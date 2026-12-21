"""Route a focused Helper keycap's GTK input into its chord capture session."""

from gi.repository import Gdk, Gtk

from waydroid_helper.controller.core.handler import InputEventType
from waydroid_helper.controller.widgets.base.decorator_contracts import EditableWidgetBehavior

from .base_decorator import WidgetDecorator, widget_decorator
from .editable_session import EditableCaptureSession


class EditableDecorator(WidgetDecorator, EditableWidgetBehavior):
    """A click starts capture after the workspace has ruled out a drag."""

    BEHAVIOR_CONTRACTS = (EditableWidgetBehavior,)

    def __init__(self, widget, max_keys=2):
        super().__init__(widget)
        self._capture_session = EditableCaptureSession(max_keys)
        self._events = widget.runtime_context.input_event_factory

        widget.set_focusable(True)
        widget.set_can_focus(True)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._capture_key, InputEventType.KEY_PRESS)
        keys.connect("key-released", self._capture_key, InputEventType.KEY_RELEASE)
        widget.add_controller(keys)

        buttons = Gtk.GestureClick(button=0)
        buttons.connect("pressed", self._capture_button, InputEventType.MOUSE_PRESS)
        buttons.connect("released", self._capture_button, InputEventType.MOUSE_RELEASE)
        widget.add_controller(buttons)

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
        self.capture_region(self._wrapped_widget.get_region_at_position(x, y))

    def capture_region(self, region):
        current = self._capture_session.current_edit_region
        if current and region and current["id"] == region["id"]:
            return
        self.finish_editing()
        widget = self._wrapped_widget
        if region and self._capture_session.begin_region_editing(widget, region):
            widget.set_capture_region(region["id"])
            widget.grab_focus()

    def _capture_key(self, controller, keyval, keycode, _state, event_type):
        if not self._capture_session.is_editing:
            return False
        # The session tracks physical modifiers in press order.
        event = self._events.create_key_event(event_type, controller, keyval, keycode, 0)
        if event and event.key:
            self.capture_external_key(event.key, event_type == InputEventType.KEY_PRESS)
        return True

    def _capture_button(self, controller, n_press, x, y, event_type):
        if (
            not self._capture_session.is_editing
            or not self._wrapped_widget.runtime_context.is_edit_mode()
        ):
            return False
        event = self._events.create_mouse_capture_event(event_type, controller, n_press, x, y)
        # The primary button remains available for selecting or moving controls.
        if not event or event.button in (None, Gdk.BUTTON_PRIMARY) or not event.key:
            return False
        return self.capture_external_key(event.key, event_type == InputEventType.MOUSE_PRESS)

    def _capture_scroll(self, controller, dx, dy):
        if not self._capture_session.is_editing:
            return False
        event = self._events.create_scroll_event(controller, dx, dy)
        if event.key is None:
            return False
        self.capture_external_key(event.key, True)
        self.capture_external_key(event.key, False)
        return True

    def capture_external_key(self, key, pressed):
        if not self._capture_session.is_editing:
            return False
        if pressed:
            self._capture_session.capture_key(self._wrapped_widget, key)
        else:
            self._capture_session.release_key(self._wrapped_widget, key)
        self._wrapped_widget.queue_draw()
        return True

    def finish_editing(self, apply_changes=True):
        if self._capture_session.is_editing:
            self._capture_session.finish(self._wrapped_widget, apply_changes)
            self._wrapped_widget.set_capture_region(None)

    def cancel_editing(self):
        self.finish_editing(False)


Editable = widget_decorator(EditableDecorator)
