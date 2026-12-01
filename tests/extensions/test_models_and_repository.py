"""Tests for v2 extension models, catalog parsing, and legacy v1 local DB migration."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from waydroid_helper.extensions.models import Catalog, InstalledPackage
from waydroid_helper.extensions.repository import ExtensionRepository


def make_sample_catalog_dict() -> dict:
    return {
        "schema_version": 2,
        "generated_at": "2026-12-01T00:00:00Z",
        "categories": [
            {"id": "arm_translation", "name": "Arm Translation", "order": 10},
            {"id": "root", "name": "Root Manager", "order": 40},
            {"id": "launcher", "name": "Launchers", "order": 50},
        ],
        "extensions": [
            {
                "id": "houdini",
                "name": "Houdini",
                "category": "arm_translation",
                "summary": "Intel ARM translation",
                "provides": ["arm_translation", "houdini"],
                "conflicts": ["arm_translation"],
                "legacy_names": ["houdini-hpe-14", "houdini-wsa11"],
                "legacy_variant_map": {
                    "houdini-hpe-14": "hpe-14",
                    "houdini-wsa11": "wsa11",
                },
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
                        "created_at": 200,
                        "files": ["EXTENSION", "hooks.yaml"],
                        "sources": {
                            "any": [
                                {
                                    "filename": "houdini-1.3.zip",
                                    "url": "https://example.invalid/houdini-1.3.zip",
                                    "sha256": "abc123",
                                }
                            ]
                        },
                        "hooks": {
                            "props": {"ro.dalvik.vm.native.bridge": "libhoudini.so"},
                        },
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
                        "sources": {
                            "any": [
                                {
                                    "filename": "houdini-38765.zip",
                                    "url": "https://example.invalid/houdini-38765.zip",
                                    "sha256": "def456",
                                }
                            ]
                        },
                        "hooks": {},
                    },
                ],
            },
            {
                "id": "smartdock",
                "name": "SmartDock",
                "category": "launcher",
                "summary": "Desktop launcher",
                "provides": ["launcher", "smartdock"],
                "conflicts": ["launcher"],
                "legacy_names": ["smartdock"],
                "variants": [],
                "releases": [
                    {
                        "id": "1.14.2",
                        "package_name": "smartdock",
                        "version": "1.14.2",
                        "variant": None,
                        "path": "v2/packages/smartdock/versions/1.14.2",
                        "android_versions": [],
                        "arch": [],
                        "created_at": 300,
                        "files": ["EXTENSION"],
                        "sources": {
                            "any": [
                                {
                                    "filename": "smartdock-1.14.2.apk",
                                    "url": "https://example.invalid/smartdock.apk",
                                    "sha256": "999",
                                }
                            ]
                        },
                        "hooks": {"props": {"qemu.hw.mainkeys": "1"}},
                    }
                ],
            },
        ],
    }


def test_catalog_parsing_and_legacy_lookup() -> None:
    catalog = Catalog.from_dict(make_sample_catalog_dict())
    assert catalog.schema_version == 2
    assert [c.id for c in catalog.categories] == ["arm_translation", "root", "launcher"]

    houdini = catalog.get_extension("houdini")
    assert houdini is not None
    assert houdini.has_variants
    assert houdini.match_query("intel arm")
    assert not houdini.match_query("microg")

    resolved = catalog.resolve_legacy_name("houdini-hpe-14")
    assert resolved is not None
    assert resolved[0].id == "houdini"
    assert resolved[1] == "hpe-14"


def test_repository_file_remote_fetch_cache_and_legacy_migration(tmp_path: Path) -> None:
    remote_dir = tmp_path / "remote"
    (remote_dir / "v2").mkdir(parents=True)
    raw = make_sample_catalog_dict()
    (remote_dir / "v2" / "index.json").write_text(json.dumps(raw), encoding="utf-8")

    storage_dir = tmp_path / "storage"
    # Seed legacy v1 installed records (including space-bug provides and arm_translaton typo).
    legacy_houdini = storage_dir / "local" / "houdini-hpe-14"
    legacy_houdini.mkdir(parents=True)
    (legacy_houdini / "desc").write_text(
        json.dumps(
            {
                "name": "houdini-hpe-14",
                "version": "1.2",
                "installed_files": ["system/lib64/libhoudini.so"],
                "props": ["ro.dalvik.vm.native.bridge"],
                "provides": ["arm_translaton"],
                "conflicts": ["arm_translaton"],
            }
        ),
        encoding="utf-8",
    )

    legacy_custom = storage_dir / "local" / "legacy-launcher"
    legacy_custom.mkdir(parents=True)
    (legacy_custom / "desc").write_text(
        json.dumps(
            {
                "name": "legacy-launcher",
                "version": "0.1",
                "installed_files": ["system/priv-app/Foo/foo.apk"],
                "provides": ["foo launcher"],
                "conflicts": ["launcher"],
            }
        ),
        encoding="utf-8",
    )

    repo = ExtensionRepository(storage_dir, remote_base=remote_dir.as_uri())

    async def run() -> None:
        catalog = await repo.load_or_fetch_index()
        assert (storage_dir / "extensions_v2.json").is_file()
        assert len(catalog.extensions) == 2

        installed = await repo.load_installed(catalog)
        assert "houdini" in installed
        assert installed["houdini"].variant == "hpe-14"
        assert installed["houdini"].release_id == "hpe-14/1.2"
        assert installed["houdini"].provides == ["arm_translation", "houdini"]
        assert installed["houdini"].legacy_dir_name == "houdini-hpe-14"

        # Space-separated legacy provides must be split cleanly into tokens.
        assert "legacy-launcher" in installed
        assert installed["legacy-launcher"].provides == ["foo", "launcher"]

        # Saving v2 record supersedes and removes the old legacy folder.
        upgraded = InstalledPackage(
            extension_id="houdini",
            release_id="hpe-14/1.3",
            version="1.3",
            variant="hpe-14",
            package_name="houdini-hpe-14",
            installed_files=["system/lib64/libhoudini.so"],
            legacy_dir_name="houdini-hpe-14",
        )
        await repo.save_installed(upgraded)
        assert not legacy_houdini.exists()
        reloaded = await repo.load_installed(catalog)
        assert reloaded["houdini"].version == "1.3"

    asyncio.run(run())


def test_catalog_rejects_non_v2_schema() -> None:
    with pytest.raises(ValueError):
        Catalog.from_dict({"schema_version": 1, "categories": [], "extensions": []})
