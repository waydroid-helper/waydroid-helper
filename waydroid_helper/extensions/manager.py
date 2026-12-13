"""Orchestrator for v2 extension catalog, compatibility/conflict resolution, and transactions."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from collections.abc import Awaitable, Callable
from gettext import gettext as _
from pathlib import Path
from typing import TYPE_CHECKING, Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import GLib, GObject

from waydroid_helper.extensions.downloader import ExtensionDownloader
from waydroid_helper.extensions.hooks import (
    ExecutionPlan,
    build_install_execution_plan,
    build_uninstall_execution_plan,
    resolve_installed_apk_data_paths,
)
from waydroid_helper.extensions.models import (
    Catalog,
    Category,
    CompatibilityReport,
    ConflictInfo,
    Extension,
    ExtensionManagerState,
    InstalledPackage,
    OperationKind,
    OperationPlan,
    Release,
    SystemdUserHooks,
    Variant,
)
from waydroid_helper.extensions.repository import ExtensionRepository
from waydroid_helper.extensions.resolver import (
    check_compatibility,
    detect_conflicts,
    find_available_update,
    has_compatible_release,
    plan_install,
    plan_uninstall,
    recommend_release,
    recommend_variant,
)
from waydroid_helper.extensions.systemd_user import SystemdUserTransaction
from waydroid_helper.models import SessionState as WaydroidState
from waydroid_helper.util.arch import host as detect_host_arch
from waydroid_helper.util.host import (
    FLATPAK, check_host_components, host_command, host_data_dir, host_environment, system_command,
)
from waydroid_helper.util.log import logger
from waydroid_helper.util.state_waiter import wait_for_state
from waydroid_helper.util.task import Task

if TYPE_CHECKING:
    from waydroid_helper.waydroid import Waydroid

ANDROID_VERSION_TO_SDK: dict[str, str] = {
    "11": "30",
    "12": "31",
    "12L": "32",
    "13": "33",
    "14": "34",
    "15": "35",
}

LineHandler = Callable[[str], Awaitable[bool] | None]
CommandRunner = Callable[
    [list[str], dict[str, str] | None, LineHandler | None],
    Awaitable[int],
]


async def default_command_runner(
    argv: list[str],
    env: dict[str, str] | None = None,
    on_line: LineHandler | None = None,
) -> int:
    proc = await asyncio.create_subprocess_exec(
        *system_command(argv, env=env),
        stdin=asyncio.subprocess.PIPE if "run_tx" in argv else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=host_environment(env, system_path=not FLATPAK),
    )
    assert proc.stdout is not None
    try:
        async for raw_line in proc.stdout:
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            answer = on_line(line) if on_line else None
            if answer is not None:
                accepted = await answer
                assert proc.stdin is not None
                proc.stdin.write(b"ok\n" if accepted else b"abort\n")
                await proc.stdin.drain()
        return await proc.wait()
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
        if proc.returncode is None:
            # EOF tells the worker to roll back, including when this task is cancelled.
            await proc.communicate()


class ExtensionManager(GObject.Object):
    """High-level v2 extension manager with GObject signals for reactive GTK4 UI."""

    __gsignals__ = {
        "catalog-updated": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "installed-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "operation-started": (GObject.SignalFlags.RUN_FIRST, None, (str, str, str)),
        "operation-progress": (
            GObject.SignalFlags.RUN_FIRST,
            None,
            (str, str, str, str, float),
        ),
        "operation-log": (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
        "operation-completed": (GObject.SignalFlags.RUN_FIRST, None, (str, str, str, str)),
        "operation-failed": (GObject.SignalFlags.RUN_FIRST, None, (str, str, str)),
    }

    state = GObject.Property(type=object)
    waydroid: Any = GObject.Property(type=object)

    def __init__(
        self,
        waydroid: "Waydroid | Any | None" = None,
        *,
        storage_dir: str | Path | None = None,
        cache_dir: str | Path | None = None,
        remote_base: str | None = None,
        host_arch: str | None = None,
        command_runner: CommandRunner | None = None,
        auto_init: bool = True,
    ) -> None:
        super().__init__()
        self.state = ExtensionManagerState.UNINITIALIZED
        self.error_message: str = ""
        if waydroid is not None:
            self.set_property("waydroid", waydroid)

        project_name = os.getenv("PROJECT_NAME", "waydroid-helper")
        self.repository = ExtensionRepository(storage_dir, remote_base=remote_base)
        self.storage_dir = self.repository.storage_dir
        self.cache_dir = Path(
            cache_dir or os.path.join(GLib.get_user_cache_dir(), project_name)
        )
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        self.arch: str = host_arch or detect_host_arch()
        self.downloader = ExtensionDownloader(self.cache_dir, self.repository)
        self._run_command: CommandRunner = command_runner or default_command_runner

        self.catalog: Catalog = Catalog.empty()
        self.installed: dict[str, InstalledPackage] = {}

        # Lock ordering: always acquire _fetch_lock before _lock, never the reverse.
        # _fetch_lock serializes remote metadata fetches so slow network I/O never blocks _lock.
        self._fetch_lock = asyncio.Lock()
        self._lock = asyncio.Lock()
        self._task = Task()
        self._active_op: tuple[str, str, str] | None = None
        self._last_progress: dict[str, tuple[str, str, float]] = {}
        self._operation_logs: dict[str, list[str]] = {}

        if auto_init:
            self._task.create_task(self.initialize())

    @property
    def current_android_version(self) -> str:
        if self.waydroid is None:
            return ""
        try:
            return str(self.waydroid.get_android_version() or "")
        except Exception:
            return ""

    @property
    def active_operation(self) -> tuple[str, str, str] | None:
        return self._active_op

    def is_busy(self) -> bool:
        return self._active_op is not None

    def get_operation_logs(self, extension_id: str) -> list[str]:
        return list(self._operation_logs.get(extension_id, []))

    def get_last_progress(self, extension_id: str) -> tuple[str, str, float] | None:
        return self._last_progress.get(extension_id)

    def android_version_to_sdk(self, android_version: str) -> str:
        if android_version in ANDROID_VERSION_TO_SDK:
            return ANDROID_VERSION_TO_SDK[android_version]
        logger.warning(f"Unknown Android version '{android_version}', falling back to SDK 30")
        return "30"

    async def _commit_catalog(self, catalog: Catalog) -> None:
        installed = await self.repository.load_installed(catalog)
        catalog_changed = catalog != self.catalog
        installed_changed = installed != self.installed
        was_ready = self.state == ExtensionManagerState.READY

        self.catalog, self.installed = catalog, installed
        self.error_message = ""
        self.state = ExtensionManagerState.READY

        if catalog_changed or not was_ready:
            self.emit("catalog-updated")
        if installed_changed or not was_ready:
            self.emit("installed-changed")

    async def initialize(self) -> None:
        async with self._fetch_lock:
            async with self._lock:
                self.state = ExtensionManagerState.LOADING
                self.error_message = ""
            try:
                catalog = await self.repository.load_or_fetch_index()
                async with self._lock:
                    await self._commit_catalog(catalog)
            except Exception as exc:
                logger.error(f"Failed to initialize ExtensionManager: {exc}")
                async with self._lock:
                    self.error_message = str(exc)
                    # Installed records carry their own removal hooks and file lists.
                    # Keep uninstall available even on the first launch without an index.
                    try:
                        self.installed = await self.repository.load_installed(self.catalog)
                    except Exception as records_error:
                        logger.error(f"Failed to load installed extensions: {records_error}")
                    self.state = ExtensionManagerState.ERROR
                    self.emit("installed-changed")

    async def refresh_catalog(self) -> bool:
        async with self._fetch_lock:
            try:
                catalog = await self.repository.fetch_remote_index()
                async with self._lock:
                    await self._commit_catalog(catalog)
                return True
            except Exception as exc:
                logger.error(f"Failed to refresh v2 extension catalog: {exc}")
                async with self._lock:
                    self.error_message = str(exc)
                    if self.state != ExtensionManagerState.READY:
                        self.state = ExtensionManagerState.ERROR
                return False

    # --- Query helpers ---

    def get_categories(self) -> list[Category]:
        return list(self.catalog.categories)

    def get_extensions(
        self,
        *,
        category_id: str | None = None,
        query: str = "",
        compatible_only: bool = False,
    ) -> list[Extension]:
        results: list[Extension] = []
        for ext in self.catalog.extensions:
            if category_id and ext.category != category_id:
                continue
            if query and not ext.match_query(query):
                category = self.catalog.get_category(ext.category)
                if category is None or query.strip().casefold() not in category.name.casefold():
                    continue
            if compatible_only and not self.has_compatible_release(ext):
                continue
            results.append(ext)
        return results

    def get_extension(self, extension_id: str) -> Extension | None:
        return self.catalog.get_extension(extension_id)

    def get_installed(self, extension_id: str) -> InstalledPackage | None:
        return self.installed.get(extension_id)

    def list_installed(self) -> list[InstalledPackage]:
        return list(self.installed.values())

    def is_installed(self, extension_id: str, release_id: str | None = None) -> bool:
        inst = self.installed.get(extension_id)
        if inst is None:
            return False
        if release_id is None:
            return True
        return inst.release_id == release_id

    def check_compatibility(self, release: Release) -> CompatibilityReport:
        return check_compatibility(release, self.arch, self.current_android_version)

    def has_compatible_release(
        self, extension: Extension, variant_id: str | None = None
    ) -> bool:
        return has_compatible_release(
            extension, self.arch, self.current_android_version, variant_id
        )

    def recommend_variant(self, extension: Extension) -> Variant | None:
        return recommend_variant(extension, self.arch, self.current_android_version)

    def recommend_release(
        self, extension: Extension, variant_id: str | None = None
    ) -> Release | None:
        return recommend_release(
            extension, self.arch, self.current_android_version, variant_id
        )

    def detect_conflicts(self, extension: Extension) -> list[ConflictInfo]:
        return detect_conflicts(extension, self.installed, self.catalog)

    def find_update(self, extension_id: str) -> Release | None:
        ext = self.catalog.get_extension(extension_id)
        inst = self.installed.get(extension_id)
        if ext is None or inst is None:
            return None
        return find_available_update(ext, inst, self.arch, self.current_android_version)

    def list_updatable(self) -> list[tuple[Extension, InstalledPackage, Release]]:
        updates: list[tuple[Extension, InstalledPackage, Release]] = []
        for ext_id, inst in self.installed.items():
            ext = self.catalog.get_extension(ext_id)
            if ext is None:
                continue
            newer = find_available_update(ext, inst, self.arch, self.current_android_version)
            if newer is not None:
                updates.append((ext, inst, newer))
        return updates

    @staticmethod
    def _lookup_release(
        catalog: Catalog, extension_id: str, release_id: str
    ) -> tuple[Extension, Release]:
        ext = catalog.get_extension(extension_id)
        if ext is None:
            raise KeyError(f"Unknown extension: {extension_id}")
        rel = ext.get_release(release_id)
        if rel is None:
            raise KeyError(f"Unknown release {release_id} for extension {extension_id}")
        return ext, rel

    def plan_install(self, extension_id: str, release_id: str) -> OperationPlan:
        ext, rel = self._lookup_release(self.catalog, extension_id, release_id)
        return plan_install(
            ext, rel, self.installed, self.catalog, self.arch, self.current_android_version
        )

    async def prepare_install(self, extension_id: str, release_id: str) -> OperationPlan:
        async with self._fetch_lock:
            try:
                catalog = await self.repository.fetch_remote_index()
            except Exception as exc:
                logger.error(f"Failed to refresh v2 extension catalog: {exc}")
                async with self._lock:
                    self.error_message = str(exc)
                    if self.state != ExtensionManagerState.READY:
                        self.state = ExtensionManagerState.ERROR
                message = _("Could not refresh the extension catalog.")
                raise RuntimeError(f"{message}\n{exc}") from exc

            try:
                _ext, rel = self._lookup_release(catalog, extension_id, release_id)
            except KeyError:
                async with self._lock:
                    await self._commit_catalog(catalog)
                raise

            hooks = await self.repository.fetch_release_hooks(rel)
            fresh_catalog = catalog.with_release_hooks(extension_id, release_id, hooks)

            async with self._lock:
                await self._commit_catalog(fresh_catalog)
                return self.plan_install(extension_id, release_id)

    def plan_uninstall(self, extension_id: str) -> OperationPlan:
        inst = self.installed.get(extension_id)
        if inst is None:
            raise KeyError(f"Extension {extension_id} is not installed")
        return plan_uninstall(self.catalog.get_extension(extension_id), inst)

    def seccomp_release_candidates(self, plan: OperationPlan) -> tuple[str, ...]:
        """Return syscalls whose last installed requester leaves in this operation."""
        replaced_ids = {conflict.extension_id for conflict in plan.conflicts_to_remove}
        replaced_ids.add(plan.extension.id)
        outgoing: set[str] = set()
        remaining: set[str] = set()

        # Installed records retain the requested syscalls after a release leaves the catalog.
        for package in self.installed.values():
            if package.extension_id in replaced_ids:
                outgoing.update(package.hooks.seccomp_allow)
            else:
                remaining.update(package.hooks.seccomp_allow)
        if plan.target_release is not None:
            remaining.update(plan.target_release.hooks.seccomp_allow)
        return tuple(sorted(outgoing - remaining))

    def _confirmed_seccomp_restore(
        self, plan: OperationPlan, approved: tuple[str, ...]
    ) -> tuple[str, ...]:
        # Recheck the user's selection under the operation lock. Another operation
        # may have changed the installed requesters since the dialog was opened.
        return tuple(name for name in self.seccomp_release_candidates(plan) if name in approved)

    # --- Internal execution helpers ---

    def _emit_progress(
        self,
        extension_id: str,
        release_id: str,
        stage: str,
        message: str,
        fraction: float,
    ) -> None:
        clamped = max(0.0, min(1.0, fraction))
        self._last_progress[extension_id] = (stage, message, clamped)
        self.emit("operation-progress", extension_id, release_id, stage, message, clamped)

    def _emit_log(self, extension_id: str, line: str) -> None:
        buf = self._operation_logs.setdefault(extension_id, [])
        buf.append(line)
        if len(buf) > 1000:
            del buf[: len(buf) - 1000]
        self.emit("operation-log", extension_id, line)

    def _fail_operation(self, extension_id: str, release_id: str, error: Exception) -> None:
        self._emit_log(extension_id, f"ERROR: {error}")
        last = self.get_last_progress(extension_id)
        self._emit_progress(extension_id, release_id, "failed", _("Operation failed: {0}").format(error),
                            last[2] if last else 0.0)
        self._active_op = None
        self.emit("operation-failed", extension_id, release_id, str(error))

    def _cli_path(self) -> str:
        return os.environ.get("WAYDROID_CLI_PATH", "waydroid-cli")

    def _waydroid_data_dir(self) -> Path:
        return host_data_dir() / "waydroid" / "data"

    async def _set_session(self, running: bool) -> None:
        waydroid = self.waydroid
        if waydroid is None:
            return
        target = WaydroidState.RUNNING if running else WaydroidState.STOPPED
        if waydroid.state == target or (not running and waydroid.state == WaydroidState.UNINITIALIZED):
            return
        change = waydroid.start_session if running else waydroid.stop_session
        if not await change():
            raise RuntimeError(_("Could not start Waydroid") if running else _("Could not stop Waydroid"))
        if waydroid.state != target and not await wait_for_state(waydroid, target):
            raise RuntimeError(_("Timed out waiting for the Waydroid session"))

    async def _prepare_runtime(self) -> None:
        await self._set_session(True)
        if self.waydroid is None or not await self.waydroid.wait_for_boot(timeout=30):
            raise RuntimeError(_("Android did not finish booting"))

    async def _execute_plan_transactions(
        self,
        extension_id: str,
        release_id: str,
        exec_plan: ExecutionPlan,
        *,
        new: InstalledPackage | None,
        removed: list[InstalledPackage],
        host_progress_range: tuple[float, float],
    ) -> None:
        steps = []
        checkpoints: dict[int, str] = {}
        for phase, batch in (
            ("pre_hooks", exec_plan.pre_runtime_steps),
            ("applying", exec_plan.host_steps),
            ("post_hooks", exec_plan.post_runtime_steps),
        ):
            if batch:
                checkpoints[len(steps)] = phase
            for step in batch:
                if step["action"] == "rm_apk":
                    paths = resolve_installed_apk_data_paths(step["apks"], self._waydroid_data_dir())
                    if paths:
                        steps.append({"action": "rm_data", "paths": paths})
                steps.append(step)
        checkpoints[len(steps)] = "commit"
        was_running = self.waydroid is not None and self.waydroid.state == WaydroidState.RUNNING
        previous = list(removed)
        if new and (replaced := self.installed.get(new.extension_id)) is not None:
            previous.append(replaced)
        incoming = new.hooks.systemd_user if new else SystemdUserHooks()
        if new and (missing := set(incoming.paths) - set(new.installed_files)):
            raise ValueError(
                _("Package is missing the following systemd user units. {0}").format(", ".join(sorted(missing)))
            )
        if incoming.paths:
            replaced_ids = {package.extension_id for package in previous}
            other_units = {
                path for extension_id, package in self.installed.items()
                if extension_id not in replaced_ids
                for path in package.hooks.systemd_user.paths
            }
            if duplicate := set(incoming.paths) & other_units:
                raise ValueError(
                    _("Another installed extension owns the following systemd user units. {0}").format(
                        ", ".join(sorted(duplicate))
                    )
                )
        outgoing = tuple(path for package in previous for path in package.hooks.systemd_user.paths)

        try:
            with self.repository.installed_transaction(new, removed) as commit_records:
                if steps:
                    await self._run_transaction(
                        extension_id, release_id, steps, checkpoints, was_running,
                        host_progress_range, commit_records, incoming, outgoing,
                    )
                else:
                    commit_records()
            for pkg in removed:
                self.installed.pop(pkg.extension_id, None)
            if new:
                self.installed[new.extension_id] = new
        finally:
            if exec_plan.props_changed and self.waydroid is not None:
                try:
                    await self.waydroid.retry_load_privileged_properties()
                    if any(step.get("config") for step in steps):
                        await self.waydroid.retry_load_waydroid_properties()
                except Exception as exc:
                    logger.warning(f"Could not refresh Waydroid properties: {exc}")

    async def _run_transaction(
        self, extension_id: str, release_id: str, steps: list[dict[str, Any]],
        checkpoints: dict[int, str], was_running: bool,
        progress_range: tuple[float, float], commit_records: Callable[[], None],
        incoming: SystemdUserHooks, outgoing: tuple[str, ...],
    ) -> None:
        current_phase = ""
        completed = False
        phase_error: Exception | None = None
        last_error = ""
        expected_phases = iter(checkpoints.values())

        async def run_host(argv: list[str]) -> list[str]:
            output: list[str] = []

            def capture(line: str) -> None:
                output.append(line)
                self._emit_log(extension_id, line)

            self._emit_log(extension_id, f"$ {' '.join(argv)}")
            rc = await self._run_command(host_command(*argv), None, capture)
            if rc != 0:
                raise RuntimeError(
                    "\n".join(output) or _("{0} failed with exit code {1}").format(argv[0], rc)
                )
            return output

        systemd = SystemdUserTransaction(incoming, outgoing, run_host)

        async def on_phase(phase: str) -> bool:
            nonlocal current_phase, completed, phase_error
            try:
                if phase == "rollback":
                    await self._set_session(False)
                    await systemd.deactivate_incoming()
                    return True
                if phase != next(expected_phases, None):
                    raise RuntimeError(_("Unexpected transaction phase"))
                current_phase = phase
                if phase == "applying":
                    await self._set_session(False)
                    await systemd.deactivate_previous()
                elif phase == "pre_hooks":
                    await self._prepare_runtime()
                elif phase == "post_hooks":
                    await systemd.activate()
                    await self._prepare_runtime()
                elif phase == "commit":
                    await systemd.activate()
                    await self._set_session(was_running)
                    commit_records()
                    completed = True
                return True
            except Exception as exc:
                phase_error = exc
                return False

        def on_line(line: str) -> Awaitable[bool] | None:
            nonlocal last_error
            self._emit_log(extension_id, line)
            if line.startswith("[TX_PHASE] "):
                return on_phase(line.removeprefix("[TX_PHASE] "))
            if line.startswith("Error: "):
                last_error = line.removeprefix("Error: ")
            if line.startswith("[TX_STEP "):
                header, action = line.split("] ", 1)
                step_index = int(header.removeprefix("[TX_STEP ").split("/")[0])
                start, end = progress_range
                self._emit_progress(
                    extension_id, release_id, current_phase,
                    _("Executing {0} ({1}/{2})...").format(action, step_index, len(steps)),
                    start + (end - start) * step_index / len(steps),
                )
            return None

        tx_dir = self.cache_dir / "extensions_v2" / "tx"
        tx_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", dir=tx_dir) as plan:
            json.dump({"steps": steps, "checkpoints": checkpoints}, plan)
            plan.flush()
            try:
                rc = await self._run_command(["pkexec", self._cli_path(), "run_tx", plan.name], None, on_line)
                if phase_error:
                    raise phase_error
                if rc == 126 and not current_phase and not last_error:
                    raise RuntimeError(_("Administrator authorization was cancelled."))
                if rc != 0 or not completed:
                    raise RuntimeError(last_error or _("Privileged transaction failed with exit code {0}").format(rc))
            except BaseException:
                if current_phase:
                    await systemd.restore()
                    await self._set_session(was_running)
                raise

    # --- Public transactional operations ---

    async def install_release(
        self,
        extension_id: str,
        release_id: str,
        *,
        remove_conflicts: bool = True,
        restore_seccomp: tuple[str, ...] = (),
        confirmed_plan: OperationPlan | None = None,
    ) -> OperationPlan:
        if confirmed_plan is None:
            confirmed_plan = await self.prepare_install(extension_id, release_id)

        async with self._lock:
            plan = self.plan_install(extension_id, release_id)
            if plan != confirmed_plan:
                raise RuntimeError(_("The installation plan changed. Select the release again."))
            assert plan.target_release is not None
            release = plan.target_release

            if plan.conflicts_to_remove and not remove_conflicts:
                names = ", ".join(c.display_name for c in plan.conflicts_to_remove)
                raise RuntimeError(_("Conflicting extensions installed: {0}").format(names))

            conflicting_pkgs = [
                self.installed[c.extension_id]
                for c in plan.conflicts_to_remove
                if c.extension_id in self.installed
            ]
            await check_host_components()
            self._active_op = (extension_id, release.id, plan.kind.value)
            self._operation_logs[extension_id] = []
            self.emit("operation-started", extension_id, release.id, plan.kind.value)

            work_dir = None
            try:
                # Stage 1: Streaming download & checksum verification (0% -> 35%).
                self._emit_progress(
                    extension_id,
                    release.id,
                    "downloading",
                    _("Downloading {0} {1}...").format(plan.extension.name, release.version),
                    0.02,
                )
                self._emit_log(
                    extension_id,
                    f"Starting {plan.kind.value} for {extension_id}@{release.id}",
                )

                def on_dl_progress(fname: str, downloaded: int, total: int) -> None:
                    if total > 0:
                        ratio = downloaded / total
                        mb_done = downloaded / (1024 * 1024)
                        mb_tot = total / (1024 * 1024)
                        msg = _("Downloading {0} ({1:.1f} / {2:.1f} MB)").format(
                            fname, mb_done, mb_tot
                        )
                        frac = 0.05 + 0.30 * ratio
                    else:
                        mb_done = downloaded / (1024 * 1024)
                        msg = _("Downloading {0} ({1:.1f} MB)").format(fname, mb_done)
                        frac = 0.20
                    self._emit_progress(extension_id, release.id, "downloading", msg, frac)

                self.cache_dir.mkdir(parents=True, exist_ok=True)
                work_dir = tempfile.TemporaryDirectory(prefix="extension-build-", dir=self.cache_dir)
                startdir = Path(work_dir.name)
                await self.downloader.download_release(
                    extension_id, release, self.arch, startdir, on_progress=on_dl_progress
                )
                self._emit_log(extension_id, f"Downloaded release assets to {startdir}")

                # Stage 2: Unprivileged fakeroot build (35% -> 55%).
                self._emit_progress(
                    extension_id,
                    release.id,
                    "building",
                    _("Building package in fakeroot..."),
                    0.38,
                )
                build_argv = [
                    self._cli_path(),
                    "call_package",
                    str(startdir),
                    release.package_name,
                    release.version,
                ]
                build_env = {
                    "CARCH": self.arch,
                    "SDK": self.android_version_to_sdk(self.current_android_version),
                }
                self._emit_log(extension_id, f"$ {' '.join(build_argv)}")
                rc = await self._run_command(
                    build_argv,
                    build_env,
                    lambda line: self._emit_log(extension_id, line),
                )
                if rc != 0:
                    raise RuntimeError(_("Package build failed with exit code {0}").format(rc))

                archive_path = startdir / f"{release.package_name}-{release.version}.tar.gz"
                manifest_path = startdir / "manifest.json"
                if not archive_path.is_file():
                    raise FileNotFoundError(f"Built package archive missing: {archive_path}")
                if not manifest_path.is_file():
                    raise FileNotFoundError(f"Built package manifest missing: {manifest_path}")

                manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
                raw_files = manifest_data.get("files")
                if not isinstance(raw_files, list):
                    raise ValueError(f"Invalid package manifest: {manifest_path}")
                installed_files = [str(f) for f in raw_files]

                # Stage 3: Privilege-separated batched transaction (55% -> 98%).
                exec_plan = build_install_execution_plan(
                    operation_kind=plan.kind,
                    target_release=release,
                    startdir=startdir,
                    archive_path=archive_path,
                    existing_installed=plan.existing_installed,
                    conflicting_installed=conflicting_pkgs,
                    restore_seccomp=self._confirmed_seccomp_restore(plan, restore_seccomp),
                )
                legacy_dir_name = (
                    plan.existing_installed.legacy_dir_name
                    if plan.existing_installed is not None
                    else None
                )
                new_record = InstalledPackage(
                    extension_id=extension_id,
                    release_id=release.id,
                    version=release.version,
                    variant=release.variant,
                    package_name=release.package_name,
                    installed_files=installed_files,
                    props=sorted(release.hooks.props),
                    gpu_driver=plan.extension.gpu_driver,
                    provides=list(plan.extension.provides),
                    conflicts=list(plan.extension.conflicts),
                    hooks=release.hooks,
                    installed_at=int(time.time()),
                    legacy_dir_name=legacy_dir_name,
                )
                await self._execute_plan_transactions(
                    extension_id, release.id, exec_plan, new=new_record, removed=conflicting_pkgs,
                    host_progress_range=(0.55, 0.97),
                )

                self._emit_progress(
                    extension_id, release.id, "completed", _("Completed"), 1.0
                )
                self._emit_log(extension_id, f"Successfully completed {plan.kind.value}.")
                self._active_op = None
                self.emit("installed-changed")
                self.emit(
                    "operation-completed",
                    extension_id,
                    release.id,
                    plan.kind.value,
                    json.dumps(list(plan.notices), ensure_ascii=False),
                )
                return plan
            except Exception as exc:
                logger.error(f"Operation failed for {extension_id}@{release.id}: {exc}")
                self._fail_operation(extension_id, release.id, exc)
                raise
            finally:
                self._active_op = None
                if work_dir is not None:
                    work_dir.cleanup()

    async def uninstall_extension(
        self, extension_id: str, *, restore_seccomp: tuple[str, ...] = (), config_changes: dict[str, str] | None = None
    ) -> OperationPlan:
        async with self._lock:
            plan = self.plan_uninstall(extension_id)
            assert plan.existing_installed is not None
            inst = plan.existing_installed
            exec_plan = build_uninstall_execution_plan(
                inst, restore_seccomp=self._confirmed_seccomp_restore(plan, restore_seccomp),
                config_changes=config_changes,
            )
            if exec_plan.pre_runtime_steps or exec_plan.host_steps or exec_plan.post_runtime_steps:
                await check_host_components()

            self._active_op = (extension_id, inst.release_id, OperationKind.UNINSTALL.value)
            self._operation_logs[extension_id] = []
            self.emit(
                "operation-started",
                extension_id,
                inst.release_id,
                OperationKind.UNINSTALL.value,
            )

            try:
                self._emit_progress(
                    extension_id,
                    inst.release_id,
                    "uninstalling",
                    _("Uninstalling {0}...").format(plan.extension.name),
                    0.10,
                )
                self._emit_log(
                    extension_id,
                    f"Starting uninstall for {extension_id}@{inst.release_id}",
                )

                await self._execute_plan_transactions(
                    extension_id,
                    inst.release_id,
                    exec_plan,
                    new=None,
                    removed=[inst],
                    host_progress_range=(0.20, 0.85),
                )

                self._emit_progress(
                    extension_id, inst.release_id, "completed", _("Uninstalled"), 1.0
                )
                self._emit_log(extension_id, "Uninstallation completed.")
                self._active_op = None
                self.emit("installed-changed")
                self.emit(
                    "operation-completed",
                    extension_id,
                    inst.release_id,
                    OperationKind.UNINSTALL.value,
                    json.dumps(list(plan.notices), ensure_ascii=False),
                )
                return plan
            except Exception as exc:
                logger.error(f"Uninstall failed for {extension_id}: {exc}")
                self._fail_operation(extension_id, inst.release_id, exc)
                raise
            finally:
                self._active_op = None
