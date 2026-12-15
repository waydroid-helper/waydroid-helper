"""Regression tests for extension discovery after upgrade (issue #153)."""

import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

# Standalone tests have no Gtk.Application shutdown hook for the log listener.
with patch.dict(os.environ, WAYDROID_HELPER_EMULATOR="1"):
    from waydroid_helper.extensions.manager import ExtensionManager, ExtensionManagerState


class ExtensionRefreshTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.manager = ExtensionManager(
            storage_dir=directory.name, cache_dir=directory.name, auto_init=False
        )
        self.repository = self.manager.repository
        self.fetch = AsyncMock(return_value=b'{"schema_version": 2}')
        self.repository._fetch_metadata = self.fetch
        self.results = []
        self.manager.connect("refresh-finished", lambda _, ok: self.results.append(ok))

    async def test_upgrade_publishes_snapshot_before_one_remote_request(self):
        await self.repository.save_cached_index({"schema_version": 2})
        started = asyncio.Event()
        pending = asyncio.get_running_loop().create_future()

        async def download(*args):
            started.set()
            return await pending

        self.fetch.side_effect = download
        startup = asyncio.create_task(self.manager.initialize())
        await asyncio.wait_for(started.wait(), timeout=3)
        self.assertTrue(self.manager.refreshing)
        self.assertEqual(self.manager.state, ExtensionManagerState.READY)
        self.assertIsNone(self.manager.get_extension("droidloom-nvidia"))
        await self.manager.refresh_catalog()
        pending.set_result(json.dumps({
            "schema_version": 2,
            "extensions": [{"id": "droidloom-nvidia", "name": "NVIDIA", "category": "gpu"}],
        }).encode())
        await startup
        self.fetch.assert_awaited_once()
        self.assertIsNotNone(self.manager.get_extension("droidloom-nvidia"))
        saved = await self.repository.load_cached_index()
        self.assertEqual(saved, self.manager.catalog)
        self.assertEqual(self.results, [True])

    async def test_first_launch_and_unchanged_manual_refresh(self):
        changes = []
        self.manager.connect("catalog-updated", lambda _: changes.append(True))
        await self.manager.initialize()
        self.fetch.assert_awaited_once()
        await self.manager.refresh_catalog()
        self.assertEqual(self.fetch.await_count, 2)
        self.assertEqual(self.results, [True, True])
        self.assertEqual(len(changes), 1)

    async def test_failure_preserves_list_and_retry_recovers(self):
        await self.repository.save_cached_index({"schema_version": 2, "generated_at": "old"})
        self.fetch.return_value = b"invalid JSON"
        await self.manager.initialize()
        self.assertEqual(self.manager.state, ExtensionManagerState.READY)
        self.assertEqual(self.manager.catalog.generated_at, "old")
        self.assertFalse(self.manager.refreshing)
        self.fetch.return_value = b'{"schema_version": 2}'
        await self.manager.refresh_catalog()
        self.assertEqual(self.manager.error_message, "")
        self.assertEqual(self.results, [False, True])

    async def test_offline_first_launch(self):
        self.fetch.side_effect = OSError("offline")
        await self.manager.initialize()
        self.fetch.assert_awaited_once()
        self.assertEqual(self.manager.state, ExtensionManagerState.ERROR)
        self.assertFalse(self.manager.refreshing)
        self.assertEqual(self.results, [False])
