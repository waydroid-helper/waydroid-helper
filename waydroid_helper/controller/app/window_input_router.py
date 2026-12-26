"""GTK input routes shared by the overlay and the embedded emulator."""

from __future__ import annotations

from enum import Enum, auto
from functools import partial
from typing import TYPE_CHECKING

from gi.repository import Gdk, Gtk

from waydroid_helper.controller.android import AKeyCode
from waydroid_helper.controller.gtk_input import (
    android_button,
    android_buttons,
    android_modifiers,
    keyboard_key,
    wheel_key,
)

if TYPE_CHECKING:
    from waydroid_helper.controller.app.window import MappingWindow


class Route(Enum):
    MAPPED = auto()
    INJECTED = auto()
    NATIVE = auto()
    CONSUMED = auto()


class WindowInputRouter:
    """The first DOWN owns all repeats and the matching UP."""

    def __init__(self, window: MappingWindow, native_keyboard: Gtk.Widget | None):
        self.window = window
        self.host = window.input_surface
        self.guest = native_keyboard
        self.mapper = window.key_mapping_manager
        self.keyboard = window.keyboard
        self.mouse = window.mouse
        self._keys: dict[tuple[int, int], tuple[Route, int]] = {}
        self._buttons: dict[tuple[int, int], Route] = {}
        self._button_mask = 0

    @property
    def native_drag(self) -> bool:
        return Route.NATIVE in self._buttons.values()

    def _native_pointer(self, button: int = 0) -> bool:
        # Android cancels an injected touch stream when the Wayland mouse
        # takes over, even on hover. Keep scroll and drag in the same stream.
        if not self.window.native_passthrough or self.window.server.has_touches:
            return False
        # A drag can begin before a mapped finger (e.g. drag, then press W).
        # Choose its device at DOWN so the two contacts can coexist.
        return button != Gdk.BUTTON_PRIMARY or self.window.ime_visible or not self.mapper.has_bindings

    def suspend_input(self, *, reset_device: bool) -> None:
        # Casilda still needs UP for presses already delivered to it. The
        # Android IME only cancels mappings, leaving injected presses intact.
        for source, (route, symbol) in self._keys.items():
            if route == Route.MAPPED or (reset_device and route == Route.INJECTED):
                self._keys[source] = Route.CONSUMED, symbol
        for source, route in self._buttons.items():
            if route == Route.MAPPED or (reset_device and route == Route.INJECTED):
                self._buttons[source] = Route.CONSUMED

    def forget_buttons(self):
        self._buttons.clear()
        self._button_mask = 0

    def forget_input(self):
        self._keys.clear()
        self.forget_buttons()

    def install(self) -> None:
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._capture_press)
        keys.connect("key-released", self._release)
        keys.connect("modifiers", self._modifiers_changed)
        self.window.add_controller(keys)

        # Leave focus handling and text entry to GTK before taking unclaimed
        # keyboard input on the mapping surface.
        canvas_keys = Gtk.EventControllerKey()
        canvas_keys.connect("key-pressed", self._canvas_press)
        self.host.add_controller(canvas_keys)

        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect("scroll", self.on_window_mouse_scroll)
        self.host.add_controller(scroll)

        buttons = Gtk.EventControllerLegacy()
        buttons.connect("event", self.on_window_mouse_event)
        self.host.add_controller(buttons)

        edit = Gtk.GestureClick(button=0)
        edit.connect("pressed", self._edit_press)
        edit.connect("released", self._edit_release)
        self.host.add_controller(edit)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self.on_window_mouse_motion)
        self.host.add_controller(motion)

        zoom = Gtk.GestureZoom()
        for status in ("begin", "scale-changed", "end", "cancel"):
            zoom.connect(status, partial(self.on_window_mouse_zoom, status=status))
        self.host.add_controller(zoom)

        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: self.mouse.finish_zoom(cancel=True))
        self.host.add_controller(focus)

    def _mapping(self):
        return (
            self.window.current_mode == self.window.MAPPING_MODE
            and not self.window._is_closing
            and self.window.server.input_available()
        )

    @staticmethod
    def _source(controller, code):
        # GDK exposes the seat's keyboard or pointer. Negative codes identify
        # mouse buttons. Only plain values cross into the mapping core.
        return hash(controller.get_current_event_device()), code

    def _capture_press(self, controller, keyval, keycode, state):
        source = self._source(controller, keycode)
        guest_focus = self.guest is not None and self.window.get_focus() is self.guest
        if source in self._keys:
            route, _ = self._keys[source]
            if route == Route.NATIVE:
                if guest_focus:
                    return False
                controller.forward(self.guest)
            elif route == Route.INJECTED:
                self.keyboard.repeat(source, android_modifiers(state))
            return True

        if self.window.settings_popover_presenter.modal_active:
            return False
        if self.window.handle_shortcut(keyval, keycode, state):
            self._keys[source] = Route.CONSUMED, keyval
            return True
        if guest_focus:
            self._keys[source] = Route.NATIVE, keyval
        return False

    def _canvas_press(self, controller, keyval, keycode, state):
        window = self.window
        if window.settings_popover_presenter.modal_active:
            return False
        if window.current_mode == window.EDIT_MODE:
            if keyval == Gdk.KEY_Escape:
                window.clear_all_selections()
                return True
            if keyval == Gdk.KEY_Delete:
                window.workspace_manager.delete_selected_widgets()
                return True
            return False

        source = self._source(controller, keycode)
        if not self._mapping():
            self._keys[source] = Route.CONSUMED, keyval
            return True
        # The canvas IM context gets first refusal for composition and
        # candidate selection. An unhandled Escape dismisses the Android IME.
        if window.ime_visible and keyval == Gdk.KEY_Escape:
            self._keys[source] = Route.CONSUMED, keyval
            self.keyboard.tap(AKeyCode.AKEYCODE_BACK)
            return True
        key = keyboard_key(self.host, window.key_registry, keyval, keycode)
        if not window.ime_visible and self.mapper.press(key, source):
            self._keys[source] = Route.MAPPED, keyval
        elif window.native_passthrough:
            self._keys[source] = Route.NATIVE, keyval
            controller.forward(self.guest)
        else:
            self._keys[source] = Route.INJECTED, keyval
            codepoint = Gdk.keyval_to_unicode(keyval)
            self.keyboard.press(
                source,
                Gdk.keyval_name(keyval),
                Gdk.keyval_name(key.keyval),
                chr(codepoint) if codepoint else None,
                android_modifiers(state),
            )
        return True

    def _release(self, controller, _keyval, keycode, state):
        source = self._source(controller, keycode)
        self.window.shortcut_released(keycode)
        pressed = self._keys.pop(source, None)
        if pressed is None:
            return
        route, symbol = pressed
        if symbol in (Gdk.KEY_Control_L, Gdk.KEY_Control_R) and not any(
            val in (Gdk.KEY_Control_L, Gdk.KEY_Control_R) for _, val in self._keys.values()
        ):
            self.mouse.finish_wheel_zoom()
        self.mapper.release(source)
        if route == Route.INJECTED:
            self.keyboard.release(source, android_modifiers(state))
        elif route == Route.NATIVE and self.window.get_focus() is not self.guest:
            controller.forward(self.guest)

    def _modifiers_changed(self, controller, state):
        if not state & Gdk.ModifierType.CONTROL_MASK:
            self.mouse.finish_wheel_zoom()
        return False

    def on_window_mouse_event(self, controller, _event):
        event = controller.get_current_event()
        if event is None:
            return False
        kind = event.get_event_type()
        if kind not in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
            return False
        button = event.get_button()
        source = self._source(controller, -button)
        mask = android_button(button)
        if kind == Gdk.EventType.BUTTON_RELEASE:
            route = self._buttons.pop(source, None)
            if route is None:
                return self._mapping()
            self._button_mask &= ~mask
            self.mapper.release(source)
            if route == Route.INJECTED:
                self.mouse.button(mask, False, self.window.gtk_input.event_position(event))
            return route != Route.NATIVE

        if not self._mapping():
            return False
        if android_buttons(event.get_modifier_state()) & ~(self._button_mask | mask):
            return True  # The drag started outside this surface.
        pos = self.window.gtk_input.event_position(event)
        if pos is None:
            return False
        self._button_mask |= mask
        key = self.window.key_registry.create_mouse_key(button)
        if not self.window.ime_visible and self.mapper.press(key, source, position=pos):
            route = Route.MAPPED
        elif self.window.pointer.captured:
            route = Route.CONSUMED
        elif self._native_pointer(button):
            route = Route.NATIVE
        else:
            route = Route.INJECTED
            self.mouse.button(mask, True, pos)
        self._buttons[source] = route
        return route != Route.NATIVE

    def on_window_mouse_motion(self, controller, x, y) -> bool:
        if self.window.settings_popover_presenter.modal_active:
            return False
        if self.window.current_mode == self.window.EDIT_MODE:
            self.window.workspace_manager.handle_pointer_motion(x, y)
            return False
        if not self._mapping():
            return False
        if self.window.pointer.captured:
            return True
        if android_buttons(controller.get_current_event_state()) & ~self._button_mask:
            return not self._native_pointer()
        position = int(x), int(y)
        self.mouse.remember_position(*position)
        self.mapper.motion(position)
        if self._native_pointer():
            return False
        self.mouse.motion(self._button_mask)
        return True

    def on_window_mouse_scroll(self, controller, dx, dy):
        if not self._mapping():
            return False
        pos = self.window.gtk_input.event_position(controller.get_current_event())
        surface = controller.get_unit() == Gdk.ScrollUnit.SURFACE
        if not surface and not self.window.ime_visible:
            key = wheel_key(self.window.key_registry, dx, dy)
            if key and self.mapper.pulse(key, position=pos):
                return True
        if self.window.pointer.captured:
            return True
        ctrl = bool(controller.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK)
        if not ctrl and self._native_pointer():
            return False
        return self.mouse.scroll(dx, dy, pos, ctrl=ctrl, surface=surface)

    def on_window_mouse_zoom(self, controller, zoom, status):
        if self._mapping() and not self.window.pointer.captured:
            pos = self.window.gtk_input.event_position(controller.get_current_event())
            self.mouse.zoom(status, zoom, pos)

    def _edit_press(self, controller, n_press, x, y):
        if (
            self.window.current_mode != self.window.EDIT_MODE
            or self.window.settings_popover_presenter.modal_active
        ):
            return
        button = controller.get_current_button()
        workspace = self.window.workspace_manager
        if button == Gdk.BUTTON_SECONDARY:
            if workspace.get_widget_at_position(x, y) is None:
                self.window.menu_manager.show_widget_creation_menu(x, y)
        elif button == Gdk.BUTTON_PRIMARY:
            workspace.handle_primary_press(n_press, x, y)

    def _edit_release(self, controller, n_press, x, y):
        if (
            self.window.current_mode == self.window.EDIT_MODE
            and not self.window.settings_popover_presenter.modal_active
            and controller.get_current_button() == Gdk.BUTTON_PRIMARY
        ):
            self.window.workspace_manager.handle_pointer_release(x, y)
