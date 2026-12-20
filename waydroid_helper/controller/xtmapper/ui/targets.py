"""XtMapper editing targets using the emulator's control artwork and hit boxes."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from gi.repository import Graphene, Gsk, Gtk

from waydroid_helper.controller.widgets.base import binding_art, control_art as art
from waydroid_helper.controller.widgets.base.draw_overlay import snapshot_artwork
from waydroid_helper.controller.widgets.base.edit_controls import EditControlAction, EditControls
from waydroid_helper.controller.widgets.decorators.resize_geometry import ResizeGeometryCalculator
from waydroid_helper.util.numeric import clamp

from ..controls import Camera, DPad, Macro, MouseAim, MouseWalk, Paired, RightClick, Swipe
from ..gestures import Hit
from ..session import KeySlot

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


class Target(Gtk.Widget):
    """One independently movable target, using the shared Helper edit buttons."""

    SETTINGS_SYMBOL = "gear"
    mapping_mode = False

    def __init__(self, canvas: XtCanvas, index: int, point: int):
        super().__init__(can_target=False)
        self.canvas = canvas
        self.index = index
        self.point = point
        self.buttons = EditControls()
        self.is_selected = self.is_hovered = False
        self.hover_key = None
        self.keycaps: dict[int, binding_art.Keycap] = {}
        self.signature: tuple[int, tuple[str, ...]] | None = None
        self.set_parent(canvas)

    @property
    def control(self):
        return self.canvas.session.profile.controls[self.index]

    def geometry(self, width, height):
        return 50, None

    def position(self, width, height):
        x, y = self.control.points[self.point]
        self.cx, self.cy = x * width, y * height
        side, self.resize_area = self.geometry(width, height)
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

    def labels(self, keys):
        if not keys:
            return {}
        slot = max(0, self.point)
        return {
            slot: binding_art.label_keycap(
                self, (0, 0, self.width, self.height), key_label(keys[slot])
            )
        }

    def _visible_button(self, bounds):
        # Existing Android profiles can have targets right against the edge.
        # Keep their actions reachable without changing any exported point.
        x, y, w, h = bounds
        canvas = self.canvas
        return (
            clamp(x, -self.x, canvas.get_width() - self.x - w),
            clamp(y, -self.y, canvas.get_height() - self.y - h),
            w,
            h,
        )

    def get_delete_button_bounds(self):
        return self._visible_button(
            self.buttons.default_delete_button_bounds(self.width, self.height)
        )

    def get_settings_button_bounds(self):
        return self._visible_button(
            self.buttons.default_settings_button_bounds(self.width, self.height)
        )

    def settings_rect(self):
        x, y, w, h = self.get_settings_button_bounds()
        return self.x + x, self.y + y, w, h

    def hit(self, x, y):
        local_x, local_y = x - self.x, y - self.y
        if self.is_selected and self.resize_area:
            w, h = self.resize_area
            direction = ResizeGeometryCalculator.handle_at(
                x - self.cx + w / 2, y - self.cy + h / 2, w, h
            )
            if direction:
                return Hit(self.index, self.point, resize=direction)
        action = self.buttons.action_at(self, local_x, local_y)
        if action != EditControlAction.NONE:
            return Hit(self.index, self.point, action=action)
        if 0 <= local_x <= self.width and 0 <= local_y <= self.height:
            key = next(
                (i for i, cap in self.keycaps.items() if cap.contains(local_x, local_y)), None
            )
            return Hit(self.index, self.point, key)
        return None

    def hover(self, hit, x=0, y=0):
        key = hit.key if hit else None
        changed = self.is_hovered != bool(hit) or self.hover_key != key
        self.is_hovered, self.hover_key = bool(hit), key
        if hit:
            changed |= self.buttons.update_hover(self, x - self.x, y - self.y)
        else:
            changed |= self.buttons.clear_hover()
        if changed:
            self.queue_draw()

    def do_snapshot(self, snapshot):
        snapshot_artwork(self, snapshot, self._draw)

    def draw_body(self, cr, x, y, radius):
        art.disc(cr, x, y, radius, art.BODY, art.OUTLINE)

    def draw_selection(self, cr, x, y, radius):
        art.ring(cr, x, y, radius, self.is_selected)

    def guides(self, snapshot, width, height):
        """Optional decoration behind the target."""

    def _draw(self, cr, width, height):
        x, y, radius = width / 2, height / 2, width / 2 - 6
        self.draw_body(cr, x, y, radius)
        canvas = self.canvas
        for i, cap in self.keycaps.items():
            binding_art.paint_keycap(
                cr,
                cap,
                editing=canvas.session.binding == KeySlot(self.index, i),
                hovered=self.hover_key == i,
                caret=canvas.caret_visible,
            )
        if self.is_selected or self.is_hovered:
            self.draw_selection(cr, x, y, radius)
            self.buttons.draw(self, cr)


class RadialTarget(Target):
    def geometry(self, width, height):
        side = max(60, round(self.control.radius * min(width, height) * 2) + 12)
        return side, (side, side)

    def draw_body(self, cr, x, y, radius):
        art.mouse_walk(cr, x, y, radius)


class DPadTarget(RadialTarget):
    def draw_body(self, cr, x, y, radius):
        art.direction_pad(cr, x, y, radius)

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
            x, y = control.extent
            return 62, (2 * x * width, 2 * y * height)
        return 62, None

    def draw_body(self, cr, x, y, radius):
        super().draw_body(cr, x, y, radius)
        art.sights(cr, x, y, radius)

    def guides(self, snapshot, width, height):
        if self.resize_area:
            w, h = self.resize_area
            snapshot.save()
            snapshot.translate(Graphene.Point().init(self.cx - w / 2, self.cy - h / 2))
            art.snapshot_range_guides(snapshot, w, h, (w / 2, h / 2), self.is_selected)
            snapshot.restore()


class MouseButtonTarget(Target):
    def labels(self, keys):
        return {}

    def draw_body(self, cr, x, y, radius):
        super().draw_body(cr, x, y, radius)
        art.mouse(cr, x, y, self.width * 0.24, isinstance(self.control, RightClick))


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

    def draw_body(self, cr, x, y, radius):
        art.path_keycap(cr, x, y)

    def draw_selection(self, cr, x, y, radius):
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
