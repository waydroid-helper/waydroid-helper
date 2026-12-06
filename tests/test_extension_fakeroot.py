import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


CLI = Path(__file__).resolve().parents[1] / "waydroid_helper/waydroid-cli.in"


@unittest.skipIf(os.geteuid() == 0, "Extension recipes run as the desktop user")
class ExtensionFakerootTest(unittest.TestCase):
    def test_runtime_failure_retries_with_sysv_and_cleans_build_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = root / "bin"
            tools.mkdir()
            primary = tools / "fakeroot"
            primary.write_text('#!/bin/sh\ntouch "$srcdir/stale" "$pkgdir/stale"\nexit 42\n')
            sysv = tools / "fakeroot-sysv"
            sysv.write_text(
                '#!/bin/sh\n'
                '[ ! -e "$srcdir/stale" ] && [ ! -e "$pkgdir/stale" ] || exit 43\n'
                'exec "$@"\n'
            )
            for tool in (primary, sysv):
                tool.chmod(0o755)
            (root / "EXTENSION").write_text('package() { touch "$pkgdir/file"; }\n')

            result = subprocess.run(
                ["bash", str(CLI), "call_package", str(root), "test", "1"],
                env={**os.environ, "PATH": f"{tools}:{os.environ['PATH']}"},
                capture_output=True, text=True, timeout=15,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Using fakeroot-sysv as fallback", result.stdout)
            self.assertEqual(json.loads((root / "manifest.json").read_text()), {"files": ["file"]})
