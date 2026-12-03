import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


CLI = Path(__file__).resolve().parents[1] / "waydroid_helper/waydroid-cli.in"


def request(extension, *syscalls):
    return {"action": "set_seccomp_allow", "extensions": {extension: list(syscalls)}}


@unittest.skipIf(os.geteuid() == 0, "The CLI accepts test directories only as a desktop user")
class SeccompAllowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.profile = self.root / "var/lxc/waydroid/waydroid.seccomp"
        self.profile.parent.mkdir(parents=True)
        self.template = self.root / "template"
        self.template.write_text("2\ndenylist\nreboot\nkeyctl errno 0\n")
        waydroid = self.root / "waydroid"
        waydroid.write_text('#!/bin/sh\n[ "$1 $2" = "upgrade -o" ] && cp "$TEMPLATE" "$PROFILE"\n')
        waydroid.chmod(0o755)

    def transaction(self, *steps, expect_success=True):
        plan = self.root / "plan.json"
        plan.write_text(json.dumps({"steps": steps}))
        env = dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}",
                   WAYDROID_CLI_TEST_VAR_DIR=str(self.root / "var"),
                   WAYDROID_CLI_TEST_DATA_DIR=str(self.root / "data"),
                   TEMPLATE=str(self.template), PROFILE=str(self.profile))
        result = subprocess.run(["bash", str(CLI), "run_tx", str(plan)], env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, expect_success, result.stderr)

    def test_manually_allowed_before_install_and_rebuild(self):
        original = "2\ndenylist\nkeyctl errno 0\n"
        self.profile.write_text(original)
        self.transaction({"action": "upgrade_offline"}, request("magisk", "reboot"))
        self.transaction({"action": "upgrade_offline"})
        self.transaction(request("magisk"))
        self.assertEqual(self.profile.read_text(), original)

    def test_shared_rules_and_changed_release(self):
        original = self.template.read_text()
        self.profile.write_text(original)
        self.transaction(request("first", "reboot"), request("second", "reboot", "keyctl"))
        self.transaction(request("first"), {"action": "upgrade_offline"})
        self.assertNotIn("reboot", self.profile.read_text().splitlines())
        self.transaction(request("second", "keyctl"))
        self.assertIn("reboot", self.profile.read_text().splitlines())
        self.assertNotIn("keyctl errno 0", self.profile.read_text().splitlines())
        self.transaction(request("second"))
        self.assertEqual(self.profile.read_text(), original)

    def test_failed_upgrade_restores_profile_and_owners(self):
        self.profile.write_bytes(self.template.read_bytes())
        self.transaction(request("first", "keyctl"))
        before = self.profile.read_bytes()
        self.transaction(request("second", "reboot"), {"action": "upgrade_offline"},
                         {"action": "extract_overlay", "archive": str(self.root / "missing")},
                         expect_success=False)
        self.assertEqual(self.profile.read_bytes(), before)
        self.transaction(request("first"))
        self.assertEqual(self.profile.read_bytes(), self.template.read_bytes())
