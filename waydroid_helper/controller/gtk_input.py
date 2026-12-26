#!/usr/bin/env python3
"""GTK input adapter for the controller backend."""

from __future__ import annotations

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Graphene, Gtk

from waydroid_helper.controller.android.input import (
    AMotionEventAction as Motion,
    AMetaState,
    AMotionEventButtons,
)
from waydroid_helper.controller.core.key_system import Key, KeyRegistry

_TOUCH_ACTIONS = {
    Gdk.EventType.TOUCH_BEGIN: Motion.DOWN,
    Gdk.EventType.TOUCH_UPDATE: Motion.MOVE,
    Gdk.EventType.TOUCH_END: Motion.UP,
    Gdk.EventType.TOUCH_CANCEL: Motion.CANCEL,
}


class GdkKeySymbolResolver:
    """Resolve GDK key symbols behind the core KeyRegistry abstraction."""

    def name_from_code(self, code: int) -> str | None:
        return Gdk.keyval_name(code)

    def code_from_name(self, name: str) -> int | None:
        keyval = Gdk.keyval_from_name(name)
        if keyval == Gdk.KEY_VoidSymbol:
            return None
        return int(keyval)


class GtkInput:
    """Translate only the GTK values a route needs."""

    def __init__(self, widget: Gtk.Widget, surface_to_widget: bool = False):
        self._surface_to_widget = surface_to_widget
        self._widget = widget

    def create_touch_event(
        self, event: Gdk.TouchEvent
    ) -> tuple[Gdk.EventSequence, Motion, tuple[int, int] | None]:
        action = _TOUCH_ACTIONS[event.get_event_type()]
        position = None if action == Motion.CANCEL else self.event_position(event)
        return event.get_event_sequence(), action, position

    def event_position(self, event: Gdk.Event | None) -> tuple[int, int] | None:
        if event is None:
            return None
        ok, x, y = event.get_position()
        if not ok and isinstance(event, Gdk.ScrollEvent):
            # Scroll events can arrive without coordinates. The first notch
            # after a profile change may also precede any pointer motion.
            # Query the seat pointer. A physical wheel device has no cursor.
            surface, seat = event.get_surface(), event.get_seat()
            pointer = seat.get_pointer() if seat else None
            if surface is not None and pointer is not None:
                ok, x, y, _state = surface.get_device_position(pointer)
        if not ok:
            return None

        if self._surface_to_widget:
            # GDK events expose surface coordinates, unlike GTK controller signals.
            # Convert through the native widget so CSD shadows, the header and
            # the viewport transform are all accounted for by GTK itself.
            native = self._widget.get_native()
            if not isinstance(native, Gtk.Widget):
                return None
            dx, dy = native.get_surface_transform()
            ok, point = native.compute_point(self._widget, Graphene.Point().init(x - dx, y - dy))
            if not ok:
                return None
            x, y = point.x, point.y

        return int(x), int(y)


def keyboard_key(widget: Gtk.Widget, registry: KeyRegistry, keyval: int, keycode: int) -> Key:
    # Use the first layout's unshifted symbol, even when a modifier changes
    # the delivered keyval (e.g. Shift+1). Keep actual modifier sides.
    if keyval not in _MODIFIER_KEYS:
        success, physical, *_ = widget.get_display().translate_key(keycode, Gdk.ModifierType(0), 0)
        if success:
            keyval = Gdk.keyval_to_upper(physical)
    return registry.create_from_keyval(keyval)


def wheel_key(registry: KeyRegistry, dx: float, dy: float) -> Key | None:
    if not (dx or dy):
        return None
    if abs(dx) > abs(dy):
        name = "Wheel_Right" if dx > 0 else "Wheel_Left"
    else:
        name = "Wheel_Down" if dy > 0 else "Wheel_Up"
    return registry.get_by_name(name)


def android_modifiers(state: int) -> int:
    meta = 0
    if state & Gdk.ModifierType.SHIFT_MASK:
        meta |= AMetaState.SHIFT_ON
    if state & Gdk.ModifierType.ALT_MASK:
        meta |= AMetaState.ALT_ON
    if state & (Gdk.ModifierType.META_MASK | Gdk.ModifierType.SUPER_MASK):
        meta |= AMetaState.META_ON
    if state & Gdk.ModifierType.CONTROL_MASK:
        meta |= AMetaState.CTRL_ON
    return meta


def android_buttons(state: int) -> int:
    buttons = 0
    if state & Gdk.ModifierType.BUTTON1_MASK:
        buttons |= AMotionEventButtons.PRIMARY
    if state & Gdk.ModifierType.BUTTON2_MASK:
        buttons |= AMotionEventButtons.TERTIARY
    if state & Gdk.ModifierType.BUTTON3_MASK:
        buttons |= AMotionEventButtons.SECONDARY
    if state & Gdk.ModifierType.BUTTON4_MASK:
        buttons |= AMotionEventButtons.BACK
    if state & Gdk.ModifierType.BUTTON5_MASK:
        buttons |= AMotionEventButtons.FORWARD
    return int(buttons)


_BUTTONS = {
    Gdk.BUTTON_PRIMARY: AMotionEventButtons.PRIMARY,
    Gdk.BUTTON_MIDDLE: AMotionEventButtons.TERTIARY,
    Gdk.BUTTON_SECONDARY: AMotionEventButtons.SECONDARY,
    8: AMotionEventButtons.BACK,
    9: AMotionEventButtons.FORWARD,
}


def android_button(button: int) -> int:
    return int(_BUTTONS.get(button, 0))


_MODIFIER_KEYS = {
    Gdk.KEY_Control_L,
    Gdk.KEY_Control_R,
    Gdk.KEY_Alt_L,
    Gdk.KEY_Alt_R,
    Gdk.KEY_Shift_L,
    Gdk.KEY_Shift_R,
    Gdk.KEY_Super_L,
    Gdk.KEY_Super_R,
    Gdk.KEY_Meta_L,
    Gdk.KEY_Meta_R,
    Gdk.KEY_Hyper_L,
    Gdk.KEY_Hyper_R,
}
