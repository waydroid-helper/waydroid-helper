"""XtMapper editing targets using the emulator's control artwork and hit boxes."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from gi.repository import Graphene, Gsk

from waydroid_helper.controller.widgets.base import binding_art, control_art as art
from waydroid_helper.controller.widgets.base.editable_widget import EditableWidget
from waydroid_helper.controller.widgets.base.edit_controls import (
    ButtonBounds,
    EditControlAction,
    EditControls,
)
from waydroid_helper.controller.widgets.base.resize_handles import ResizeHandles
from waydroid_helper.util.numeric import clamp

from ..controls import Camera, DPad, Macro, MouseAim, MouseWalk, Paired, RightClick, Swipe
from ..gestures import Hit

if TYPE_CHECKING:
    from .canvas import XtCanvas

KEY_NAMES = {
    "UP": "↑",
    "LEFT": "←",
    "RIGHT": "→",
    "DOWN": "↓",
    "LEFTCTRL": "Ctrl",
    "RIGHTCTRL": "Ctrl",
    "LEFTSHIFT": "Shift",
    "RIGHTSHIFT": "Shift",
    "LEFTALT": "Alt",
    "RIGHTALT": "Alt",
    "LEFTMETA": "Super",
    "RIGHTMETA": "Super",
    "SPACE": "Space",
    "ENTER": "Enter",
    "GRAVE": "`",
    "RMB": "RMB",
    "MMB": "MMB",
    "LEFTBRACE": "[",
    "RIGHTBRACE": "]",
    "SLASH": "/",
    "BACKSLASH": "\\",
    "SEMICOLON": ";",
    "APOSTROPHE": "'",
    "MINUS": "-",
    "EQUAL": "=",
    "COMMA": ",",
    "DOT": ".",
    "ESC": "Esc",
    "TAB": "Tab",
    "CAPSLOCK": "Caps",
    "BACKSPACE": "Backspace",
    "DELETE": "Delete",
}


def key_label(key):
    return KEY_NAMES.get(key, key)


class Target(EditableWidget):
    """One independently positioned point of an XtMapper control."""

    # Let buttons extend outside the knob when it touches the canvas edge.
    EDIT_PADDING = EditControls.BUTTON_SIZE

    def __init__(self, canvas: XtCanvas, index: int, point: int):
        super().__init__(can_target=False)
        self.canvas = canvas
        self.index = index
        self.point = point
        self.keycaps: dict[int, binding_art.Keycap] = {}
        self.signature: tuple[int, tuple[str, ...]] | None = None
        self._button_bounds: tuple[ButtonBounds, ButtonBounds] | None = None
        self.handles: ResizeHandles | None = None
        self.set_parent(canvas)

    @property
    def control(self):
        return self.canvas.session.profile.controls[self.index]

    def geometry(self, width, height):
        return 50, None

    def position(self, width, height):
        x, y = self.control.points[self.point]
        self.cx, self.cy = x * width, y * height
        side, self.handles = self.geometry(width, height)
        self.width = self.height = side
        self.x, self.y = self.cx - side / 2, self.cy - side / 2
        self.allocate(
            side, side, -1, Gsk.Transform().translate(Graphene.Point().init(self.x, self.y))
        )
        keys = self.canvas.session.profile.keys(self.index)
        signature = (side, keys)
        if self.signature != signature:
            self.signature = signature
            self.keycaps = self.labels(keys)
            self.queue_draw()
        buttons = self._layout_buttons(width, height)
        if self._button_bounds != buttons:
            self._button_bounds = buttons
            if self.edit_controls_visible:
                self.queue_draw()

    def labels(self, keys):
        if not keys:
            return {}
        slot = max(0, self.point)
        return {
            slot: binding_art.label_keycap(
                self, (0, 0, self.width, self.height), key_label(keys[slot])
            )
        }

    def _layout_buttons(self, width, height) -> tuple[ButtonBounds, ButtonBounds]:
        delete = super().get_delete_button_bounds()
        settings = super().get_settings_button_bounds()
        size = EditControls.BUTTON_SIZE
        left, top = -self.x, -self.y
        right, bottom = left + width - size, top + height - size
        if all(left <= x <= right and top <= y <= bottom for x, y, _, _ in (delete, settings)):
            return delete, settings

        # Clamping each button independently can put Delete on top of the
        # binding or the gear. Keep the pair on one side of the true touch
        # point and reserve a gap even in the very corner of a native profile.
        x = self.width - size / 2
        if x > right:
            x = -size / 2
        x = clamp(x, left, right)
        stride = size + 4
        upper = clamp(delete[1], top, bottom - stride)
        lower = clamp(settings[1], upper + stride, bottom)
        return (x, upper, size, size), (x, lower, size, size)

    def get_delete_button_bounds(self):
        return self._button_bounds[0] if self._button_bounds else super().get_delete_button_bounds()

    def get_settings_button_bounds(self):
        return (
            self._button_bounds[1] if self._button_bounds else super().get_settings_button_bounds()
        )

    def settings_rect(self):
        x, y, w, h = self.get_settings_button_bounds()
        return self.x + x, self.y + y, w, h

    def hit(self, x, y):
        local_x, local_y = x - self.x, y - self.y
        if self.is_selected and self.handles:
            if direction := self.handles.hit(x, y):
                return Hit(self.index, self.point, resize=direction)
        action = self.edit_action_at(local_x, local_y)
        if action != EditControlAction.NONE:
            return Hit(self.index, self.point, action=action)
        if 0 <= local_x <= self.width and 0 <= local_y <= self.height:
            key = next(
                (i for i, cap in self.keycaps.items() if cap.contains(local_x, local_y)), None
            )
            return Hit(self.index, self.point, key)
        return None

    def guides(self, snapshot, width, height):
        """Optional decoration behind the target."""

    def draw_bindings(self, cr, width, height):
        for slot, cap in self.keycaps.items():
            self.draw_keycap(cr, slot, cap)


class RadialTarget(Target):
    def geometry(self, width, height):
        side = max(60, round(self.control.radius * min(width, height) * 2) + 12)
        return side, ResizeHandles.centered(self.cx, self.cy, side, side)

    def draw_widget_content(self, cr, width, height):
        art.mouse_walk(cr, width / 2, height / 2, width / 2 - 6)


class DPadTarget(RadialTarget):
    def draw_widget_content(self, cr, width, height):
        art.direction_pad(cr, width / 2, height / 2, width / 2 - 6)

    def labels(self, keys):
        side = self.width
        r = side / 2 - 8
        directions = ((0, -1), (0, 1), (-1, 0), (1, 0))
        return {
            i: binding_art.label_keycap(
                self,
                (
                    side / 2 + dx * r * 0.65 - r * 0.35,
                    side / 2 + dy * r * 0.65 - r * 0.35,
                    0.7 * r,
                    0.7 * r,
                ),
                key_label(keys[i]),
            )
            for i, (dx, dy) in enumerate(directions)
        }


class SightTarget(Target):
    def geometry(self, width, height):
        control = self.control
        if isinstance(control, MouseAim) and control.limited:
            if control.uses_screen_bounds:
                return 62, ResizeHandles(width, height, anchor=(self.cx, self.cy))
            x, y = control.extent
            return 62, ResizeHandles.centered(self.cx, self.cy, 2 * x * width, 2 * y * height)
        return 62, None

    def draw_widget_content(self, cr, width, height):
        super().draw_widget_content(cr, width, height)
        art.sights(cr, width / 2, height / 2, width / 2 - 6)

    def guides(self, snapshot, width, height):
        if self.handles:
            w, h = self.handles.width, self.handles.height
            snapshot.save()
            snapshot.translate(Graphene.Point().init(*self.handles.origin))
            anchor = self.handles.anchor or (w / 2, h / 2)
            art.snapshot_range_guides(snapshot, w, h, anchor, self.is_selected)
            snapshot.restore()


class MouseButtonTarget(Target):
    def labels(self, keys):
        return {}

    def draw_widget_content(self, cr, width, height):
        super().draw_widget_content(cr, width, height)
        art.mouse(cr, width / 2, height / 2, width * 0.24, isinstance(self.control, RightClick))


class EndpointTarget(Target):
    def midpoint(self, width, height):
        a, b = self.control.points
        return (a[0] + b[0]) * width / 2, (a[1] + b[1]) * height / 2

    def centre_hit(self, x, y, width, height):
        cx, cy = self.midpoint(width, height)
        return math.hypot(x - cx, y - cy) <= 12

    def guides(self, snapshot, width, height):
        if self.point != 0:
            return
        points = [(x * width, y * height) for x, y in self.control.points]
        art.snapshot_path(snapshot, points, 1.5)
        cx, cy = self.midpoint(width, height)
        cr = snapshot.append_cairo(Graphene.Rect().init(cx - 9, cy - 9, 18, 18))
        art.disc(cr, cx, cy, 7, art.BODY, art.OUTLINE)
        art.caption(cr, cx, cy, "↔" if isinstance(self.control, Swipe) else "⇆", 10)


class MacroTarget(Target):
    def labels(self, keys):
        return {0: binding_art.label_keycap(self, (1, 14, 48, 22), key_label(keys[0]))}

    def draw_widget_content(self, cr, width, height):
        art.path_keycap(cr, width / 2, height / 2)

    def draw_selection_border(self, cr, width, height):
        x, y = width / 2, height / 2
        art.rounded(cr, x - 18, y - 14, 36, 28, 14)
        cr.set_source_rgb(*((0.02, 0.76, 0.99) if self.is_selected else (1, 1, 1)))
        cr.set_line_width(2)
        cr.stroke()

    def guides(self, snapshot, width, height):
        if self.is_selected or self.is_hovered:
            art.snapshot_path(
                snapshot, [(x * width, y * height) for x, y in self.control.points], 1.5
            )


def target_type(control, point):
    match control:
        case MouseAim():
            return MouseButtonTarget if point == 1 else SightTarget
        case Camera():
            return SightTarget
        case RightClick():
            return MouseButtonTarget
        case Paired():
            return EndpointTarget
        case Macro():
            return MacroTarget
        case DPad():
            return DPadTarget
        case MouseWalk():
            return RadialTarget
        case _:
            return Target
