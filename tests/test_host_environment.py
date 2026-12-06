import importlib.util
import os
import unittest
from pathlib import Path
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "host", Path(__file__).resolve().parents[1] / "waydroid_helper/util/host.py"
)
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


class HostEnvironmentTest(unittest.TestCase):
    def test_appimage_restores_host_values_and_keeps_session_overrides(self):
        appdir = "/tmp/waydroid appimage"
        bundle_env = {
            "APPDIR": appdir,
            "PATH": f"{appdir}/bin:/usr/bin",
            "SHARUN_DIR": appdir,
            "GI_TYPELIB_PATH": f"{appdir}/lib/girepository-1.0",
            "GIO_LAUNCH_DESKTOP": f"{appdir}/bin/gio-launch-desktop",
            "GSETTINGS_BACKEND": "keyfile",
            "XDG_CACHE_HOME": "/home/user/.cache/AppImage-Cache",
            "XDG_DATA_DIRS": f"{appdir}/share:/usr/share",
            "WAYDROID_HELPER_HOST_PATH": "1/home/user/.local/bin:/usr/bin",
            "WAYDROID_HELPER_HOST_XDG_DATA_DIRS": "1/custom/share:/usr/share",
            "WAYDROID_HELPER_HOST_XDG_CACHE_HOME": "1/home/user/.cache",
            "WAYDROID_HELPER_HOST_GSETTINGS_BACKEND": "",
            "WAYDROID_HELPER_HOST_PYTHONPATH": "1/home/user/devel",
            "WAYLAND_DISPLAY": "wayland-0",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
        }
        with patch.object(host, "APPIMAGE_DIR", appdir), patch.dict(os.environ, bundle_env, clear=True):
            shell_env = host.host_environment()
            waydroid_env = host.host_environment({"WAYLAND_DISPLAY": "casilda/wayland-0"}, system_path=True)

        self.assertEqual(shell_env, {
            "PATH": "/home/user/.local/bin:/usr/bin",
            "PYTHONPATH": "/home/user/devel",
            "XDG_CACHE_HOME": "/home/user/.cache",
            "XDG_DATA_DIRS": "/custom/share:/usr/share",
            "WAYLAND_DISPLAY": "wayland-0",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
        })
        self.assertEqual(waydroid_env["PATH"], "/usr/bin:/bin:/home/user/.local/bin")
        self.assertEqual(waydroid_env["WAYLAND_DISPLAY"], "casilda/wayland-0")
        self.assertNotIn("PYTHONPATH", waydroid_env)

    def test_flatpak_uses_its_own_adb_and_forwards_only_explicit_host_overrides(self):
        sandbox_env = {"PATH": "/app/bin:/usr/bin", "WAYLAND_DISPLAY": "wayland-99"}
        with patch.object(host, "FLATPAK", True), patch.dict(os.environ, sandbox_env, clear=True):
            self.assertEqual(host.adb_environment(), sandbox_env)
            self.assertEqual(
                host.system_command(["waydroid", "status"], env={"LC_ALL": "C"}),
                ["flatpak-spawn", "--host", "--watch-bus", "--env=LC_ALL=C", "--", "waydroid", "status"],
            )
