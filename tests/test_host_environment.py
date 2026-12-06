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
            "LIBGL_DRIVERS_PATH": f"{appdir}/lib/dri",
            "GSETTINGS_BACKEND": "keyfile",
            "HOME": "/portable/home",
            "REAL_HOME": "/home/user",
            "XDG_CACHE_HOME": "/home/user/.cache/AppImage-Cache",
            "XDG_CONFIG_HOME": "/portable/config",
            "XDG_DATA_HOME": "/portable/data",
            "XDG_STATE_HOME": "/portable/state",
            "XDG_DATA_DIRS": f"{appdir}/share:/custom/share:{appdir}-other:/usr/share",
            "XDG_CONFIG_DIRS": f"/etc/xdg:{appdir}/etc/xdg",
            "HOSTPATH": "/home/user/.local/bin:/usr/bin",
            "HOST_HOME": "/home/user",
            "HOST_XDG_CACHE_HOME": "/home/user/.cache",
            "HOST_XDG_CONFIG_HOME": "/home/user/.config",
            "HOST_XDG_DATA_HOME": "/home/user/.local/share",
            "HOST_XDG_STATE_HOME": "/home/user/.local/state",
            "PYTHONPATH": "/home/user/devel",
            "WAYLAND_DISPLAY": "wayland-0",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
        }
        with patch.object(host, "APPIMAGE_DIR", appdir), patch.dict(os.environ, bundle_env, clear=True):
            shell_env = host.host_environment()
            waydroid_env = host.host_environment({"WAYLAND_DISPLAY": "casilda/wayland-0"}, system_path=True)

        self.assertEqual(shell_env, {
            "PATH": "/home/user/.local/bin:/usr/bin",
            "PYTHONPATH": "/home/user/devel",
            "HOME": "/home/user",
            "XDG_CACHE_HOME": "/home/user/.cache",
            "XDG_CONFIG_HOME": "/home/user/.config",
            "XDG_DATA_HOME": "/home/user/.local/share",
            "XDG_STATE_HOME": "/home/user/.local/state",
            "XDG_DATA_DIRS": f"/custom/share:{appdir}-other:/usr/share",
            "XDG_CONFIG_DIRS": "/etc/xdg",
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
