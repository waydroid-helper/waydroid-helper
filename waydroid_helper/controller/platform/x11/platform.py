"""
X11 平台实现
提供 X11 特定的功能，如指针锁定、相对鼠标移动等
"""

import ctypes
import ctypes.util

from gi.repository import GdkX11, Gtk

from ..base import PlatformBase

# 加载 X11 库
libx11_path = ctypes.util.find_library("X11")
libx11 = ctypes.CDLL(libx11_path)

libx11.XWarpPointer.argtypes = [
    ctypes.c_void_p,
    ctypes.c_ulong,
    ctypes.c_ulong,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_uint,
    ctypes.c_uint,
    ctypes.c_int,
    ctypes.c_int,
]
libx11.XFlush.argtypes = [ctypes.c_void_p]
libgtk_path = ctypes.util.find_library("gtk-4")

libgtk = ctypes.CDLL(libgtk_path)
libgtk.gdk_x11_display_get_xdisplay.restype = ctypes.c_void_p
libgtk.gdk_x11_display_get_xdisplay.argtypes = [ctypes.c_void_p]


class X11Platform(PlatformBase):
    def __init__(self, widget, pointer):
        super().__init__(widget, pointer)
        self.pointer_locked = False
        self._xdisplay = ctypes.c_void_p(
            libgtk.gdk_x11_display_get_xdisplay(hash(widget.get_display()))
        )
        self._x11_window = GdkX11.X11Surface.get_xid(widget.get_surface())
        self._factor = (
            widget.get_display().get_monitor_at_surface(widget.get_surface()).get_scale_factor()
        )

        self.motion_controller = Gtk.EventControllerMotion(
            propagation_phase=Gtk.PropagationPhase.CAPTURE
        )
        self.motion_controller.connect("motion", self.on_motion)
        self.widget.add_controller(self.motion_controller)

    def lock_pointer(self) -> bool:
        self.pointer_locked = True
        self.warp_to_center()
        return True

    def unlock_pointer(self) -> bool:
        self.pointer_locked = False
        return True

    def cleanup(self):
        self.unlock_pointer()
        self.widget.remove_controller(self.motion_controller)

    def on_motion(self, controller, x, y):
        if not self.pointer_locked:
            return
        dx = x - self.widget.get_allocated_width() // 2
        dy = y - self.widget.get_allocated_height() // 2
        # A motion at the centre is the result of our own warp.
        if dx or dy:
            self.pointer.motion(dx, dy)
            self.warp_to_center()

    def warp_to_center(self):
        # XWarpPointer uses the surface origin. GTK motion is relative to the
        # window's content, which starts inside the client-side shadow.
        dx, dy = self.widget.get_surface_transform()
        libx11.XWarpPointer(
            self._xdisplay,
            ctypes.c_ulong(0),
            ctypes.c_ulong(self._x11_window),
            0,
            0,
            0,
            0,
            round((self.widget.get_allocated_width() // 2 + dx) * self._factor),
            round((self.widget.get_allocated_height() // 2 + dy) * self._factor),
        )
        libx11.XFlush(self._xdisplay)
