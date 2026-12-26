#!/usr/bin/env python3
"""Source-neutral key model and registry."""

from dataclasses import dataclass
from enum import Enum
from gettext import pgettext
from typing import Protocol


_ARROW_GLYPHS = {"Up": "↑", "Down": "↓", "Left": "←", "Right": "→"}
_MOUSE_BUTTONS = {
    "Mouse_Left": pgettext("Mouse button keycap", "LMB"),
    "Mouse_Right": pgettext("Mouse button keycap", "RMB"),
    "Mouse_Middle": pgettext("Mouse button keycap", "MMB"),
    "Mouse_Back": pgettext("Mouse button keycap", "Back"),
    "Mouse_Forward": pgettext("Mouse button keycap", "Fwd"),
}


class KeyType(Enum):
    """按键类型枚举"""

    MODIFIER = "modifier"  # 修饰键：Ctrl, Alt, Shift等
    FUNCTION = "function"  # 功能键：F1-F12, Enter, Escape等
    CHARACTER = "character"  # 字符键：A-Z, 0-9等
    SPECIAL = "special"  # 特殊键：Space, Tab等
    MOUSE = "mouse"  # 鼠标按键：左键、右键、中键等


@dataclass(frozen=True)
class Key:
    """按键数据类 - 不可变、可哈希"""

    name: str  # 显示名称，如 "Ctrl", "A", "F1"
    keyval: int  # Source-neutral code; GTK adapters currently use keysyms.
    key_type: KeyType  # 按键类型

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return f"Key({self.name})"

    @property
    def logical(self) -> "Key":
        """New keyboard bindings share the two physical sides of a modifier."""
        return _MODIFIER_SIDES.get(self.name, self)

    @property
    def is_wheel(self) -> bool:
        return self.name.startswith("Wheel_")

    @property
    def keycap(self) -> str:
        if self.key_type == KeyType.MODIFIER:
            return self.name.removesuffix("_L").removesuffix("_R")
        if self.name.startswith("Pad_"):
            return self.name.removeprefix("Pad_").replace("_", " ")
        if self.is_wheel:
            direction = self.name.removeprefix("Wheel_")
            return pgettext("Mouse wheel keycap", "Wheel") + _ARROW_GLYPHS.get(direction, direction)
        return _MOUSE_BUTTONS.get(self.name, self.name)


_MODIFIERS = {
    name: Key(name, code, KeyType.MODIFIER)
    for name, code in (("Ctrl", 0xFFE3), ("Shift", 0xFFE1), ("Alt", 0xFFE9))
}
_MODIFIER_SIDES = {
    f"{name}_{side}": key for name, key in _MODIFIERS.items() for side in ("L", "R")
}


class KeySymbolResolver(Protocol):
    """Optional adapter for source-specific key symbol lookup."""

    def name_from_code(self, code: int) -> str | None:
        ...

    def code_from_name(self, name: str) -> int | None:
        ...


STANDARD_KEY_SYMBOLS: dict[str, int] = {
    "Ctrl_L": 0xFFE3,
    "Ctrl_R": 0xFFE4,
    "Alt_L": 0xFFE9,
    "Alt_R": 0xFFEA,
    "Shift_L": 0xFFE1,
    "Shift_R": 0xFFE2,
    "Super_L": 0xFFEB,
    "Super_R": 0xFFEC,
    "Enter": 0xFF0D,
    "Escape": 0xFF1B,
    "Backspace": 0xFF08,
    "Delete": 0xFFFF,
    "Tab": 0xFF09,
    "Home": 0xFF50,
    "End": 0xFF57,
    "PageUp": 0xFF55,
    "PageDown": 0xFF56,
    "Insert": 0xFF63,
    "Left": 0xFF51,
    "Right": 0xFF53,
    "Up": 0xFF52,
    "Down": 0xFF54,
    "Space": 0x20,
}


class KeyRegistry:
    """按键注册表 - 管理所有标准按键"""

    def __init__(self, symbol_resolver: KeySymbolResolver | None = None):
        self._symbol_resolver = symbol_resolver
        self.keycap_labels: dict[str, str] = {}
        self._keys: dict[int, Key] = {}  # keyval -> Key
        self._names: dict[str, Key] = {}  # name -> Key
        self._init_standard_keys()

    def _init_standard_keys(self):
        """初始化标准按键"""
        self._names.update(_MODIFIERS)
        self.register_symbol_key("Ctrl_L", KeyType.MODIFIER)
        self.register_symbol_key("Ctrl_R", KeyType.MODIFIER)
        self.register_symbol_key("Alt_L", KeyType.MODIFIER)
        self.register_symbol_key("Alt_R", KeyType.MODIFIER)
        self.register_symbol_key("Shift_L", KeyType.MODIFIER)
        self.register_symbol_key("Shift_R", KeyType.MODIFIER)
        self.register_symbol_key("Super_L", KeyType.MODIFIER)
        self.register_symbol_key("Super_R", KeyType.MODIFIER)

        # 功能键
        self.register_symbol_key("Enter", KeyType.FUNCTION)
        self.register_symbol_key("Escape", KeyType.FUNCTION)
        self.register_symbol_key("Backspace", KeyType.FUNCTION)
        self.register_symbol_key("Delete", KeyType.FUNCTION)
        self.register_symbol_key("Tab", KeyType.FUNCTION)
        self.register_symbol_key("Home", KeyType.FUNCTION)
        self.register_symbol_key("End", KeyType.FUNCTION)
        self.register_symbol_key("PageUp", KeyType.FUNCTION)
        self.register_symbol_key("PageDown", KeyType.FUNCTION)
        self.register_symbol_key("Insert", KeyType.FUNCTION)
        self.register_symbol_key("Left", KeyType.FUNCTION)
        self.register_symbol_key("Right", KeyType.FUNCTION)
        self.register_symbol_key("Up", KeyType.FUNCTION)
        self.register_symbol_key("Down", KeyType.FUNCTION)

        # F键
        for i in range(1, 13):
            self.register_key(f"F{i}", 0xFFBD + i, KeyType.FUNCTION)

        # 特殊键
        self.register_symbol_key("Space", KeyType.SPECIAL)

        # 字符键 A-Z - 同时注册大写和小写的keyval
        for i in range(26):
            char = chr(ord("A") + i)
            lower_keyval = ord(char.lower())
            upper_keyval = ord(char.upper())

            # 创建一个Key对象
            key = Key(char, upper_keyval, KeyType.CHARACTER)  # 使用大写keyval作为标准

            # 同时用大写和小写keyval注册同一个Key对象
            self._keys[upper_keyval] = key
            self._keys[lower_keyval] = key
            self._names[char] = key

        # 数字键 0-9
        for i in range(10):
            self.register_key(str(i), ord(str(i)), KeyType.CHARACTER)

        # 鼠标按键 - 使用负数作为keyval以避免与键盘按键冲突
        self.register_key("Mouse_Left", -1, KeyType.MOUSE)
        self.register_key("Mouse_Middle", -2, KeyType.MOUSE)
        self.register_key("Mouse_Right", -3, KeyType.MOUSE)
        for code, name in enumerate(
            ("Wheel_Up", "Wheel_Down", "Wheel_Left", "Wheel_Right"), 1
        ):
            self.register_key(name, -32768 - code, KeyType.MOUSE)
        self.register_key("Mouse_Back", -8, KeyType.MOUSE)
        self.register_key("Mouse_Forward", -9, KeyType.MOUSE)

    def register_symbol_key(self, name: str, key_type: KeyType) -> None:
        """Register a well-known symbolic key without importing a toolkit."""
        keyval = self._resolve_code_from_name(name)
        if keyval is None:
            keyval = STANDARD_KEY_SYMBOLS[name]
        self.register_key(name, keyval, key_type)

    def register_key(self, name: str, keyval: int, key_type: KeyType) -> Key:
        """注册一个按键"""
        key = Key(name, keyval, key_type)
        self._keys[keyval] = key
        self._names[name] = key
        return key

    def get_by_keyval(self, keyval: int) -> Key | None:
        """通过keyval获取按键"""
        return self._keys.get(keyval)

    def get_by_name(self, name: str) -> Key | None:
        """通过名称获取按键"""
        return self._names.get(name)

    def create_from_keyval(self, keyval: int) -> Key:
        return self._keys.get(keyval) or self.create_from_symbol(self._resolve_name_from_code(keyval), keyval)

    def create_from_symbol(
        self,
        key_name: str | None,
        keyval: int,
        key_type: KeyType | None = None,
    ) -> Key:
        """Create or reuse a key from a source-specific symbolic name/code."""
        key = self.get_by_keyval(keyval)
        if key:
            return key

        if key_name:
            key = self.get_by_name(key_name)
            if key:
                return key

        # 处理可打印字符
        if 32 <= keyval <= 126:
            char = chr(keyval).upper()
            return self.register_key(char, keyval, KeyType.CHARACTER)

        # 处理未知按键
        key_name = key_name or f"Key{keyval}"
        return self.register_key(key_name, keyval, key_type or KeyType.SPECIAL)

    def create_mouse_key(self, button: int) -> Key:
        return self._keys.get(-button) or self.register_key(
            f"Mouse_Button{button}", -button, KeyType.MOUSE
        )

    def deserialize_key(self, key_name: str) -> Key:
        if key := self.get_by_name(key_name):
            return key
        if len(key_name) == 1 and 32 <= ord(key_name) <= 126:
            return self.create_from_keyval(ord(key_name))
        if key_name.startswith("Mouse_Button"):
            button = key_name.removeprefix("Mouse_Button")
            if button.isdecimal():
                return self.create_mouse_key(int(button))
        keyval = self._resolve_code_from_name(key_name)
        if keyval is not None:
            return self.create_from_symbol(key_name, keyval)

        # A file can be read before gamepad or desktop key symbols are
        # available. Preserve the name without giving it a physical code.
        return Key(key_name, 0, KeyType.SPECIAL)

    def _resolve_code_from_name(self, name: str) -> int | None:
        if self._symbol_resolver is None:
            return None
        return self._symbol_resolver.code_from_name(name)

    def _resolve_name_from_code(self, code: int) -> str | None:
        if self._symbol_resolver is None:
            return None
        return self._symbol_resolver.name_from_code(code)


@dataclass(frozen=True)
class KeyCombination:
    """A trigger after an optional held key. Old arrays have no trigger order."""

    keys: tuple[Key, ...]
    legacy: bool

    def __init__(self, keys: list[Key], *, legacy: bool = False):
        if keys and keys[0].name.startswith("Pad_"):
            keys = sorted(keys, key=lambda k: k.name)
            legacy = True
        if not legacy:
            keys = [key.logical for key in keys]
        object.__setattr__(self, "keys", tuple(keys))
        object.__setattr__(self, "legacy", legacy)

    @property
    def unordered(self) -> bool:
        return self.legacy and len(self.keys) > 1

    @property
    def trigger(self) -> Key:
        return self.keys[-1]

    @property
    def held(self) -> Key | None:
        return self.keys[0] if len(self.keys) > 1 and not self.unordered else None

    def __str__(self) -> str:
        return "+".join(key.name for key in self.keys)

    def __repr__(self):
        return f"<KeyCombination({self})>"

    def __len__(self):
        return len(self.keys)

    def __iter__(self):
        return iter(self.keys)

    def __contains__(self, key: Key):
        return key in self.keys

    @property
    def display_text(self) -> str:
        return self.format_keycap()

    def format_keycap(self, labels: dict[str, str] | None = None) -> str:
        names = (labels[key.name] if labels and key.name in labels else key.keycap for key in self)
        return "+".join(_ARROW_GLYPHS.get(name, name) for name in names)

    def matches_saved_label(self, text: str) -> bool:
        # Older layouts saved either raw key names (Ctrl_L+Up) or the
        # generated caption (Ctrl+Up). Only refresh those exact captions.
        return (
            text == str(self)
            or text == "+".join(key.keycap for key in self)
            or (self.unordered and text == "+".join(sorted(k.name for k in self.keys)))
        )

    @classmethod
    def from_names(cls, names: list[str], registry: KeyRegistry) -> "KeyCombination":
        return cls([registry.deserialize_key(name) for name in names])


def bound_trigger(keys: set[KeyCombination]) -> str | None:
    """A continuous axis has one physical source. Chords retain digital semantics."""
    if len(keys) == 1:
        combo = next(iter(keys))
        if len(combo) == 1 and combo.keys[0].name in ("Pad_LT", "Pad_RT"):
            return combo.keys[0].name[4:]
    return None
