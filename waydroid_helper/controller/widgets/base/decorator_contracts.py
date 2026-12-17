#!/usr/bin/env python3
"""Explicit behavior contracts installed by widget decorators."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from gi.repository import Gtk

    from waydroid_helper.controller.widgets.base.base_widget import EditableRegion


class WidgetDecoratorBehavior(ABC):
    """Marker base for behavior objects owned by widget decorators."""


class EditableWidgetBehavior(WidgetDecoratorBehavior):
    """Behavior contract for widgets that support key-capture editing."""

    @abstractmethod
    def capture_at(self, x: float, y: float) -> None:
        """Begin capture on the keycap under a completed pointer click."""

    @abstractmethod
    def capture_region(self, region: EditableRegion | None) -> None:
        """Switch key capture to the selected editable region."""

    @abstractmethod
    def capture_external_key(self, key, pressed: bool) -> bool:
        ...

    @abstractmethod
    def finish_editing(self, apply_changes: bool = True) -> None:
        ...

    @abstractmethod
    def cancel_editing(self) -> None:
        ...


class ResizableWidgetBehavior(WidgetDecoratorBehavior):
    """Behavior contract for widgets that support edit-mode resizing."""

    @abstractmethod
    def snapshot_handles(self, snapshot: Gtk.Snapshot) -> None:
        ...

    @abstractmethod
    def handle_at(self, x: float, y: float) -> str | None:
        ...

    @abstractmethod
    def check_resize_direction(self, x: float, y: float) -> str | None:
        ...

    @abstractmethod
    def start_resize(self, x: float, y: float, resize_direction: str) -> None:
        ...

    @abstractmethod
    def on_resize_release(self) -> None:
        ...

    @abstractmethod
    def handle_resize_motion(self, global_x: float, global_y: float) -> None:
        ...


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
