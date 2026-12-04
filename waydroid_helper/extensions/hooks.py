"""Privilege-separated AUR lifecycle hook planner and transaction builder."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from waydroid_helper.extensions.models import (
    HooksSpec,
    InstalledPackage,
    OperationKind,
    Release,
)
from waydroid_helper.util.abx_reader import AbxReader
from waydroid_helper.util.log import logger

ANDROID_RUNTIME_ACTIONS = {"rm_apk", "clear_apk_data"}
HOST_ROOT_ACTIONS = {"rm_overlay_rw", "rm_data", "cp_to_data"}


@dataclass
class ExecutionPlan:
    """Batched privilege-separated execution plan for a single install/upgrade/uninstall."""

    pre_runtime_steps: list[dict[str, Any]] = field(default_factory=list)
    host_steps: list[dict[str, Any]] = field(default_factory=list)
    post_runtime_steps: list[dict[str, Any]] = field(default_factory=list)
    props_changed: bool = False


def expand_hook_vars(value: str, variables: dict[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        key = match.group(1) or match.group(2)
        return variables.get(key, match.group(0))

    return re.sub(r"\$\{(\w+)\}|\$(\w+)", replace, value)


def resolve_hook_steps(
    raw_steps: list[dict[str, Any]],
    variables: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split a hook phase into (host_steps, runtime_steps) with validated arguments."""
    var_map = variables or {}
    host_steps: list[dict[str, Any]] = []
    runtime_steps: list[dict[str, Any]] = []

    for step in raw_steps:
        for action, args in step.items():
            if action == "rm_overlay_rw":
                paths = [expand_hook_vars(str(p), var_map) for p in args]
                if paths:
                    host_steps.append({"action": "rm_overlay_rw", "paths": paths})
            elif action == "rm_data":
                paths = [expand_hook_vars(str(p), var_map) for p in args]
                if paths:
                    host_steps.append({"action": "rm_data", "paths": paths})
            elif action == "cp_to_data":
                src = expand_hook_vars(str(args["src"]), var_map)
                dest = expand_hook_vars(str(args["dest"]), var_map)
                host_steps.append({"action": "cp_to_data", "src": src, "dest": dest})
            elif action == "rm_apk":
                apks = [expand_hook_vars(str(a), var_map) for a in args]
                if apks:
                    runtime_steps.append({"action": "rm_apk", "apks": apks})
            elif action == "clear_apk_data":
                apks = [expand_hook_vars(str(a), var_map) for a in args]
                if apks:
                    runtime_steps.append({"action": "clear_apk_data", "apks": apks})
            else:
                logger.warning(f"Ignoring unknown hook action: {action}")

    return host_steps, runtime_steps


def resolve_installed_apk_data_paths(
    apks: list[str],
    waydroid_data_dir: Path,
) -> list[str]:
    """Inspect Android system/packages.xml (XML or ABX) to locate app/ directories for APK cleanup."""
    packages_xml = waydroid_data_dir / "system" / "packages.xml"
    if not packages_xml.is_file():
        return []

    try:
        with packages_xml.open("rb") as fh:
            header = fh.read(4)
            if header == b"ABX\0":
                content = AbxReader(str(packages_xml)).to_xml_string()
            else:
                fh.seek(0)
                content = fh.read().decode("utf-8", errors="replace")

        remaining = set(apks)
        paths: list[str] = []
        tree = ET.fromstring(content)
        for package in tree.findall("package"):
            name = package.get("name")
            code_path = package.get("codePath", "")
            if name not in remaining:
                continue
            path = PurePosixPath(code_path)
            app_root = PurePosixPath("/data/app")
            if path.is_relative_to(app_root) and path != app_root and ".." not in path.parts:
                if path.suffix == ".apk" and path.parent != app_root:
                    path = path.parent
                paths.append(str(path.relative_to("/data")))
            remaining.discard(name)
            if not remaining:
                break
        return paths
    except Exception as exc:
        logger.warning(f"Could not inspect {packages_xml} for APK paths: {exc}")
        return []


def install_seccomp_changes(
    extension_id: str,
    target_release: Release,
    existing_installed: InstalledPackage | None,
    conflicting_installed: list[InstalledPackage],
) -> dict[str, list[str]]:
    """Collect requester updates for the host capability check and transaction."""
    changes: dict[str, list[str]] = {
        pkg.extension_id: [] for pkg in conflicting_installed if pkg.hooks.seccomp_allow
    }
    if target_release.hooks.seccomp_allow or (existing_installed and existing_installed.hooks.seccomp_allow):
        changes[extension_id] = list(target_release.hooks.seccomp_allow)
    return changes


def build_install_execution_plan(
    operation_kind: OperationKind,
    target_release: Release,
    startdir: Path,
    archive_path: Path,
    existing_installed: InstalledPackage | None,
    conflicting_installed: list[InstalledPackage],
    extension_id: str,
    *,
    restore_seccomp: tuple[str, ...] = (),
) -> ExecutionPlan:
    """Build a unified, minimal-pkexec ExecutionPlan for install / upgrade / variant switch."""
    plan = ExecutionPlan()
    variables = {
        "startdir": str(startdir),
        "pkgdir": str(startdir / "pkg"),
        "srcdir": str(startdir / "src"),
    }

    props_to_remove: set[str] = set()
    props_to_set: dict[str, str] = dict(target_release.hooks.props)

    # 1. Remove conflicting packages first (pre_remove -> overlay removal -> post_remove).
    for conflict_pkg in conflicting_installed:
        pre_host, pre_rt = resolve_hook_steps(conflict_pkg.hooks.pre_remove)
        post_host, post_rt = resolve_hook_steps(conflict_pkg.hooks.post_remove)

        plan.pre_runtime_steps.extend(pre_rt)
        plan.pre_runtime_steps.extend(post_rt)
        plan.host_steps.extend(pre_host)
        if conflict_pkg.installed_files:
            plan.host_steps.append(
                {"action": "rm_overlay_manifest", "files": list(conflict_pkg.installed_files)}
            )
        plan.host_steps.extend(post_host)
        props_to_remove.update(conflict_pkg.props)

    # 2. Target lifecycle phase selection (fresh install vs upgrade/downgrade/reinstall/switch).
    is_upgrade_flow = operation_kind != OperationKind.INSTALL and existing_installed is not None
    if is_upgrade_flow:
        pre_phase_raw = target_release.hooks.pre_upgrade
        post_phase_raw = target_release.hooks.post_upgrade
        # Fall back to pre_install/post_install only when upgrade hooks were not explicitly provided
        # AND there are no destructive hooks, OR keep empty if upgrade needs nothing.
    else:
        pre_phase_raw = target_release.hooks.pre_install
        post_phase_raw = target_release.hooks.post_install

    pre_host, pre_rt = resolve_hook_steps(pre_phase_raw, variables)
    post_host, post_rt = resolve_hook_steps(post_phase_raw, variables)

    plan.pre_runtime_steps.extend(pre_rt)
    plan.host_steps.extend(pre_host)

    # 3. On same-extension upgrade/switch, clean previous version's overlay files before extracting new ones.
    if is_upgrade_flow and existing_installed is not None:
        if existing_installed.installed_files:
            plan.host_steps.append(
                {
                    "action": "rm_overlay_manifest",
                    "files": list(existing_installed.installed_files),
                }
            )
        props_to_remove.update(existing_installed.props)

    # 4. Extract newly built overlay archive.
    plan.host_steps.append({"action": "extract_overlay", "archive": str(archive_path)})

    # 5. Apply aggregated Waydroid properties and run offline upgrade ONCE if needed.
    # Avoid removing keys that the newly installed release is immediately setting.
    effective_remove = sorted(props_to_remove - set(props_to_set.keys()))
    if effective_remove or props_to_set:
        plan.host_steps.append(
            {
                "action": "set_props",
                "set": props_to_set,
                "remove": effective_remove,
            }
        )
        plan.host_steps.append({"action": "upgrade_offline"})
        plan.props_changed = True

    # 6. Post-install / post-upgrade hooks.
    plan.host_steps.extend(post_host)
    plan.post_runtime_steps.extend(post_rt)

    changes = install_seccomp_changes(extension_id, target_release, existing_installed, conflicting_installed)
    if changes:
        plan.host_steps.append({
            "action": "set_seccomp_allow",
            "extensions": changes,
            "restore": list(restore_seccomp),
        })
    return plan


def build_uninstall_execution_plan(
    installed: InstalledPackage, *, restore_seccomp: tuple[str, ...] = ()
) -> ExecutionPlan:
    """Build a unified, minimal-pkexec ExecutionPlan for uninstalling an extension."""
    plan = ExecutionPlan()
    hooks: HooksSpec = installed.hooks

    pre_host, pre_rt = resolve_hook_steps(hooks.pre_remove)
    post_host, post_rt = resolve_hook_steps(hooks.post_remove)

    plan.pre_runtime_steps.extend(pre_rt)
    plan.host_steps.extend(pre_host)

    if installed.installed_files:
        plan.host_steps.append(
            {"action": "rm_overlay_manifest", "files": list(installed.installed_files)}
        )

    if installed.props:
        plan.host_steps.append(
            {
                "action": "set_props",
                "set": {},
                "remove": sorted(set(installed.props)),
            }
        )
        plan.host_steps.append({"action": "upgrade_offline"})
        plan.props_changed = True

    plan.host_steps.extend(post_host)
    plan.post_runtime_steps.extend(post_rt)
    if hooks.seccomp_allow:
        plan.host_steps.append({
            "action": "set_seccomp_allow",
            "extensions": {installed.extension_id: []},
            "restore": list(restore_seccomp),
        })
    return plan
