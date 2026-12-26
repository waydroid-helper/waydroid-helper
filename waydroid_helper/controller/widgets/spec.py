"""Control capabilities shared by capture, layout validation and dispatch."""

from dataclasses import dataclass
from enum import Enum, auto
from typing import Protocol

from waydroid_helper.controller.core.types import ResizeStrategy


class Placement(Enum):
    POINT = auto()
    PATH = auto()
    ENDPOINTS = auto()


class Bindings(Enum):
    KEYS = auto()
    DIRECTIONS = auto()
    ROWS = auto()
    FIXED = auto()
    NONE = auto()


class TriggerSource(Protocol):
    @property
    def available_triggers(self) -> set[str]: ...


@dataclass(frozen=True)
class EditingContext:
    """A profile stays fixed for a control's lifetime. Devices can reconnect."""

    kind: str | None = None
    gamepad: TriggerSource | None = None

    @property
    def available_triggers(self) -> set[str]:
        return self.gamepad.available_triggers if self.gamepad else set()

    def accepts(self, name: str) -> bool:
        return self.kind is None or name.startswith("Pad_") == (self.kind == "gamepad")


@dataclass(frozen=True)
class WidgetSpec:
    id: str
    icon: str = "input-gaming-symbolic"
    inputs: tuple[str, ...] = ("keyboard",)
    placement: Placement = Placement.POINT
    bindings: Bindings = Bindings.KEYS
    analog_trigger: bool = False
    embedded_only: bool = False
    in_menu: bool = True
    resize: ResizeStrategy | None = None
    wheel: bool = False
    follows_pointer: bool = False
    defaults: tuple[str, ...] = ()
    cancel_target: str | None = None

    @property
    def editable(self) -> bool:
        return self.bindings not in (Bindings.FIXED, Bindings.NONE)

    @property
    def digital(self) -> bool:
        return not self.analog_trigger and self.bindings != Bindings.NONE

    @property
    def rows(self) -> tuple[str, ...]:
        if self.bindings == Bindings.DIRECTIONS:
            return ("up", "down", "left", "right")
        if self.bindings == Bindings.ROWS:
            return ("forward", "reverse")
        if self.bindings == Bindings.NONE:
            return ()
        return ("default",)

    def accepts_binding(self, trigger: str, held: str | None = None) -> bool:
        if self.analog_trigger:
            return held is None and trigger in ("Pad_LT", "Pad_RT")
        if self.bindings == Bindings.FIXED:
            return held is None and trigger in self.defaults
        if not self.editable or trigger == "Mouse_Left":
            return False
        if trigger.startswith("Wheel_") and not self.wheel:
            return False
        if held is None:
            return True
        if held == trigger or held.startswith(("Mouse_", "Wheel_")):
            return False
        if self.bindings == Bindings.ROWS:
            return trigger.startswith("Wheel_")
        return self.bindings == Bindings.KEYS

    def visible_in(self, context: EditingContext) -> bool:
        if context.kind is None:
            return self.in_menu and not self.embedded_only
        return self.in_menu and context.kind in self.inputs


# Layout identifiers are part of the on-disk format. Keep this table free of
# GTK imports so profile migration can use it before any widgets are created.
GAMEPAD = ("gamepad",)
BOTH = ("keyboard", "gamepad")
SPECS = {
    spec.id: spec
    for spec in (
        WidgetSpec("aim", "find-location-symbolic", resize=ResizeStrategy.NORMAL),
        WidgetSpec(
            "analogstick",
            "mapping-left-stick-symbolic",
            inputs=GAMEPAD,
            embedded_only=True,
            bindings=Bindings.NONE,
            resize=ResizeStrategy.CENTER,
        ),
        WidgetSpec("cancelcasting", in_menu=False),
        WidgetSpec(
            "directionalpad",
            "mapping-d-pad-symbolic",
            bindings=Bindings.DIRECTIONS,
            resize=ResizeStrategy.CENTER,
            defaults=("W", "S", "A", "D"),
        ),
        WidgetSpec(
            "dualstagetrigger",
            "mapping-dual-stage-symbolic",
            inputs=GAMEPAD,
            placement=Placement.ENDPOINTS,
            analog_trigger=True,
            embedded_only=True,
            defaults=("Pad_LT",),
        ),
        WidgetSpec("fire", "mapping-fire-symbolic", bindings=Bindings.FIXED, defaults=("Mouse_Left",)),
        WidgetSpec("gamepadcancelcasting", inputs=GAMEPAD, embedded_only=True, in_menu=False),
        WidgetSpec(
            "gamepadskillcasting",
            "mapping-cast-symbolic",
            inputs=GAMEPAD,
            embedded_only=True,
            resize=ResizeStrategy.CENTER,
            cancel_target="gamepadcancelcasting",
        ),
        WidgetSpec("macro", "mapping-macro-symbolic", inputs=BOTH, wheel=True),
        WidgetSpec(
            "pinch",
            "mapping-pinch-symbolic",
            bindings=Bindings.ROWS,
            wheel=True,
            defaults=("Wheel_Up", "Wheel_Down"),
        ),
        WidgetSpec(
            "recordedaction", "mapping-recorded-action-symbolic", embedded_only=True, wheel=True
        ),
        WidgetSpec("repeatedclick", "mapping-repeat-tap-symbolic", inputs=BOTH, wheel=True),
        WidgetSpec(
            "rightclicktowalk",
            "mapping-right-click-symbolic",
            bindings=Bindings.FIXED,
            follows_pointer=True,
            resize=ResizeStrategy.CENTER,
            defaults=("Mouse_Right",),
        ),
        WidgetSpec(
            "rightstick",
            "mapping-right-stick-symbolic",
            inputs=GAMEPAD,
            embedded_only=True,
            bindings=Bindings.NONE,
            resize=ResizeStrategy.CENTER,
        ),
        WidgetSpec(
            "scroll",
            "mapping-scroll-symbolic",
            bindings=Bindings.ROWS,
            wheel=True,
            defaults=("Up", "Down"),
        ),
        WidgetSpec("singleclick", "mapping-tap-symbolic", inputs=BOTH, wheel=True),
        WidgetSpec(
            "skillcasting",
            "mapping-cast-symbolic",
            resize=ResizeStrategy.CENTER,
            follows_pointer=True,
            cancel_target="cancelcasting",
        ),
        WidgetSpec(
            "swipe", "mapping-swipe-symbolic", inputs=BOTH, placement=Placement.PATH, wheel=True
        ),
        WidgetSpec(
            "triggerslider",
            "mapping-trigger-slider-symbolic",
            inputs=GAMEPAD,
            placement=Placement.PATH,
            analog_trigger=True,
            embedded_only=True,
            defaults=("Pad_RT",),
        ),
    )
}
