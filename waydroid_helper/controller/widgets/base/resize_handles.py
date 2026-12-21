"""The four visible resize handles in the coordinate system of their owner."""

from __future__ import annotations

from dataclasses import dataclass

from gi.repository import Gdk, Graphene, Gtk


@dataclass(frozen=True, slots=True)
class ResizeHandles:
    """Draw and hit-test exactly the same points on a widget or its canvas."""

    width: float
    height: float
    anchor: tuple[float, float] | None = None
    origin: tuple[float, float] = (0, 0)

    SIZE = 4
    HIT_RADIUS = 8

    @classmethod
    def centered(cls, cx: float, cy: float, width: float, height: float) -> ResizeHandles:
        return cls(width, height, origin=(cx - width / 2, cy - height / 2))

    def positions(self) -> tuple[tuple[str, float, float], ...]:
        left, top = self.origin
        ax, ay = self.anchor or (self.width / 2, self.height / 2)
        inset = self.SIZE / 2
        return (
            ("n", left + ax, top + inset),
            ("s", left + ax, top + self.height - inset),
            ("w", left + inset, top + ay),
            ("e", left + self.width - inset, top + ay),
        )

    def hit(self, x: float, y: float) -> str | None:
        for direction, cx, cy in self.positions():
            if abs(x - cx) <= self.HIT_RADIUS and abs(y - cy) <= self.HIT_RADIUS:
                return direction
        return None

    def snapshot(self, snapshot: Gtk.Snapshot) -> None:
        color = Gdk.RGBA()
        color.red, color.green, color.blue, color.alpha = 0.82, 0.86, 0.9, 0.88
        size = self.SIZE
        for _, x, y in self.positions():
            bounds = Graphene.Rect().init(x - size / 2, y - size / 2, size, size)
            snapshot.append_color(color, bounds)
