"""Immutable XtMapper controls. Geometry is in fractions of the Android image."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from gettext import gettext as _
from typing import ClassVar

Point = tuple[float, float]
Size = tuple[int, int]
DPADS = (("W", "S", "A", "D"), ("UP", "DOWN", "LEFT", "RIGHT"), ("I", "K", "J", "L"))


@dataclass(frozen=True, slots=True)
class Control:
    """Each target can move independently unless the control represents a path."""

    points: tuple[Point, ...]
    name: ClassVar[str]
    keys: tuple[str, ...] = field(default=(), kw_only=True)
    key_count: ClassVar[int] = 0
    targets: ClassVar[tuple[int, ...]] = (0,)
    limit: ClassVar[int | None] = None

    def __post_init__(self):
        if len(self.points) != len(self.targets) or len(self.keys) != self.key_count:
            raise ValueError(_("Invalid XtMapper control."))

    @classmethod
    def at(cls, position: Point) -> Control:
        return cls((position,))

    def with_key(self, slot: int, key: str) -> Control:
        if not 0 <= slot < len(self.keys):
            raise IndexError(slot)
        return replace(self, keys=self.keys[:slot] + (key,) + self.keys[slot + 1 :])

    def binding_error(self) -> tuple[int, str] | None:
        for index, key in enumerate(self.keys):
            if not key:
                return index, _("Bind a key to “%s” before saving.") % self.name
            if key in self.keys[:index]:
                return index, _("Assign distinct keys to each position in “%s”.") % self.name
        return None

    def moved(self, point: int | None, dx: float, dy: float) -> Control:
        """A drag of the centre moves both ends without distorting the path."""
        indices = range(len(self.points)) if point is None else (point,)
        xs, ys = zip(*(self.points[i] for i in indices))
        dx = max(-min(xs), min(1 - max(xs), dx))
        dy = max(-min(ys), min(1 - max(ys), dy))
        points = list(self.points)
        for i in indices:
            x, y = points[i]
            points[i] = x + dx, y + dy
        return replace(self, points=tuple(points))


@dataclass(frozen=True, slots=True, kw_only=True)
class Tap(Control):
    name = _("Tap")
    key_count = 1
    keys: tuple[str] = ("",)
    offset: float = 0.0  # Pixel pivot saved by the Android editor.


@dataclass(frozen=True, slots=True, kw_only=True)
class Radial(Control):
    radius: float = 0.115

    def resized(self, radius: float) -> Radial:
        return replace(self, radius=max(0.025, min(0.5, radius)))


@dataclass(frozen=True, slots=True, kw_only=True)
class DPad(Radial):
    name = _("D-pad")
    limit = len(DPADS)
    key_count = 4
    keys: tuple[str, str, str, str] = DPADS[0]


class MouseWalk(Radial):
    __slots__ = ()
    name = _("Mouse walk")
    limit = 1


class RightClick(Control):
    __slots__ = ()
    name = _("Right click")
    limit = 1


@dataclass(frozen=True, slots=True, kw_only=True)
class Paired(Control):
    targets = (0, 1)
    key_count = 2
    keys: tuple[str, str] = ("", "")

    @classmethod
    def at(cls, position: Point) -> Paired:
        return cls((position, position))


class Swipe(Paired):
    __slots__ = ()
    name = _("Two-way swipe")


@dataclass(frozen=True, slots=True, kw_only=True)
class Shift(Paired):
    name = _("Shift key")
    duration: int = -1


@dataclass(frozen=True, slots=True, kw_only=True)
class MouseMotion(Control):
    limit = 1
    sensitivity_x: float = 1.0
    sensitivity_y: float = 1.0


@dataclass(frozen=True, slots=True, kw_only=True)
class Camera(MouseMotion):
    name = _("Camera")
    key_count = 1
    keys: tuple[str] = ("",)
    toggle: bool = True


@dataclass(frozen=True, slots=True, kw_only=True)
class MouseAim(MouseMotion):
    """The trigger is the profile's AIM shortcut. The second point is left click."""

    name = _("Mouse aim")
    targets = (0, 1)
    limited: bool = True
    extent: Point = (0.13, 0.18)
    nonlinear: bool = False

    @classmethod
    def at(cls, position: Point) -> MouseAim:
        x, y = position
        return cls((position, (x + (0.15 if x < 0.75 else -0.15), y)))

    @property
    def uses_screen_bounds(self) -> bool:
        # XtMapper treats either zero half-extent as the entire display.
        return 0 in self.extent

    def resized(self, horizontal: bool, distance: float) -> MouseAim:
        x, y = self.extent
        if self.uses_screen_bounds:
            # On the first resize, keep the other axis covering the screen.
            cx, cy = self.points[0]
            x, y = max(cx, 1 - cx), max(cy, 1 - cy)
        size = max(0.02, min(distance, 1.0))
        return replace(self, extent=(size, y) if horizontal else (x, size))


@dataclass(frozen=True, slots=True, kw_only=True)
class Macro(Control):
    name = _("Record macro")
    targets = (-1,)
    key_count = 1
    keys: tuple[str] = ("",)
    delays: tuple[int, ...] = (0,)

    def __post_init__(self):
        if not self.points or len(self.points) != len(self.delays) or len(self.keys) != 1:
            raise ValueError(_("Draw a path for the recording."))

    def moved(self, point: int | None, dx: float, dy: float) -> Control:
        return Control.moved(self, None, dx, dy)
