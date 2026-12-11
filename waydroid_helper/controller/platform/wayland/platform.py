"""
Wayland 平台实现
提供 Wayland 特定的功能，如指针锁定、相对鼠标移动等
"""

import ctypes
import time
from typing import Callable

from gi.repository import GObject
from pywayland import ffi
from pywayland.client import Display
from pywayland.protocol.pointer_constraints_unstable_v1 import \
    ZwpPointerConstraintsV1
from pywayland.protocol.relative_pointer_unstable_v1 import \
    ZwpRelativePointerManagerV1
from pywayland.protocol.wayland import WlSeat, WlSurface

from ..base import PlatformBase
from waydroid_helper.util.log import logger

# 加载libgtk-4.so.1
libgtk = ctypes.CDLL("libgtk-4.so.1")

# 定义函数原型
libgtk.gdk_wayland_surface_get_wl_surface.restype = ctypes.c_void_p
libgtk.gdk_wayland_surface_get_wl_surface.argtypes = [ctypes.c_void_p]
libgtk.gdk_wayland_display_get_wl_display.restype = ctypes.c_void_p
libgtk.gdk_wayland_display_get_wl_display.argtypes = [ctypes.c_void_p]


def get_wayland_surface(widget):
    gdk_surface = widget.get_surface()
    return libgtk.gdk_wayland_surface_get_wl_surface(hash(gdk_surface))


def get_wayland_display(widget):
    """获取Wayland显示"""
    logger.debug(f"Getting Wayland display: {widget}")
    gdk_display = widget.get_display()
    return libgtk.gdk_wayland_display_get_wl_display(hash(gdk_display))


class PointerConstraint(GObject.Object):
    __gsignals__ = {
        "relative-motion": (
            GObject.SignalFlags.RUN_FIRST,
            None,
            (float, float, float, float),
        ),
        "unlocked": (
            GObject.SignalFlags.RUN_FIRST,
            None,
            (),
        ),
    }

    def __init__(self, widget):
        super().__init__()
        self.widget = widget
        self.wl_display_ptr = None
        self.wl_surface_ptr = None
        self.pointer_constraints = None
        self.relative_pointer_manager = None
        self.locked_pointer = None
        self.relative_pointer = None
        self.registry = None
        self.seat = None
        self.pointer = None
        self.is_locked = False
        self._unlocking = False
        self.requested_at = None

    def seat_handle_capabilities(self, seat, caps):
        if (caps & WlSeat.capability.pointer) and not self.pointer:
            self.pointer = seat.get_pointer()
        elif not (caps & WlSeat.capability.pointer) and self.pointer:
            self._handle_unlocked(self.locked_pointer)
            self.unlock_pointer()
            self.pointer.release()
            self.pointer = None

    def registry_global(self, registry, id, interface, version):
        if interface == ZwpPointerConstraintsV1.name:
            self.pointer_constraints = registry.bind(
                id, ZwpPointerConstraintsV1, version
            )
        elif interface == WlSeat.name and self.seat is None:
            self.seat = registry.bind(id, WlSeat, min(version, WlSeat.version))
            self.seat.dispatcher["capabilities"] = self.seat_handle_capabilities
        elif interface == ZwpRelativePointerManagerV1.name:
            self.relative_pointer_manager = registry.bind(
                id, ZwpRelativePointerManagerV1, version
            )

    def setup(self):
        # 获取Wayland显示和表面
        self.wl_display_ptr = get_wayland_display(self.widget)
        self.wl_surface_ptr = get_wayland_surface(self.widget)

        # 创建PyWayland显示对象
        self.wl_display = Display()
        self.wl_display._ptr = ffi.cast("struct wl_display *", self.wl_display_ptr)
        self.wl_surface = WlSurface()
        self.wl_surface._ptr = ffi.cast("struct wl_proxy *", self.wl_surface_ptr)

        # 获取全局对象
        self.registry = self.wl_display.get_registry()
        self.registry.dispatcher["global"] = self.registry_global

        self.wl_display.roundtrip()
        self.wl_display.roundtrip()
        if not (
            self.pointer_constraints
            and self.relative_pointer_manager
            and self.seat
        ):
            logger.error("Failed to get required Wayland pointer interfaces")
            raise RuntimeError("Failed to get required Wayland pointer interfaces")

    def _handle_locked(self, _locked_pointer):
        if _locked_pointer is self.locked_pointer:
            self.is_locked = True
            logger.debug("Wayland pointer lock confirmed by compositor")

    def _handle_unlocked(self, _locked_pointer):
        if _locked_pointer is not self.locked_pointer or _locked_pointer is None:
            return
        self.is_locked = False
        if not self._unlocking:
            logger.debug("Wayland pointer unlocked by compositor")
            self.emit("unlocked")

    def relative_pointer_handle_relative_motion(
        self,
        zwp_relative_pointer_v1,
        utime_hi,
        utime_lo,
        dx,
        dy,
        dx_unaccel,
        dy_unaccel,
    ):
        if self.is_locked and zwp_relative_pointer_v1 is self.relative_pointer:
            if self.requested_at is not None:
                logger.debug("First locked motion after %.1f ms", (time.monotonic() - self.requested_at) * 1000)
                self.requested_at = None
            self.emit("relative-motion", dx, dy, dx_unaccel, dy_unaccel)

    def lock_pointer(self):
        try:
            if not (self.pointer_constraints and self.pointer):
                logger.error("Cannot lock mouse: missing pointer constraints or pointer")
                return False

            self._unlocking = False
            self.requested_at = time.monotonic()
            self.locked_pointer = self.pointer_constraints.lock_pointer(
                self.wl_surface,
                self.pointer,
                None,
                ZwpPointerConstraintsV1.lifetime.persistent,
            )
            if self.locked_pointer is None:
                return False
            self.locked_pointer.dispatcher["locked"] = self._handle_locked
            self.locked_pointer.dispatcher["unlocked"] = self._handle_unlocked

            if self.relative_pointer_manager and self.pointer:
                self.relative_pointer = (
                    self.relative_pointer_manager.get_relative_pointer(self.pointer)
                )
                if self.relative_pointer:
                    self.relative_pointer.dispatcher["relative_motion"] = (
                        self.relative_pointer_handle_relative_motion
                    )

            self.wl_display.flush()
            return True
        except Exception as e:
            logger.error(f"Failed to lock mouse: {e}")
            return False

    def unlock_pointer(self):
        self._unlocking = True
        try:
            self.is_locked = False
            self.requested_at = None
            if self.locked_pointer:
                self.locked_pointer.destroy()
                self.locked_pointer = None
            if self.relative_pointer:
                self.relative_pointer.destroy()
                self.relative_pointer = None
            self.wl_display.flush()
            return True
        except Exception as e:
            logger.error(f"Failed to unlock mouse: {e}")
            return False
        finally:
            self._unlocking = False

    def close(self):
        self.unlock_pointer()
        for proxy in (self.pointer, self.seat):
            if proxy:
                proxy.release()
        for proxy in (self.relative_pointer_manager, self.pointer_constraints, self.registry):
            if proxy:
                proxy.destroy()
        self.wl_display.flush()


class WaylandPlatform(PlatformBase):
    """Wayland 平台功能实现"""

    def __init__(self, widget):
        super().__init__(widget)
        logger.debug(f"Initializing WaylandPlatform: {widget}")
        self.pointer_constraint = None
        self._relative_pointer_callback = None
        self._pointer_unlocked_callback = None
        widget.connect("unrealize", lambda *_: self.cleanup())

    def cleanup(self):
        """清理 Wayland 资源"""
        if self.pointer_constraint:
            self.pointer_constraint.close()
            self.pointer_constraint = None
        logger.debug("Cleaning up Wayland platform resources")

    def relative_pointer_callback(self, obj, dx, dy, dx_unaccel, dy_unaccel):
        if self._relative_pointer_callback:
            self._relative_pointer_callback(dx, dy, dx_unaccel, dy_unaccel)

    def _pointer_unlocked_signal_callback(self, _obj):
        if self._pointer_unlocked_callback:
            self._pointer_unlocked_callback()

    def prepare(self) -> None:
        if self.pointer_constraint is None:
            constraint = PointerConstraint(self.widget)
            try:
                constraint.setup()
            except RuntimeError:
                constraint.close()
                return
            constraint.connect("relative-motion", self.relative_pointer_callback)
            constraint.connect("unlocked", self._pointer_unlocked_signal_callback)
            self.pointer_constraint = constraint

    def lock_pointer(self) -> bool:
        self.prepare()
        if self.pointer_constraint is None:
            return False
        self.unlock_pointer()
        if self.pointer_constraint.lock_pointer():
            return True
        self.unlock_pointer()
        return False

    def unlock_pointer(self) -> bool:
        """解锁鼠标指针"""
        if not self.pointer_constraint:
            return True

        return self.pointer_constraint.unlock_pointer()

    def is_pointer_locked(self) -> bool:
        """检查鼠标是否被锁定"""
        return self.pointer_constraint is not None and self.pointer_constraint.is_locked

    def set_relative_pointer_callback(
        self, callback: Callable[[float, float, float, float], None] | None
    ):
        self._relative_pointer_callback = callback

    def set_pointer_unlocked_callback(
        self, callback: Callable[[], None] | None
    ) -> None:
        self._pointer_unlocked_callback = callback
