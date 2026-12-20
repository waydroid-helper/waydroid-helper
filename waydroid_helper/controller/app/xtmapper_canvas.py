"""XtMapper editing targets using the emulator's control artwork and hit boxes."""

from dataclasses import dataclass
import math

from gi.repository import Graphene, Gsk, Gtk

from waydroid_helper.controller.widgets.base import binding_art, control_art as art
from waydroid_helper.controller.widgets.base.draw_overlay import snapshot_artwork
from waydroid_helper.controller.widgets.base.edit_controls import EditControlAction, EditControls
from waydroid_helper.controller.widgets.decorators.resizable import snapshot_resize_handles
from waydroid_helper.controller.widgets.decorators.resize_geometry import ResizeGeometryCalculator
from waydroid_helper.util.numeric import clamp

from .xtmapper_profile import Control, PAIR_TAGS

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


@dataclass
class Hit:
    control: Control
    point: int | None
    key: int | None = None
    resize: str | None = None
    action: EditControlAction = EditControlAction.NONE


class Target(Gtk.Widget):
    """A single movable point. Linked points belong to one Android control."""

    SETTINGS_SYMBOL = "gear"
    mapping_mode = False

    def __init__(self, canvas, control, point):
        super().__init__(can_target=False)
        self.control = control
        self.point = point
        self.kind = "fire" if control.kind == "aim" and point == 1 else control.kind
        self.buttons = EditControls()
        self.is_selected = self.is_hovered = False
        self.hover_key = None
        self.keycaps = {}
        self.signature = None
        self.set_parent(canvas)

    def position(self, width, height):
        c = self.control
        x, y = c.points[self.point]
        self.cx, self.cy = x * width, y * height
        side = 50
        self.resize_area = None
        if self.kind in ("walk", "dpad"):
            side = max(60, round(c.radius * min(width, height) * 2) + 12)
            self.resize_area = (side, side)
        elif self.kind in ("aim", "camera"):
            side = 62
            if self.kind == "aim" and c.limited:
                self.resize_area = (2 * c.extent[0] * width, 2 * c.extent[1] * height)
        self.width = self.height = side
        self.x, self.y = self.cx - side / 2, self.cy - side / 2
        self.allocate(
            side, side, -1, Gsk.Transform().translate(Graphene.Point().init(self.x, self.y))
        )
        signature = (side, tuple(c.keys))
        if self.signature != signature:
            self.signature = signature
            self.keycaps = self._labels()
            self.queue_draw()

    def _labels(self):
        keys, side = self.control.keys, self.width
        if self.kind == "dpad":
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
        if not keys or self.kind == "fire":
            return {}
        index = self.point if self.kind in PAIR_TAGS else 0
        bounds = (1, 14, 48, 22) if self.kind == "macro" else (0, 0, side, side)
        return {index: binding_art.label_keycap(self, bounds, key_label(keys[index]))}

    def _visible_button(self, bounds):
        # Existing Android profiles can have targets right against the edge.
        # Keep their actions reachable without changing any exported point.
        x, y, w, h = bounds
        canvas = self.get_parent()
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
                return Hit(self.control, self.point, resize=direction)
        action = self.buttons.action_at(self, local_x, local_y)
        if action != EditControlAction.NONE:
            return Hit(self.control, self.point, action=action)
        if 0 <= local_x <= self.width and 0 <= local_y <= self.height:
            key = next(
                (i for i, cap in self.keycaps.items() if cap.contains(local_x, local_y)), None
            )
            return Hit(self.control, self.point, key)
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

    def _draw(self, cr, width, height):
        x, y, radius = width / 2, height / 2, width / 2 - 6
        if self.kind == "dpad":
            art.direction_pad(cr, x, y, radius)
        elif self.kind == "walk":
            art.mouse_walk(cr, x, y, radius)
        elif self.kind == "macro":
            art.path_keycap(cr, x, y)
        else:
            art.disc(cr, x, y, radius, art.BODY, art.OUTLINE)
            if self.kind in ("aim", "camera"):
                art.sights(cr, x, y, radius)
            elif self.kind in ("fire", "right"):
                art.mouse(cr, x, y, width * 0.24, self.kind == "right")
        editor = self.get_parent().editor
        for i, cap in self.keycaps.items():
            binding_art.paint_keycap(
                cr,
                cap,
                editing=self.is_selected and editor.binding == i,
                hovered=self.hover_key == i,
                caret=editor.caret_visible,
            )
        if self.is_selected or self.is_hovered:
            if self.kind == "macro":
                art.rounded(cr, x - 18, y - 14, 36, 28, 14)
                cr.set_source_rgb(*((0.02, 0.76, 0.99) if self.is_selected else (1, 1, 1)))
                cr.set_line_width(2)
                cr.stroke()
            else:
                art.ring(cr, x, y, radius, self.is_selected)
            self.buttons.draw(self, cr)


class XtCanvas(Gtk.Widget):
    """Retain each target separately so a blink or drag never repaints the guest."""

    def __init__(self, editor):
        super().__init__(focusable=True, hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.editor = editor
        self.add_css_class("mapping-edit-shade")
        self.targets = []
        self.hovered = None
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        motion.connect("leave", lambda *_: self.clear_hover())
        self.add_controller(motion)

    def clear(self):
        self.clear_hover()
        for target in self.targets:
            target.unparent()
        self.targets.clear()
        # Controllers hold bound methods in GTK. Break these references when
        # the edit transaction ends, but keep them intact during a save retry.
        for controller in list(self.observe_controllers()):
            self.remove_controller(controller)
        self.editor = None

    def sync(self):
        old = {(id(t.control), t.point): t for t in self.targets}
        self.targets = []
        for control in self.editor.profile.controls:
            if control.kind in PAIR_TAGS or control.kind == "aim":
                points = (0, 1)
            else:
                points = (-1,) if control.kind == "macro" else (0,)
            for point in points:
                t = old.pop((id(control), point), None) or Target(self, control, point)
                selected = control is self.editor.selected
                if t.is_selected or selected:
                    t.queue_draw()
                t.is_selected = selected
                self.targets.append(t)
        self.targets.sort(key=lambda t: t.is_selected)
        for target in old.values():
            if target is self.hovered:
                self.clear_hover()
            target.unparent()
        self.queue_allocate()
        self.queue_draw()

    def do_size_allocate(self, width, height, baseline):
        for target in self.targets:
            target.position(width, height)
        if self.editor.popup and self.editor.popup.get_parent() is self:
            self.editor.popup.present()

    def selected_rect(self):
        for target in self.targets:
            if target.is_selected and target.signature:
                return target.settings_rect()
        return None

    def hit(self, x, y, *, hover=False):
        for t in reversed(self.targets):
            if t.signature and (hit := t.hit(x, y)):
                if hover:
                    if t is not self.hovered:
                        self.clear_hover()
                        self.hovered = t
                    t.hover(hit, x, y)
                return hit
        if hover:
            self.clear_hover()
        for c in self.editor.profile.controls:
            if c.kind in PAIR_TAGS:
                a, b = c.points
                cx, cy = (a[0] + b[0]) * self.get_width() / 2, (a[1] + b[1]) * self.get_height() / 2
                if math.hypot(x - cx, y - cy) <= 12:
                    return Hit(c, None)
        return None

    def _motion(self, controller, x, y):
        if self.editor.placing or self.editor.drag:
            return
        hit = self.hit(x, y, hover=True)
        cursor = None
        if hit and hit.resize:
            cursor = "ns-resize" if hit.resize in ("n", "s") else "ew-resize"
        elif hit and hit.point is None:
            cursor = "grab"
        self.set_cursor_from_name(cursor)

    def clear_hover(self):
        if self.hovered:
            self.hovered.hover(None)
            self.hovered = None

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        for t in self.targets:
            c = t.control
            if t.kind == "aim" and t.resize_area:
                w, h = t.resize_area
                snapshot.save()
                snapshot.translate(Graphene.Point().init(t.cx - w / 2, t.cy - h / 2))
                art.snapshot_range_guides(snapshot, w, h, (w / 2, h / 2), t.is_selected)
                snapshot.restore()
            elif t.kind in PAIR_TAGS and t.point == 0:
                points = [(x * width, y * height) for x, y in c.points]
                art.snapshot_path(snapshot, points, 1.5)
                (x, y), (x2, y2) = points
                cx, cy = (x + x2) / 2, (y + y2) / 2
                cr = snapshot.append_cairo(Graphene.Rect().init(cx - 9, cy - 9, 18, 18))
                art.disc(cr, cx, cy, 7, art.BODY, art.OUTLINE)
                art.caption(cr, cx, cy, "↔" if t.kind == "swipe" else "⇆", 10)
            elif t.kind == "macro" and (t.is_selected or t.is_hovered):
                art.snapshot_path(snapshot, [(x * width, y * height) for x, y in c.points], 1.5)
        for t in self.targets:
            self.snapshot_child(t, snapshot)
            if t.is_selected and t.resize_area:
                w, h = t.resize_area
                snapshot.save()
                snapshot.translate(Graphene.Point().init(t.cx - w / 2, t.cy - h / 2))
                snapshot_resize_handles(snapshot, w, h)
                snapshot.restore()
