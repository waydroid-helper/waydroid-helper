"""Resize a Helper control from the geometry captured at pointer press."""

from __future__ import annotations

from dataclasses import dataclass

from gi.repository import Gtk

from waydroid_helper.controller.widgets.base.decorator_contracts import ResizableWidgetBehavior
from waydroid_helper.controller.widgets.base.resize_handles import ResizeHandles

from .base_decorator import WidgetDecorator, widget_decorator
from .resize_geometry import ResizeGeometryCalculator, ResizeSnapshot, ResizeStrategy


@dataclass(frozen=True, slots=True)
class ResizeDrag:
    direction: str
    strategy: ResizeStrategy
    start_x: float
    start_y: float
    initial: ResizeSnapshot


class ResizableDecorator(WidgetDecorator, ResizableWidgetBehavior):
    """Translate workspace drags into changes to a control's editable bounds."""

    BEHAVIOR_CONTRACTS = (ResizableWidgetBehavior,)
    RESIZE_NORMAL = ResizeStrategy.NORMAL
    RESIZE_CENTER = ResizeStrategy.CENTER
    RESIZE_SYMMETRIC = ResizeStrategy.SYMMETRIC

    def __init__(self, widget, resize_strategy=ResizeStrategy.NORMAL):
        super().__init__(widget)
        self.resize_strategy = resize_strategy
        self._geometry = ResizeGeometryCalculator()
        self._drag: ResizeDrag | None = None

    @property
    def _anchor(self):
        # Pan controls install their custom anchor after BaseWidget.__init__.
        return self._wrapped_widget.resize_anchor

    def _strategy_for(self, widget):
        strategy = self.resize_strategy
        return ResizeStrategy(strategy(widget) if callable(strategy) else strategy)

    def check_resize_direction(self, x, y):
        widget = self._wrapped_widget
        return self._geometry.hit_test(x, y, widget.get_width(), widget.get_height())

    def start_resize(self, x, y, resize_direction):
        widget = self._wrapped_widget
        parent = widget.get_parent()
        if not isinstance(parent, Gtk.Fixed):
            return
        widget_x, widget_y = parent.get_child_position(widget)
        # Analog sticks can change action between drags. Resolve the strategy
        # once per gesture, alongside the original size and position.
        self._drag = ResizeDrag(
            resize_direction,
            self._strategy_for(widget),
            widget_x + x,
            widget_y + y,
            ResizeSnapshot(
                widget.width, widget.height, widget.x, widget.y, widget.min_width, widget.min_height
            ),
        )
        self._anchor.on_resize_started()

    def on_resize_release(self):
        if self._drag:
            self._drag = None
            self._anchor.on_resize_finished()

    def handle_resize_motion(self, global_x, global_y):
        drag = self._drag
        widget = self._wrapped_widget
        parent = widget.get_parent()
        if drag is None or not isinstance(parent, Gtk.Fixed):
            return

        result = self._geometry.calculate(
            drag.direction,
            global_x - drag.start_x,
            global_y - drag.start_y,
            drag.initial,
            drag.strategy,
        )
        previous = widget.x, widget.y, widget.width, widget.height
        widget.width, widget.height = result.width, result.height
        widget.x, widget.y = result.x, result.y
        widget.set_size_request(int(result.width), int(result.height))
        parent.move(widget, result.x, result.y)
        self._anchor.on_bounds_resized(*previous)
        widget.queue_draw()

    def _handles(self):
        width, height = self._wrapped_widget.get_width(), self._wrapped_widget.get_height()
        anchor = self._anchor.get_resize_handle_anchor(width, height)
        return ResizeHandles(width, height, anchor=anchor)

    def handle_at(self, x, y):
        return self._handles().hit(x, y)

    def snapshot_handles(self, snapshot):
        # Keep handles out of the knob texture so resizing only uploads the knob.
        self._handles().snapshot(snapshot)


Resizable = widget_decorator(ResizableDecorator)
