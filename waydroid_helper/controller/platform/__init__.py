"""Per-window host pointer backends."""

from waydroid_helper.util.log import logger

from .base import PlatformBase


def is_wayland(display) -> bool:
    return display.__gtype__.name == "GdkWaylandDisplay"


def is_x11(display) -> bool:
    return display.__gtype__.name == "GdkX11Display"


class WindowPlatform:
    """Own one backend per realized surface, shared by all its controls."""

    def __init__(self, window):
        self.window = window
        self._backend: PlatformBase | None = None
        # Wayland must discover the compositor interfaces before pointer lock.
        # X11 can defer creating its motion controller until the first lock.
        if is_wayland(window.get_display()):
            window.connect("map", self._prepare)
        window.connect("unrealize", self._release)

    def _prepare(self, _window):
        backend = self.get()
        if backend is not None:
            backend.prepare()

    def _release(self, _window):
        if self._backend is not None:
            self._backend.cleanup()
            self._backend = None

    def get(self) -> PlatformBase | None:
        if self._backend is None:
            try:
                if is_wayland(self.window.get_display()):
                    from .wayland import WaylandPlatform
                    self._backend = WaylandPlatform(self.window)
                elif is_x11(self.window.get_display()):
                    from .x11 import X11Platform
                    self._backend = X11Platform(self.window)
            except ImportError:
                logger.exception("Could not load host pointer support")
        return self._backend
