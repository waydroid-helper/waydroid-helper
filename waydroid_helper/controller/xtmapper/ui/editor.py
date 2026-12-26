"""GTK adapters for an XtMapper edit session."""

from gettext import gettext as _, pgettext
import time

from gi.repository import Gdk, Gtk

from waydroid_helper.controller.app.emulator_editor import EditorSession
from waydroid_helper.controller.shortcuts import Shortcut as WindowShortcut
from waydroid_helper.controller.widgets.base.edit_controls import EditControlAction

from ..controls import Camera, DPad, Macro, MouseAim, Tap
from ..gestures import normalized
from ..profile import Shortcut
from ..session import KeySlot
from .canvas import XtCanvas
from .settings import EditorPopovers


class XtMapperEditor(EditorSession):
    canvas: XtCanvas

    def __init__(self, window, package, session, labels, *, cancel, save):
        self.session = session
        self.labels = labels
        self.settings = EditorPopovers(self)
        super().__init__(
            window,
            XtCanvas(session),
            tool=(_("Settings"), "emblem-system-symbolic", self.settings.options),
            cancel=cancel,
            save=save,
        )
        self.header.title.set_text(_("Editing profile · %s") % ("XtMapper · " + package))
        self._pending_modifier = None
        self._captured_keys: set[int] = set()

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

    def mount(self):
        self.window.viewport.set_editor(self.canvas)

    def unmount(self):
        self.settings.dispose()
        self.canvas.clear()
        self.window.viewport.set_editor(None)

    def sync(self, text=None):
        self.header.save.set_sensitive(not self.session.dragging and self.session.changed)
        self.canvas.sync()
        if text:
            self.window.show_notification(text, duration_ms=4000)

    def has_control_at(self, x, y):
        return self.session.placing or self.canvas.hit(x, y) is not None

    def reset(self):
        self._pending_modifier = None
        self.session.reset()
        self.canvas.grab_focus()
        self.sync()

    def show_menu(self):
        self.reset()
        w, h = self.canvas.size
        self.settings.catalog((w / 2, h / 2))

    def clear(self):
        self.session.clear()
        self.sync()

    def place(self, kind, position):
        self.settings.close()
        self.canvas.grab_focus()
        self.session.place(kind, normalized(position, self.canvas.size))
        if self.session.placing:
            tip = (
                _("Drag to record a gesture. Release to finish.")
                if kind is Macro
                else _("Drag on the Android screen to record a swipe")
            )
        elif kind is DPad:
            tip = pgettext(
                "Controller Widgets",
                "Place the pad over the movement wheel, then click a direction to change its key",
            )
        elif kind is Tap:
            tip = pgettext(
                "Controller Widgets",
                "Click the center and press the key or button that should tap here",
            )
        else:
            tip = _(
                "Click a key label and press the input to bind. Drag the control to move it. Open its settings to adjust it."
            )
        self.sync(tip)

    def place_fire(self, position):
        self.settings.close()
        self.canvas.grab_focus()
        self.session.place_fire(normalized(position, self.canvas.size))
        self.sync()

    def bind(self, target):
        self.settings.close()
        self._pending_modifier = None
        self.session.capture(target)
        self.canvas.grab_focus()
        self.sync(
            _("Press a physical key to bind it. Esc cancels.")
            if isinstance(target, Shortcut)
            else None
        )

    def _assign(self, code):
        # Casilda uses the same XKB-to-evdev offset, independent of keyboard layout.
        label = self.labels.get(code - 8)
        if label:
            self.session.assign(label)
            self.sync()
        else:
            self.sync(_("XtMapper does not recognize this physical key."))

    def forget_keys(self):
        self._pending_modifier = None
        self._captured_keys.clear()

    def key_released(self, code):
        self._captured_keys.discard(code)
        if self._pending_modifier == code:
            self._pending_modifier = None
            if self.session.binding:
                self._assign(code)

    def key(self, val, code, state, action):
        # After capture, repeats of the same press must not become commands.
        if code in self._captured_keys:
            return True
        if self.settings.popup:
            return False
        if self.session.dragging and val != Gdk.KEY_Escape:
            return True
        if self.session.binding and action:
            self._pending_modifier = None
            self.sync(self.window.shortcuts.message(action))
            return True
        if super().key(val, code, state, action):
            return True
        if action == WindowShortcut.FULLSCREEN:
            self.window.toggle_fullscreen()
            return True
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        if self.session.binding and val in (
            Gdk.KEY_Control_L,
            Gdk.KEY_Control_R,
            Gdk.KEY_Shift_L,
            Gdk.KEY_Shift_R,
            Gdk.KEY_Alt_L,
            Gdk.KEY_Alt_R,
            Gdk.KEY_Super_L,
            Gdk.KEY_Super_R,
        ):
            # Defer bare modifiers so Ctrl+S, Ctrl+Shift+Z and Shift+F10 work
            # during key capture.
            self._pending_modifier = code
            return True
        self._pending_modifier = None
        if ctrl and val in (Gdk.KEY_s, Gdk.KEY_S):
            self.save()
        elif ctrl and val in (Gdk.KEY_z, Gdk.KEY_Z):
            self.session.history(redo=shift)
            self.sync()
        elif self.session.binding:
            self._captured_keys.add(code)
            self._assign(code)
        elif val in (Gdk.KEY_Delete, Gdk.KEY_BackSpace):
            self.session.delete()
            self.sync()
        elif val in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and self.session.selected is not None:
            self.settings.control()
        elif val in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab) or not self.canvas.has_focus():
            return False
        return True

    def _mouse(self, gesture, n, x, y):
        if self.session.dragging:
            return
        button = gesture.get_current_button()
        if button == Gdk.BUTTON_SECONDARY and not self.canvas.hit(x, y):
            self.reset()
            self.settings.catalog((x, y))
            return
        binding = self.session.binding
        if not isinstance(binding, KeySlot):
            return
        control = self.session.profile.controls[binding.index]
        if button == Gdk.BUTTON_MIDDLE and isinstance(control, (Camera, MouseAim)):
            self.session.assign("MMB")
        elif button == Gdk.BUTTON_SECONDARY and isinstance(control, MouseAim):
            self.session.assign("RMB")
        self.sync()

    def _begin(self, gesture, x, y):
        self.canvas.grab_focus()
        self._pending_modifier = None
        hit = self.canvas.hit(x, y) if not self.session.placing else None
        self.session.press((x, y), self.canvas.size, hit, time.monotonic())
        self.sync()

    def _move(self, gesture, dx, dy):
        if self.session.dragging:
            self.session.motion(dx, dy, time.monotonic())
            self.canvas.clear_hover()
            self.canvas.refresh_geometry()

    def _end(self, gesture, dx, dy):
        action = self.session.release(dx, dy, time.monotonic())
        if action == EditControlAction.SETTINGS:
            hovered = self.canvas.hovered
            self.settings.control(hovered.settings_rect() if hovered else None)
        else:
            self.sync()

    def _cancel_drag(self, gesture, sequence):
        if self.session.dragging:
            self.reset()
