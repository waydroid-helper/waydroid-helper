"""Tests for AUR-style lifecycle hook planning, privilege separation, and batched tx generation."""

from __future__ import annotations

from pathlib import Path

from waydroid_helper.extensions.hooks import (
    build_install_execution_plan,
    build_uninstall_execution_plan,
    expand_hook_vars,
    resolve_installed_apk_data_paths,
)
from waydroid_helper.extensions.models import (
    HooksSpec,
    InstalledPackage,
    OperationKind,
    Release,
)


def make_magisk_release() -> Release:
    return Release(
        id="v31.1",
        package_name="Magisk",
        version="v31.1",
        variant=None,
        path="v2/packages/magisk/versions/v31.1",
        hooks=HooksSpec(
            pre_install=[
                {"rm_overlay_rw": ["system/system/etc/init/magisk"]},
                {"rm_data": ["adb/magisk", "adb/magisk.db"]},
            ],
            post_install=[
                {"cp_to_data": {"src": "$pkgdir/system/etc/init/magisk", "dest": "adb/"}}
            ],
            pre_upgrade=[{"rm_overlay_rw": ["system/system/etc/init/magisk"]}],
            post_upgrade=[
                {"rm_data": ["adb/magisk"]},
                {"cp_to_data": {"src": "$pkgdir/system/etc/init/magisk", "dest": "adb/"}},
            ],
            post_remove=[
                {"rm_overlay_rw": ["system/system/etc/init/magisk"]},
                {"rm_data": ["adb/magisk", "adb/magisk.db"]},
                {"rm_apk": ["com.topjohnwu.magisk"]},
            ],
        ),
    )


def test_magisk_upgrade_preserves_database_unlike_fresh_install_or_remove(tmp_path: Path) -> None:
    rel = make_magisk_release()
    startdir = tmp_path / "cache" / "magisk"
    archive = startdir / "Magisk-v31.1.tar.gz"
    existing = InstalledPackage(
        extension_id="magisk",
        release_id="v30.7",
        version="v30.7",
        variant=None,
        package_name="Magisk",
        installed_files=["system/etc/init/magisk/magisk", "system/etc/init/bootanim.rc"],
        hooks=rel.hooks,
    )

    plan = build_install_execution_plan(
        operation_kind=OperationKind.UPGRADE,
        target_release=rel,
        startdir=startdir,
        archive_path=archive,
        existing_installed=existing,
        conflicting_installed=[],
    )

    assert plan.pre_runtime_steps == []
    assert plan.post_runtime_steps == []

    actions = [s["action"] for s in plan.host_steps]
    assert actions == [
        "rm_overlay_rw",
        "rm_overlay_manifest",
        "extract_overlay",
        "rm_data",
        "cp_to_data",
    ]
    # Upgrade removes adb/magisk binaries ONLY — NEVER adb/magisk.db!
    rm_data_step = next(s for s in plan.host_steps if s["action"] == "rm_data")
    assert rm_data_step["paths"] == ["adb/magisk"]
    cp_step = next(s for s in plan.host_steps if s["action"] == "cp_to_data")
    assert cp_step["src"] == f"{startdir}/pkg/system/etc/init/magisk"


def test_conflict_replacement_batches_props_and_single_offline_upgrade(tmp_path: Path) -> None:
    # Replacing houdini (old props) with ndk_translation (new props sharing keys + removing one)
    old_houdini = InstalledPackage(
        extension_id="houdini",
        release_id="hpe-14/1.3",
        version="1.3",
        variant="hpe-14",
        package_name="houdini-hpe-14",
        installed_files=["system/lib64/libhoudini.so"],
        props=["ro.dalvik.vm.native.bridge", "ro.houdini.only_prop"],
        hooks=HooksSpec(
            post_remove=[{"rm_overlay_rw": ["system/lib64/libhoudini.so"]}],
        ),
    )
    new_ndk = Release(
        id="chromeos-zork/R136",
        package_name="ndk_translation-chromeos_zork",
        version="R136",
        variant="chromeos-zork",
        path="v2/packages/ndk_translation/versions/chromeos-zork--R136",
        hooks=HooksSpec(
            props={"ro.dalvik.vm.native.bridge": "libndk_translation.so"},
        ),
    )

    plan = build_install_execution_plan(
        operation_kind=OperationKind.INSTALL,
        target_release=new_ndk,
        startdir=tmp_path,
        archive_path=tmp_path / "ndk.tar.gz",
        existing_installed=None,
        conflicting_installed=[old_houdini],
    )

    assert plan.props_changed is True
    # Only ONE set_props and ONE upgrade_offline step!
    prop_steps = [s for s in plan.host_steps if s["action"] == "set_props"]
    upgrade_steps = [s for s in plan.host_steps if s["action"] == "upgrade_offline"]
    assert len(prop_steps) == 1
    assert len(upgrade_steps) == 1
    # Key overwritten by new package must NOT be listed in remove.
    assert prop_steps[0]["remove"] == ["ro.houdini.only_prop"]
    assert prop_steps[0]["set"] == {"ro.dalvik.vm.native.bridge": "libndk_translation.so"}


def test_uninstall_plan_separates_host_and_runtime_hooks() -> None:
    rel = make_magisk_release()
    installed = InstalledPackage(
        extension_id="magisk",
        release_id="v31.1",
        version="v31.1",
        variant=None,
        package_name="Magisk",
        installed_files=["system/etc/init/magisk/magisk"],
        props=["qemu.hw.mainkeys"],
        hooks=rel.hooks,
    )

    plan = build_uninstall_execution_plan(installed)
    assert plan.pre_runtime_steps == []
    assert plan.post_runtime_steps == [{"action": "rm_apk", "apks": ["com.topjohnwu.magisk"]}]
    assert [s["action"] for s in plan.host_steps] == [
        "rm_overlay_manifest",
        "set_props",
        "upgrade_offline",
        "rm_overlay_rw",
        "rm_data",
    ]


def test_expand_vars_and_packages_xml_lookup(tmp_path: Path) -> None:
    assert expand_hook_vars("$pkgdir/foo/${startdir}", {"pkgdir": "/a", "startdir": "/b"}) == "/a/foo//b"

    data_dir = tmp_path / "data"
    (data_dir / "system").mkdir(parents=True)
    (data_dir / "system" / "packages.xml").write_text(
        """<?xml version='1.0' encoding='utf-8'?>
        <packages>
            <package name="com.topjohnwu.magisk" codePath="/data/app/~~xyz/com.topjohnwu.magisk-abc==/base.apk" />
            <package name="com.android.vending" codePath="/system/priv-app/Phonesky" />
            <package name="com.example.demo" codePath="/data/app/~~slot/com.example.demo-hash==" />
            <package name="com.other.app" codePath="/data/app/~~111/com.other.app-222==/base.apk" />
        </packages>
        """,
        encoding="utf-8",
    )
    paths = resolve_installed_apk_data_paths(
        ["com.topjohnwu.magisk", "com.android.vending", "com.example.demo"], data_dir
    )
    assert paths == ["app/~~xyz/com.topjohnwu.magisk-abc==", "app/~~slot/com.example.demo-hash=="]
