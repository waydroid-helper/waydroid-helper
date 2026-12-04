import importlib.util
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_standalone(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


mount_service = _load_standalone(
    "_standalone_mount_service", "waydroid_helper/tools/mount_service.py"
)
monitor_service = _load_standalone(
    "_standalone_monitor_service", "waydroid_helper/tools/monitor_service.py"
)

MountError = mount_service.MountError
MountManager = mount_service.MountManager
extract_waydroid_media_parts = mount_service.extract_waydroid_media_parts
Monitor = monitor_service.Monitor
extract_android_user_id = monitor_service.extract_android_user_id


def _make_passwd(uid: int, gid: int, home: str) -> pwd.struct_passwd:
    return pwd.struct_passwd(("tester", "x", uid, gid, "", home, "/bin/sh"))


class FakeRunner:
    def __init__(self, *, fuse_version: str = "3.18", fail_bindfs: bool = False):
        self.fuse_version = fuse_version
        self.fail_bindfs = fail_bindfs
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, cmd, **kwargs):
        cmd_list = list(cmd)
        self.calls.append((cmd_list, dict(kwargs)))
        if cmd_list[:2] == ["bindfs", "--fuse-version"]:
            return subprocess.CompletedProcess(
                cmd_list,
                0,
                stdout=f"libfuse interface compile-time version {self.fuse_version}\n",
                stderr="",
            )
        if cmd_list[0] == "bindfs":
            if self.fail_bindfs:
                return subprocess.CompletedProcess(
                    cmd_list, 1, stdout="", stderr="bindfs failed"
                )
            return subprocess.CompletedProcess(cmd_list, 0, stdout="", stderr="")
        if cmd_list[0] == "umount":
            return subprocess.CompletedProcess(cmd_list, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd_list, 0, stdout="", stderr="")


class FakeAuthorizer:
    def __init__(self, *, allow: bool = True):
        self.allow = allow
        self.calls: list[tuple[int, str | None, str, str]] = []

    def __call__(self, caller_uid: int, sender: str | None, operation: str, target: str):
        self.calls.append((caller_uid, sender, operation, target))
        if not self.allow:
            raise MountError("Shared folder authorization was declined")


class MountServiceSecurityTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.uid = os.getuid()
        self.gid = os.getgid()
        self.home = self.root / "home/alice"
        self.config_dir = self.root / "var/lib/waydroid-helper/mounts"
        self.mountinfo = self.root / "mountinfo"
        self.mountinfo.write_text("", encoding="utf-8")

        self.src_downloads = self.home / "Downloads"
        self.src_work = self.home / "Work Docs"
        self.target_u0_dl = self.home / ".local/share/waydroid/data/media/0/Download"
        self.target_u10_dl = self.home / ".local/share/waydroid/data/media/10/Download"
        self.target_u10_docs = self.home / ".local/share/waydroid/data/media/10/My Docs"
        for directory in (
            self.src_downloads,
            self.src_work,
            self.target_u0_dl,
            self.target_u10_dl,
            self.target_u10_docs,
        ):
            directory.mkdir(parents=True)

        self.runner = FakeRunner()
        self.auth = FakeAuthorizer()
        self.manager = MountManager(
            config_dir=str(self.config_dir),
            mountinfo_path=str(self.mountinfo),
            runner=self.runner,
            authorizer=self.auth,
            passwd_lookup=lambda u: _make_passwd(u, self.gid, str(self.home)),
        )

    def _write_mountinfo(self, entries: list[tuple[str, str, str]]) -> None:
        lines = []
        for idx, (mount_point, fstype, source) in enumerate(entries, start=10):
            esc_mp = mount_point.replace("\\", "\\134").replace(" ", "\\040")
            esc_src = source.replace("\\", "\\134").replace(" ", "\\040")
            lines.append(
                f"{idx} 1 0:{idx} / {esc_mp} rw,nosuid,nodev - {fstype} {esc_src} rw"
            )
        self.mountinfo.write_text("\n".join(lines) + "\n", encoding="utf-8")

    @unittest.skipIf(os.geteuid() == 0, "Security checks target unprivileged callers")
    def test_bind_mount_requires_prior_authorization_and_runs_without_polkit(self):
        # Unconfigured mount is denied without invoking bindfs.
        with self.assertRaises(MountError):
            self.manager.bind_mount(
                self.uid, str(self.src_downloads), str(self.target_u0_dl), self.uid, self.gid
            )
        self.assertEqual(self.runner.calls, [])

        # Configuring authorizes once via polkit.
        res = self.manager.add_mount(
            self.uid, ":1.42", str(self.src_downloads), str(self.target_u0_dl)
        )
        self.assertEqual(res["returncode"], 0)
        self.assertEqual(len(self.auth.calls), 1)
        self.assertEqual(
            self.manager.list_mounts(self.uid),
            [(str(self.src_downloads), str(self.target_u0_dl))],
        )

        # Runtime BindMount and Unmount require zero polkit prompts.
        res = self.manager.bind_mount(
            self.uid, str(self.src_downloads), str(self.target_u0_dl), self.uid, self.gid
        )
        self.assertEqual(res["returncode"], 0)
        self.assertEqual(len(self.auth.calls), 1)

        bind_calls = [c for c in self.runner.calls if c[0][0] == "bindfs" and "--fuse-version" not in c[0]]
        self.assertEqual(len(bind_calls), 1)
        cmd, kwargs = bind_calls[0]
        self.assertIn("pass_fds", kwargs)
        self.assertEqual(len(kwargs["pass_fds"]), 2)
        sfd, tfd = kwargs["pass_fds"]
        self.assertEqual(cmd[-2:], [f"/proc/self/fd/{sfd}", f"/proc/self/fd/{tfd}"])
        self.assertIn(f"--create-for-user={self.uid}", cmd)
        self.assertIn(f"--create-for-group={self.gid}", cmd)
        opt_idx = cmd.index("-o") + 1
        self.assertIn("nodev", cmd[opt_idx])
        self.assertIn("nosuid", cmd[opt_idx])
        self.assertIn(f"fsname={self.src_downloads}", cmd[opt_idx])

    @unittest.skipIf(os.geteuid() == 0, "Security checks target unprivileged callers")
    def test_multi_android_users_same_linux_user(self):
        # Same source shared to Android user 0 and Android user 10, plus a user-10-only folder.
        self.manager.add_mount(
            self.uid, ":1.1", str(self.src_downloads), str(self.target_u0_dl)
        )
        self.manager.add_mount(
            self.uid, ":1.1", str(self.src_downloads), str(self.target_u10_dl)
        )
        self.manager.add_mount(
            self.uid, ":1.1", str(self.src_work), str(self.target_u10_docs)
        )
        self.assertEqual(len(self.auth.calls), 3)

        # Auto-mounting for user 0 and user 10 triggers no additional polkit calls.
        for src, tgt in (
            (self.src_downloads, self.target_u0_dl),
            (self.src_downloads, self.target_u10_dl),
            (self.src_work, self.target_u10_docs),
        ):
            res = self.manager.bind_mount(
                self.uid, str(src), str(tgt), self.uid, self.gid
            )
            self.assertEqual(res["returncode"], 0)
        self.assertEqual(len(self.auth.calls), 3)

    @unittest.skipIf(os.geteuid() == 0, "Security checks target unprivileged callers")
    def test_blocks_lpe_vectors(self):
        # 1. Reading /etc via bindfs
        with self.assertRaises(MountError):
            self.manager.add_mount(self.uid, ":1.1", "/etc", str(self.target_u0_dl))
        # 2. Mounting over /etc/sudoers.d (or /tmp)
        with self.assertRaises(MountError):
            self.manager.add_mount(self.uid, ":1.1", str(self.src_downloads), "/tmp")
        # 3. Mounting directly on media/0 without subdirectory
        with self.assertRaises(MountError):
            self.manager.add_mount(
                self.uid,
                ":1.1",
                str(self.src_downloads),
                str(self.home / ".local/share/waydroid/data/media/0"),
            )
        # 4. Overlapping source and target (recursive mount loop)
        with self.assertRaises(MountError):
            self.manager.add_mount(
                self.uid, ":1.1", str(self.home), str(self.target_u0_dl)
            )
        # None of those invalid attempts should even prompt polkit.
        self.assertEqual(self.auth.calls, [])

        # 5. Mismatched uid/gid on BindMount (e.g., uid=0)
        self.manager.add_mount(
            self.uid, ":1.1", str(self.src_downloads), str(self.target_u0_dl)
        )
        with self.assertRaises(MountError):
            self.manager.bind_mount(
                self.uid, str(self.src_downloads), str(self.target_u0_dl), 0, 0
            )

        # 6. Source owned by another Linux user
        other_manager = MountManager(
            config_dir=str(self.config_dir),
            mountinfo_path=str(self.mountinfo),
            runner=self.runner,
            authorizer=self.auth,
            passwd_lookup=lambda u: _make_passwd(u, self.gid, str(self.home)),
        )
        with self.assertRaises(MountError):
            other_manager.add_mount(
                self.uid + 1, ":1.2", str(self.src_downloads), str(self.target_u0_dl)
            )

        # 7. Target inside another user's relocated directory
        other_root = self.root / "other/waydroid/data/media/0/Download"
        other_root.mkdir(parents=True)
        with self.assertRaises(MountError):
            other_manager.add_mount(
                self.uid + 1, ":1.2", str(self.src_downloads), str(other_root)
            )

    @unittest.skipIf(os.geteuid() == 0, "Security checks target unprivileged callers")
    def test_blocks_post_authorization_symlink_swap(self):
        self.manager.add_mount(
            self.uid, ":1.1", str(self.src_downloads), str(self.target_u0_dl)
        )
        # Replace authorized source with a symlink pointing to /etc.
        shutil.rmtree(self.src_downloads)
        os.symlink("/etc", self.src_downloads)

        with self.assertRaises(MountError):
            self.manager.bind_mount(
                self.uid, str(self.src_downloads), str(self.target_u0_dl), self.uid, self.gid
            )
        self.assertEqual(self.runner.calls, [])

    @unittest.skipIf(os.geteuid() == 0, "Security checks target unprivileged callers")
    def test_unmount_validation_and_spaces_in_mountinfo(self):
        # Arbitrary system unmount is denied.
        with self.assertRaises(MountError):
            self.manager.unmount(self.uid, "/tmp")

        self.manager.add_mount(
            self.uid, ":1.1", str(self.src_work), str(self.target_u10_docs)
        )
        # Not mounted yet -> clean no-op without calling umount.
        res = self.manager.unmount(self.uid, str(self.target_u10_docs))
        self.assertEqual(res["returncode"], 0)
        self.assertEqual(self.runner.calls, [])

        # Mounted with non-bindfs filesystem -> refused.
        self._write_mountinfo([(str(self.target_u10_docs), "ext4", "/dev/sda1")])
        with self.assertRaises(MountError):
            self.manager.unmount(self.uid, str(self.target_u10_docs))
        self.assertEqual(self.runner.calls, [])

        # Mounted with fuse.bindfs (with spaces escaped in mountinfo) -> unmounted cleanly.
        self._write_mountinfo(
            [(str(self.target_u10_docs), "fuse.bindfs", str(self.src_work))]
        )
        res = self.manager.unmount(self.uid, str(self.target_u10_docs))
        self.assertEqual(res["returncode"], 0)
        self.assertEqual(self.runner.calls[-1][0], ["umount", "-l", str(self.target_u10_docs)])

    @unittest.skipIf(os.geteuid() == 0, "Security checks target unprivileged callers")
    def test_silverblue_symlinked_home_and_relocated_xdg_data(self):
        # Simulate Fedora Silverblue where /home -> /var/home
        var_home = self.root / "var_home/bob"
        home_link = self.root / "home_link"
        os.symlink(self.root / "var_home", home_link)
        bob_src = var_home / "Pics"
        bob_tgt = var_home / ".local/share/waydroid/data/media/0/Pictures"
        bob_src.mkdir(parents=True)
        bob_tgt.mkdir(parents=True)

        # Also simulate relocated XDG_DATA_HOME outside $HOME owned by caller.
        reloc_tgt = self.root / "ssd_data/waydroid/data/media/10/Movies"
        reloc_tgt.mkdir(parents=True)

        mgr = MountManager(
            config_dir=str(self.config_dir),
            mountinfo_path=str(self.mountinfo),
            runner=self.runner,
            authorizer=self.auth,
            passwd_lookup=lambda u: _make_passwd(u, self.gid, str(home_link / "bob")),
        )
        res1 = mgr.add_mount(
            self.uid,
            ":1.9",
            str(home_link / "bob/Pics"),
            str(home_link / "bob/.local/share/waydroid/data/media/0/Pictures"),
        )
        self.assertEqual(res1["source"], str(bob_src))
        self.assertEqual(res1["target"], str(bob_tgt))

        res2 = mgr.add_mount(self.uid, ":1.9", str(bob_src), str(reloc_tgt))
        self.assertEqual(res2["target"], str(reloc_tgt))

        self.assertEqual(
            mgr.bind_mount(
                self.uid, str(home_link / "bob/Pics"), str(bob_tgt), self.uid, self.gid
            )["returncode"],
            0,
        )
        self.assertEqual(
            mgr.bind_mount(self.uid, str(bob_src), str(reloc_tgt), self.uid, self.gid)[
                "returncode"
            ],
            0,
        )

    @unittest.skipIf(os.geteuid() == 0, "Security checks target unprivileged callers")
    def test_comma_in_source_omits_fsname_and_fuse2_adds_nonempty(self):
        comma_src = self.home / "a,b=c"
        comma_src.mkdir()
        self.runner.fuse_version = "2.9"
        self.manager.add_mount(
            self.uid, ":1.1", str(comma_src), str(self.target_u0_dl)
        )
        res = self.manager.bind_mount(
            self.uid, str(comma_src), str(self.target_u0_dl), self.uid, self.gid
        )
        self.assertEqual(res["returncode"], 0)
        bind_cmd = [
            c[0] for c in self.runner.calls if c[0][0] == "bindfs" and "--fuse-version" not in c[0]
        ][-1]
        opts = bind_cmd[bind_cmd.index("-o") + 1]
        self.assertIn("nodev", opts)
        self.assertIn("nosuid", opts)
        self.assertIn("nonempty", opts)
        self.assertNotIn("fsname=", opts)

    @unittest.skipIf(os.geteuid() == 0, "Security checks target unprivileged callers")
    def test_remove_deleted_source_and_batch_set_mounts(self):
        self.manager.set_mounts(
            self.uid,
            ":1.5",
            [
                (str(self.src_downloads), str(self.target_u0_dl)),
                (str(self.src_work), str(self.target_u10_docs)),
            ],
        )
        self.assertEqual(len(self.auth.calls), 1)
        self.assertEqual(len(self.manager.list_mounts(self.uid)), 2)

        # Even if user deleted source directory from disk, RemoveMount still works and unmounts target.
        shutil.rmtree(self.src_work)
        self._write_mountinfo(
            [(str(self.target_u10_docs), "fuse.bindfs", str(self.src_work))]
        )
        res = self.manager.remove_mount(
            self.uid, ":1.5", str(self.src_work), str(self.target_u10_docs)
        )
        self.assertEqual(res["returncode"], 0)
        self.assertEqual(
            self.runner.calls[-1][0], ["umount", "-l", str(self.target_u10_docs)]
        )
        self.assertEqual(
            self.manager.list_mounts(self.uid),
            [(str(self.src_downloads), str(self.target_u0_dl))],
        )

    @unittest.skipIf(os.geteuid() == 0, "Security checks target unprivileged callers")
    def test_polkit_denial_leaves_config_unchanged(self):
        self.auth.allow = False
        with self.assertRaises(MountError):
            self.manager.add_mount(
                self.uid, ":1.1", str(self.src_downloads), str(self.target_u0_dl)
            )
        self.assertEqual(self.manager.list_mounts(self.uid), [])

    def test_extract_android_user_id_precision(self):
        # Subfolder named '10' under user 0 must still resolve to Android user '0'.
        nested = "/home/alice/.local/share/waydroid/data/media/0/backup/10/sub"
        self.assertEqual(extract_android_user_id(nested), "0")
        parsed = extract_waydroid_media_parts(nested)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed[1], "0")

        u10 = "/home/alice/.local/share/waydroid/data/media/10/Download"
        self.assertEqual(extract_android_user_id(u10), "10")
        self.assertIsNone(extract_android_user_id("/home/alice/.local/share/waydroid/data/media/0"))
        self.assertIsNone(extract_android_user_id("/home/alice/0/Download"))

    def test_monitor_dynamic_sync_and_multi_user_switch(self):
        class FakeMountIface:
            def __init__(self):
                self.mounts: list[tuple[str, str]] = []
                self.current_user = "0"
                self.mounted: list[tuple[str, str]] = []
                self.unmounted: list[str] = []

            def ListMounts(self):
                return list(self.mounts)

            def GetCurrentUser(self):
                return self.current_user

            def BindMount(self, source, target, uid, gid):
                self.mounted.append((str(source), str(target)))
                return {"returncode": 0, "stdout": "", "stderr": ""}

            def Unmount(self, target):
                self.unmounted.append(str(target))
                return {"returncode": 0, "stdout": "", "stderr": ""}

        iface = FakeMountIface()
        iface.mounts = [
            ("/home/a/dl", "/home/a/.local/share/waydroid/data/media/0/Download"),
            ("/home/a/dl", "/home/a/.local/share/waydroid/data/media/10/Download"),
        ]
        monitor = Monitor(mount_interface=iface)
        self.addCleanup(lambda: (os.close(monitor.pipe_r), os.close(monitor.pipe_w)))

        monitor.current_user_id = "0"
        monitor.mount_for_user("0")
        self.assertEqual(
            iface.mounted,
            [("/home/a/dl", "/home/a/.local/share/waydroid/data/media/0/Download")],
        )

        # Dynamically add a second folder for Android user 0; sync picks it up without restart.
        iface.mounts.append(
            ("/home/a/pics", "/home/a/.local/share/waydroid/data/media/0/Pictures")
        )
        monitor.sync_mounts_for_user("0")
        self.assertEqual(
            iface.mounted[-1],
            ("/home/a/pics", "/home/a/.local/share/waydroid/data/media/0/Pictures"),
        )

        # Switch to Android user 10: unmounts user 0 folders and mounts user 10 folders.
        monitor.unmount_for_user("0")
        self.assertEqual(
            set(iface.unmounted),
            {
                "/home/a/.local/share/waydroid/data/media/0/Download",
                "/home/a/.local/share/waydroid/data/media/0/Pictures",
            },
        )
        monitor.current_user_id = "10"
        monitor.mount_for_user("10")
        self.assertEqual(
            iface.mounted[-1],
            ("/home/a/dl", "/home/a/.local/share/waydroid/data/media/10/Download"),
        )

    def test_legacy_override_parsing_and_cleanup(self):
        try:
            from waydroid_helper.shared_folder import (
                _parse_legacy_override_content,
                _strip_legacy_override_vars,
            )
            from waydroid_helper.util.log import cleanup_logging
        except ModuleNotFoundError as exc:
            self.skipTest(f"GUI dependencies not installed in this Python: {exc}")
        self.addCleanup(cleanup_logging)

        legacy = (
            "[Service]\n"
            'Environment="SOURCE=/home/a/Downloads:/home/a/Music"\n'
            'Environment="TARGET=/home/a/.local/share/waydroid/data/media/0/Download:/home/a/.local/share/waydroid/data/media/10/Music"\n'
        )
        self.assertEqual(
            _parse_legacy_override_content(legacy),
            [
                ("/home/a/Downloads", "/home/a/.local/share/waydroid/data/media/0/Download"),
                ("/home/a/Music", "/home/a/.local/share/waydroid/data/media/10/Music"),
            ],
        )
        self.assertIsNone(_strip_legacy_override_vars(legacy))

        with_custom = legacy + "RestartSec=10\n"
        self.assertEqual(
            _strip_legacy_override_vars(with_custom),
            "[Service]\nRestartSec=10\n",
        )

    def test_polkit_policy_uses_auth_admin_keep(self):
        policy_path = REPO_ROOT / "data/com.jaoushingan.WaydroidHelper.policy.in"
        tree = ET.parse(policy_path)
        action = tree.find(".//action[@id='com.jaoushingan.WaydroidHelper.mount']")
        self.assertIsNotNone(action)
        assert action is not None
        self.assertEqual(action.findtext("./defaults/allow_active"), "auth_admin_keep")

    def test_host_services_run_standalone_under_python_isolated_mode(self):
        # Simulate flatpak/host-service running mount_service.py & monitor_service.py without waydroid_helper installed.
        with tempfile.TemporaryDirectory() as isolated:
            for name in ("mount_service.py", "monitor_service.py"):
                dst = Path(isolated) / name
                shutil.copy2(REPO_ROOT / "waydroid_helper/tools" / name, dst)
                proc = subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-c",
                        f"import runpy; ns = runpy.run_path({str(dst)!r}); assert callable(ns['start'])",
                    ],
                    cwd=isolated,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
