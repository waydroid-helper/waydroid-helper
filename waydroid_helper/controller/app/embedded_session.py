"""Own one Waydroid session attached to the window's Wayland socket."""

import asyncio
import ipaddress
from gettext import gettext as _
from pathlib import Path
from tempfile import TemporaryDirectory

from waydroid_helper.util.host import display_directory
from waydroid_helper.models import SessionState
from waydroid_helper.sdk import PropertyManager, WaydroidSDK

import gi
from gi.repository import GLib

from waydroid_helper.util.log import logger


def compositor_type():
    try:
        gi.require_version("Casilda", "1.0")
        from gi.repository import Casilda

        return Casilda.Compositor
    except (ImportError, ValueError) as error:
        raise RuntimeError(
            _("Could not load the Casilda compositor: %s") % error
        ) from error


class EmbeddedSession:
    def __init__(self):
        self.sdk = WaydroidSDK()
        self.properties = PropertyManager()
        # A compositor can retain native GTK references until process exit.
        # Keep its socket and lock in a private runtime directory so window
        # teardown can release both independently of the GObject finalizer.
        self._runtime_dir = TemporaryDirectory(prefix="wdh-", dir=display_directory())
        self.socket = str((Path(self._runtime_dir.name) / "wayland-0").relative_to(GLib.get_user_runtime_dir()))
        self.launcher = None

    async def status(self):
        status = await self.sdk.get_session_info()
        if status.state == SessionState.UNINITIALIZED:
            raise RuntimeError(_("Waydroid is not initialized"))
        if status.state == SessionState.STOPPED:
            return status
        if status.state == SessionState.RUNNING and status.wayland_display:
            return status
        raise RuntimeError(_("Could not determine the Waydroid session status."))

    async def stop_confirmed_session(self, previous_display):
        # The confirmation may have been open while another launcher acted.
        # Recheck socket ownership before stopping, then wait for D-Bus to
        # release the previous session before creating its replacement.
        status = await self.status()
        if status.state == SessionState.STOPPED:
            return
        if status.wayland_display != previous_display:
            raise RuntimeError(_("The active Waydroid session changed. Please try again."))
        if not await self.sdk.stop_session(wait=True):
            raise RuntimeError(_("Could not stop Waydroid"))
        async with asyncio.timeout(20):
            while True:
                status = await self.status()
                if status.state == SessionState.STOPPED:
                    return
                if status.wayland_display != previous_display:
                    raise RuntimeError(_("Another Waydroid session is running."))
                await asyncio.sleep(0.15)

    def release_display(self):
        """Release the socket after the final shutdown, never during an Android restart."""
        self._runtime_dir.cleanup()

    async def start(self, *, dpi=None):
        # show-full-ui reuses a running session even when WAYLAND_DISPLAY is
        # different. Check ownership again after the confirmation dialog so
        # a concurrent desktop launch cannot attach our input to its display.
        status = await self.status()
        if status.state == SessionState.STOPPED:
            overrides = {"WAYLAND_DISPLAY": self.socket}
            # Waydroid's session launcher can set the boot density in units of
            # 20 DPI. Custom values are set exactly by Android's window manager.
            if dpi and dpi % 20 == 0:
                overrides["GRID_UNIT_PX"] = str(dpi // 20)
            self.launcher = await self.sdk.launch_full_ui(env=overrides)
            logger.info(
                "Starting embedded Waydroid on %s (pid %s)", self.socket, self.launcher.process.pid
            )
        elif status.wayland_display != self.socket or not self.launcher:
            raise RuntimeError(_("Another Waydroid session is running."))
        async with asyncio.timeout(100):
            while True:
                if self.launcher.process.returncode is not None:
                    logger.warning(
                        "Embedded launcher exited on %s: %s", self.socket,
                        self.launcher.stderr_text().strip() or self.launcher.stdout_text().strip(),
                    )
                    raise RuntimeError(
                        _("Waydroid exited during startup (status %s).")
                        % self.launcher.process.returncode
                    )
                status = await self.status()
                display = status.wayland_display
                if display and display != self.socket:
                    raise RuntimeError(_("Another Waydroid session is running."))
                if display == self.socket and status.ip_address:
                    # The IP lease can predate Android's platform binder service.
                    # Its first property read may time out while Android boots.
                    try:
                        booted = await self.properties.get_property("sys.boot_completed")
                    except TimeoutError:
                        logger.info("Waiting for Android platform service on %s", display)
                        continue
                    if booted == "1":
                        return str(ipaddress.IPv4Address(status.ip_address))
                await asyncio.sleep(0.5)

    async def close(self):
        if self.launcher is None:
            return
        # The launcher also holds the Waydroid user's session service during
        # startup. Terminate it if closed before it has advertised our socket.
        try:
            if (await self.sdk.get_session_info()).wayland_display == self.socket:
                if not await self.sdk.stop_session(wait=True):
                    raise RuntimeError(_("Could not stop Waydroid"))
        finally:
            process = self.launcher.process
            if process.returncode is None:
                process.terminate()
            try:
                await self.launcher.wait(timeout=8)
            except TimeoutError:
                process.kill()
                await self.launcher.wait()
            finally:
                self.launcher = None
