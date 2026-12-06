"""Own one Waydroid session attached to the window's Wayland socket."""

import asyncio
import ipaddress
import os
from gettext import gettext as _
from pathlib import Path
from tempfile import TemporaryDirectory

from waydroid_helper.util.host import display_directory, host_command, host_environment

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


async def waydroid_output(*arguments):
    overrides = {"LC_ALL": "C"}
    process = await asyncio.create_subprocess_exec(
        *host_command("waydroid", *arguments, env=overrides),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=host_environment(overrides, system_path=True),
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), 20)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        diagnostic = err.decode(errors="replace").strip() or out.decode(errors="replace").strip()
        raise RuntimeError(diagnostic or f"waydroid {arguments[0]} ({process.returncode})")
    return out.decode(errors="replace").strip()


async def session_status():
    output = await waydroid_output("status")
    fields = {}
    for line in output.splitlines():
        name, separator, value = line.partition(":")
        if separator:
            fields[name.strip()] = value.strip()
    return fields


async def stop_confirmed_session(previous_display):
    # The GTK confirmation may have been open while another launcher acted.
    # Check the display again before stopping, and wait for D-Bus ownership
    # to disappear before allowing show-full-ui to create the replacement.
    status = await session_status()
    if status.get("Session") == "STOPPED":
        return
    if not previous_display or status.get("Wayland display") != previous_display:
        raise RuntimeError(_("The active Waydroid session changed. Please try again."))
    await waydroid_output("session", "stop")
    async with asyncio.timeout(20):
        while True:
            status = await session_status()
            if status.get("Session") == "STOPPED":
                return
            if status.get("Wayland display") not in (None, previous_display):
                raise RuntimeError(_("Another Waydroid session is running."))
            await asyncio.sleep(0.15)


class EmbeddedSession:
    def __init__(self):
        # A compositor can retain native GTK references until process exit.
        # Keep its socket and lock in a private runtime directory so window
        # teardown can release both independently of the GObject finalizer.
        self._runtime_dir = TemporaryDirectory(prefix="wdh-", dir=display_directory())
        self.socket = str((Path(self._runtime_dir.name) / "wayland-0").relative_to(GLib.get_user_runtime_dir()))
        self.launcher = None

    def release_display(self):
        """Release the socket after the final shutdown, never during an Android restart."""
        self._runtime_dir.cleanup()

    async def start(self, *, dpi=None):
        # show-full-ui reuses a running session even when WAYLAND_DISPLAY is
        # different. Check ownership again after the confirmation dialog so
        # a concurrent desktop launch cannot attach our input to its display.
        status = await session_status()
        if status.get("Session") == "STOPPED":
            overrides = {"WAYLAND_DISPLAY": self.socket}
            # Waydroid's session launcher can set the boot density in units of
            # 20 DPI. Custom values are set exactly by Android's window manager.
            if dpi and dpi % 20 == 0:
                overrides["GRID_UNIT_PX"] = str(dpi // 20)
            self.launcher = await asyncio.create_subprocess_exec(
                *host_command("waydroid", "show-full-ui", env=overrides),
                env=host_environment(overrides, system_path=True),
            )
            logger.info(
                "Starting embedded Waydroid on %s (pid %s)", self.socket, self.launcher.pid
            )
        elif status.get("Wayland display") != self.socket or not self.launcher:
            raise RuntimeError(_("Another Waydroid session is running."))
        async with asyncio.timeout(100):
            while True:
                status = await session_status()
                display = status.get("Wayland display")
                if display and display != self.socket:
                    raise RuntimeError(_("Another Waydroid session is running."))
                if display == self.socket and status.get("IP address") not in (None, "UNKNOWN"):
                    # The IP lease can predate Android's platform binder service.
                    # Its first property read may time out while Android boots.
                    try:
                        booted = await waydroid_output(
                            "prop", "get", "sys.boot_completed"
                        )
                    except TimeoutError:
                        logger.info("Waiting for Android platform service on %s", display)
                        continue
                    if booted == "1":
                        return str(ipaddress.IPv4Address(status["IP address"]))
                if self.launcher.returncode is not None:
                    raise RuntimeError(
                        _("Waydroid exited during startup (status %s).")
                        % self.launcher.returncode
                    )
                await asyncio.sleep(0.5)

    async def close(self):
        if self.launcher is None:
            return
        # The launcher also holds the Waydroid user's session service during
        # startup. Terminate it if closed before it has advertised our socket.
        try:
            if (await session_status()).get("Wayland display") == self.socket:
                await waydroid_output("session", "stop")
        finally:
            if self.launcher.returncode is None:
                self.launcher.terminate()
            try:
                await asyncio.wait_for(self.launcher.wait(), 8)
            except TimeoutError:
                self.launcher.kill()
                await self.launcher.wait()
