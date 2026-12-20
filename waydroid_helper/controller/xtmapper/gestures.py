"""Drag previews. A gesture never modifies the editor's committed history."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

from waydroid_helper.controller.widgets.base.edit_controls import EditControlAction
from waydroid_helper.controller.widgets.base.edit_interaction import is_drag

from .controls import Macro, MouseAim, Paired, Point, Radial, Size
from .profile import Profile


def normalized(position: Point, size: Size) -> Point:
    x, y = position
    w, h = size
    return max(0, min(1, x / w)), max(0, min(1, y / h))


@dataclass(frozen=True, slots=True)
class Hit:
    index: int
    point: int | None
    key: int | None = None
    resize: str | None = None
    action: EditControlAction = EditControlAction.NONE


@dataclass(frozen=True, slots=True)
class Placement:
    kind: type[Paired] | type[Macro]


class Drag:
    """Recompute from the press position to avoid drift at the canvas edge."""

    def __init__(self, initial: Profile, position: Point, size: Size, hit: Hit | None):
        self.initial = self.preview = initial
        self.position = position
        self.size = size
        self.hit = hit
        self.moved = False

    def update(self, dx: float, dy: float, now: float, *, final: bool = False):
        self.moved |= is_drag(dx, dy)
        hit = self.hit
        if not self.moved or not hit or hit.action != EditControlAction.NONE:
            return
        control = self.initial.controls[hit.index]
        w, h = self.size
        if hit.resize:
            x, y = self.position
            a, b = control.points[0]
            horizontal = hit.resize in ("w", "e")
            distance = abs(x + dx - a * w) if horizontal else abs(y + dy - b * h)
            if isinstance(control, MouseAim):
                control = control.resized(horizontal, distance / (w if horizontal else h))
            elif isinstance(control, Radial):
                control = control.resized((distance - 4) / min(w, h))
        else:
            control = control.moved(hit.point, dx / w, dy / h)
        self.preview = self.initial.update(hit.index, control)


class Drawing:
    """Two-point controls and recorded gestures start with a drag after placement."""

    def __init__(self, initial: Profile, position: Point, size: Size, tool: Placement, now: float):
        self.position = position
        self.size = size
        self.tool = tool
        self.index = len(initial.controls)
        self.preview = initial.place(tool.kind, normalized(position, size))
        self.last_sample = now
        self.moved = False

    def update(self, dx: float, dy: float, now: float, *, final: bool = False):
        x, y = self.position
        point = normalized((x + dx, y + dy), self.size)
        control = self.preview.controls[self.index]
        distance = math.hypot(point[0] * self.size[0] - x, point[1] * self.size[1] - y)
        if isinstance(control, Macro):
            delay = max(0, round((now - self.last_sample) * 1000))
            if not final and (delay < 8 or len(control.points) >= 4094):
                return
            self.last_sample = now
            self.moved |= distance >= 3
            points, delays = (*control.points, point), (*control.delays, delay)
            if final:
                # XtMapper waits before MOVE events, then issues UP immediately.
                # Keep the last interval even for a hold followed by a release.
                points, delays = (*points, point), (*delays, 0)
            control = replace(control, points=points, delays=delays)
        else:
            self.moved = distance >= 3
            control = replace(control, points=(control.points[0], point))
        self.preview = self.preview.update(self.index, control)
