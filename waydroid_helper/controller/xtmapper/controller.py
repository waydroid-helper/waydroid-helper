"""Coordinate exclusive input routing and one per-application editing session."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum, auto
from gettext import gettext as _
from typing import Awaitable, Callable, Protocol

from waydroid_helper.util.log import logger

from .controls import Size
from .device import XtMapperDevice
from .repository import MissingImporter, Snapshot
from .service import PACKAGE
from .session import EditSession


@dataclass(frozen=True, slots=True)
class Foreground:
    package: str
    task: int

    @property
    def mappable(self) -> bool:
        return self.package not in ("", "home", PACKAGE, "android", "com.android.systemui")


@dataclass(frozen=True, slots=True)
class Draft:
    source: Snapshot
    session: EditSession


class MapperHost(Protocol):
    """The emulator supplies UI and input routing. No GTK objects enter the device code."""

    @property
    def closing(self) -> bool: ...
    @property
    def helper_editing(self) -> bool: ...
    @property
    def preferred(self) -> bool: ...
    @property
    def foreground(self) -> Foreground: ...
    @property
    def resolution(self) -> Size | None: ...

    async def require_extension(self, *, restore: bool) -> bool: ...
    async def show_extension(self) -> None: ...
    async def release_helper(self) -> None: ...
    def restore_helper(self, serial: str) -> None: ...
    def remember(self, enabled: bool, *, restore: bool) -> None: ...
    def route_changed(self) -> None: ...
    def sync(self) -> None: ...
    def notify(self, text: str) -> None: ...
    def focus_task(self, task: int) -> None: ...
    def show_editor(self, draft: Draft) -> None: ...
    def refresh_editor(self) -> None: ...
    def hide_editor(self) -> None: ...


class Operation(Enum):
    SWITCH = auto()
    OPEN = auto()
    SAVE = auto()


class XtMapperController:
    def __init__(
        self,
        host: MapperHost,
        connect: Callable[[str], XtMapperDevice] = XtMapperDevice.connect,
    ):
        self._host = host
        self._connect = connect
        self._device: XtMapperDevice | None = None
        self._operation: Operation | None = None
        self._task: asyncio.Task | None = None
        self._draft: Draft | None = None
        self._return_task = 0
        self._restore_pending = False
        self.active = False
        self.error = ""

    @property
    def connected(self) -> bool:
        return self._device is not None

    @property
    def busy(self) -> bool:
        return self._operation is not None

    @property
    def editing(self) -> bool:
        return self._draft is not None

    @property
    def available(self) -> bool:
        return (
            self.connected
            and not self.busy
            and not self.editing
            and not self._host.closing
            and not self._host.helper_editing
        )

    def attach(self, serial: str):
        self._device = self._connect(serial)
        self._restore_pending = self._host.preferred
        if self._restore_pending:
            self.restore_if_ready()
        else:
            self._host.restore_helper(serial)
            self._host.sync()

    def restore_if_ready(self):
        # A Helper edit can start from the toolbar while Android boots.
        if self._restore_pending and self.available:
            self._restore_pending = False
            self.select(True, restore=True)

    async def detach(self):
        self._restore_pending = False
        device, self._device = self._device, None
        task = self._task
        if task:
            # Let an explicit save finish before a normal shutdown. On a lost
            # connection there is no longer a device to resume.
            if self._operation is not Operation.SAVE or not self._host.closing:
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if device:
            await device.profiles.close()
        self._task = self._operation = None
        self._dismiss()
        self.active = False
        self.error = ""
        self._return_task = 0
        self._host.sync()

    def _run(self, operation: Operation, action: Callable[[XtMapperDevice], Awaitable[None]]):
        if self._device is None or self.busy:
            return
        self._operation = operation
        self._task = asyncio.create_task(self._execute(operation, self._device, action))
        self._host.sync()

    async def _execute(
        self,
        operation: Operation,
        device: XtMapperDevice,
        action: Callable[[XtMapperDevice], Awaitable[None]],
    ):
        try:
            await action(device)
        except Exception as error:
            logger.warning("XtMapper %s: %s", operation.name, error)
            if not self._live():
                return
            if isinstance(error, MissingImporter):
                try:
                    await self._host.show_extension()
                except Exception:
                    logger.exception("Could not show the XtMapper extension")
            self._host.notify(str(error) or _("Android did not respond."))
        finally:
            self._operation = self._task = None
            if self.connected:
                self._host.sync()
                self._prefetch()

    def _route(self, active: bool):
        if self.active != active:
            self.active = active
            self._host.route_changed()

    def select(self, enabled: bool, *, restore: bool = False):
        if self._device is None:
            self._host.notify(_("Android input is not connected."))
            return
        if not self.available:
            return
        self.error = ""
        self._device.profiles.invalidate()
        if restore:
            # Reserve the guest surface before scrcpy can acquire it.
            self._route(True)
        self._run(Operation.SWITCH, lambda device: self._select(device, enabled, restore))

    def open(self):
        self.select(True)

    async def _select(self, device: XtMapperDevice, enabled: bool, restore: bool):
        service = device.service
        try:
            if enabled:
                if not await self._host.require_extension(restore=restore):
                    return
                await service.check_installation()
                self._route(True)
                await self._host.release_helper()
                await service.activate(foreground=not restore)
            else:
                if self.active:
                    await service.stop()
                self._route(False)
            self._host.remember(enabled, restore=restore)
        except Exception as error:
            # Loss of ADB is not evidence that the native client is gone.
            if enabled and self.active:
                try:
                    if await service.state() in ("", "stopped"):
                        self._route(False)
                except Exception:
                    logger.warning("Could not check XtMapper status on %s", service.serial)
            self.error = str(error) or _("Android did not respond.")
            raise
        finally:
            if not self.active and self.connected:
                self._host.restore_helper(service.serial)

    def foreground_changed(self):
        foreground = self._host.foreground
        if self._operation is Operation.SAVE and foreground.package != PACKAGE:
            self._return_task = foreground.task
        if self._device:
            self._device.profiles.invalidate()
            self._prefetch()

    def _prefetch(self):
        app = self._host.foreground
        if self._device and self.active and self.available and app.mappable:
            if size := self._host.resolution:
                self._device.profiles.prefetch(app.package, size)

    def edit(self):
        if not self.active or not self.available:
            return
        app = self._host.foreground
        if not app.mappable:
            self._host.notify(_("Open the Android app you want to map first."))
            return
        size = self._host.resolution
        if size is None:
            self._host.notify(_("Android screen size is unavailable."))
            return
        self._run(Operation.OPEN, lambda device: self._edit(device, app, size))

    async def _edit(self, device: XtMapperDevice, app: Foreground, size: Size):
        try:
            snapshot = await device.profiles.load(app.package, size)
        except asyncio.CancelledError:
            if not self.connected or self._host.closing or self._host.foreground == app:
                raise
            raise RuntimeError(_("The foreground app changed. Open the editor again.")) from None
        if self._host.foreground != app:
            raise RuntimeError(_("The foreground app changed. Open the editor again."))
        if self._host.closing:
            return
        self._present(Draft(snapshot, EditSession(snapshot.profile)))
        if snapshot.copying:
            self._host.notify(
                _("Editing a copy of “%s”. Saving will bind the copy to this app.")
                % snapshot.source
            )

    def _present(self, draft: Draft):
        self._draft = draft
        try:
            self._host.show_editor(draft)
        except Exception:
            self._dismiss()
            raise

    def _dismiss(self):
        if self._draft:
            self._draft = None
            self._host.hide_editor()

    def cancel_edit(self):
        if not self.busy and self.editing:
            self._dismiss()
            self._host.sync()
            self._prefetch()

    def save_edit(self):
        draft = self._draft
        if self.busy or not draft or draft.session.dragging or self._device is None:
            return
        if not draft.session.changed:
            self.cancel_edit()
            return
        if error := draft.session.check_bindings():
            self._host.refresh_editor()
            self._host.notify(error)
            return
        size = self._host.resolution
        if size is None:
            self._host.notify(_("Android screen size is unavailable."))
            return
        # Keep only the data for a retry. No dormant GTK target or caret survives
        # the asynchronous save, and the guest immediately gets its input back.
        self._dismiss()
        self._device.profiles.invalidate()
        self._return_task = self._host.foreground.task
        self._run(Operation.SAVE, lambda device: self._save(device, draft, size))

    def _live(self) -> bool:
        return self.connected and not self._host.closing

    def _restore_focus(self):
        if self._return_task and self._host.foreground.package == PACKAGE:
            try:
                self._host.focus_task(self._return_task)
            except Exception:
                # The task observer can disconnect during the service restart.
                # Losing a window does not change the outcome of an import.
                logger.exception("Could not return to the Android task")

    async def _save(self, device: XtMapperDevice, draft: Draft, size: Size):
        source = draft.source
        try:
            data = await asyncio.to_thread(source.encode, draft.session.profile, size)
            if self._live():
                self._host.notify(_("Saving and activating the XtMapper profile…"))
            outcome = await device.install(source, data, should_resume=self._live)
        except Exception:
            if self._live():
                self._present(draft)
            raise

        if outcome.restart_error:
            logger.warning("Restarting XtMapper: %s", outcome.restart_error)
        if not self._live():
            if isinstance(outcome.write, Exception):
                logger.warning("Saving XtMapper profile on exit: %s", outcome.write)
            return

        self.error = (
            _("XtMapper did not restart. Choose “Open XtMapper” to try again.")
            if outcome.restart_error
            else ""
        )
        self._restore_focus()
        if isinstance(outcome.write, Exception):
            self._present(draft)
            if self.error:
                reason = str(outcome.write) or _("Android did not respond.")
                raise RuntimeError(f"{reason} {self.error}") from outcome.write
            raise outcome.write

        if outcome.restart_error:
            self._host.notify(_("Profile saved. Reopen XtMapper to start mapping."))
        elif outcome.running and outcome.write.auto:
            self._host.notify(_("XtMapper controls saved for %s.") % source.package)
        else:
            self._host.notify(_("Saved. Activate “%s” in XtMapper.") % outcome.write.name)
