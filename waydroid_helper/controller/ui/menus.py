#!/usr/bin/env python3
"""Dynamic context menu UI."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from functools import partial
from gettext import gettext as _
from typing import Any, Protocol

import gi
from gi.repository import Gdk, Gtk

from waydroid_helper.controller.ui.editor_controls import control_button, control_menu_grid
from waydroid_helper.controller.ui.layout_file_actions import LayoutFileActions
from waydroid_helper.controller.widgets.factory import WidgetFactory
from waydroid_helper.controller.widgets.spec import EditingContext

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")


class WidgetSource(Protocol):
    def iter_widgets(self) -> Iterable[Any]: ...


class ContextMenuHost(Protocol):
    workspace_manager: WidgetSource

    embedded: bool

    def editing_context(self) -> EditingContext: ...

    def place_control(self, widget_type: str, x: float, y: float) -> None: ...

    def attach_widget_at_position(self, widget: Any, x: float, y: float) -> None: ...

    def on_clear_widgets(self, button: Gtk.Button | None) -> None: ...


class WidgetLayoutOperations(Protocol):
    def save_layout(self, file_path: str, widgets: Iterable[Any]) -> None: ...

    def load_layout(
        self,
        file_path: str,
        widget_factory: WidgetFactory,
        clear_widgets: Callable[[], None],
        create_widget_at_position: Callable[[Any, int, int], None],
    ) -> int: ...


class ContextMenuManager:
    """Builds the context popover and delegates non-UI work to services."""

    def __init__(
        self,
        parent_window: ContextMenuHost,
        layout_service: WidgetLayoutOperations,
        file_actions: LayoutFileActions,
        anchor: Gtk.Widget,
    ):
        self.parent_window = parent_window
        self.layout_service = layout_service
        self.file_actions = file_actions
        self.anchor = anchor
        self._popover: "Gtk.Popover | None" = None
        self._flow_box: "Gtk.FlowBox | None" = None
        self._tool_flow: "Gtk.FlowBox | None" = None

    def show_widget_creation_menu(
        self, x: int, y: int, widget_factory: WidgetFactory
    ):
        if self._popover is None:
            self._popover = self._create_popover()

        self._update_menu_content(x, y, widget_factory)

        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        self._popover.set_pointing_to(rect)
        self._popover.popup()

    def _create_popover(self) -> Gtk.Popover:
        popover = Gtk.Popover(has_arrow=False, autohide=True)
        popover.set_parent(self.anchor)
        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        popover.set_child(main_box)
        scrolled, self._flow_box = control_menu_grid()
        main_box.append(scrolled)

        if self.parent_window.embedded:
            return popover

        separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        separator.set_margin_top(4)
        separator.set_margin_bottom(4)
        main_box.append(separator)

        tool_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        tool_box.set_margin_top(4)
        tool_box.set_margin_bottom(8)
        tool_box.set_margin_start(8)
        tool_box.set_margin_end(8)
        main_box.append(tool_box)

        self._tool_flow = Gtk.FlowBox()
        self._tool_flow.set_orientation(Gtk.Orientation.HORIZONTAL)
        self._tool_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self._tool_flow.set_column_spacing(4)
        self._tool_flow.set_row_spacing(4)
        self._tool_flow.set_min_children_per_line(3)
        self._tool_flow.set_max_children_per_line(5)
        tool_box.append(self._tool_flow)
        return popover

    def _clear_flow_box(self, flow_box: "Gtk.FlowBox | None") -> None:
        if flow_box is None:
            return
        child = flow_box.get_first_child()
        while child:
            next_child = child.get_next_sibling()
            flow_box.remove(child)
            child = next_child

    def _update_menu_content(
        self, x: int, y: int, widget_factory: WidgetFactory
    ) -> None:
        self._clear_flow_box(self._flow_box)
        self._clear_flow_box(self._tool_flow)

        if self._flow_box is None or self._popover is None:
            return

        self._populate_widget_buttons(x, y, widget_factory)
        if not self.parent_window.embedded:
            self._populate_tool_buttons(widget_factory)

    def _populate_widget_buttons(
        self, x: int, y: int, widget_factory: WidgetFactory
    ) -> None:
        entries = widget_factory.menu_entries(self.parent_window.editing_context())
        if self._flow_box is None:
            return

        if not entries:
            label = Gtk.Label(label=_("No widgets found"))
            label.set_margin_top(20)
            label.set_margin_bottom(20)
            self._flow_box.append(label)
            return

        for entry in entries:
            if self.parent_window.embedded:
                button = control_button(entry.name, entry.spec.icon, enabled=entry.enabled)
                if not entry.enabled:
                    button.set_tooltip_text(_("Requires a controller with analog triggers"))
            else:
                button = Gtk.Button(label=entry.name)
                button.set_size_request(100, 40)
            self._connect_action(
                button, partial(self.parent_window.place_control, entry.spec.id, x, y)
            )
            self._flow_box.append(button)

    def _populate_tool_buttons(self, widget_factory: WidgetFactory) -> None:
        if self._tool_flow is None:
            return

        tool_items = [
            (_("Refresh widgets"), widget_factory.reload_widgets),
            (_("Clear all"), self._clear_all_widgets),
            (_("Save layout"), self.save_layout),
            (_("Load layout"), lambda: self.load_layout(widget_factory)),
        ]

        for label, callback in tool_items:
            button = Gtk.Button(label=label)
            button.set_size_request(70, 35)
            self._connect_action(button, callback)
            self._tool_flow.append(button)

    def _connect_action(self, button: Gtk.Button, action: Callable[[], None]) -> None:
        def activate(_button):
            action()
            if self._popover:
                self._popover.popdown()

        button.connect("clicked", activate)

    def _clear_all_widgets(self) -> None:
        self.parent_window.on_clear_widgets(None)

    def save_layout(self) -> None:
        self.file_actions.save_layout(
            lambda path: self.layout_service.save_layout(
                path,
                self.parent_window.workspace_manager.iter_widgets(),
            )
        )

    def load_layout(self, widget_factory: WidgetFactory) -> None:
        self.file_actions.load_layout(
            lambda path: self.open_layout(path, widget_factory)
        )

    def open_layout(self, path: str, widget_factory: WidgetFactory) -> int:
        return self.layout_service.load_layout(
            path,
            widget_factory,
            lambda: self.parent_window.on_clear_widgets(None),
            self.parent_window.attach_widget_at_position,
        )
