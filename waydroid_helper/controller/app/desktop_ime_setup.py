"""Connect the desktop input method to the embedded Android session."""

import asyncio
import os
from gettext import gettext as _

from waydroid_helper.controller.app.emulator_display import device_command
from waydroid_helper.util.log import logger


EXTENSION = "waydroid-desktop-ime"
PACKAGE = "org.waydroid.helper.desktopime"
LEGACY_PACKAGE = "org.waydroid.helper.hostime"
PREFERENCE = "emulator-desktop-ime-enabled"


async def _android_user(serial):
    user = (await device_command(serial, "shell", "am", "get-current-user")).decode().strip()
    if not user.isdecimal():
        raise RuntimeError(_("Could not identify the current Android user."))
    return user


class DesktopImeSetup:
    def __init__(self, window, bridge):
        self.window = window
        self.bridge = bridge
        self.serial = None
        self.operation = None
        self.monitor = None
        self.package = None

    def attach(self, serial):
        self.serial = serial
        if self.window.preferences.get_boolean(PREFERENCE):
            self.operation = asyncio.create_task(self._configure(interactive=False))
        elif os.environ.get("WAYDROID_HELPER_HOST_IME") == "1":
            # Keep existing prototype launches usable until the user opts into
            # the independently signed release. The two packages can coexist.
            self.operation = asyncio.create_task(self._enable(legacy=True))

    async def detach(self):
        self.serial = None
        if self.operation:
            self.operation.cancel()
            await asyncio.gather(self.operation, return_exceptions=True)
        await self._stop_monitor()

    async def _stop_monitor(self):
        if self.monitor:
            self.monitor.cancel()
            await asyncio.gather(self.monitor, return_exceptions=True)
            self.monitor = None
        self.package = None

    @property
    def enabled(self):
        return self.package == PACKAGE and self.window.preferences.get_boolean(PREFERENCE)

    def configure(self):
        if self.operation and not self.operation.done():
            self.window.show_notification(_("Setting up the desktop input method…"))
            return
        self.operation = asyncio.create_task(self._configure(interactive=True))

    async def _configure(self, *, interactive):
        try:
            if interactive:
                if not await self.window.require_extension(EXTENSION):
                    return
                if not self.serial:
                    self.window.show_notification(_("Android input is not connected."))
                    return
                if self.enabled:
                    await self._disable()
                    return
            elif not await self.window.extension_repository.is_installed(EXTENSION):
                return
            await self._enable(remember=interactive)
        except Exception as error:
            logger.warning("Desktop IME setup failed: %s", error)
            self.window.show_notification(str(error))

    async def _disable(self):
        if not self.window.preferences.set_boolean(PREFERENCE, False):
            self.window.show_notification(_("Could not save the input method setting."))
            return
        await self._stop_monitor()
        self.window.show_notification(_("Desktop input method turned off."))

    async def _enable(self, *, remember=False, legacy=False):
        package = LEGACY_PACKAGE if legacy else PACKAGE
        try:
            user = await _android_user(self.serial)
            await self._stop_monitor()
            ready = asyncio.get_running_loop().create_future()
            self.monitor = asyncio.create_task(self._watch(user, package, ready))
            try:
                await asyncio.wait_for(ready, 20)
                if remember and not self.window.preferences.set_boolean(PREFERENCE, True):
                    raise RuntimeError(_("Could not save the input method setting."))
            except BaseException:
                await self._stop_monitor()
                raise
            if remember:
                self.window.show_notification(_("Desktop input method enabled."))
        except Exception as error:
            logger.warning("Desktop IME setup on %s failed: %s", self.serial, error)
            detail = str(error) or _("Android did not respond.")
            self.window.show_notification(_("Could not enable the desktop input method: %s") % detail)

    async def _watch(self, user, package, ready):
        delay = 1

        def connected():
            nonlocal delay
            delay = 1
            self.package = package
            if not ready.done():
                ready.set_result(None)

        while self.serial:
            try:
                if user != await _android_user(self.serial):
                    message = _("The active Android user changed. Set up the input method again.")
                    if not ready.done():
                        ready.set_exception(RuntimeError(message))
                    else:
                        self.window.show_notification(message)
                    return
                if ready.done() and package == PACKAGE and not await self.window.extension_repository.is_installed(EXTENSION):
                    return
                await self.bridge.serve(self.serial, user, package, connected, legacy=package == LEGACY_PACKAGE)
            except Exception as error:
                if not ready.done():
                    ready.set_exception(error)
                    return
                logger.warning("Desktop IME disconnected on %s: %s", self.serial, error)
            finally:
                self.package = None
            await asyncio.sleep(delay)
            delay = min(15, delay * 2)
