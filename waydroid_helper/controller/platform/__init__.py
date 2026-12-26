"""One relative pointer and one active recipient per mapping window."""

from __future__ import annotations

from typing import Protocol

from waydroid_helper.util.log import logger

from .base import PlatformBase


def is_wayland(display) -> bool:
    return display.__gtype__.name == "GdkWaylandDisplay"


def is_x11(display) -> bool:
    return display.__gtype__.name == "GdkX11Display"


class PointerTarget(Protocol):
    def on_relative_pointer_motion(self, dx: float, dy: float) -> None: ...
    def on_pointer_unlocked(self) -> None: ...


class WindowPointer:
    """Attach the backend once. Moving between Aim and Fire keeps the same lock."""

    def __init__(self, window) -> None:
        self.window = window
        self._backend: PlatformBase | None = None
        self._owner: PointerTarget | None = None
        window.connect("map", self._prepare)
        window.connect("unrealize", self._release)

    def _prepare(self, window):
        if self._backend is not None:
            return
        try:
            if is_wayland(window.get_display()):
                from .wayland import WaylandPlatform

                self._backend = WaylandPlatform(window, self)
            elif is_x11(window.get_display()):
                from .x11 import X11Platform

                self._backend = X11Platform(window, self)
        except ImportError:
            logger.exception("Could not load host pointer support")
        if self._backend:
            self._backend.prepare()

    def _release(self, _window):
        self.unlocked()
        if self._backend is not None:
            self._backend.cleanup()
            self._backend = None

    @property
    def captured(self) -> bool:
        return self._owner is not None

    def acquire(self, target: PointerTarget) -> bool:
        if self._owner is not None or not self._backend or not self._backend.lock_pointer():
            return False
        self._owner = target
        self.window.pointer_capture_changed(True)
        return True

    def transfer(self, current: PointerTarget, target: PointerTarget) -> bool:
        if self._owner is not current:
            return False
        self._owner = target
        return True

    def release(self, target: PointerTarget) -> None:
        if self._owner is target and self._backend is not None:
            self._owner = None
            self._backend.unlock_pointer()
            self.window.pointer_capture_changed(False)

    def motion(self, dx: float, dy: float) -> None:
        if self._owner is not None:
            self._owner.on_relative_pointer_motion(dx, dy)

    def unlocked(self) -> None:
        if self._owner is not None:
            self._owner.on_pointer_unlocked()
