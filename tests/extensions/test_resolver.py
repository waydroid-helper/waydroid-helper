"""Tests for compatibility checking, conflict resolution, variant recommendation, and update detection."""

from __future__ import annotations

from waydroid_helper.extensions.models import (
    Catalog,
    InstalledPackage,
    OperationKind,
)
from waydroid_helper.extensions.resolver import (
    check_compatibility,
    detect_conflicts,
    find_available_update,
    plan_install,
    recommend_release,
    recommend_variant,
)


def make_catalog() -> Catalog:
    return Catalog.from_dict(
        {
            "schema_version": 2,
            "generated_at": "2026-12-01T00:00:00Z",
            "categories": [
                {"id": "arm_translation", "name": "Arm Translation", "order": 10},
                {"id": "gapps", "name": "GApps", "order": 20},
                {"id": "microg", "name": "MicroG", "order": 30},
                {"id": "root", "name": "Root Manager", "order": 40},
            ],
            "extensions": [
                {
                    "id": "houdini",
                    "name": "Houdini",
                    "category": "arm_translation",
                    "provides": ["arm_translation", "houdini"],
                    "conflicts": ["arm_translation"],
                    "variants": [
                        {"id": "hpe-14", "name": "HPE 14", "recommended": True},
                        {"id": "wsa11", "name": "WSA 11"},
                    ],
                    "releases": [
                        {
                            "id": "hpe-14/1.3",
                            "package_name": "houdini-hpe-14",
                            "version": "1.3",
                            "variant": "hpe-14",
                            "path": "v2/packages/houdini/versions/hpe-14--1.3",
                            "android_versions": ["13"],
                            "arch": ["x86_64"],
                            "created_at": 300,
                            "files": ["EXTENSION"],
                            "sources": {"any": []},
                        },
                        {
                            "id": "hpe-14/1.2",
                            "package_name": "houdini-hpe-14",
                            "version": "1.2",
                            "variant": "hpe-14",
                            "path": "v2/packages/houdini/versions/hpe-14--1.2",
                            "android_versions": ["13"],
                            "arch": ["x86_64"],
                            "created_at": 200,
                            "files": ["EXTENSION"],
                            "sources": {"any": []},
                        },
                        {
                            "id": "wsa11/38765",
                            "package_name": "houdini-wsa11",
                            "version": "38765",
                            "variant": "wsa11",
                            "path": "v2/packages/houdini/versions/wsa11--38765",
                            "android_versions": ["11"],
                            "arch": ["x86_64"],
                            "created_at": 100,
                            "files": ["EXTENSION"],
                            "sources": {"any": []},
                        },
                    ],
                },
                {
                    "id": "mindthegapps",
                    "name": "MindTheGapps",
                    "category": "gapps",
                    "provides": ["gapps"],
                    "conflicts": ["gapps", "microg"],
                    "releases": [
                        {
                            "id": "20250913",
                            "package_name": "MindTheGapps",
                            "version": "20250913",
                            "variant": None,
                            "path": "v2/packages/mindthegapps/versions/20250913",
                            "android_versions": ["13"],
                            "arch": ["x86_64", "arm64", "arm"],
                            "created_at": 400,
                            "files": ["EXTENSION"],
                            "sources": {"any": []},
                        }
                    ],
                },
                {
                    "id": "minmicrog",
                    "name": "MinMicroG",
                    "category": "microg",
                    "provides": ["microg"],
                    "conflicts": ["gapps", "microg"],
                    "variants": [
                        {"id": "standard", "name": "Standard", "recommended": True},
                        {"id": "minimal", "name": "Minimal"},
                    ],
                    "releases": [
                        {
                            "id": "standard/20251015",
                            "package_name": "MinMicroG-Standard",
                            "version": "20251015",
                            "variant": "standard",
                            "path": "v2/packages/minmicrog/versions/standard--20251015",
                            "android_versions": [],
                            "arch": [],
                            "created_at": 500,
                            "files": ["EXTENSION"],
                            "sources": {"any": []},
                        },
                        {
                            "id": "minimal/20251015",
                            "package_name": "MinMicroG-Minimal",
                            "version": "20251015",
                            "variant": "minimal",
                            "path": "v2/packages/minmicrog/versions/minimal--20251015",
                            "android_versions": [],
                            "arch": [],
                            "created_at": 490,
                            "files": ["EXTENSION"],
                            "sources": {"any": []},
                        },
                    ],
                },
                {
                    "id": "magisk",
                    "name": "Magisk",
                    "category": "root",
                    "provides": ["root", "magisk"],
                    "conflicts": ["root", "magisk"],
                    "releases": [
                        {
                            "id": "v31.1",
                            "package_name": "Magisk",
                            "version": "v31.1",
                            "variant": None,
                            "path": "v2/packages/magisk/versions/v31.1",
                            "android_versions": [],
                            "arch": [],
                            "created_at": 600,
                            "files": ["EXTENSION"],
                            "sources": {"any": []},
                            "hooks": {
                                "notices": {
                                    "post_install": "Open Magisk app",
                                    "post_upgrade": "Binaries updated",
                                }
                            },
                        },
                        {
                            "id": "v30.7",
                            "package_name": "Magisk",
                            "version": "v30.7",
                            "variant": None,
                            "path": "v2/packages/magisk/versions/v30.7",
                            "android_versions": [],
                            "arch": [],
                            "created_at": 500,
                            "files": ["EXTENSION"],
                            "sources": {"any": []},
                        },
                    ],
                },
            ],
        }
    )


def test_compatibility_and_variant_recommendation() -> None:
    catalog = make_catalog()
    houdini = catalog.get_extension("houdini")
    assert houdini is not None

    # Android 13 x86_64 -> recommends HPE 14 v1.3
    var13 = recommend_variant(houdini, "x86_64", "13")
    assert var13 is not None and var13.id == "hpe-14"
    rel13 = recommend_release(houdini, "x86_64", "13")
    assert rel13 is not None and rel13.id == "hpe-14/1.3"
    assert check_compatibility(rel13, "x86_64", "13").is_compatible

    # Android 11 x86_64 -> falls back to compatible WSA 11 variant
    var11 = recommend_variant(houdini, "x86_64", "11")
    assert var11 is not None and var11.id == "wsa11"
    rel11 = recommend_release(houdini, "x86_64", "11")
    assert rel11 is not None and rel11.id == "wsa11/38765"

    # arm64 -> incompatible with x86_64-only Houdini
    compat_arm = check_compatibility(rel13, "arm64", "13")
    assert not compat_arm.is_compatible
    assert not compat_arm.arch_compatible
    assert compat_arm.android_compatible


def test_cross_package_conflicts_vs_same_package_upgrade() -> None:
    catalog = make_catalog()
    magisk = catalog.get_extension("magisk")
    mindthegapps = catalog.get_extension("mindthegapps")
    minmicrog = catalog.get_extension("minmicrog")
    assert magisk and mindthegapps and minmicrog

    installed = {
        "magisk": InstalledPackage(
            extension_id="magisk",
            release_id="v30.7",
            version="v30.7",
            variant=None,
            package_name="Magisk",
            provides=["root", "magisk"],
            conflicts=["root", "magisk"],
        ),
        "mindthegapps": InstalledPackage(
            extension_id="mindthegapps",
            release_id="20250913",
            version="20250913",
            variant=None,
            package_name="MindTheGapps",
            provides=["gapps"],
            conflicts=["gapps", "microg"],
        ),
    }

    # Same package upgrade MUST NOT self-conflict!
    assert detect_conflicts(magisk, installed, catalog) == []
    magisk_v31 = magisk.get_release("v31.1")
    assert magisk_v31 is not None
    upgrade_plan = plan_install(magisk, magisk_v31, installed, catalog, "x86_64", "13")
    assert upgrade_plan.kind == OperationKind.UPGRADE
    assert upgrade_plan.conflicts_to_remove == ()
    assert upgrade_plan.notices == ("Binaries updated",)

    # Downgrade classification
    installed["magisk"].release_id = "v31.1"
    installed["magisk"].version = "v31.1"
    magisk_v30 = magisk.get_release("v30.7")
    assert magisk_v30 is not None
    downgrade_plan = plan_install(magisk, magisk_v30, installed, catalog, "x86_64", "13")
    assert downgrade_plan.kind == OperationKind.DOWNGRADE

    # Cross-package conflict: MinMicroG conflicts with MindTheGapps on gapps/microg
    microg_conflicts = detect_conflicts(minmicrog, installed, catalog)
    assert len(microg_conflicts) == 1
    assert microg_conflicts[0].extension_id == "mindthegapps"
    assert set(microg_conflicts[0].reasons) == {"gapps", "microg"}


def test_variant_switch_and_update_detection() -> None:
    catalog = make_catalog()
    houdini = catalog.get_extension("houdini")
    minmicrog = catalog.get_extension("minmicrog")
    assert houdini and minmicrog

    inst_houdini = InstalledPackage(
        extension_id="houdini",
        release_id="hpe-14/1.2",
        version="1.2",
        variant="hpe-14",
        package_name="houdini-hpe-14",
    )
    newer = find_available_update(houdini, inst_houdini, "x86_64", "13")
    assert newer is not None and newer.id == "hpe-14/1.3"

    # Already on latest -> no update
    inst_houdini.release_id = "hpe-14/1.3"
    inst_houdini.version = "1.3"
    assert find_available_update(houdini, inst_houdini, "x86_64", "13") is None

    # Switching MinMicroG minimal -> standard classifies as SWITCH_VARIANT with zero conflicts
    inst_microg = InstalledPackage(
        extension_id="minmicrog",
        release_id="minimal/20251015",
        version="20251015",
        variant="minimal",
        package_name="MinMicroG-Minimal",
        provides=["microg"],
        conflicts=["gapps", "microg"],
    )
    std_rel = minmicrog.get_release("standard/20251015")
    assert std_rel is not None
    switch_plan = plan_install(
        minmicrog, std_rel, {"minmicrog": inst_microg}, catalog, "x86_64", "13"
    )
    assert switch_plan.kind == OperationKind.SWITCH_VARIANT
    assert switch_plan.conflicts_to_remove == ()
