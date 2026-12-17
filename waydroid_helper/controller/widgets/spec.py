"""Stable layout IDs and editor policy shared by profiles and widget discovery."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto


class Placement(Enum):
    POINT = auto()
    PATH = auto()
    ENDPOINTS = auto()


class Bindings(Enum):
    KEYS = auto()
    DIRECTIONS = auto()
    ROWS = auto()


@dataclass(frozen=True)
class EditingContext:
    """A profile stays fixed for a control's lifetime. Devices can reconnect."""

    kind: str | None = None
    available_triggers: Callable[[], set[str]] = set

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
    digital: bool = True
    embedded_only: bool = False
    in_menu: bool = True

    def visible_in(self, context: EditingContext) -> bool:
        if context.kind is None:
            return self.in_menu and not self.embedded_only
        return self.in_menu and context.kind in self.inputs


# Layout identifiers are part of the on-disk format. Keep this table free of
# GTK imports so profile migration can use it before any widgets are created.
GAMEPAD = ("gamepad",)
BOTH = ("keyboard", "gamepad")
SPECS = {
    spec.id: spec for spec in (
        WidgetSpec("aim", "find-location-symbolic"),
        WidgetSpec("analogstick", "mapping-left-stick-symbolic", inputs=GAMEPAD, embedded_only=True),
        WidgetSpec("cancelcasting", in_menu=False),
        WidgetSpec("directionalpad", "mapping-d-pad-symbolic", bindings=Bindings.DIRECTIONS),
        WidgetSpec(
            "dualstagetrigger", "mapping-dual-stage-symbolic",
            inputs=GAMEPAD, placement=Placement.ENDPOINTS, analog_trigger=True, digital=False, embedded_only=True,
        ),
        WidgetSpec("fire", "mapping-fire-symbolic"),
        WidgetSpec("gamepadcancelcasting", inputs=GAMEPAD, embedded_only=True, in_menu=False),
        WidgetSpec("gamepadskillcasting", "mapping-cast-symbolic", inputs=GAMEPAD, embedded_only=True),
        WidgetSpec("macro", "mapping-macro-symbolic", inputs=BOTH),
        WidgetSpec("pinch", "mapping-pinch-symbolic", bindings=Bindings.ROWS),
        WidgetSpec("recordedaction", "mapping-recorded-action-symbolic", embedded_only=True),
        WidgetSpec("repeatedclick", "mapping-repeat-tap-symbolic", inputs=BOTH),
        WidgetSpec("rightclicktowalk", "mapping-right-click-symbolic"),
        WidgetSpec("rightstick", "mapping-right-stick-symbolic", inputs=GAMEPAD, embedded_only=True),
        WidgetSpec("scroll", "mapping-scroll-symbolic", bindings=Bindings.ROWS),
        WidgetSpec("singleclick", "mapping-tap-symbolic", inputs=BOTH),
        WidgetSpec("skillcasting", "mapping-cast-symbolic"),
        WidgetSpec("swipe", "mapping-swipe-symbolic", inputs=BOTH, placement=Placement.PATH),
        WidgetSpec(
            "triggerslider", "mapping-trigger-slider-symbolic",
            inputs=GAMEPAD, placement=Placement.PATH, analog_trigger=True, digital=False, embedded_only=True,
        ),
    )
}
