#!/usr/bin/env python3
"""GTK controller wiring and input dispatch for TransparentWindow."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gtk

from waydroid_helper.controller.app import widget_capabilities as capabilities
from waydroid_helper.controller.app.mode_controller import ModeController
from waydroid_helper.controller.core.event_bus import Event, EventType
from waydroid_helper.controller.core.handler.event_handlers import InputEventType

if TYPE_CHECKING:
    from waydroid_helper.controller.app.input_event_factory import GtkInputEventFactory
    from waydroid_helper.controller.app.workspace_manager import WorkspaceManager
    from waydroid_helper.controller.core.event_bus import EventBus
    from waydroid_helper.controller.core.handler.event_handlers import (
        InputEventHandlerChain,
    )


@dataclass(frozen=True)
class WindowInputRouterDependencies:
    """Explicit collaborators required by GTK input routing.

    Keeping this dependency object separate from TransparentWindow prevents the
    router from reading arbitrary window internals. The composition root decides
    how UI actions map to application services and supplies only those actions.
    """

    host: Gtk.Widget
    window: Gtk.Window
    native_keyboard: Gtk.Widget | None
    input_available: Callable[[], bool]
    get_current_mode: Callable[[], str]
    switch_mode: Callable[[str], bool]
    switch_to_profile: Callable[[int], None]
    toggle_widget_transparency: Callable[[], bool]
    clear_selections: Callable[[], None]
    show_widget_creation_menu: Callable[[float, float], None]
    mode_controller: ModeController
    input_event_factory: "GtkInputEventFactory"
    event_handler_chain: "InputEventHandlerChain"
    event_bus: "EventBus"
    workspace_manager: "WorkspaceManager"
    finish_wheel_zoom: Callable[[], None]
    cancel_zoom: Callable[[], None]
    native_passthrough: Callable[[], bool] = lambda: False


class WindowInputRouter:
    """Keeps GTK event controller callbacks out of the window object."""

    def __init__(self, dependencies: WindowInputRouterDependencies) -> None:
        self._dependencies = dependencies
        self._key_owners: dict[int, Gtk.Widget | None] = {}
        self._routed_keys: set[int] = set()
        self._routed_buttons: dict[int, int] = {}
        self._buttons = 0
        self._f1_pressed = False
        self._f1_digit_used = False
        self._digit_keyvals = {
            Gdk.KEY_1: 1,
            Gdk.KEY_2: 2,
            Gdk.KEY_3: 3,
            Gdk.KEY_4: 4,
            Gdk.KEY_5: 5,
            Gdk.KEY_6: 6,
            Gdk.KEY_7: 7,
            Gdk.KEY_8: 8,
            Gdk.KEY_9: 9,
            Gdk.KEY_0: 10,
        }

    def suspend_input(self):
        for code, owner in self._key_owners.items():
            if owner is self._dependencies.host:
                self._key_owners[code] = None
        self._routed_keys.clear()
        self._routed_buttons.clear()
        self._buttons = 0

    def forget_input(self):
        self._key_owners.clear()
        self._f1_pressed = False
        self._f1_digit_used = False
        self.suspend_input()

    def install(self) -> None:
        physical_keys = Gtk.EventControllerKey.new()
        physical_keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        physical_keys.connect("key-pressed", self._track_key_press)
        physical_keys.connect("key-released", self._track_key_release)
        self._dependencies.window.add_controller(physical_keys)

        key_controller = Gtk.EventControllerKey.new()
        key_controller.connect("modifiers", self._on_modifiers_changed)
        key_controller.connect("key-pressed", self.on_global_key_press)
        key_controller.connect("key-released", self.on_global_key_release)
        self._dependencies.host.add_controller(key_controller)

        scroll_controller = Gtk.EventControllerScroll.new(
            flags=Gtk.EventControllerScrollFlags.BOTH_AXES
        )
        scroll_controller.connect("scroll-begin", self.on_window_mouse_scroll)
        scroll_controller.connect("scroll", self.on_window_mouse_scroll)
        scroll_controller.connect("scroll-end", self.on_window_mouse_scroll)
        self._dependencies.host.add_controller(scroll_controller)

        click_controller = Gtk.EventControllerLegacy()
        click_controller.connect("event", self.on_window_mouse_event)
        self._dependencies.host.add_controller(click_controller)

        click_edit_controller = Gtk.GestureClick()
        click_edit_controller.set_button(0)
        click_edit_controller.connect("pressed", self.on_window_mouse_pressed)
        click_edit_controller.connect("released", self.on_window_mouse_released)
        self._dependencies.host.add_controller(click_edit_controller)

        motion_controller = Gtk.EventControllerMotion.new()
        motion_controller.connect("motion", self.on_window_mouse_motion)
        self._dependencies.host.add_controller(motion_controller)

        zoom_controller = Gtk.GestureZoom()
        zoom_controller.connect(
            "begin", partial(self.on_window_mouse_zoom, status="begin")
        )
        zoom_controller.connect(
            "scale-changed",
            partial(self.on_window_mouse_zoom, status="scale-changed"),
        )
        zoom_controller.connect("end", partial(self.on_window_mouse_zoom, status="end"))
        zoom_controller.connect("cancel", partial(self.on_window_mouse_zoom, status="cancel"))
        self._dependencies.host.add_controller(zoom_controller)

        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: self._dependencies.cancel_zoom())
        self._dependencies.host.add_controller(focus)

    def _track_key_press(self, _controller, _keyval, keycode, _state):
        deps = self._dependencies
        guest = deps.native_keyboard
        if keycode not in self._key_owners:
            if deps.input_available():
                self._key_owners[keycode] = deps.host
            elif guest is not None and deps.window.get_focus() is guest:
                self._key_owners[keycode] = guest
            else:
                self._key_owners[keycode] = None
        elif guest is not None and deps.window.get_focus() is guest:
            # Never turn an auto-repeat from the canvas into a native DOWN.
            return self._key_owners[keycode] is not guest
        return False

    def _track_key_release(self, controller, _keyval, keycode, _state):
        # GTK can consume the release in capture after a suppressed repeat.
        # End physical ownership here, even when the canvas never sees UP.
        owner = self._key_owners.pop(keycode, None)
        if owner is not None and owner is self._dependencies.native_keyboard:
            if self._dependencies.window.get_focus() is not owner:
                controller.forward(owner)

    def _on_modifiers_changed(self, controller, state):
        # A mouse wheel has no physical gesture-end event. Keep its contacts
        # alive across slow detents and direction changes until Ctrl is released.
        if not state & Gdk.ModifierType.CONTROL_MASK:
            self._dependencies.finish_wheel_zoom()
        return False

    def on_window_mouse_event(self, controller, event):
        if (
            self._dependencies.get_current_mode() != ModeController.MAPPING_MODE
            or not self._dependencies.input_available()
        ):
            return False

        input_event = self._dependencies.input_event_factory.create_mouse_button_event(
            controller,
            controller.get_current_event(),
        )
        if input_event is None or input_event.button is None:
            return False

        button = input_event.button
        if input_event.event_type == InputEventType.MOUSE_PRESS:
            if input_event.buttons & ~(self._buttons | input_event.action_button):
                return True
            # Track raw button IDs even if the button has no Android mask.
            # Each supported button occupies a distinct bit, so motion
            # events can reuse the current mask without scanning the mapping.
            self._routed_buttons[button] = input_event.action_button
            self._buttons |= input_event.action_button
        elif button in self._routed_buttons:
            self._buttons &= ~self._routed_buttons.pop(button)
        else:
            return True
        input_event.buttons = self._buttons
        return bool(self._dependencies.event_handler_chain.process_event(input_event))

    def on_window_mouse_pressed(self, controller, n_press, x, y):
        if self._dependencies.get_current_mode() == ModeController.MAPPING_MODE:
            return False

        button = controller.get_current_button()
        if button == Gdk.BUTTON_SECONDARY:
            widget_at_position = self._dependencies.workspace_manager.get_widget_at_position(
                x, y
            )
            if not widget_at_position:
                self._dependencies.show_widget_creation_menu(x, y)
                return None

            local_x, local_y = self._dependencies.workspace_manager.global_to_local_coords(
                widget_at_position,
                x,
                y,
            )
            capabilities.notify_right_click(widget_at_position, local_x, local_y)
            return None

        if button == Gdk.BUTTON_PRIMARY:
            self._dependencies.workspace_manager.handle_primary_press(n_press, x, y)

    def on_window_mouse_motion(self, controller, x, y):
        if self._dependencies.get_current_mode() == ModeController.MAPPING_MODE:
            if not self._dependencies.input_available():
                return False
            input_event = self._dependencies.input_event_factory.create_mouse_motion_event(
                controller,
                x,
                y,
            )
            if input_event is None or input_event.buttons & ~self._buttons:
                return False
            input_event.buttons = self._buttons

            self._dependencies.event_bus.emit(
                Event(EventType.MOUSE_MOTION, self._dependencies.host, input_event)
            )
            self._dependencies.event_handler_chain.process_event(input_event)
            return True

        self._dependencies.workspace_manager.handle_pointer_motion(x, y)

    def on_window_mouse_scroll(
        self,
        controller: Gtk.EventControllerScroll,
        dx: float | None = None,
        dy: float | None = None,
    ):
        if (
            self._dependencies.get_current_mode() == ModeController.MAPPING_MODE
            and self._dependencies.input_available()
        ):
            input_event = self._dependencies.input_event_factory.create_scroll_event(
                controller,
                dx,
                dy,
            )
            consumed = self._dependencies.event_handler_chain.process_event(input_event)
            if dx is not None and dy is not None:
                return bool(consumed)

    def on_window_mouse_zoom(self, controller, zoom, status: str):
        if (
            self._dependencies.get_current_mode() != ModeController.MAPPING_MODE
            or not self._dependencies.input_available()
        ):
            return
        input_event = self._dependencies.input_event_factory.create_zoom_event(
            controller,
            zoom,
            status,
        )
        self._dependencies.event_handler_chain.process_event(input_event)

    def on_window_mouse_released(self, controller, n_press, x, y):
        if self._dependencies.get_current_mode() == ModeController.MAPPING_MODE:
            return False
        if controller.get_current_button() == Gdk.BUTTON_PRIMARY:
            self._dependencies.workspace_manager.handle_pointer_release(x, y)

    def on_global_key_press(self, controller, keyval, keycode, state):
        current_mode = self._dependencies.get_current_mode()
        if self._dependencies.mode_controller.is_mode_switch_key(keyval):
            # Defer the mode toggle to F1 release so F1+digit profile
            # switching can be detected while F1 is held.
            self._f1_pressed = True
            return True

        if self._f1_pressed and keyval in self._digit_keyvals:
            self._f1_digit_used = True
            self._dependencies.switch_to_profile(self._digit_keyvals[keyval])
            return True

        if self._is_mapping_transparency_toggle_key(keyval):
            self._dependencies.toggle_widget_transparency()
            return True

        if current_mode == ModeController.MAPPING_MODE and self._dependencies.input_available():
            deps = self._dependencies
            owner = self._key_owners.get(keycode)
            if deps.native_keyboard is not None and owner is deps.native_keyboard:
                # The original press went to Casilda. Keep auto-repeat on
                # that route even across an IME or mapping change.
                controller.forward(owner)
                return True
            if owner is not deps.host:
                return True
            self._routed_keys.add(keycode)
            input_event = self._dependencies.input_event_factory.create_key_event(
                InputEventType.KEY_PRESS,
                controller,
                keyval,
                keycode,
                state,
            )
            if input_event is not None:
                handled = self._dependencies.event_handler_chain.process_event(input_event)
                if handled:
                    return True
            if deps.native_keyboard is not None and deps.native_passthrough():
                # Keep focus on the canvas for desktop IME and shortcuts.
                # The window capture controller forwards the matching UP,
                # including when a dialog takes focus before release.
                self._key_owners[keycode] = deps.native_keyboard
                controller.forward(deps.native_keyboard)
                return True

        if keyval == Gdk.KEY_Escape:
            if current_mode == ModeController.EDIT_MODE:
                self._dependencies.clear_selections()
            return True

        if current_mode == ModeController.EDIT_MODE and keyval == Gdk.KEY_Delete:
            self._dependencies.workspace_manager.delete_selected_widgets()
            return True

        return False

    def on_global_key_release(self, controller, keyval, keycode, state):
        if self._dependencies.mode_controller.is_mode_switch_key(keyval):
            if not self._f1_digit_used:
                current_mode = self._dependencies.get_current_mode()
                self._dependencies.switch_mode(
                    self._dependencies.mode_controller.toggle(current_mode)
                )
            self._f1_pressed = False
            self._f1_digit_used = False
            return True

        if keycode not in self._routed_keys:
            return True
        self._routed_keys.remove(keycode)
        if keyval in (Gdk.KEY_Control_L, Gdk.KEY_Control_R):
            self._dependencies.finish_wheel_zoom()
        if (
            self._dependencies.get_current_mode() != ModeController.MAPPING_MODE
            or not self._dependencies.input_available()
        ):
            return False

        if self._is_mapping_transparency_toggle_key(keyval):
            return True

        input_event = self._dependencies.input_event_factory.create_key_event(
            InputEventType.KEY_RELEASE,
            controller,
            keyval,
            keycode,
            state,
        )
        if input_event is not None:
            handled = self._dependencies.event_handler_chain.process_event(input_event)
            if handled:
                return True

        return False

    def _is_mapping_transparency_toggle_key(self, keyval: int) -> bool:
        return (
            self._dependencies.get_current_mode() == ModeController.MAPPING_MODE
            and keyval == Gdk.KEY_F12
        )
