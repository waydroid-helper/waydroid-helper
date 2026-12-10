import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from waydroid_helper.sdk import ConfigManager
from waydroid_helper.util import android_image, host


class AndroidImageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = root / "bin"
        self.bin.mkdir()
        self.sbin = root / "sbin"
        self.sbin.mkdir()
        self.image = root / "images with spaces" / "system.img"
        self.image.parent.mkdir()
        config = root / "waydroid.cfg"
        config.write_text(f"[waydroid]\nimages_path = {self.image.parent}\n[properties]\n", encoding="utf-8")
        self.config = ConfigManager()
        self.assertTrue(self.config.load_config(str(config)))
        self.enterContext(patch.object(host, "FLATPAK", False))
        self.enterContext(patch.object(host, "_SYSTEM_PATH", str(self.bin)))
        self.enterContext(patch.dict(os.environ, PATH=str(self.bin)))
        self.enterContext(patch.object(android_image, "_DEBUGFS_DIRECTORIES", (str(self.sbin),)))

    def write_debugfs(self, directory, release):
        debugfs = directory / "debugfs"
        debugfs.write_text(
            "#!/bin/sh\n"
            "[ \"$1\" = -R ] && [ \"$2\" = 'cat /system/build.prop' ] && [ -f \"$4\" ] || exit 1\n"
            f"printf 'ro.build.version.release=%s\\n' '{release}'\n",
            encoding="utf-8",
        )
        debugfs.chmod(0o755)

    async def test_debugfs_on_path_takes_precedence(self):
        self.image.touch()
        self.write_debugfs(self.bin, "13")
        self.write_debugfs(self.sbin, "14")
        self.assertEqual(await self.config.get_android_version(), "13")

    async def test_finds_debugfs_outside_path(self):
        self.image.touch()
        self.write_debugfs(self.sbin, "14")
        self.assertEqual(await self.config.get_android_version(), "14")

    async def test_missing_debugfs_returns_empty_version(self):
        self.image.touch()
        self.assertEqual(await self.config.get_android_version(), "")

    async def test_empty_debugfs_result_returns_empty_version(self):
        self.image.touch()
        self.write_debugfs(self.bin, "")
        self.assertEqual(await self.config.get_android_version(), "")
