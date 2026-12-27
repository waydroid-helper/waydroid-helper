"""Inject mouse buttons, movement, scrolling and two-finger zoom."""

import asyncio
import math
from typing import TYPE_CHECKING

from waydroid_helper.controller.android.input import AMotionEventAction
from waydroid_helper.controller.core.control_msg import (
    MOUSE_CONTACT_BUTTONS,
    InjectScrollEventMsg,
    InjectTouchEventMsg,
    PointerId,
    TouchDownGroup,
    TouchMoveFrame,
)
from waydroid_helper.controller.core.event_bus import Event, EventType
from waydroid_helper.controller.core.pinch import PINCH_LOOKUP_TIMEOUT, PinchContacts
from waydroid_helper.controller.core.runtime import ControllerRuntimeContext
from waydroid_helper.util.log import logger
from waydroid_helper.util.numeric import clamp

if TYPE_CHECKING:
    from waydroid_helper.util.adb_helper import AdbHelper


class MouseInjector:
    def __init__(self, context: ControllerRuntimeContext, adb: "AdbHelper") -> None:
        self.event_bus = context.event_bus
        self.screen_geometry = context.screen_geometry
        self.adb = adb
        self.natural_scroll = True
        self.mouse_hover = False
        self._current_x: float = 0
        self._current_y: float = 0
        self._buttons = 0
        self._have_pointer_position = False
        self._pinch_begin_position: tuple[int, int] | None = None
        self._zoom_source: str | None = None
        self._contacts: PinchContacts | None = None
        self._lookup: asyncio.Task | None = None
        self._pending_scales: list[float] = []
        self._zoom_scale = 1.0

    def remember_position(self, x, y):
        self._current_x = max(0, x)
        self._current_y = max(0, y)
        self._have_pointer_position = True

    def motion(self, buttons: int) -> bool:
        x, y = self._current_x, self._current_y
        if not self._buttons and (self._zoom_source is not None or buttons):
            return True

        dragging = self._buttons & MOUSE_CONTACT_BUTTONS
        if not self.mouse_hover and not dragging:
            return False
        action = AMotionEventAction.MOVE if dragging else AMotionEventAction.HOVER_MOVE
        w, h = self.screen_geometry.get_host_resolution()
        msg = InjectTouchEventMsg(
            action=action,
            pointer_id=PointerId.MOUSE,
            position=(int(x), int(y), w, h),
            device_resolution=self.screen_geometry.get_device_resolution_for_client(w, h),
            pressure=1.0,
            action_button=0,
            buttons=self._buttons,
        )
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg, replaceable=True))
        return True

    def button(self, action_button: int, pressed: bool, position: tuple[int, int] | None) -> bool:
        if not action_button:
            return False
        if position is not None:
            self.remember_position(*position)
        action = AMotionEventAction.DOWN if pressed else AMotionEventAction.UP
        if action == AMotionEventAction.DOWN:
            self._buttons |= action_button
        elif self._buttons & action_button:
            self._buttons &= ~action_button
        else:
            return False

        x, y = self._current_x, self._current_y
        self.finish_zoom(cancel=True)

        w, h = self.screen_geometry.get_host_resolution()
        device_resolution = self.screen_geometry.get_device_resolution_for_client(w, h)

        pressure = 1.0 if action == AMotionEventAction.DOWN else 0.0
        msg = InjectTouchEventMsg(
            action=action,
            pointer_id=PointerId.MOUSE,
            position=(int(x), int(y), w, h),
            device_resolution=device_resolution,
            pressure=pressure,
            action_button=action_button,
            buttons=self._buttons,
        )
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg))
        return True

    def scroll(
        self, dx: float, dy: float, position: tuple[int, int] | None, *, ctrl: bool, surface: bool
    ) -> bool:
        # GTK also reports the boundaries of a scroll sequence. These carry
        # no movement and must not start a second pair of zoom contacts.
        if dx == 0 and dy == 0:
            return False

        if ctrl:
            if dy:
                # Wheel notches and surface scroll pixels use different units.
                # Compose in log space so equal opposite deltas undo each other.
                sensitivity = 0.01 if surface else 0.1
                previous = self._zoom_scale if self._zoom_source == "wheel" else 1.0
                log_scale = math.log(previous) - dy * sensitivity
                self._update_zoom("wheel", math.exp(clamp(log_scale, -8, 8)), position)
            return True

        x, y = position or (self._current_x, self._current_y)
        w, h = self.screen_geometry.get_host_resolution()
        factor = 0.005 if surface else 1 / 16
        if self.natural_scroll:
            factor = -factor

        # The wire encoder already saturates each signed fixed-point axis.
        msg = InjectScrollEventMsg(
            position=(max(0, round(x)), max(0, round(y)), w, h),
            device_resolution=self.screen_geometry.get_device_resolution_for_client(w, h),
            hscroll=dx * factor,
            vscroll=dy * factor,
            buttons=self._buttons,
        )
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg))
        return True

    def _move_contacts(self, contacts: PinchContacts, scale: float) -> None:
        messages = contacts.move(scale)
        if messages:
            self.event_bus.emit(Event(EventType.CONTROL_MSG, self, TouchMoveFrame(tuple(messages))))

    async def _start_zoom(self, position, resolution, epoch, deadline):
        loop = asyncio.get_running_loop()
        try:
            async with asyncio.timeout_at(deadline):
                contacts = await PinchContacts.at(position, resolution, self.adb.read_input_windows)
        except TimeoutError:
            logger.debug("Pinch hit test exceeded %.0f ms", PINCH_LOOKUP_TIMEOUT * 1000)
            contacts = None
        except (OSError, RuntimeError) as error:
            logger.warning("Cannot locate pinch target: %s", error)
            contacts = None
        if self._lookup is not asyncio.current_task():
            return
        self._lookup = None
        if (
            contacts is None
            or loop.time() >= deadline
            or epoch != self.screen_geometry.epoch
            or position[2:] != self.screen_geometry.get_host_resolution()
        ):
            logger.debug("No touchable pinch interval at %s", position)
            self._pending_scales.clear()
            return
        self._contacts = contacts
        logger.debug(
            "Pinch target ready after %.1f ms", (loop.time() - deadline + PINCH_LOOKUP_TIMEOUT) * 1000
        )
        first, second = contacts.down()
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, TouchDownGroup((first, second))))
        for scale in self._pending_scales:
            self._move_contacts(contacts, scale)
        self._pending_scales.clear()
        if self._zoom_source is None:
            self.finish_zoom()

    def _update_zoom(self, source: str, scale: float, position: tuple[int, int] | None) -> None:
        if not math.isfinite(scale) or scale <= 0:
            return
        if self._zoom_source != source:
            self.finish_zoom(cancel=True)
            if scale == 1.0:
                return
            w, h = self.screen_geometry.get_host_resolution()
            if position is None and not self._have_pointer_position:
                return
            x, y = position if position is not None else (self._current_x, self._current_y)
            if not (0 <= x < w and 0 <= y < h):
                return
            self._zoom_source = source
            resolution = self.screen_geometry.get_device_resolution_for_client(w, h)
            deadline = asyncio.get_running_loop().time() + PINCH_LOOKUP_TIMEOUT
            self._lookup = asyncio.create_task(
                self._start_zoom(
                    (int(x), int(y), w, h), resolution, self.screen_geometry.epoch, deadline
                )
            )
        if scale != self._zoom_scale:
            self._zoom_scale = scale
            if self._contacts is not None:
                self._move_contacts(self._contacts, scale)
            elif self._lookup is not None:
                self._pending_scales.append(scale)

    def finish_zoom(self, *, cancel: bool = False) -> None:
        self._pinch_begin_position = None
        self._zoom_source = None
        self._zoom_scale = 1.0
        # A quick Ctrl release can precede the ADB reply. Honor the completed
        # gesture once its target is known. On focus loss, click, or a new
        # gesture, discard pending input so it cannot land on a different UI.
        if cancel and self._lookup is not None:
            self._lookup.cancel()
            self._lookup = None
            self._pending_scales.clear()
        if self._contacts is not None:
            for message in self._contacts.up():
                self.event_bus.emit(Event(EventType.CONTROL_MSG, self, message))
            self._contacts = None

    def finish_wheel_zoom(self) -> None:
        if self._zoom_source == "wheel":
            self.finish_zoom()

    def reset(self) -> None:
        self.finish_zoom(cancel=True)
        self._buttons = 0
        self._have_pointer_position = False

    def zoom(self, status: str, scale: float, position: tuple[int, int] | None) -> None:
        # GtkGestureZoom reports scale relative to the gesture start. Preserve
        # it as an absolute value, including reversals, instead of integrating
        # rounded pointer distances or restarting contacts at a window edge.
        if status == "begin":
            self._pinch_begin_position = position
        elif status == "scale-changed" and scale is not None:
            self._update_zoom("pinch", scale, self._pinch_begin_position or position)
        elif status in ("end", "cancel"):
            self._pinch_begin_position = None
            if self._zoom_source == "pinch":
                self.finish_zoom(cancel=status == "cancel")
