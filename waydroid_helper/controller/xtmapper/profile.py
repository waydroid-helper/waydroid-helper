"""The editable layout, independent of GTK, Android storage and Helper profiles."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum, auto
from gettext import gettext as _
from types import MappingProxyType
from typing import Mapping

from .controls import DPADS, Control, DPad, MouseAim, Point


class Shortcut(Enum):
    PAUSE = auto()
    EDITOR = auto()
    SWITCH = auto()
    BLOCK = auto()
    AIM = auto()
    GRAVE_AIM = auto()


DEFAULT_SHORTCUTS = MappingProxyType(
    {
        Shortcut.PAUSE: "P",
        Shortcut.EDITOR: "E",
        Shortcut.SWITCH: "S",
        Shortcut.BLOCK: "B",
        Shortcut.AIM: "",
        Shortcut.GRAVE_AIM: "",
    }
)


@dataclass(frozen=True, slots=True)
class Options:
    """Global XtMapper settings that can be edited alongside a profile."""

    show_controls: bool = False
    show_controls_opacity: float = 0.2
    mouse_aim_shortcut_toggle: bool = True
    ctrl_mouse_wheel_zoom: bool = False
    ctrl_drag_mouse_gesture: bool = True
    swipe_delay_ms: int = 10
    shift_transition_ms: int = 100
    right_click_mouse_aim: bool = True

    def __post_init__(self):
        switches = (
            self.show_controls,
            self.mouse_aim_shortcut_toggle,
            self.ctrl_mouse_wheel_zoom,
            self.ctrl_drag_mouse_gesture,
            self.right_click_mouse_aim,
        )
        if (
            not all(isinstance(value, bool) for value in switches)
            or type(self.show_controls_opacity) not in (int, float)
            or not 0 <= self.show_controls_opacity <= 1
            or type(self.swipe_delay_ms) is not int
            or not 0 <= self.swipe_delay_ms <= 500
            or type(self.shift_transition_ms) is not int
            or not 0 <= self.shift_transition_ms <= 500
            or self.shift_transition_ms % 10
        ):
            raise ValueError(_("Invalid XtMapper settings."))


@dataclass(frozen=True, slots=True)
class Profile:
    controls: tuple[Control, ...] = ()
    options: Options = Options()
    shortcuts: Mapping[Shortcut, str] = field(default_factory=lambda: DEFAULT_SHORTCUTS)

    def with_shortcut(self, shortcut: Shortcut, key: str) -> Profile:
        return replace(self, shortcuts=MappingProxyType({**self.shortcuts, shortcut: key}))

    def keys(self, index: int) -> tuple[str, ...]:
        control = self.controls[index]
        if isinstance(control, MouseAim):
            return (self.shortcuts[Shortcut.AIM],)
        return control.keys

    def bind(self, index: int, slot: int, key: str) -> Profile:
        control = self.controls[index]
        if isinstance(control, MouseAim):
            return self.with_shortcut(Shortcut.AIM, key)
        return self.update(index, control.with_key(slot, key))

    def update(self, index: int, control: Control) -> Profile:
        if type(control) is not type(self.controls[index]):
            raise TypeError("A control cannot change its type")
        return replace(
            self, controls=self.controls[:index] + (control,) + self.controls[index + 1 :]
        )

    def can_add(self, kind: type[Control]) -> bool:
        return kind.limit is None or sum(isinstance(c, kind) for c in self.controls) < kind.limit

    def add(self, control: Control) -> Profile:
        if not self.can_add(type(control)):
            raise ValueError(_("This control is already at XtMapper’s limit."))
        return replace(self, controls=(*self.controls, control))

    def place(self, kind: type[Control], position: Point) -> Profile:
        control = kind.at(position)
        if kind is DPad:
            used = {c.keys for c in self.controls if isinstance(c, DPad)}
            preset = next((keys for keys in DPADS if keys not in used), DPADS[0])
            control = replace(control, keys=preset)
        profile = self.add(control)
        if kind is MouseAim and not self.shortcuts[Shortcut.AIM]:
            profile = profile.with_shortcut(Shortcut.AIM, "F6")
        return profile

    @property
    def aim_index(self) -> int | None:
        return next((i for i, c in enumerate(self.controls) if isinstance(c, MouseAim)), None)

    def remove(self, index: int) -> Profile:
        profile = replace(self, controls=self.controls[:index] + self.controls[index + 1 :])
        if isinstance(self.controls[index], MouseAim):
            profile = profile.with_shortcut(Shortcut.AIM, "")
        return profile

    def cleared(self) -> Profile:
        return replace(self, controls=()).with_shortcut(Shortcut.AIM, "")
