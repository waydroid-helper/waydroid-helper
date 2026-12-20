"""Keyboard and mouse editing for a single application's XtMapper profile."""

from gettext import gettext as _, pgettext
import math
import time

from gi.repository import Gdk, GLib, Gtk

from waydroid_helper.controller.widgets.base.edit_controls import EditControlAction

from .mapping_panel import EditorHeader
from .xtmapper_canvas import XtCanvas
from .xtmapper_profile import PAIR_TAGS
from .xtmapper_settings import XtSettings


class XtEditorHeader(EditorHeader):
    def __init__(self, editor):
        mapper = editor.mapper
        tools = [
            (_("Tutorial"), "help-browser-symbolic", self.tutorial),
            (_("Settings"), "emblem-system-symbolic", editor.settings.options),
            (_("Clear"), "edit-clear-all-symbolic", editor.clear),
        ]
        super().__init__(mapper.window, tools, mapper.cancel_edit, mapper.save_edit)
        self.options, _label = self.tools["emblem-system-symbolic"]
        self.title.set_text(_("Editing profile · %s") % ("XtMapper · " + editor.profile.package))


class XtMapperEditor:
    def __init__(self, mapper, profile, labels, *, copy_profile=False):
        self.mapper = mapper
        self.profile = profile
        self.original = None if copy_profile else profile.snapshot()
        self.labels = labels
        self.selected = self.binding = self.drag = None
        self.placing = None
        self.undo_stack = []
        self.redo_stack = []
        self.popup = None
        self.caret_visible = False
        self._blink = 0
        self.canvas = self.widget = XtCanvas(self)
        self.settings = XtSettings(self)
        self.header = XtEditorHeader(self)
        self.bar = self.header.widget
        self._gestures()
        self.sync()

    def compact(self, compact):
        self.header.compact(compact)

    def _gestures(self):
        drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._move)
        drag.connect("drag-end", self._end)
        drag.connect("cancel", self._cancel_drag)
        self.canvas.add_controller(drag)
        for button in (Gdk.BUTTON_SECONDARY, Gdk.BUTTON_MIDDLE):
            click = Gtk.GestureClick(button=button)
            click.connect("pressed", self._mouse)
            self.canvas.add_controller(click)

    def close_popup(self):
        if self.popup:
            self.popup.popdown()
            self.popup = None

    def suspend(self):
        self.close_popup()
        if self._blink:
            GLib.source_remove(self._blink)
            self._blink = 0

    def dispose(self):
        self.suspend()
        self.header.disconnect_actions()
        self.canvas.clear()
        self.settings.editor = None

    def _blink_caret(self):
        self.caret_visible = not self.caret_visible
        for target in self.canvas.targets:
            if target.is_selected and self.binding in target.keycaps:
                target.queue_draw()
        return GLib.SOURCE_CONTINUE

    def sync(self, text=None):
        self.header.save.set_sensitive(self.drag is None and self.original != self.profile)
        self.caret_visible = isinstance(self.binding, int)
        if self.caret_visible and not self._blink:
            self._blink = GLib.timeout_add(500, self._blink_caret)
        elif not self.caret_visible and self._blink:
            GLib.source_remove(self._blink)
            self._blink = 0
        self.canvas.sync()
        if text:
            self.mapper.window.show_notification(text, duration_ms=4000)

    def remember(self):
        if not self.undo_stack or self.undo_stack[-1] != self.profile:
            self.undo_stack.append(self.profile.snapshot())
            del self.undo_stack[:-32]
        self.redo_stack.clear()

    def history(self, redo):
        src, dst = self.redo_stack, self.undo_stack
        if not redo:
            src, dst = dst, src
        if src and not self.drag:
            dst.append(self.profile)
            self.profile = src.pop()
            self.reset()

    def reset(self):
        self.selected = self.binding = self.placing = None
        self.canvas.set_cursor_from_name(None)
        self.canvas.grab_focus()
        self.sync()

    def clear(self):
        if not self.drag:
            if self.profile.controls:
                self.remember()
                self.profile.controls.clear()
                self.profile.shortcuts["AIM"] = ""
            self.reset()

    def check_bindings(self):
        for control in self.profile.controls:
            if error := control.binding_error():
                self.reset()
                self.selected = control
                self.binding, message = error
                self.sync(message)
                return False
        return True

    def delete(self):
        if self.selected and not self.drag:
            self.remember()
            if self.selected.kind == "aim":
                self.profile.shortcuts["AIM"] = ""
            self.profile.controls = [c for c in self.profile.controls if c is not self.selected]
            self.reset()

    def arm(self, kind, position):
        self.close_popup()
        self.reset()
        if kind == "macro" or kind in PAIR_TAGS:
            self.placing = kind
            self.canvas.set_cursor_from_name("crosshair")
            self.sync(
                _("Drag to record a gesture. Release to finish.")
                if kind == "macro"
                else _("Drag on the Android screen to record a swipe")
            )
            return
        self.remember()
        self.selected = self.profile.place(kind, *position)
        if kind == "dpad":
            tip = pgettext(
                "Controller Widgets",
                "Place the pad over the movement wheel, then click a direction to change its key",
            )
        elif kind == "tap":
            tip = pgettext(
                "Controller Widgets",
                "Click the center and press the key or button that should tap here",
            )
        else:
            tip = _(
                "Click a key label and press the input to bind. Drag the control to move it. Open its settings to adjust it."
            )
        self.sync(tip)

    def bind(self, key):
        self.close_popup()
        self.binding = key
        self.placing = None
        self.canvas.grab_focus()
        self.sync(
            _("Press a physical key to bind it. Esc cancels.") if isinstance(key, str) else None
        )

    def assign(self, label):
        if isinstance(self.binding, int) and self.selected.keys[self.binding] == label:
            return
        self.remember()
        if isinstance(self.binding, str):
            self.profile.shortcuts[self.binding] = label
            self.binding = None
        else:
            self.selected.keys[self.binding] = label
        self.sync()

    def key(self, val, code, state):
        if self.popup:
            return False
        if self.drag:
            return True
        if val == Gdk.KEY_Escape:
            self.reset()
        elif val == Gdk.KEY_F1:
            self.mapper.save_edit()
        elif val == Gdk.KEY_F11:
            self.mapper.window.toggle_fullscreen()
        elif val == Gdk.KEY_Menu or (val == Gdk.KEY_F10 and state & Gdk.ModifierType.SHIFT_MASK):
            self.reset()
            self.settings.catalog((self.canvas.get_width() / 2, self.canvas.get_height() / 2))
        elif self.binding is not None:
            # Match Casilda's XKB to evdev offset, independently of the layout.
            label = self.labels.get(code - 8)
            if label:
                self.assign(label)
            else:
                self.sync(_("XtMapper does not recognize this physical key."))
        elif val in (Gdk.KEY_Delete, Gdk.KEY_BackSpace):
            self.delete()
        elif state & Gdk.ModifierType.CONTROL_MASK:
            if val in (Gdk.KEY_z, Gdk.KEY_Z):
                self.history(bool(state & Gdk.ModifierType.SHIFT_MASK))
            elif val in (Gdk.KEY_s, Gdk.KEY_S):
                self.mapper.save_edit()
        elif val in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and self.selected:
            self.settings.control()
        elif val in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            return False
        elif not self.canvas.has_focus():
            return False
        return True

    def _pos(self, x, y):
        return (
            max(0, min(1, x / self.canvas.get_width())),
            max(0, min(1, y / self.canvas.get_height())),
        )

    def _mouse(self, gesture, n, x, y):
        if self.drag:
            return
        button = gesture.get_current_button()
        if button == Gdk.BUTTON_SECONDARY and not self.canvas.hit(x, y):
            self.reset()
            self.settings.catalog((x, y))
            return
        if self.selected and self.binding == 0:
            if button == Gdk.BUTTON_MIDDLE and self.selected.kind in ("camera", "aim"):
                self.assign("MMB")
                return
            if button == Gdk.BUTTON_SECONDARY and self.selected.kind == "aim":
                self.assign("RMB")
                return

    def _begin(self, gesture, x, y):
        self.canvas.grab_focus()
        self.binding = None
        hit = self.canvas.hit(x, y) if not self.placing else None
        self.drag = (x, y, hit)
        self.moved = False
        self.previous = (0, 0)
        if self.placing:
            self.remember()
            self.selected = self.profile.place(self.placing, *self._pos(x, y))
            if self.placing == "macro":
                self.selected.delays.append(0)
                self.last_sample = time.monotonic()
        else:
            self.selected = hit.control if hit else None
        self.sync()

    def _sample(self, x, y, final):
        c = self.selected
        if self.placing in PAIR_TAGS:
            c.points[1] = self._pos(x, y)
        else:
            now = time.monotonic()
            elapsed = round((now - self.last_sample) * 1000)
            if not final and (elapsed < 8 or len(c.points) >= 4095):
                return
            c.points.append(self._pos(x, y))
            c.delays.append(elapsed)
            self.last_sample = now
        self.canvas.queue_allocate()
        self.canvas.queue_draw()

    def _move(self, gesture, dx, dy):
        if not self.drag:
            return
        x, y, hit = self.drag
        if self.placing:
            self._sample(x + dx, y + dy, False)
            return
        if not hit or hit.action != EditControlAction.NONE:
            return
        if not self.moved:
            if max(abs(dx), abs(dy)) <= 5:
                return
            self.remember()
            self.moved = True
            self.canvas.clear_hover()
        c = hit.control
        w, h = self.canvas.get_width(), self.canvas.get_height()
        if hit.resize:
            a, b = c.points[0]
            horizontal = hit.resize in ("w", "e")
            distance = abs(x + dx - a * w) if horizontal else abs(y + dy - b * h)
            if c.kind == "aim":
                rx, ry = c.extent
                if horizontal:
                    rx = max(0.02, min(distance / w, 1))
                else:
                    ry = max(0.02, min(distance / h, 1))
                c.extent = rx, ry
            else:
                c.radius = max(0.025, min(0.5, (distance - 4) / min(w, h)))
        else:
            c.translate(hit.point, (dx - self.previous[0]) / w, (dy - self.previous[1]) / h)
        self.previous = dx, dy
        self.canvas.queue_allocate()
        self.canvas.queue_draw()

    def _end(self, gesture, dx, dy):
        if not self.drag:
            return
        x, y, hit = self.drag
        self.drag = None
        if self.placing:
            self._sample(x + dx, y + dy, True)
            w, h = self.canvas.get_width(), self.canvas.get_height()
            if not any(math.hypot(a * w - x, b * h - y) >= 3 for a, b in self.selected.points):
                # A stray click during path placement must not create a button.
                self.profile = self.undo_stack.pop()
                self.selected = None
                self.sync()
                return
            self.placing = None
            self.canvas.set_cursor_from_name(None)
            self.binding = 0
        elif hit and not self.moved and max(abs(dx), abs(dy)) <= 5:
            if hit.action == EditControlAction.DELETE:
                self.delete()
                return
            if hit.action == EditControlAction.SETTINGS:
                self.settings.control(
                    self.canvas.hovered.settings_rect() if self.canvas.hovered else None
                )
                return
            self.binding = hit.key
        self.sync()

    def _cancel_drag(self, gesture, sequence):
        if self.drag:
            self.drag = None
            if self.placing or self.moved:
                self.history(False)
            self.reset()
