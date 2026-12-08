import json
import tempfile
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import patch

import httpx

from waydroid_helper.extensions.manager import ExtensionManager
from waydroid_helper.extensions.models import ExtensionManagerState, OperationKind


class ExtensionCatalogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.manager = ExtensionManager(
            storage_dir=root / "data", cache_dir=root / "cache",
            remote_base="https://catalog.example/", host_arch="x86_64", auto_init=False,
        )
        self.cache = self.manager.storage_dir / "extension-catalog.json"
        self.index = {
            "schema_version": 2,
            "extensions": [{
                "id": "teto", "name": "Teto", "category": "arm_translation",
                "legacy_names": ["Teto13"],
                "releases": [{
                    "id": "teto-a13/v1.0.0", "version": "v1.0.0", "package_name": "teto-a13",
                    "path": "packages/teto/versions/teto-a13--v1.0.0",
                    "files": ["EXTENSION", "hooks.yaml"],
                }],
            }],
        }
        self.requests = []
        self.responses = {}

        def respond(request):
            self.requests.append(request.url.path)
            if request.url.path in self.responses:
                return self.responses[request.url.path]
            raise httpx.ConnectError("offline", request=request)

        client = partial(httpx.AsyncClient, transport=httpx.MockTransport(respond))
        transport_patch = patch.object(httpx, "AsyncClient", client)
        transport_patch.start()
        self.addCleanup(transport_patch.stop)

    def write_installed_record(self):
        path = self.manager.storage_dir / "local_v2" / "teto" / "record.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({
            "extension_id": "teto", "release_id": "teto-a13/v1.0.0", "version": "v1.0.0",
        }))
        return path

    async def test_cached_start_resolves_legacy_records_without_requests(self):
        self.cache.write_text(json.dumps(self.index))
        legacy = self.manager.storage_dir / "local" / "Teto13"
        legacy.mkdir(parents=True)
        (legacy / "desc").write_text(json.dumps({"name": "Teto13", "version": "1.0.0"}))
        await self.manager.initialize()
        self.assertEqual(self.manager.state, ExtensionManagerState.READY)
        self.assertIsNotNone(self.manager.get_extension("teto"))
        self.assertTrue(self.manager.is_installed("teto"))
        self.assertTrue(await self.manager.repository.is_installed("teto"))
        self.assertEqual(self.requests, [])

    async def test_valid_empty_index_survives_failed_refresh(self):
        original = b'{"schema_version":2,"extensions":[]}'
        self.cache.write_bytes(original)
        await self.manager.initialize()
        self.assertEqual(self.requests, [])
        self.responses["/index.json"] = httpx.Response(200, json={"schema_version": 99})
        self.assertFalse(await self.manager.refresh_catalog())
        self.assertEqual(self.requests, ["/index.json"])
        self.assertEqual(self.manager.state, ExtensionManagerState.READY)
        self.assertEqual(self.cache.read_bytes(), original)

    async def test_corrupt_index_is_replaced_after_successful_fetch(self):
        self.cache.write_text("{")
        self.responses["/index.json"] = httpx.Response(200, json=self.index)
        await self.manager.initialize()
        self.assertEqual(self.manager.state, ExtensionManagerState.READY)
        self.assertEqual(json.loads(self.cache.read_bytes()), self.index)
        self.assertEqual(self.requests, ["/index.json"])

    async def test_file_repository_reads_its_own_index(self):
        repo_dir = self.manager.storage_dir.parent / "local repo"
        repo_dir.mkdir()
        (repo_dir / "index.json").write_text(json.dumps(self.index))
        original = b'{"schema_version":2,"extensions":[]}'
        self.cache.write_bytes(original)
        local = ExtensionManager(
            storage_dir=self.manager.storage_dir, cache_dir=self.manager.cache_dir,
            remote_base=repo_dir.as_uri(), auto_init=False,
        )
        await local.initialize()
        self.assertIsNotNone(local.get_extension("teto"))
        self.assertEqual(self.cache.read_bytes(), original)
        self.assertEqual(self.requests, [])

    async def test_offline_without_index_can_uninstall_from_record(self):
        record = self.write_installed_record()
        await self.manager.initialize()
        self.assertEqual(self.manager.state, ExtensionManagerState.ERROR)
        self.assertTrue(self.manager.is_installed("teto"))
        await self.manager.uninstall_extension("teto")
        self.assertFalse(record.exists())
        self.assertEqual(self.requests, ["/index.json"])

    async def test_reinstall_refreshes_index_and_uses_release_hooks(self):
        self.write_installed_record()
        self.cache.write_text(json.dumps(self.index))
        await self.manager.initialize()
        self.assertEqual(self.requests, [])

        hooks_path = "/packages/teto/versions/teto-a13--v1.0.0/hooks.yaml"
        updated_index = {**self.index, "generated_at": "updated"}
        self.responses["/index.json"] = httpx.Response(200, json=updated_index)
        self.responses[hooks_path] = httpx.Response(
            200, text="props:\n  berberis.mode: lite-translate-or-interpret\n"
        )
        plan = await self.manager.prepare_install("teto", "teto-a13/v1.0.0")
        self.assertEqual(plan.kind, OperationKind.REINSTALL)
        self.assertEqual(plan.target_release.hooks.props, {"berberis.mode": "lite-translate-or-interpret"})
        self.assertEqual(json.loads(self.cache.read_bytes()), updated_index)
        self.assertEqual(self.requests, ["/index.json", hooks_path])
