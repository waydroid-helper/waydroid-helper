"""End-to-end tests for ExtensionDownloader, ExtensionManager transactions, and waydroid-cli packaging."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from waydroid_helper.extensions.manager import ExtensionManager
from waydroid_helper.extensions.models import ExtensionManagerState
from waydroid_helper.models import SessionState as WaydroidState


class FakeWaydroid:
    def __init__(self, *, state: WaydroidState = WaydroidState.RUNNING, android: str = "13") -> None:
        self.state = state
        self._android = android
        self.events: list[str] = []

    def get_android_version(self) -> str:
        return self._android

    async def start_session(self) -> bool:
        self.events.append("start_session")
        self.state = WaydroidState.RUNNING
        return True

    async def stop_session(self) -> bool:
        self.events.append("stop_session")
        self.state = WaydroidState.STOPPED
        return True

    async def retry_load_privileged_properties(self) -> bool:
        self.events.append("reload_props")
        return True


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _setup_local_v2_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "remote_repo"
    payload_v1 = b"fake-archive-v1-content"
    payload_v2 = b"fake-archive-v2-content"
    payload_other = b"fake-other-content"

    assets_dir = repo / "downloads"
    assets_dir.mkdir(parents=True)
    (assets_dir / "magisk-v30.apk").write_bytes(payload_v1)
    (assets_dir / "magisk-v31.apk").write_bytes(payload_v2)
    (assets_dir / "kitsune-27.apk").write_bytes(payload_other)

    for rel_sub in (
        "v2/packages/magisk/versions/v30",
        "v2/packages/magisk/versions/v31",
        "v2/packages/kitsune/versions/27",
    ):
        d = repo / rel_sub
        d.mkdir(parents=True)
        (d / "EXTENSION").write_text("package() { :; }\n", encoding="utf-8")

    index = {
        "schema_version": 2,
        "generated_at": "2026-12-01T00:00:00Z",
        "categories": [{"id": "root", "name": "Root Manager", "order": 10}],
        "extensions": [
            {
                "id": "magisk",
                "name": "Magisk",
                "category": "root",
                "summary": "Root manager",
                "provides": ["root", "magisk"],
                "conflicts": ["root", "magisk"],
                "variants": [],
                "releases": [
                    {
                        "id": "v31",
                        "package_name": "Magisk",
                        "version": "v31",
                        "variant": None,
                        "path": "v2/packages/magisk/versions/v31",
                        "android_versions": ["13"],
                        "arch": ["x86_64"],
                        "created_at": 200,
                        "files": ["EXTENSION"],
                        "sources": {
                            "any": [
                                {
                                    "filename": "Magisk-v31.apk",
                                    "url": (assets_dir / "magisk-v31.apk").as_uri(),
                                    "sha256": _sha256(payload_v2),
                                }
                            ]
                        },
                        "hooks": {
                            "props": {"ro.magisk.enabled": "1"},
                            "pre_upgrade": [{"rm_overlay_rw": ["system/etc/init/magisk"]}],
                            "post_upgrade": [{"rm_data": ["adb/magisk"]}],
                            "post_remove": [{"rm_data": ["adb/magisk", "adb/magisk.db"]}],
                            "notices": {"post_upgrade": "Preserved DB"},
                        },
                    },
                    {
                        "id": "v30",
                        "package_name": "Magisk",
                        "version": "v30",
                        "variant": None,
                        "path": "v2/packages/magisk/versions/v30",
                        "android_versions": ["13"],
                        "arch": ["x86_64"],
                        "created_at": 100,
                        "files": ["EXTENSION"],
                        "sources": {
                            "any": [
                                {
                                    "filename": "Magisk-v30.apk",
                                    "url": (assets_dir / "magisk-v30.apk").as_uri(),
                                    "sha256": _sha256(payload_v1),
                                }
                            ]
                        },
                        "hooks": {
                            "props": {"ro.magisk.enabled": "1"},
                            "pre_install": [{"rm_overlay_rw": ["system/etc/init/magisk"]}],
                            "post_remove": [{"rm_data": ["adb/magisk", "adb/magisk.db"]}],
                            "notices": {"post_install": "Launch Magisk"},
                        },
                    },
                ],
            },
            {
                "id": "kitsune",
                "name": "Kitsune",
                "category": "root",
                "summary": "Kitsune fork",
                "provides": ["root", "magisk", "kitsune"],
                "conflicts": ["root", "magisk"],
                "variants": [],
                "releases": [
                    {
                        "id": "27",
                        "package_name": "Kitsune",
                        "version": "27",
                        "variant": None,
                        "path": "v2/packages/kitsune/versions/27",
                        "android_versions": ["13"],
                        "arch": ["x86_64"],
                        "created_at": 150,
                        "files": ["EXTENSION"],
                        "sources": {
                            "any": [
                                {
                                    "filename": "Kitsune-27.apk",
                                    "url": (assets_dir / "kitsune-27.apk").as_uri(),
                                    "sha256": _sha256(payload_other),
                                }
                            ]
                        },
                        "hooks": {},
                    }
                ],
            },
        ],
    }
    (repo / "v2" / "index.json").write_text(json.dumps(index), encoding="utf-8")
    return repo


def test_manager_install_upgrade_conflict_and_rollback(tmp_path: Path) -> None:
    remote_repo = _setup_local_v2_repo(tmp_path)
    storage_dir = tmp_path / "storage"
    cache_dir = tmp_path / "cache"
    waydroid = FakeWaydroid(state=WaydroidState.RUNNING, android="13")

    executed_txs: list[list[dict[str, Any]]] = []
    fail_next_tx = {"flag": False}

    async def fake_runner(argv, env, on_line):
        if "call_package" in argv:
            idx = argv.index("call_package")
            startdir = Path(argv[idx + 1])
            pkg_name = argv[idx + 2]
            version = argv[idx + 3]
            (startdir / f"{pkg_name}-{version}.tar.gz").write_bytes(b"tarball")
            (startdir / "manifest.json").write_text(
                json.dumps({"files": [f"system/etc/init/{pkg_name}-{version}.rc"]}),
                encoding="utf-8",
            )
            if on_line:
                on_line(f"Built {pkg_name}-{version}")
            return 0

        if "run_tx" in argv:
            tx_path = Path(argv[argv.index("run_tx") + 1])
            plan = json.loads(tx_path.read_text(encoding="utf-8"))
            executed_txs.append(plan["steps"])
            for i, step in enumerate(plan["steps"]):
                if str(i) in plan["checkpoints"]:
                    assert await on_line(f"[TX_PHASE] {plan['checkpoints'][str(i)]}")
                if fail_next_tx["flag"]:
                    fail_next_tx["flag"] = False
                    return 1
                on_line(f"[TX_STEP {i+1}/{len(plan['steps'])}] {step['action']}")
            assert await on_line("[TX_PHASE] commit")
            return 0

        raise AssertionError(f"Unexpected command: {argv}")

    mgr = ExtensionManager(
        waydroid=waydroid,
        storage_dir=storage_dir,
        cache_dir=cache_dir,
        remote_base=remote_repo.as_uri(),
        host_arch="x86_64",
        command_runner=fake_runner,
        auto_init=False,
    )

    completed_events: list[tuple[str, str, str, list[str], bool]] = []
    failed_events: list[tuple[str, str, str, bool]] = []
    mgr.connect(
        "operation-completed",
        lambda m, eid, rid, kind, notices_json: completed_events.append(
            (eid, rid, kind, json.loads(notices_json), m.is_busy())
        ),
    )
    mgr.connect(
        "operation-failed",
        lambda m, eid, rid, err: failed_events.append((eid, rid, err, m.is_busy())),
    )

    async def scenario() -> None:
        await mgr.initialize()
        assert mgr.state == ExtensionManagerState.READY

        # 1. Install older historical version Magisk v30.
        waydroid.events.clear()
        await mgr.install_release("magisk", "v30")
        assert mgr.is_installed("magisk", "v30")
        assert len(executed_txs) == 1
        assert waydroid.events == ["stop_session", "start_session", "reload_props"]
        assert [s["action"] for s in executed_txs[-1]] == [
            "rm_overlay_rw",
            "extract_overlay",
            "set_props",
            "upgrade_offline",
        ]
        assert completed_events[-1] == ("magisk", "v30", "install", ["Launch Magisk"], False)

        # Update detection finds v31!
        upd = mgr.find_update("magisk")
        assert upd is not None and upd.id == "v31"

        # 2. Upgrade Magisk v30 -> v31 uses pre_upgrade/post_upgrade (NOT post_remove!)
        await mgr.install_release("magisk", "v31")
        assert mgr.is_installed("magisk", "v31")
        assert len(executed_txs) == 2
        assert [s["action"] for s in executed_txs[-1]] == [
            "rm_overlay_rw",
            "rm_overlay_manifest",
            "extract_overlay",
            "set_props",
            "upgrade_offline",
            "rm_data",
        ]
        assert completed_events[-1] == ("magisk", "v31", "upgrade", ["Preserved DB"], False)

        # 3. Failed tx MUST NOT corrupt local DB state, MUST restore running session,
        #    and MUST report is_busy() == False inside operation-failed handler.
        waydroid.events.clear()
        assert waydroid.state == WaydroidState.RUNNING
        fail_next_tx["flag"] = True
        with pytest.raises(RuntimeError):
            await mgr.install_release("kitsune", "27", remove_conflicts=True)
        assert mgr.is_installed("magisk", "v31")
        assert not mgr.is_installed("kitsune")
        assert waydroid.state == WaydroidState.RUNNING
        assert waydroid.events == ["stop_session", "start_session", "reload_props"]
        assert len(failed_events) == 1
        assert failed_events[-1][3] is False

        # 4. Install conflicting Kitsune removes Magisk and installs Kitsune in ONE run_tx!
        await mgr.install_release("kitsune", "27", remove_conflicts=True)
        assert mgr.is_installed("kitsune", "27")
        assert not mgr.is_installed("magisk")
        tx_actions = [s["action"] for s in executed_txs[-1]]
        assert "rm_overlay_manifest" in tx_actions
        assert "extract_overlay" in tx_actions
        assert tx_actions.count("upgrade_offline") == 1

        # 5. Uninstall Kitsune cleanly removes record.
        await mgr.uninstall_extension("kitsune")
        assert not mgr.is_installed("kitsune")

    asyncio.run(scenario())


@pytest.mark.skipif(
    shutil.which("fakeroot") is None and shutil.which("fakeroot-sysv") is None,
    reason="fakeroot not installed",
)
def test_waydroid_cli_call_package_runs_prepare_and_writes_manifest(tmp_path: Path) -> None:
    cli_path = Path(__file__).resolve().parents[2] / "waydroid_helper" / "waydroid-cli.in"
    startdir = tmp_path / "pkg_build"
    startdir.mkdir()
    (startdir / "EXTENSION").write_text(
        """
name=demo
version=1.0
prepare() {
    echo "prepared" > "$srcdir/hello.txt"
}
package() {
    install -Dm644 "$srcdir/hello.txt" "$pkgdir/system/etc/demo/hello.txt"
    ln -s hello.txt "$pkgdir/system/etc/demo/link.txt"
}
""",
        encoding="utf-8",
    )

    result = subprocess.run(
        ["bash", str(cli_path), "call_package", str(startdir), "demo", "1.0"],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", "CARCH": "x86_64", "SDK": "33"},
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (startdir / "demo-1.0.tar.gz").is_file()
    manifest = json.loads((startdir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["files"] == [
        "system/etc/demo/hello.txt",
        "system/etc/demo/link.txt",
    ]


@pytest.mark.skipif(os.geteuid() == 0, reason="Waydroid test roots require an unprivileged user")
def test_waydroid_cli_rm_overlay_manifest_removes_symlink_not_target(tmp_path: Path) -> None:
    cli_path = Path(__file__).resolve().parents[2] / "waydroid_helper" / "waydroid-cli.in"
    var_dir = tmp_path / "var"
    lib_dir = var_dir / "overlay" / "vendor" / "lib64"
    lib_dir.mkdir(parents=True)

    target_lib = lib_dir / "libprotobuf-cpp-lite-3.9.1.so"
    target_lib.write_bytes(b"real-library-bytes")
    link_lib = lib_dir / "libprotobuf-cpp-lite.so"
    link_lib.symlink_to("libprotobuf-cpp-lite-3.9.1.so")

    manifest = tmp_path / "manifest.txt"
    manifest.write_text("vendor/lib64/libprotobuf-cpp-lite.so\n", encoding="utf-8")

    result = subprocess.run(
        ["bash", str(cli_path), "rm_overlay_manifest", str(manifest)],
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "WAYDROID_CLI_TEST_VAR_DIR": str(var_dir),
            "WAYDROID_CLI_TEST_DATA_DIR": str(tmp_path / "data"),
        },
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert not link_lib.is_symlink() and not link_lib.exists()
    assert target_lib.is_file()
    assert target_lib.read_bytes() == b"real-library-bytes"


@pytest.mark.skipif(os.geteuid() == 0, reason="Waydroid test roots require an unprivileged user")
def test_waydroid_cli_run_tx_rolls_back_overlay_and_cfg_on_failure(tmp_path: Path) -> None:
    import tarfile

    cli_path = Path(__file__).resolve().parents[2] / "waydroid_helper" / "waydroid-cli.in"
    var_dir = tmp_path / "var"
    lib_dir = var_dir / "overlay" / "vendor" / "lib64"
    lib_dir.mkdir(parents=True)

    old_lib = lib_dir / "libold-1.0.so"
    old_lib.write_bytes(b"old-v1-content")
    old_link = lib_dir / "libold.so"
    old_link.symlink_to("libold-1.0.so")

    cfg_file = var_dir / "waydroid.cfg"
    cfg_file.write_text("[properties]\nro.keep = old\n", encoding="utf-8")

    # Case A: rm_overlay_manifest succeeds, then extract_overlay fails on corrupt archive.
    corrupt_archive = tmp_path / "corrupt.tar.gz"
    corrupt_archive.write_bytes(b"not-a-valid-gzip-archive")
    plan_a = tmp_path / "plan_a.json"
    plan_a.write_text(
        json.dumps(
            {
                "steps": [
                    {
                        "action": "rm_overlay_manifest",
                        "files": ["vendor/lib64/libold.so", "vendor/lib64/libold-1.0.so"],
                    },
                    {"action": "extract_overlay", "archive": str(corrupt_archive)},
                ]
            }
        ),
        encoding="utf-8",
    )

    res_a = subprocess.run(
        ["bash", str(cli_path), "run_tx", str(plan_a)],
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "WAYDROID_CLI_TEST_VAR_DIR": str(var_dir),
            "WAYDROID_CLI_TEST_DATA_DIR": str(tmp_path / "data"),
        },
        check=False,
    )
    assert res_a.returncode != 0
    assert old_lib.is_file() and old_lib.read_bytes() == b"old-v1-content"
    assert old_link.is_symlink() and old_link.readlink() == Path("libold-1.0.so")

    # Case B: rm_overlay_manifest + extract_overlay + set_props succeed, later step fails.
    staging = tmp_path / "new_pkg"
    (staging / "vendor" / "lib64").mkdir(parents=True)
    (staging / "vendor" / "lib64" / "libnew-2.0.so").write_bytes(b"new-v2-content")
    (staging / "vendor" / "empty" / "subdir").mkdir(parents=True)
    (var_dir / "overlay").chmod(0o711)
    (var_dir / "overlay" / "vendor").chmod(0o700)
    lib_dir.chmod(0o750)
    copy_src = tmp_path / "demo"
    copy_src.mkdir()
    (copy_src / "demo.db").write_bytes(b"new value")
    dest_dir = tmp_path / "data" / "adb" / "demo"
    dest_dir.mkdir(parents=True)
    (dest_dir / "previous.db").write_bytes(b"previous value")
    (dest_dir / "demo.db").symlink_to("previous.db")
    valid_archive = tmp_path / "valid.tar.gz"
    with tarfile.open(valid_archive, "w:gz") as tf:
        tf.add(staging, arcname=".")

    plan_b = tmp_path / "plan_b.json"
    plan_b.write_text(
        json.dumps(
            {
                "steps": [
                    {
                        "action": "rm_overlay_manifest",
                        "files": ["vendor/lib64/libold.so", "vendor/lib64/libold-1.0.so"],
                    },
                    {"action": "extract_overlay", "archive": str(valid_archive)},
                    {"action": "set_props", "set": {"ro.keep": "new"}, "remove": []},
                    {"action": "cp_to_data", "src": str(copy_src), "dest": "adb/"},
                    {"action": "copy_to_var", "src": str(copy_src), "dest": "new/"},
                    {"action": "cp_to_data", "src": str(tmp_path / "missing"), "dest": "adb/missing"},
                ]
            }
        ),
        encoding="utf-8",
    )

    res_b = subprocess.run(
        ["bash", str(cli_path), "run_tx", str(plan_b)],
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "WAYDROID_CLI_TEST_VAR_DIR": str(var_dir),
            "WAYDROID_CLI_TEST_DATA_DIR": str(tmp_path / "data"),
        },
        check=False,
    )
    assert res_b.returncode != 0
    # Newly extracted file must be cleaned up, old files and waydroid.cfg restored!
    assert not (lib_dir / "libnew-2.0.so").exists()
    assert old_lib.is_file() and old_lib.read_bytes() == b"old-v1-content"
    assert old_link.is_symlink() and old_link.readlink() == Path("libold-1.0.so")
    assert "ro.keep = old" in cfg_file.read_text(encoding="utf-8")
    assert not (var_dir / "new").exists()
    assert not (var_dir / "overlay" / "vendor" / "empty").exists()
    assert (var_dir / "overlay").stat().st_mode & 0o777 == 0o711
    assert (var_dir / "overlay" / "vendor").stat().st_mode & 0o777 == 0o700
    assert lib_dir.stat().st_mode & 0o777 == 0o750
    assert (dest_dir / "demo.db").readlink() == Path("previous.db")
    assert (dest_dir / "previous.db").read_bytes() == b"previous value"


@pytest.mark.skipif(os.geteuid() == 0, reason="Waydroid test roots require an unprivileged user")
@pytest.mark.parametrize("failure", ["authorization", "stop", "boot", "restart", "record"])
def test_uninstall_failure_preserves_files_records_and_session(tmp_path, monkeypatch, failure):
    from waydroid_helper.extensions.manager import default_command_runner
    from waydroid_helper.extensions.models import HooksSpec, InstalledPackage

    var = tmp_path / "var"
    data = tmp_path / "data"
    library = var / "overlay" / "vendor" / "lib64" / "demo.so"
    writable = var / "overlay_rw" / "system" / "demo"
    app_data = data / "data" / "com.example.demo" / "settings"
    for path in (library, writable, app_data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"original")
    (var / "overlay").chmod(0o711)
    (var / "overlay" / "vendor").chmod(0o700)
    library.chmod(0o640)
    hook = HooksSpec(post_remove=[
        {"rm_data": ["data/com.example.demo"]},
        {"rm_overlay_rw": ["system/demo"]},
        {"rm_apk": ["com.example.demo"]},
    ])
    waydroid = FakeWaydroid()
    cli = Path(__file__).resolve().parents[2] / "waydroid_helper" / "waydroid-cli.in"
    calls = []
    async def runner(argv, env, on_line):
        assert argv[:3] == ["pkexec", str(cli), "run_tx"]
        calls.append(argv)
        if failure == "authorization":
            return 126
        return await default_command_runner(["bash", *argv[1:]], env, on_line)

    monkeypatch.setenv("WAYDROID_CLI_TEST_VAR_DIR", str(var))
    monkeypatch.setenv("WAYDROID_CLI_TEST_DATA_DIR", str(data))
    monkeypatch.setenv("WAYDROID_CLI_PATH", str(cli))
    # Android package manager calls stay inside this fixture.
    waydroid_cmd = tmp_path / "waydroid"
    waydroid_cmd.write_text("#!/bin/sh\nexit 0\n")
    waydroid_cmd.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    mgr = ExtensionManager(
        waydroid, storage_dir=tmp_path / "records", cache_dir=tmp_path / "cache",
        command_runner=runner, auto_init=False,
    )
    record = InstalledPackage("demo", "1", "1", None, "Demo",
                              installed_files=["vendor/lib64/demo.so"], hooks=hook)
    asyncio.run(mgr.repository.save_installed(record))
    mgr.installed["demo"] = record
    if failure == "stop":
        async def refuse_stop():
            return False
        waydroid.stop_session = refuse_stop
    elif failure in ("boot", "restart"):
        # A post-remove hook needs Android. Fail its boot or the subsequent return to STOPPED.
        if failure == "boot":
            start_session = waydroid.start_session
            async def fail_first_start():
                assert not library.exists() and not app_data.exists()
                waydroid.start_session = start_session
                return False
            waydroid.start_session = fail_first_start
        else:
            waydroid.state = WaydroidState.STOPPED
            stop_session = waydroid.stop_session
            async def fail_first_stop():
                assert not library.exists()
                waydroid.stop_session = stop_session
                return False
            waydroid.stop_session = fail_first_stop
    elif failure == "record":
        rename = Path.rename
        def refuse_record_move(path, dest):
            if path == mgr.repository.local_v2_dir / "demo":
                assert not library.exists()
                raise OSError("record write failed")
            return rename(path, dest)
        monkeypatch.setattr(Path, "rename", refuse_record_move)

    initial_state = waydroid.state
    with pytest.raises((RuntimeError, OSError)) as error:
        asyncio.run(mgr.uninstall_extension("demo"))
    if failure == "authorization":
        assert str(error.value) == "Administrator authorization was cancelled."
    assert len(calls) == 1
    assert waydroid.state == initial_state
    assert mgr.is_installed("demo", "1")
    assert asyncio.run(mgr.repository.load_installed(mgr.catalog)) == {"demo": record}
    for path in (library, writable, app_data):
        assert path.read_bytes() == b"original"
    assert (var / "overlay").stat().st_mode & 0o777 == 0o711
    assert (var / "overlay" / "vendor").stat().st_mode & 0o777 == 0o700
    assert library.stat().st_mode & 0o777 == 0o640
