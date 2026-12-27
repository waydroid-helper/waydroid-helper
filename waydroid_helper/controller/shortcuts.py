"""Window commands, shared by the shortcut editor and input routing."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from gettext import gettext as _
from typing import TYPE_CHECKING

import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, GObject

from waydroid_helper.controller.core.key_system import KeyRegistry, KeyType
from waydroid_helper.controller.gtk_input import GdkKeySymbolResolver, keyboard_key
from waydroid_helper.util import connect_weakly

if TYPE_CHECKING:
    from waydroid_helper.controller.bindings import BindingRows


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


@dataclass(frozen=True)
class ProfileShortcut:
    ident: str
    name: str

    @property
    def title(self) -> str:
        return _("Switch to %s") % self.name


ShortcutAction = Shortcut | ProfileShortcut


OVERLAY_SHORTCUTS = (Shortcut.EDIT, Shortcut.HINTS)
XTMAPPER_SHORTCUTS = (Shortcut.EDIT, Shortcut.FULLSCREEN)
_MODIFIERS = (
    (Gdk.ModifierType.CONTROL_MASK, "Ctrl"),
    (Gdk.ModifierType.ALT_MASK, "Alt"),
    (Gdk.ModifierType.SHIFT_MASK, "Shift"),
    (Gdk.ModifierType.SUPER_MASK, "Super"),
)


class WindowShortcuts(GObject.Object):
    """Index window commands and the foreground app's profile shortcuts together."""

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_LAST, None, ())}
    SETTING = "mapper-window-shortcuts"

    def __init__(self, settings: Gio.Settings, *, embedded: bool):
        super().__init__()
        self.settings = settings
        self.actions = tuple(Shortcut) if embedded else OVERLAY_SHORTCUTS
        self._profiles: dict[ProfileShortcut, tuple[str, ...]] = {}
        self.registry = KeyRegistry(GdkKeySymbolResolver())
        connect_weakly(settings, f"changed::{self.SETTING}", self._reload)
        self._reload()

    def _reload(self, *_args):
        overrides = self.settings.get_value(self.SETTING).unpack()
        # Window commands also apply outside this app. Keep them available
        # if their defaults were restored while a different app was open.
        self.bindings: dict[ShortcutAction, tuple[str, ...]] = dict(self._profiles)
        for action in self.actions:
            self.bindings[action] = tuple(overrides.get(action.name, action.default))
        self._index = {keys: action for action, keys in self.bindings.items()}
        self.emit("changed")

    def set_profiles(self, profiles: dict[ProfileShortcut, tuple[str, ...]]) -> None:
        if profiles != self._profiles:
            self._profiles = profiles
            self._reload()

    def label(self, action: ShortcutAction) -> str:
        return "+".join(self.bindings.get(action, ()))

    def caption(self, action: Shortcut, title: str | None = None) -> str:
        return f"{title or action.title} ({self.label(action)})"

    def message(self, action: ShortcutAction) -> str:
        return _("%(keys)s is already used by “%(action)s”") % {
            "keys": self.label(action), "action": action.title,
        }

    def assignment_conflict(self, action: ShortcutAction, keys: tuple[str, ...]) -> str | None:
        owner = self._index.get(keys)
        return self.message(owner) if owner is not None and owner != action else None

    def assign(self, action: Shortcut, keys: tuple[str, ...]) -> None:
        if reason := self.assignment_conflict(action, keys):
            raise ValueError(reason)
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

    def match(self, widget, keyval, keycode, state) -> ShortcutAction | None:
        keys = self.keys_for_event(widget, keyval, keycode, state)
        # A more specific command wins. Single keys still work while the
        # player is holding a modifier for movement or aiming.
        return self._index.get(keys) or self._index.get(keys[-1:])

    @staticmethod
    def _reserved_keys(names: tuple[str, ...], unordered: bool):
        # A reserved single key cannot reach a control as a prefix either.
        yield names
        if unordered:
            yield names[::-1]
        if len(names) > 1:
            for key in names:
                yield (key,)

    def conflict(self, names: tuple[str, ...], *, unordered: bool = False) -> str | None:
        for keys in self._reserved_keys(names, unordered):
            if command := self._index.get(keys):
                return self.message(command)
        return None

    def used_by_control(self, keys: tuple[str, ...], controls: list[BindingRows]) -> bool:
        return any(
            keys in self._reserved_keys(tuple(key.logical.name for key in combo), combo.unordered)
            for rows in controls for combos in rows.values() for combo in combos
        )
