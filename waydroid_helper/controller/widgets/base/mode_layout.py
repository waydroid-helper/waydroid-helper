from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class WidgetGeometry:
    x: float
    y: float
    width: int
    height: int


class ModeLayoutHost(Protocol):
    x: float
    y: float
    width: float
    height: float
    mapping_mode: bool
    MAPPING_MODE_WIDTH: int
    MAPPING_MODE_HEIGHT: int

    @property
    def mapping_start_x(self) -> float: ...
    @property
    def mapping_start_y(self) -> float: ...

    def get_allocated_width(self) -> int: ...
    def get_allocated_height(self) -> int: ...
    def get_parent(self): ...
    def set_size_request(self, width: int, height: int) -> None: ...
    def queue_draw(self) -> None: ...


class WidgetModeLayout:
    """Apply edit-mode and mapping-mode geometry to a widget host.

    BaseWidget owns the domain state, while this collaborator owns the GTK
    parent movement, requested size and redraw scheduling.
    """

    def set_mapping_mode(self, host: ModeLayoutHost, mapping_mode: bool) -> bool:
        if host.mapping_mode == mapping_mode:
            return False

        host.mapping_mode = mapping_mode
        if mapping_mode:
            self.place_mapping_hint(host)
        else:
            self._apply_geometry(host, self._edit_geometry(host))
        host.queue_draw()
        return True

    def get_widget_bounds(self, host: ModeLayoutHost) -> tuple[float, float, float, float]:
        parent = host.get_parent()
        if parent is None:
            return 0, 0, host.width, host.height

        x, y = parent.get_child_position(host)
        width = host.get_allocated_width()
        height = host.get_allocated_height()
        return x, y, width, height

    def place_mapping_hint(self, host: ModeLayoutHost) -> None:
        width, height = host.MAPPING_MODE_WIDTH, host.MAPPING_MODE_HEIGHT
        geometry = WidgetGeometry(host.mapping_start_x, host.mapping_start_y, width, height)
        self._apply_geometry(host, geometry)

    def _edit_geometry(self, host: ModeLayoutHost) -> WidgetGeometry:
        return WidgetGeometry(
            x=host.x,
            y=host.y,
            width=int(host.width),
            height=int(host.height),
        )

    def _apply_geometry(self, host: ModeLayoutHost, geometry: WidgetGeometry) -> None:
        parent = host.get_parent()
        if parent is not None:
            parent.move(host, geometry.x, geometry.y)

        host.set_size_request(geometry.width, geometry.height)
