"""Compatibility checks, conflict resolution, variant/version recommendation, and update detection."""

from __future__ import annotations

from gettext import gettext as _

from waydroid_helper.extensions.models import (
    Catalog,
    CompatibilityReport,
    ConflictInfo,
    Extension,
    InstalledPackage,
    OperationKind,
    OperationPlan,
    Release,
    Variant,
)


def check_compatibility(
    release: Release,
    current_arch: str,
    current_android_version: str,
) -> CompatibilityReport:
    messages: list[str] = []

    arch_ok = True
    if release.arch and current_arch and current_arch not in release.arch:
        arch_ok = False
        messages.append(
            _("Hardware architecture mismatch. Supported: {0}, Current: {1}").format(
                ", ".join(release.arch), current_arch
            )
        )

    android_ok = True
    if (
        release.android_versions
        and current_android_version
        and current_android_version not in release.android_versions
    ):
        android_ok = False
        messages.append(
            _("Android version mismatch. Supported: {0}, Current: {1}").format(
                ", ".join(release.android_versions), current_android_version
            )
        )

    return CompatibilityReport(
        arch_compatible=arch_ok,
        android_compatible=android_ok,
        supported_archs=release.arch,
        current_arch=current_arch,
        supported_android_versions=release.android_versions,
        current_android_version=current_android_version,
        messages=tuple(messages),
    )


def has_compatible_release(
    extension: Extension,
    current_arch: str,
    current_android_version: str,
    variant_id: str | None = None,
) -> bool:
    for rel in extension.releases_for_variant(variant_id):
        if check_compatibility(rel, current_arch, current_android_version).is_compatible:
            return True
    return False


def recommend_variant(
    extension: Extension,
    current_arch: str,
    current_android_version: str,
) -> Variant | None:
    if not extension.variants:
        return None

    # 1. Recommended variant that has a compatible release.
    for variant in extension.variants:
        if variant.recommended and has_compatible_release(
            extension, current_arch, current_android_version, variant.id
        ):
            return variant

    # 2. Any variant that has a compatible release.
    for variant in extension.variants:
        if has_compatible_release(
            extension, current_arch, current_android_version, variant.id
        ):
            return variant

    # 3. Marked recommended even if incompatible.
    for variant in extension.variants:
        if variant.recommended:
            return variant

    return extension.variants[0]


def recommend_release(
    extension: Extension,
    current_arch: str,
    current_android_version: str,
    variant_id: str | None = None,
) -> Release | None:
    effective_variant = variant_id
    if effective_variant is None and extension.has_variants:
        rec_var = recommend_variant(extension, current_arch, current_android_version)
        effective_variant = rec_var.id if rec_var else None

    candidates = extension.releases_for_variant(effective_variant)
    if not candidates:
        candidates = list(extension.releases)
    if not candidates:
        return None

    for rel in candidates:
        if check_compatibility(rel, current_arch, current_android_version).is_compatible:
            return rel
    return candidates[0]


def detect_conflicts(
    extension: Extension,
    installed_map: dict[str, InstalledPackage],
    catalog: Catalog,
) -> list[ConflictInfo]:
    """Detect conflicts with OTHER installed extensions (never flags self)."""
    target_provides = {extension.id, *extension.provides}
    target_conflicts = set(extension.conflicts)

    conflicts: list[ConflictInfo] = []
    for inst_id, inst in installed_map.items():
        if inst_id == extension.id:
            continue

        inst_provides = {inst.extension_id, inst.package_name, *inst.provides}
        inst_conflicts = set(inst.conflicts)

        reasons = sorted((target_conflicts & inst_provides) | (inst_conflicts & target_provides))
        if reasons:
            inst_ext = catalog.get_extension(inst.extension_id)
            display_name = inst_ext.name if inst_ext else inst.package_name
            conflicts.append(
                ConflictInfo(
                    extension_id=inst.extension_id,
                    display_name=display_name,
                    installed_version=inst.version,
                    installed_variant=inst.variant,
                    reasons=tuple(reasons),
                )
            )

    return conflicts


def find_available_update(
    extension: Extension,
    installed: InstalledPackage,
    current_arch: str,
    current_android_version: str,
) -> Release | None:
    """Return a newer compatible release for the same extension & variant, if any."""
    variant_releases = extension.releases_for_variant(installed.variant)
    compatible = [
        r
        for r in variant_releases
        if check_compatibility(r, current_arch, current_android_version).is_compatible
    ]
    if not compatible:
        return None

    latest = compatible[0]
    if latest.id == installed.release_id:
        return None

    # Releases are ordered newest-first; if installed release is present later in list, latest is newer.
    installed_idx = next(
        (idx for idx, r in enumerate(variant_releases) if r.id == installed.release_id),
        None,
    )
    latest_idx = next(
        (idx for idx, r in enumerate(variant_releases) if r.id == latest.id),
        None,
    )
    if installed_idx is not None and latest_idx is not None:
        return latest if latest_idx < installed_idx else None

    # Installed version not in catalog (e.g. removed historical version); suggest latest compatible.
    return latest


def classify_install_operation(
    extension: Extension,
    target_release: Release,
    existing: InstalledPackage | None,
) -> OperationKind:
    if existing is None:
        return OperationKind.INSTALL
    if existing.release_id == target_release.id:
        return OperationKind.REINSTALL
    if existing.variant != target_release.variant:
        return OperationKind.SWITCH_VARIANT

    same_variant = extension.releases_for_variant(target_release.variant)
    ids = [r.id for r in same_variant]
    if existing.release_id in ids and target_release.id in ids:
        if ids.index(target_release.id) < ids.index(existing.release_id):
            return OperationKind.UPGRADE
        return OperationKind.DOWNGRADE
    return OperationKind.UPGRADE


def plan_install(
    extension: Extension,
    target_release: Release,
    installed_map: dict[str, InstalledPackage],
    catalog: Catalog,
    current_arch: str,
    current_android_version: str,
) -> OperationPlan:
    existing = installed_map.get(extension.id)
    kind = classify_install_operation(extension, target_release, existing)
    conflicts = detect_conflicts(extension, installed_map, catalog)
    compat = check_compatibility(target_release, current_arch, current_android_version)

    notices: list[str] = []
    if kind == OperationKind.INSTALL:
        if notice := target_release.hooks.notices.get("post_install"):
            notices.append(notice)
    else:
        if notice := target_release.hooks.notices.get("post_upgrade") or target_release.hooks.notices.get("post_install"):
            notices.append(notice)

    return OperationPlan(
        kind=kind,
        extension=extension,
        target_release=target_release,
        existing_installed=existing,
        conflicts_to_remove=tuple(conflicts),
        compatibility=compat,
        notices=tuple(notices),
    )


def plan_uninstall(
    extension: Extension | None,
    installed: InstalledPackage,
) -> OperationPlan:
    placeholder_ext = extension or Extension(
        id=installed.extension_id,
        name=installed.package_name,
        category="other",
    )
    notices: list[str] = []
    if notice := installed.hooks.notices.get("post_remove"):
        notices.append(notice)
    return OperationPlan(
        kind=OperationKind.UNINSTALL,
        extension=placeholder_ext,
        target_release=None,
        existing_installed=installed,
        conflicts_to_remove=(),
        compatibility=None,
        notices=tuple(notices),
    )
