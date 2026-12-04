import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


CLI = Path(__file__).resolve().parents[1] / "waydroid_helper/waydroid-cli.in"
MARKER = "# Waydroid Helper seccomp_allow: "
UPGRADE = {"action": "upgrade_offline"}
PROFILE = "2\ndenylist\n[all]\nfirst_call errno 0\nsecond_call\nunrelated_call\n"


def request(owners, *, restore=None):
    step = {"action": "set_seccomp_allow", "extensions": owners}
    if restore is not None:
        step["restore"] = restore
    return step


@unittest.skipIf(os.geteuid() == 0, "The CLI requires an unprivileged user for test directories")
class SeccompUninstallChoiceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.var = self.root / "var"
        self.profile = self.var / "lxc/waydroid/waydroid.seccomp"
        self.profile.parent.mkdir(parents=True)
        self.state = self.var / "waydroid-helper-seccomp.json"
        self.template = self.root / "upstream.seccomp"
        self.template.write_text(PROFILE)
        self.profile.write_text(PROFILE)

        # Only the external Waydroid rebuild is simulated. The production CLI
        # reads, changes and rolls back both the profile and its ownership file.
        waydroid = self.root / "waydroid"
        waydroid.write_text(
            '#!/bin/sh\n'
            '[ "$#" = 2 ] && [ "$1" = upgrade ] && [ "$2" = -o ] || exit 1\n'
            'exec cp -- "$TEST_TEMPLATE" "$TEST_PROFILE"\n'
        )
        waydroid.chmod(0o755)

    def transaction(self, *steps, expect_success=True):
        plan = self.root / "plan.json"
        plan.write_text(json.dumps({"steps": steps}))
        env = {
            **os.environ,
            "PATH": f"{self.root}:{os.environ['PATH']}",
            "WAYDROID_CLI_TEST_VAR_DIR": str(self.var),
            "WAYDROID_CLI_TEST_DATA_DIR": str(self.root / "data"),
            "TEST_TEMPLATE": str(self.template),
            "TEST_PROFILE": str(self.profile),
        }
        result = subprocess.run(
            ["bash", str(CLI), "run_tx", str(plan)], env=env,
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode == 0, expect_success, result.stdout + result.stderr)
        return result

    def test_default_retains_allowance_across_rebuilds(self):
        self.transaction(request({"sample": ["first_call"]}))
        self.transaction(request({"sample": []}))
        self.assertEqual(json.loads(self.state.read_text())["retained"], ["first_call"])
        self.assertEqual(self.profile.read_text(), PROFILE.replace("first_call", MARKER + "first_call"))

        latest = PROFILE.replace("first_call errno 0", "first_call errno 7")
        self.template.write_text(latest)
        self.transaction(UPGRADE)
        self.assertEqual(self.profile.read_text(), latest.replace("first_call", MARKER + "first_call"))

    def test_explicit_restore_uses_latest_rule_and_retains_unselected_name(self):
        self.profile.write_text(PROFILE.replace("first_call errno 0\n", ""))
        self.transaction(UPGRADE, request({"sample": ["first_call", "second_call"]}))
        latest = PROFILE.replace("first_call errno 0", "first_call errno 9 # updated")
        self.template.write_text(latest)
        self.transaction(UPGRADE)
        self.assertIn(MARKER + "first_call errno 9 # updated\n", self.profile.read_text())

        self.transaction(request({"sample": []}, restore=["first_call"]))
        expected = latest.replace("second_call", MARKER + "second_call")
        self.assertEqual(self.profile.read_text(), expected)
        self.transaction(UPGRADE)
        self.assertEqual(self.profile.read_text(), expected)

    def test_shared_allowance_until_last_extension_is_removed(self):
        self.transaction(request({"first": ["first_call"], "second": ["first_call"]}))
        self.transaction(request({"first": []}, restore=["first_call"]), UPGRADE)
        self.assertEqual(self.profile.read_text(), PROFILE.replace("first_call", MARKER + "first_call"))
        self.transaction(request({"second": []}, restore=["first_call"]), UPGRADE)
        self.assertEqual(self.profile.read_text(), PROFILE)

    def test_legacy_state_uses_uninstall_choice_after_rebuild(self):
        # The original format stored an empty signature list if the user had
        # removed a deny rule before installing the extension.
        self.state.write_text(json.dumps({
            "extensions": {"legacy": ["first_call", "second_call"]},
            "original_rules": {"first_call": ["[all] first_call errno 0"], "second_call": []},
        }))
        original = PROFILE.replace("first_call", MARKER + "first_call")
        self.profile.write_text(original.replace("second_call\n", ""))
        latest = PROFILE.replace("errno 0", "errno 5")
        self.template.write_text(latest)
        self.transaction(UPGRADE, request({"legacy": []}, restore=["second_call"]))
        expected = latest.replace("first_call", MARKER + "first_call")
        self.assertEqual(self.profile.read_text(), expected)
        self.assertEqual(json.loads(self.state.read_text())["retained"], ["first_call"])
        self.transaction(UPGRADE)
        self.assertEqual(self.profile.read_text(), expected)

    def test_failed_uninstall_rolls_back_profile_and_retained_names(self):
        self.transaction(request({"prior": ["first_call"], "current": ["second_call"]}))
        self.transaction(request({"prior": []}))
        before = self.profile.read_bytes(), self.state.read_bytes()
        self.template.write_text(PROFILE.replace("errno 0", "errno 2"))
        for restore in (None, ["second_call"]):
            with self.subTest(restore=restore):
                result = self.transaction(
                    request({"current": []}, restore=restore), UPGRADE,
                    {"action": "extract_overlay", "archive": str(self.root / "absent.tar")},
                    expect_success=False,
                )
                self.assertIn("absent.tar", result.stderr)
                self.assertEqual((self.profile.read_bytes(), self.state.read_bytes()), before)
