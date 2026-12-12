"""Continuous gamepad stick input for movement wheels and camera drags."""

import math
import time
from gettext import gettext as _, pgettext

from gi.repository import GLib

from waydroid_helper.controller.android.input import AMotionEventAction as Motion
from waydroid_helper.controller.core.camera_pan import (
    CameraPanSession,
    CameraPanState,
    PanBounds,
)
from waydroid_helper.controller.core.control_msg import InjectTouchEventMsg
from waydroid_helper.controller.core.event_bus import Event, EventType
from waydroid_helper.controller.widgets.base import control_art as art
from waydroid_helper.controller.widgets.base.touch_control import TouchControl
from waydroid_helper.controller.widgets.config import (
    create_dropdown_config,
    create_slider_config,
    create_switch_config,
)
from waydroid_helper.controller.widgets.decorators import Resizable
from waydroid_helper.controller.widgets.decorators.resize_geometry import ResizeStrategy


def _stick_resize_strategy(stick):
    if stick.get_config_value("action") == "move":
        return ResizeStrategy.CENTER
    return ResizeStrategy.NORMAL


@Resizable(resize_strategy=_stick_resize_strategy)
class AnalogStick(TouchControl):
    CENTER_MAPPING_HINT = True
    MAPPING_MODE_WIDTH = MAPPING_MODE_HEIGHT = 54
    EMBEDDED_ONLY = True
    DEFAULT_STICK = "left"
    DEFAULT_ACTION = "move"
    LOOK_KNOB_RADIUS = 24
    LOOK_MIN_SIZE = 80
    ANCHOR_CENTER_SNAP_PX = 4.0
    WIDGET_NAME = _("Left stick")
    PLACED_HINT = _(
        "Place the left stick over the game's movement wheel and resize it to fit"
    )
    WIDGET_DESCRIPTION = _(
        "Place on a movement wheel or camera area and choose the physical stick."
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.add_config_item(
            create_dropdown_config(
                "stick",
                _("Stick"),
                ["left", "right"],
                value=self.DEFAULT_STICK,
                option_labels={"left": _("Left stick"), "right": _("Right stick")},
            )
        )
        self.add_config_item(
            create_dropdown_config(
                "action",
                _("Action"),
                ["move", "look"],
                value=self.DEFAULT_ACTION,
                option_labels={"move": _("Movement wheel"), "look": _("Camera pan")},
            )
        )
        self.add_config_item(
            create_slider_config("deadzone", _("Dead zone (%)"), 12, 0, 75)
        )
        self.add_config_item(
            create_slider_config("speed", _("Camera speed (%)"), 100, 10, 400)
        )
        self.add_config_item(
            create_switch_config("recenter", _("Resume panning at the edge"), True)
        )
        self.add_config_item(
            create_slider_config(
                "reset_delay_ms",
                pgettext("Controller Widgets", "Reset delay (ms)"),
                0,
                0,
                60,
                1,
                description=pgettext(
                    "Controller Widgets",
                    "Wait time between lifting and re-pressing the virtual finger at the boundary. Try 24 ms if camera movement stalls on reset.",
                ),
                sensitive=self.DEFAULT_ACTION == "look",
            )
        )
        self.add_config_item(
            create_slider_config(
                "anchor_x",
                "Anchor X",
                0.5,
                0.0,
                1.0,
                0.001,
                visible=False,
            )
        )
        self.add_config_item(
            create_slider_config(
                "anchor_y",
                "Anchor Y",
                0.5,
                0.0,
                1.0,
                0.001,
                visible=False,
            )
        )
        self.device = None
        self.vector = (0.0, 0.0)
        self.timer = 0
        self._pan_followup_timer = 0
        self._last_geometry = None
        self._anchor_drag_offset = (0.0, 0.0)
        self._resize_anchor_screen = None
        self._pan_session = CameraPanSession(
            emit_down=self._emit_pan_down,
            emit_move=self._emit_pan_move,
            emit_up=self._emit_pan_up,
            release_local_pointer=self._release_pan_pointer,
            on_reset_up_sent=self._schedule_reset_after_up_flush,
            batch_interval_s=0.016,
            reset_delay_ms=0.0,
            recenter=True,
        )
        self.add_config_change_callback("action", self._on_pan_config_changed)
        self.add_config_change_callback("recenter", self._on_pan_config_changed)
        self.add_config_change_callback("reset_delay_ms", self._on_pan_config_changed)
        self.add_config_change_callback("anchor_x", lambda *_: self.queue_draw())
        self.add_config_change_callback("anchor_y", lambda *_: self.queue_draw())
        self.config_manager.connect(
            "confirmed", lambda *_: self._sync_pan_config()
        )
        self._sync_pan_config()
        self.event_bus.subscribe(EventType.GAMEPAD_STICK, self._axis, subscriber=self)
        self.event_bus.subscribe(
            EventType.CONTROL_DISCONNECTED,
            self._on_control_disconnected,
            subscriber=self,
        )

    def _is_look_mode(self):
        return self.get_config_value("action") == "look"

    def _on_pan_config_changed(self, key, value, restoring):
        if key == "action" and not restoring:
            self.stop_gesture()
        self._sync_pan_config()
        if key == "action":
            self.queue_draw()

    def _sync_pan_config(self):
        look = self._is_look_mode()
        recenter = bool(self.get_config_value("recenter"))
        delay = self.get_config_value("reset_delay_ms")
        self._pan_session.set_recenter(recenter)
        try:
            self._pan_session.set_reset_delay_ms(float(delay or 0))
        except (TypeError, ValueError):
            self._pan_session.set_reset_delay_ms(0.0)
        self.min_width, self.min_height = (
            (self.LOOK_MIN_SIZE, self.LOOK_MIN_SIZE)
            if look
            else (self.MIN_WIDTH, self.MIN_HEIGHT)
        )
        self.config_manager.set_sensitive("reset_delay_ms", look and recenter)

    def _anchor_ratios(self):
        raw_x = self.get_config_value("anchor_x")
        raw_y = self.get_config_value("anchor_y")
        try:
            rx = float(raw_x) if raw_x is not None else 0.5
        except (TypeError, ValueError):
            rx = 0.5
        try:
            ry = float(raw_y) if raw_y is not None else 0.5
        except (TypeError, ValueError):
            ry = 0.5
        return max(0.0, min(1.0, rx)), max(0.0, min(1.0, ry))

    def _anchor_local_coords_for_size(self, width, height):
        rx, ry = self._anchor_ratios()
        margin_x = min(float(self.LOOK_KNOB_RADIUS), width / 2.0)
        margin_y = min(float(self.LOOK_KNOB_RADIUS), height / 2.0)
        ax = max(margin_x, min(width - margin_x, width * rx))
        ay = max(margin_y, min(height - margin_y, height * ry))
        return ax, ay

    @property
    def anchor_local_x(self):
        if not self._is_look_mode():
            return self.width / 2.0
        return self._anchor_local_coords_for_size(self.width, self.height)[0]

    @property
    def anchor_local_y(self):
        if not self._is_look_mode():
            return self.height / 2.0
        return self._anchor_local_coords_for_size(self.width, self.height)[1]

    @property
    def center(self):
        if self._is_look_mode():
            rx, ry = self._anchor_ratios()
            return self.x + self.width * rx, self.y + self.height * ry
        return self.x + self.width / 2, self.y + self.height / 2

    @property
    def mapping_anchor(self):
        return self.center

    def get_resize_handle_anchor(self, width, height):
        if not self._is_look_mode():
            return width / 2.0, height / 2.0
        return self._anchor_local_coords_for_size(width, height)

    def do_contains(self, x, y):
        """In camera-pan mode, leave the pan rectangle transparent until selected."""
        if self.mapping_mode:
            return False
        width = self.get_width() or self.width
        height = self.get_height() or self.height
        if not self._is_look_mode() or self.is_selected:
            return 0 <= x <= width and 0 <= y <= height
        ax, ay = self._anchor_local_coords_for_size(width, height)
        if math.hypot(x - ax, y - ay) <= self._radius(width, height):
            return True
        return self.is_point_in_delete_button(x, y) or self.is_point_in_settings_button(
            x, y
        )

    def _set_anchor_local_coords(self, local_x, local_y, *, snap_center=False):
        if self.width <= 0 or self.height <= 0:
            return
        margin_x = min(float(self.LOOK_KNOB_RADIUS), self.width / 2.0)
        margin_y = min(float(self.LOOK_KNOB_RADIUS), self.height / 2.0)
        ax = max(margin_x, min(self.width - margin_x, float(local_x)))
        ay = max(margin_y, min(self.height - margin_y, float(local_y)))
        if snap_center:
            if abs(ax - self.width / 2.0) <= self.ANCHOR_CENTER_SNAP_PX:
                ax = self.width / 2.0
            if abs(ay - self.height / 2.0) <= self.ANCHOR_CENTER_SNAP_PX:
                ay = self.height / 2.0
        self.set_config_value("anchor_x", ax / self.width)
        self.set_config_value("anchor_y", ay / self.height)

    def on_resize_started(self):
        if not self._is_look_mode():
            self._resize_anchor_screen = None
            return
        rx, ry = self._anchor_ratios()
        self._resize_anchor_screen = (
            self.x + self.width * rx,
            self.y + self.height * ry,
        )

    def on_resize_finished(self):
        self._resize_anchor_screen = None

    def on_bounds_resized(self, old_x, old_y, old_width, old_height):
        if not self._is_look_mode() or self.width <= 0 or self.height <= 0:
            return
        if self._resize_anchor_screen is not None:
            screen_ax, screen_ay = self._resize_anchor_screen
        else:
            rx, ry = self._anchor_ratios()
            screen_ax = old_x + old_width * rx
            screen_ay = old_y + old_height * ry
        margin_x = min(float(self.LOOK_KNOB_RADIUS), self.width / 2.0)
        margin_y = min(float(self.LOOK_KNOB_RADIUS), self.height / 2.0)
        local_ax = max(margin_x, min(self.width - margin_x, screen_ax - self.x))
        local_ay = max(margin_y, min(self.height - margin_y, screen_ay - self.y))
        self.set_config_value("anchor_x", local_ax / self.width)
        self.set_config_value("anchor_y", local_ay / self.height)

    def hit_test_sub_handle(self, x, y):
        if self.mapping_mode or not self._is_look_mode():
            return None
        if self.is_point_in_delete_button(x, y) or self.is_point_in_settings_button(
            x, y
        ):
            return None
        ax, ay = self._anchor_local_coords_for_size(self.width, self.height)
        if math.hypot(x - ax, y - ay) <= self._radius(self.width, self.height):
            return "anchor"
        return None

    def start_sub_handle_drag(self, handle_id, x, y):
        if handle_id != "anchor" or not self._is_look_mode():
            return
        ax, ay = self._anchor_local_coords_for_size(self.width, self.height)
        self._anchor_drag_offset = (ax - x, ay - y)

    def handle_sub_handle_motion(self, local_x, local_y):
        if not self._is_look_mode():
            return
        ox, oy = self._anchor_drag_offset
        self._set_anchor_local_coords(
            local_x + ox, local_y + oy, snap_center=True
        )

    def finish_sub_handle_drag(self):
        self._anchor_drag_offset = (0.0, 0.0)

    def _radius(self, width, height):
        if not self._is_look_mode():
            return max(2, min(width, height) / 2 - 5)
        return min(self.LOOK_KNOB_RADIUS, width / 2 - 2, height / 2 - 2)

    def get_edit_chrome_radius(self):
        return self._radius(self.width, self.height)

    def _look_button_bounds(self, angle, radius):
        size = 16
        ax, ay = self._anchor_local_coords_for_size(self.width, self.height)
        cx = ax + radius * math.cos(angle)
        cy = ay + radius * math.sin(angle)
        x = max(0.0, min(self.width - size, cx - size / 2))
        y = max(0.0, min(self.height - size, cy - size / 2))
        return (int(x), int(y), size, size)

    def get_delete_button_bounds(self):
        if not self._is_look_mode():
            return super().get_delete_button_bounds()
        return self._look_button_bounds(-math.pi / 4, self._radius(self.width, self.height))

    def get_settings_button_bounds(self):
        if not self._is_look_mode():
            return super().get_settings_button_bounds()
        return self._look_button_bounds(
            math.pi / 4, self._radius(self.width, self.height)
        )

    def draw_widget_content(self, cr, width, height):
        movement = not self._is_look_mode()
        x, y = (
            (width / 2, height / 2)
            if movement
            else self._anchor_local_coords_for_size(width, height)
        )
        radius = self._radius(width, height)
        # The movement wheel represents the entire analog range. A camera
        # stick keeps a fixed-size knob and reveals its pan bounds on selection.
        if not movement:
            if self.is_selected:
                art.range_guides(cr, width, height, anchor=(x, y))
            elif self.is_hovered:
                cr.set_source_rgba(0.85, 0.91, 0.98, 0.28)
                cr.set_line_width(1)
                cr.rectangle(2, 2, width - 4, height - 4)
                cr.stroke()
        art.disc(cr, x, y, radius, art.BODY, art.OUTLINE)
        art.disc(cr, x, y, radius * 0.77, (0.08, 0.10, 0.14, 0.54))
        art.compass(cr, x, y, radius * 0.63)
        offset = 0 if movement else radius * 0.55 * 0.28
        knob = (0.20, 0.22, 0.26, 0.94) if movement else (0.62, 0.64, 0.68, 0.96)
        art.disc(cr, x + offset, y - offset, radius * 0.36, knob)

    def draw_text_content(self, cr, width, height):
        pass

    def draw_mapping_mode_background(self, cr, width, height):
        pass  # The stick glyph includes its circular background.

    def draw_mapping_mode_content(self, cr, width, height):
        x, y = width / 2, height / 2
        radius = min(10, x - 2, y - 2)
        art.disc(cr, x, y, radius, art.HINT)
        # Each compact hint depicts a physical stick from the side. Mirror
        # the resting tilt so the two axes remain distinguishable at a glance.
        tilt = -0.22 if self.get_config_value("stick") == "left" else 0.22
        tip_x = x + tilt * radius
        tip_y = y - 0.23 * radius
        cr.save()
        cr.translate(x, y + radius * 0.42)
        cr.scale(1, 0.46)
        art.disc(cr, 0, 0, radius * 0.30, art.BODY, art.OUTLINE)
        cr.restore()
        cr.set_line_width(1.6)
        cr.move_to(x, y + radius * 0.42)
        cr.line_to(tip_x, tip_y)
        cr.set_source_rgb(0.24, 0.78, 0.96)
        cr.stroke()
        art.disc(cr, tip_x, tip_y, radius * 0.33, art.BODY, (1, 1, 1, 0.95), 1.2)

    def draw_selection_border(self, cr, width, height):
        x, y = (
            (width / 2, height / 2)
            if not self._is_look_mode()
            else self._anchor_local_coords_for_size(width, height)
        )
        art.ring(cr, x, y, self._radius(width, height), self.is_selected)

    def _current_pan_bounds(self):
        host_w, host_h = self.screen_geometry.get_host_resolution()
        if host_w <= 0 or host_h <= 0:
            return None
        dev_w, dev_h = self.screen_geometry.get_device_resolution_for_client(
            host_w, host_h
        )
        geometry = ((host_w, host_h), (dev_w, dev_h))
        if self._last_geometry is not None and self._last_geometry != geometry:
            self._cancel_pan_followup()
            self._pan_session.on_geometry_changed()
        self._last_geometry = geometry
        rx, ry = self._anchor_ratios()
        return PanBounds.from_host_rect(
            self.x,
            self.y,
            self.width,
            self.height,
            rx,
            ry,
            (host_w, host_h),
            (dev_w, dev_h),
        )

    def _emit_pan_down(self, px, py, dev_w, dev_h):
        owner = (self, 0)
        pointer = self.pointer_id_manager.get_allocated_id(owner)
        if pointer is not None:
            return False
        pointer = self.pointer_id_manager.allocate(owner)
        if pointer is None:
            return False
        message = InjectTouchEventMsg(
            Motion.DOWN, pointer, (px, py, dev_w, dev_h), (dev_w, dev_h), 1.0, 0, 1
        )
        self.contacts[0] = (px, py)
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, message))
        return True

    def _emit_pan_move(self, px, py, dev_w, dev_h):
        owner = (self, 0)
        pointer = self.pointer_id_manager.get_allocated_id(owner)
        if pointer is None:
            return False
        message = InjectTouchEventMsg(
            Motion.MOVE, pointer, (px, py, dev_w, dev_h), (dev_w, dev_h), 1.0, 0, 1
        )
        self.contacts[0] = (px, py)
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, message))
        return True

    def _emit_pan_up(self, px, py, dev_w, dev_h):
        owner = (self, 0)
        pointer = self.pointer_id_manager.get_allocated_id(owner)
        self.contacts.pop(0, None)
        if pointer is None:
            return
        message = InjectTouchEventMsg(
            Motion.UP, pointer, (px, py, dev_w, dev_h), (dev_w, dev_h), 0.0, 0, 0
        )
        self.pointer_id_manager.release(owner)
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, message))

    def _release_pan_pointer(self):
        self.contacts.pop(0, None)
        self.pointer_id_manager.release((self, 0))

    def _cancel_pan_followup(self):
        if self._pan_followup_timer:
            GLib.source_remove(self._pan_followup_timer)
            self._pan_followup_timer = 0

    def _schedule_pan_followup(self, delay_s):
        self._cancel_pan_followup()
        delay_ms = max(1, round(max(0.0, float(delay_s)) * 1000))
        self._pan_followup_timer = GLib.timeout_add(delay_ms, self._on_pan_followup)

    def _on_pan_followup(self):
        self._pan_followup_timer = 0
        if self._pan_session.state == CameraPanState.OFF:
            return GLib.SOURCE_REMOVE
        bounds = self._current_pan_bounds()
        if bounds is not None:
            result = self._pan_session.flush(time.monotonic(), bounds)
            if result.needs_followup and result.followup_delay_s is not None:
                self._schedule_pan_followup(result.followup_delay_s)
        return GLib.SOURCE_REMOVE

    def _schedule_reset_after_up_flush(self, generation):
        scheduler = self.runtime_context.schedule_after_control_barrier
        if scheduler is None:
            return False

        def on_flushed():
            if self._pan_session.state != CameraPanState.RESET_WAIT:
                return
            delay_s = self._pan_session.notify_up_flushed(generation, time.monotonic())
            if delay_s is not None:
                self._schedule_pan_followup(delay_s)

        return bool(scheduler(on_flushed))

    def _on_control_disconnected(self, _event):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self._cancel_pan_followup()
        self._pan_session.on_disconnect()
        self.device = None
        if self.contacts:
            self.contacts.clear()
            self.pointer_id_manager.release((self, 0))

    def _axis(self, event):
        device, stick, x, y = event.data
        if not self.mapping_mode or stick != self.get_config_value("stick"):
            return
        if self.device is not None and self.device != device:
            return
        length = math.hypot(x, y)
        deadzone = self.get_config_value("deadzone") / 100
        if length <= deadzone:
            if self.device is not None:
                self.stop_gesture()
            return

        # Apply a radial dead zone and rescale the remaining travel. This keeps
        # diagonal and axial movements equally fast, including partial deflection.
        gain = (min(1, length) - deadzone) / ((1 - deadzone) * length)
        self.vector = (x * gain, y * gain)
        if self.get_config_value("action") == "move":
            if not self.contacts and not self.touch(0, Motion.DOWN, *self.center):
                return
            self.device = device
            cx, cy = self.center
            self.touch(
                0,
                Motion.MOVE,
                cx + self.vector[0] * self.width / 2,
                cy + self.vector[1] * self.height / 2,
                replaceable=True,
            )
            return

        self.device = device
        if self._pan_session.state == CameraPanState.OFF:
            self._last_geometry = None
            self._pan_session.arm()
        if not self.timer:
            self.last_tick = time.monotonic()
            self.timer = GLib.timeout_add(16, self._pan)

    def _pan(self):
        now = time.monotonic()
        travel = min(now - self.last_tick, 0.05) * self.get_config_value("speed") / 100
        self.last_tick = now
        bounds = self._current_pan_bounds()
        if bounds is None:
            return GLib.SOURCE_CONTINUE
        host_dx = self.vector[0] * self.width * travel
        host_dy = self.vector[1] * self.height * travel
        dev_dx, dev_dy = bounds.scale_delta(host_dx, host_dy)
        self._pan_session.add_delta(dev_dx, dev_dy, bounds)
        result = self._pan_session.flush(now, bounds)
        if result.needs_followup and result.followup_delay_s is not None:
            self._schedule_pan_followup(result.followup_delay_s)
        return GLib.SOURCE_CONTINUE

    def stop_gesture(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self._cancel_pan_followup()
        self._pan_session.stop(send_up=True)
        self.device = None
        super().stop_gesture()


class RightStick(AnalogStick):
    WIDGET_NAME = _("Right stick")
    PLACED_HINT = _(
        "Place the right stick where you swipe to turn the camera"
    )
    DEFAULT_STICK = "right"
    DEFAULT_ACTION = "look"
