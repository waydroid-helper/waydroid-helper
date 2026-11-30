import copy
import json

from waydroid_helper import builtin_extensions as builtin


def teto_variant(catalog=None):
    catalog = catalog if catalog is not None else builtin.load_catalog()
    arm_group = next(
        group for group in catalog if group.get("path") == "arm_translation"
    )
    return next(
        group for group in arm_group["list"] if group.get("path") == "teto"
    )


def teto_packages(catalog=None):
    # Same three-level layout used by libndk/libhoudini:
    # group -> variant -> version list -> package.
    return [version["list"][0] for version in teto_variant(catalog)["list"]]


def teto_package(catalog=None, android_version="17"):
    return next(
        package
        for package in teto_packages(catalog)
        if package["android_version"] == android_version
    )


def test_bundled_catalog_has_teto():
    catalog = builtin.load_catalog()
    assert catalog[0]["path"] == "arm_translation"
    assert teto_variant(catalog)["path"] == "teto"
    package = teto_package(catalog)
    assert package["name"] == "teto"
    assert package["version"] == "917021cf3ecd-android17-15885347"
    assert package["android_version"] == "17"
    assert package["arch"] == ["x86_64"]


def test_bundled_catalog_is_pinned_to_one_archive():
    package = teto_package()
    assert package["source_x86_64"][0].startswith(
        "teto-917021cf3ecd-android17-15885347-x86_64.tar.zst::https://"
    )
    assert len(package["sha256sums_x86_64"][0]) == 64
    # Same conflict token as libndk/libhoudini, so the UI offers to replace them.
    assert package["provides"] == ["arm_translaton"]
    assert package["conflicts"] == ["arm_translaton"]


def test_bundled_catalog_has_teto_for_android13():
    package = teto_package(android_version="13")
    assert package["name"] == "teto-a13"
    assert package["version"] == "v1.0.0"
    assert package["android_version"] == "13"
    assert package["arch"] == ["x86_64"]
    assert package["source_x86_64"] == [
        "teto-a13-files.zip::https://github.com/YuryenUcahh/teto-waydroid-a13/"
        "releases/download/v1.0.0/teto-a13-files.zip"
    ]
    assert package["sha256sums_x86_64"] == [
        "8a70cd0129ab9a6fedc3c53088ae031e9e3db0797df41e99990463080b085030"
    ]
    assert package["provides"] == ["arm_translaton"]
    assert package["conflicts"] == ["arm_translaton"]


def test_merge_adds_teto_to_existing_arm_translation_group():
    remote = [
        {
            "name": "ARM translation",
            "description": "Translation layers",
            "path": "arm_translation",
            "list": [
                {
                    "name": "libndk",
                    "path": "ndk_translation",
                    "list": [],
                }
            ],
        }
    ]
    original = copy.deepcopy(remote)
    merged = builtin.merge_catalog(remote, builtin.load_catalog())

    arm_groups = [group for group in merged if group["path"] == "arm_translation"]
    assert len(arm_groups) == 1
    assert [item.get("path") for item in arm_groups[0]["list"]] == [
        "ndk_translation",
        "teto",
    ]
    assert sorted(
        package["android_version"] for package in teto_packages(merged)
    ) == ["13", "17"]
    # merge_catalog must not mutate the cached remote catalog.
    assert remote == original


def test_merge_is_idempotent():
    bundled = builtin.load_catalog()
    once = builtin.merge_catalog([], bundled)
    twice = builtin.merge_catalog(copy.deepcopy(once), bundled)
    assert twice == once


def test_local_files_are_resolved_from_bundle():
    package = teto_package()
    script = builtin.local_file(package, "EXTENSION")
    props = builtin.local_file(package, "prop.json")
    assert script is not None and script.is_file()
    assert props is not None and props.is_file()
    assert "libberberis_arm64.so" in props.read_text(encoding="utf-8")
    assert "tar --zstd" in script.read_text(encoding="utf-8")
    assert builtin.local_file(package, "does-not-exist") is None
    assert builtin.local_file({"name": "remote-package"}, "EXTENSION") is None


def test_android13_local_files_are_resolved_from_bundle():
    package = teto_package(android_version="13")
    script = builtin.local_file(package, "EXTENSION")
    props = builtin.local_file(package, "prop.json")
    assert script is not None and script.is_file()
    assert props is not None and props.is_file()

    script_text = script.read_text(encoding="utf-8")
    assert "teto-a13-files.zip" in script_text
    assert "unzip" in script_text

    properties = json.loads(props.read_text(encoding="utf-8"))
    assert properties == {
        "ro.dalvik.vm.native.bridge": "libberberis_arm64.so",
        "ro.dalvik.vm.isa.arm64": "x86_64",
        "ro.enable.native.bridge.exec": "0",
        "ro.enable.native.bridge.exec64": "0",
        "ro.berberis.flags": "android-mmap-noreserve",
        "ro.product.cpu.abilist": "x86_64,arm64-v8a,x86",
        "ro.product.cpu.abilist32": "x86",
        "ro.product.cpu.abilist64": "x86_64,arm64-v8a",
    }
