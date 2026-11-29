import copy

from waydroid_helper import builtin_extensions as builtin


def teto_variant(catalog=None):
    catalog = catalog if catalog is not None else builtin.load_catalog()
    return catalog[0]["list"][0]


def teto_package(catalog=None):
    # Same three-level layout used by libndk/libhoudini:
    # group -> variant -> version list -> package.
    return teto_variant(catalog)["list"][0]["list"][0]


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
