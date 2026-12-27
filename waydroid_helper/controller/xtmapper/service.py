"""Android lifecycle of the XtMapper app and its init-managed Wayland client."""

from __future__ import annotations

import asyncio
from gettext import gettext as _

from waydroid_helper.util.adb_helper import device_command
from waydroid_helper.util.log import logger

PACKAGE = "xtr.keymapper"
APK = "/system/app/XtMapper/XtMapper.apk"
SERVICE = "wdh_xtmapper"
CONTROL = "debug.wdh.xtmapper"


class XtMapperService:
    """A service belongs to exactly one attached emulator device."""

    def __init__(self, serial: str, command=device_command):
        self.serial = serial
        self._command = command

    async def _shell(self, *args: str) -> str:
        result = await self._command(self.serial, "shell", *args, timeout=5)
        return result.decode(errors="replace").strip()

    async def current_user(self) -> int:
        user = await self._shell("cmd", "activity", "get-current-user")
        if not user.isascii() or not user.isdecimal():
            raise RuntimeError(_("Could not identify the current Android user."))
        return int(user)

    async def check_installation(self):
        path = await self._shell(f"pm path --user current {PACKAGE} || true")
        if not path:
            raise RuntimeError(_("Restart Waydroid to load the XtMapper extension."))
        if "package:" + APK not in path.splitlines():
            raise RuntimeError(_("Another installation of XtMapper is overriding the extension."))

    async def state(self) -> str:
        return await self._shell("getprop", "init.svc." + SERVICE)

    async def _app_running(self, user: int) -> bool:
        # pidof alone may match XtMapper running in a different Android user.
        processes = await self._shell(f"ps -A -o UID,NAME | grep -F ' {PACKAGE}' || true")
        for line in processes.splitlines():
            fields = line.split()
            if len(fields) != 2 or fields[1] != PACKAGE:
                continue
            uid = fields[0]
            if uid.isdecimal() and int(uid) // 100000 == user:
                return True
        return False

    async def activate(self, *, foreground: bool):
        user = await self.current_user()
        state = await self.state()
        if state == "running" and await self._app_running(user):
            if foreground:
                await self._shell(
                    "am",
                    "start",
                    "--user",
                    str(user),
                    "-n",
                    PACKAGE + "/xtr.keymapper.activity.MainActivity",
                )
            return
        if state and state != "stopped":
            await self.stop(user)
        await self._start(user)

    async def _start(self, user: int):
        # Only a new MainActivity receives the launcher's Binder in onCreate.
        if await self._app_running(user):
            await self._close_app(user)
        await self._shell("setprop", CONTROL, "start")
        for attempt in range(30):
            await asyncio.sleep(0.2)
            state = await self.state()
            if state == "running" and await self._app_running(user):
                return
            if attempt >= 4 and state in ("", "stopped"):
                break
        raise RuntimeError(
            _("XtMapper did not start. Restart Waydroid after installing the extension.")
        )

    async def resume(self, *, stopped: bool) -> bool:
        user = await self.current_user()
        if not stopped:
            # A timeout after force-stop may leave either process alive. Wait
            # for a clean stop before handing a fresh Binder to the app.
            await self.stop(user)
        await self._start(user)
        # Restoring the game too early pauses MainActivity before its profile
        # observer has received the Binder.
        for _attempt in range(32):
            services = await self._shell(
                "dumpsys", "activity", "services", "--user", str(user), PACKAGE
            )
            # dumpsys can abbreviate the class when it shares the package namespace.
            if f"{PACKAGE}/.TouchPointer" in services or f"{PACKAGE}.TouchPointer" in services:
                return True
            await asyncio.sleep(0.12)
        return False

    async def _close_app(self, user: int):
        await self._shell("am", "force-stop", "--user", str(user), PACKAGE)

    async def stop(self, user: int | None = None):
        await self.begin_stop(user if user is not None else await self.current_user())
        await self.wait_stopped()

    async def begin_stop(self, user: int) -> None:
        # Closing the client first releases active touches and Android overlays.
        await self._close_app(user)
        if await self.state() != "stopped":
            await self._shell("setprop", CONTROL, "stop")

    async def wait_stopped(self) -> None:
        signalled = False
        for attempt in range(20):
            state = await self.state()
            if state == "stopped":
                return
            if state == "stopping" and attempt >= 2 and not signalled:
                signalled = True
                try:
                    await self._finish_stop()
                except RuntimeError as error:
                    # The process may have exited between getprop and kill.
                    logger.debug("XtMapper stop on %s: %s", self.serial, error)
            await asyncio.sleep(0.15)
        raise RuntimeError(_("XtMapper is still running. Helper mappings remain off."))

    async def _finish_stop(self):
        # Waydroid can mount cgroups read-only. init then reports "stopping"
        # without signalling the process. Only signal the verified shell
        # server belonging to this init service, never a generic app_process.
        pid = await self._shell("getprop", "init.svc_debug_pid." + SERVICE)
        if not pid.isascii() or not pid.isdecimal() or int(pid) <= 1:
            return
        args = (await self._shell("cat", f"/proc/{pid}/cmdline")).split("\0")
        if (
            f"-Djava.class.path={APK}" in args
            and "xtr.keymapper.server.RemoteServiceShell" in args
            and any(arg.startswith("--native-wayland-fd=") for arg in args)
        ):
            await self._shell("kill", "-TERM", pid)
