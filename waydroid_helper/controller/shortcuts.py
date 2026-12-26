"""Window commands, shared by the shortcut editor and input routing."""

from __future__ import annotations

from enum import Enum
from gettext import gettext as _

from gi.repository import Gdk, Gio, GLib, GObject

from waydroid_helper.controller.core.key_system import KeyRegistry, KeyType
from waydroid_helper.controller.gtk_input import GdkKeySymbolResolver, keyboard_key
from waydroid_helper.util import connect_weakly


class Shortcut(Enum):
    EDIT = _("Edit controls"), ("F1",)
    HINTS = _("Show control hints"), ("F12",)
    SCREENSHOT = _("Screenshot"), ("F9",)
    FULLSCREEN = _("Fullscreen"), ("F11",)
    PREVIOUS = _("Previous profile"), ("Ctrl", "[")
    NEXT = _("Next profile"), ("Ctrl", "]")
    VOLUME = _("Volume"), ("Ctrl", "0")
    MINI = _("Mini mode"), ("Alt", "G")

    def __init__(self, title: str, default: tuple[str, ...]):
        self.title = title
        self.default = default


OVERLAY_SHORTCUTS = (Shortcut.EDIT, Shortcut.HINTS)
XTMAPPER_SHORTCUTS = (Shortcut.EDIT, Shortcut.FULLSCREEN)
_MODIFIERS = (
    (Gdk.ModifierType.CONTROL_MASK, "Ctrl"),
    (Gdk.ModifierType.ALT_MASK, "Alt"),
    (Gdk.ModifierType.SHIFT_MASK, "Shift"),
    (Gdk.ModifierType.SUPER_MASK, "Super"),
)


class WindowShortcuts(GObject.Object):
    """Only overrides are persisted. Every consumer sees the same current bindings."""

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_LAST, None, ())}
    SETTING = "mapper-window-shortcuts"

    def __init__(self, settings: Gio.Settings, *, embedded: bool):
        super().__init__()
        self.settings = settings
        self.actions = tuple(Shortcut) if embedded else OVERLAY_SHORTCUTS
        self.registry = KeyRegistry(GdkKeySymbolResolver())
        connect_weakly(settings, f"changed::{self.SETTING}", self._reload)
        self._reload()

    def _reload(self, *_args):
        overrides = self.settings.get_value(self.SETTING).unpack()
        self.bindings = {
            action: tuple(overrides.get(action.name, action.default)) for action in self.actions
        }
        self._index = {keys: action for action, keys in self.bindings.items()}
        self.emit("changed")

    def label(self, action: Shortcut) -> str:
        return "+".join(self.bindings[action])

    def caption(self, action: Shortcut, title: str | None = None) -> str:
        return f"{title or action.title} ({self.label(action)})"

    def message(self, action: Shortcut) -> str:
        return _("%(keys)s is already used by “%(action)s”") % {
            "keys": self.label(action), "action": action.title,
        }

    def assign(self, action: Shortcut, keys: tuple[str, ...]) -> None:
        owner = self._index.get(keys)
        if owner is not None and owner != action:
            raise ValueError(self.message(owner))
        overrides = self.settings.get_value(self.SETTING).unpack()
        if keys == action.default:
            overrides.pop(action.name, None)
        else:
            overrides[action.name] = keys
        self.settings.set_value(self.SETTING, GLib.Variant("a{sas}", overrides))

    def reset(self) -> None:
        self.settings.reset(self.SETTING)

    def keys_for_event(self, widget, keyval, keycode, state) -> tuple[str, ...]:
        key = keyboard_key(widget, self.registry, keyval, keycode)
        if key.key_type == KeyType.MODIFIER:
            return ()
        return (*(name for mask, name in _MODIFIERS if state & mask), key.name)

    def match(self, widget, keyval, keycode, state) -> Shortcut | None:
        keys = self.keys_for_event(widget, keyval, keycode, state)
        # A more specific command wins. Single keys still work while the
        # player is holding a modifier for movement or aiming.
        return self._index.get(keys) or self._index.get(keys[-1:])

    def conflict(self, names: tuple[str, ...]) -> str | None:
        command = self._index.get(names)
        if command is None:
            # A reserved single key cannot reach a control as a prefix either.
            command = next((self._index[(k,)] for k in names if (k,) in self._index), None)
        return self.message(command) if command else None
