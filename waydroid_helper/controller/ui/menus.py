#!/usr/bin/env python3
"""Dynamic context menu UI."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from gettext import gettext as _
from typing import TYPE_CHECKING

import gi
from gi.repository import Gdk, Gtk

from waydroid_helper.controller.ui.editor_controls import control_button, control_menu_grid
from waydroid_helper.controller.ui.layout_file_actions import LayoutFileActions

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")


if TYPE_CHECKING:
    from waydroid_helper.controller.app.window import MappingWindow


class ContextMenuManager:
    """Builds the context popover and delegates non-UI work to services."""

    def __init__(self, parent_window: MappingWindow):
        self.parent_window = parent_window
        self.file_actions = LayoutFileActions(parent_window)
        self._popover: "Gtk.Popover | None" = None
        self._flow_box: "Gtk.FlowBox | None" = None
        self._tool_flow: "Gtk.FlowBox | None" = None

    def show_widget_creation_menu(self, x: float, y: float):
        if self._popover is None:
            self._popover = self._create_popover()

        self._update_menu_content(x, y)

        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        self._popover.set_pointing_to(rect)
        self._popover.popup()

    def _create_popover(self) -> Gtk.Popover:
        popover = Gtk.Popover(has_arrow=False, autohide=True)
        popover.set_parent(self.parent_window.canvas)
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

    def _update_menu_content(self, x: float, y: float) -> None:
        self._clear_flow_box(self._flow_box)
        self._clear_flow_box(self._tool_flow)

        if self._flow_box is None or self._popover is None:
            return

        self._populate_widget_buttons(x, y)
        if not self.parent_window.embedded:
            self._populate_tool_buttons()

    def _populate_widget_buttons(self, x: float, y: float) -> None:
        entries = self.parent_window.widget_factory.menu_entries(self.parent_window.editing_context())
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
            self._connect_action(button, partial(self.parent_window.place_control, entry.spec.id, x, y))
            self._flow_box.append(button)

    def _populate_tool_buttons(self) -> None:
        if self._tool_flow is None:
            return

        tool_items = [
            (_("Clear all"), self.parent_window.clear_widgets),
            (_("Save layout"), self.save_layout),
            (_("Load layout"), self.load_layout),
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

    def save_layout(self) -> None:
        if not self.parent_window.commit_bindings():
            return

        def save(path: str) -> None:
            try:
                self.parent_window.layout_service.save_layout(
                    path, self.parent_window.workspace_manager.iter_widgets()
                )
            except (ValueError, OSError) as error:
                self.parent_window.show_notification(str(error))

        self.file_actions.save_layout(save)

    def load_layout(self) -> None:
        self.file_actions.load_layout(self.open_layout)

    def open_layout(self, path: str) -> None:
        try:
            data = self.parent_window.layout_service.load_layout(path)
            self.parent_window.restore_layout(data)
        except (ValueError, OSError) as error:
            self.parent_window.show_notification(str(error))
