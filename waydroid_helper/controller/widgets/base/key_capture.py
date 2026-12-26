"""Capture a binding on a focused Helper keycap."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gi.repository import Gdk, Gtk

from waydroid_helper.controller.core.key_system import Key, KeyCombination
from waydroid_helper.controller.gtk_input import keyboard_key, wheel_key

if TYPE_CHECKING:
    from .base_widget import BaseWidget


class EditableCaptureSession:
    """Keep physical holds separate from the last preview the user saw."""

    def __init__(self, widget: BaseWidget) -> None:
        self.widget = widget
        self.held: dict[Key, Key] = {}

    def press(self, key: Key) -> None:
        widget = self.widget
        logical = key.logical
        if key in self.held or not widget.editing_context.accepts(logical.name):
            return
        if not widget.SPEC.accepts_binding(logical.name):
            return
        duplicate = logical in self.held.values()
        self.held[key] = logical
        if duplicate:
            return

        # Only a new press changes the preview. A discarded key never comes
        # back on release. Single-key rows simply keep the latest input.
        preview = widget.capture_preview
        keys = [logical]
        if preview:
            for previous in reversed(preview.keys):
                if previous != logical and previous in self.held.values():
                    if widget.SPEC.accepts_binding(logical.name, previous.name):
                        keys.insert(0, previous)
                    break
        widget.capture_preview = KeyCombination(keys)
        if key.is_wheel:
            del self.held[key]
            self.commit()

    def release(self, key: Key) -> None:
        if self.held.pop(key, None) is not None and not self.held:
            self.commit()

    def commit(self) -> None:
        widget = self.widget
        preview = widget.capture_preview
        # Several wheel notches may arrive during one Ctrl press. Keep the
        # displayed chord until the held keys go up so every notch agrees.
        if not self.held:
            widget.capture_preview = None
        if preview and widget.capture_region is not None:
            widget.set_binding(widget.capture_region, preview)


class KeyCapture:
    """GTK controllers for a control with editable binding rows."""

    def __init__(self, widget: BaseWidget) -> None:
        self.widget = widget
        self.session = EditableCaptureSession(widget)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._capture_key, True)
        keys.connect("key-released", self._capture_key, False)
        widget.add_controller(keys)

        buttons = Gtk.GestureClick(button=0)
        buttons.connect("pressed", self._capture_button, True)
        buttons.connect("released", self._capture_button, False)
        widget.add_controller(buttons)

        if widget.SPEC.wheel:
            scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
            scroll.connect("scroll", self._capture_scroll)
            widget.add_controller(scroll)

        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: self.finish_editing())
        widget.add_controller(focus)
        widget.connect("unmap", lambda *_: self.finish_editing())
        widget.connect("notify::is-selected", self._on_selection_changed)

    def _on_selection_changed(self, widget, _pspec):
        if not widget.is_selected:
            self.finish_editing()

    def capture_at(self, x, y):
        self.capture_region(self.widget.get_region_at_position(x, y))

    def capture_region(self, region):
        if region and self.widget.capture_region == region["id"]:
            return
        self.finish_editing()
        if region:
            self.widget.set_capture_region(region["id"])
            self.widget.grab_focus()

    def _capture_key(self, controller, keyval, keycode, _state, pressed):
        if self.widget.capture_region is None:
            return False
        key = keyboard_key(self.widget, self.widget.key_registry, keyval, keycode)
        return self.capture_external_key(key, pressed)

    def _capture_button(self, controller, n_press, x, y, pressed):
        button = controller.get_current_button()
        if button in (0, Gdk.BUTTON_PRIMARY) or self.widget.capture_region is None:
            return False
        return self.capture_external_key(self.widget.key_registry.create_mouse_key(button), pressed)

    def _capture_scroll(self, controller, dx, dy):
        if self.widget.capture_region is None or controller.get_unit() == Gdk.ScrollUnit.SURFACE:
            return False
        key = wheel_key(self.widget.key_registry, dx, dy)
        return bool(key and self.capture_external_key(key, True))

    def capture_external_key(self, key: Key, pressed: bool) -> bool:
        if self.widget.capture_region is None:
            return False
        if pressed:
            self.session.press(key)
        else:
            self.session.release(key)
        self.widget.queue_draw()
        return True

    def finish_editing(self, apply_changes=True):
        if self.widget.capture_region is None:
            return
        if apply_changes:
            self.session.commit()
        self.discard_preview()
        self.widget.set_capture_region(None)

    def discard_preview(self):
        # A rejected chord must not commit just its modifier on release.
        self.session.held.clear()
        self.widget.capture_preview = None
        self.widget.queue_draw()

    def cancel_editing(self):
        self.finish_editing(False)
