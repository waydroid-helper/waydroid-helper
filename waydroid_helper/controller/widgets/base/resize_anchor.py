"""Geometry hooks for controls with draggable resize handles."""

from typing import Protocol


class ResizeAnchor:
    """Default geometry for widgets whose handles follow the bounding box."""

    def get_resize_handle_anchor(self, width, height) -> tuple[float, float] | None:
        return None

    def on_resize_started(self) -> None:
        pass

    def on_bounds_resized(self, old_x, old_y, old_width, old_height) -> None:
        pass

    def on_resize_finished(self) -> None:
        pass


class SubHandle(Protocol):
    def hit_test_sub_handle(self, x, y) -> str | None: ...
    def start_sub_handle_drag(self, handle_id, x, y) -> None: ...
    def handle_sub_handle_motion(self, local_x, local_y) -> None: ...
    def finish_sub_handle_drag(self) -> None: ...
