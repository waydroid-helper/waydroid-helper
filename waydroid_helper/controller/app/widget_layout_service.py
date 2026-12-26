#!/usr/bin/env python3
"""Layout serialization and restoration for controller widgets."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable

from waydroid_helper.controller.bindings import (
    binding_conflicts,
    decode_rows,
    encode_rows,
    layout_bindings,
)
from waydroid_helper.controller.core.runtime import ControllerRuntimeContext
from waydroid_helper.controller.widgets.base.base_widget import BaseWidget
from waydroid_helper.util.log import logger

if TYPE_CHECKING:
    from waydroid_helper.controller.app.window import MappingWindow
    from waydroid_helper.controller.widgets.factory import WidgetFactory


class WidgetLayoutService:
    """Owns layout file shape so menu code stays UI-only."""

    def __init__(self, runtime_context: ControllerRuntimeContext, shortcuts=None) -> None:
        self.runtime_context = runtime_context
        self.shortcuts = shortcuts

    def save_layout(self, file_path: str, widgets: Iterable[BaseWidget]) -> None:
        try:
            layout_data = self.serialize_layout(widgets)
            self._validate_file(layout_data)
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(layout_data, f, indent=2, ensure_ascii=False)
        except OSError:
            logger.exception("Failed to save layout to %s", file_path)
            raise

    def _validate_file(self, data):
        issues = binding_conflicts(layout_bindings(data), self.shortcuts)
        if issues:
            raise ValueError(next(iter(issues.values())))

    def serialize_layout(self, widgets: Iterable[BaseWidget]) -> dict[str, Any]:
        screen_width, screen_height = self.runtime_context.screen_geometry.get_host_resolution()
        return {
            "version": BaseWidget.WIDGET_VERSION,
            "screen_resolution": {"width": screen_width, "height": screen_height},
            "widgets": [self._serialize_widget(widget) for widget in widgets],
            "created_at": str(Path().absolute()),
        }

    def _serialize_widget(self, widget: BaseWidget) -> dict[str, Any]:
        widget_type = widget.SPEC.id
        widget_data: dict[str, Any] = {
            "type": widget_type,
            "x": float(widget.x),
            "y": float(widget.y),
            "width": float(widget.width),
            "height": float(widget.height),
        }

        if widget.text:
            widget_data["text"] = str(widget.text)

        widget_data.update(encode_rows(widget.SPEC, widget.binding_rows))

        config_manager = widget.get_config_manager()
        if config_manager.configs:
            widget_data["config"] = config_manager.serialize()

        return widget_data

    def load_layout(self, file_path: str) -> dict[str, Any]:
        with open(file_path, encoding="utf-8") as file:
            data = json.load(file)
        self._validate_file(data)
        return data

    def _calculate_scale(self, layout_data: dict[str, Any]) -> tuple[float, float]:
        current_width, current_height = self.runtime_context.screen_geometry.get_host_resolution()
        saved_resolution = layout_data.get("screen_resolution") or {}
        saved_width = saved_resolution.get("width") or current_width or 1
        saved_height = saved_resolution.get("height") or current_height or 1
        return current_width / saved_width, current_height / saved_height

    def populate(self, layout_data: dict[str, Any], canvas: MappingWindow) -> int:
        """Rebuild controls on a cleared canvas after validating the layout."""
        version = layout_data.get("version")
        if version and version not in ("1.3", BaseWidget.WIDGET_VERSION):
            logger.warning("Unrecognized mapping layout version %s", version)
        scale_x, scale_y = self._calculate_scale(layout_data)
        widgets_created = 0
        for widget_data in layout_data["widgets"]:
            try:
                widget = self._create_widget(
                    widget_data,
                    canvas.widget_factory,
                    scale_x,
                    scale_y,
                )
                if widget is None:
                    continue

                x = widget_data.get("x", 0) * scale_x
                y = widget_data.get("y", 0) * scale_y
                # GTK requests whole-pixel sizes, but Gtk.Fixed accepts fractional
                # positions. Preserve the saved touch center even on the same
                # display when rebuilding a control with a fractional extent.
                if "width" in widget_data:
                    x += (widget_data["width"] * scale_x - widget.width) / 2
                if "height" in widget_data:
                    y += (widget_data["height"] * scale_y - widget.height) / 2
                canvas.attach_widget_at_position(widget, x, y)

                if "config" in widget_data:
                    widget.restore_config(widget_data["config"], scale_x, scale_y)

                widgets_created += 1
            except Exception:
                logger.exception("Failed to create widget from layout: %r", widget_data)

        return widgets_created

    def _create_widget(
        self,
        widget_data: dict[str, Any],
        widget_factory: "WidgetFactory",
        scale_x: float,
        scale_y: float,
    ) -> BaseWidget | None:
        widget_type = widget_data.get("type", "")
        width = int(widget_data.get("width", 100) * scale_x)
        height = int(widget_data.get("height", 100) * scale_y)
        return widget_factory.create_widget(
            widget_type,
            width=width,
            height=height,
            text=widget_data.get("text", ""),
            binding_rows=decode_rows(widget_data, self.runtime_context.key_registry),
        )
