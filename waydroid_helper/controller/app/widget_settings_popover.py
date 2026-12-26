#!/usr/bin/env python3
"""Widget settings popover presentation."""

from __future__ import annotations

from gettext import gettext as _, pgettext
from typing import TYPE_CHECKING

from gi.repository import Adw, Gdk, Gtk

from waydroid_helper.controller.core.event_bus import Event, EventType, MaskPoint
from waydroid_helper.controller.ui.editor_controls import SettingsPanel
from waydroid_helper.util.numeric import clamp


if TYPE_CHECKING:
    from waydroid_helper.controller.app.window import MappingWindow


class WidgetSettingsPopoverPresenter:
    """Builds and tears down widget settings popovers."""

    def __init__(self, window: MappingWindow) -> None:
        self.window = window
        self.modal_active = False

    def show(self, widget, autohide: bool) -> None:
        popover = Gtk.Popover()
        popover.set_autohide(autohide)

        mask = None if autohide else self._install_modal_mask()

        def closed(p):
            if mask is not None:
                self.window.canvas.remove_overlay(mask)
                self.modal_active = False
            widget.get_config_manager().clear_ui_references()
            p.unparent()
            self.window.queue_draw()

        popover.connect("closed", closed)
        popover.set_parent(self.window.canvas)
        self._populate_content(popover, widget)
        self._point_to_settings_button(popover, widget)
        popover.popup()

    def _install_modal_mask(self) -> Gtk.Box:
        # The macro editor uses a click on the canvas to insert coordinates.
        # The router leaves the surface to the mask until the popover closes.
        mask_layer = Gtk.Box()
        mask_layer.set_hexpand(True)
        mask_layer.set_vexpand(True)
        mask_layer.set_name("mask-layer")
        mask_layer.set_cursor_from_name("default")
        mask_layer.set_can_target(True)
        mask_layer.set_focusable(True)

        click_controller = Gtk.GestureClick()
        click_controller.set_button(0)

        def on_mask_clicked(controller, n_press, x, y):
            self.window.event_bus.emit(
                Event(EventType.MASK_CLICKED, self.window, MaskPoint(int(x), int(y)))
            )
            controller.set_state(Gtk.EventSequenceState.CLAIMED)
            return True

        click_controller.connect("pressed", on_mask_clicked)
        mask_layer.add_controller(click_controller)

        self.modal_active = True
        self.window.canvas.add_overlay(mask_layer)
        mask_layer.grab_focus()
        return mask_layer

    def _populate_content(self, popover: Gtk.Popover, widget) -> None:
        main_box = SettingsPanel(f"{widget.WIDGET_NAME} {_('Settings')}")
        popover.set_child(main_box)

        if widget.SPEC.cancel_target:
            main_box.append(self._cancel_settings(widget))

        config_manager = widget.get_config_manager()
        if not config_manager.configs:
            main_box.append(Gtk.Label(label=_("This widget has no settings.")))
            return

        main_box.append(config_manager.create_ui_panel())

        def on_confirm_clicked():
            config_manager.emit("confirmed")
            popover.popdown()

        main_box.add_confirm(on_confirm_clicked)

    def _cancel_settings(self, widget):
        from waydroid_helper.controller.app.emulator_preferences import add_switch_row

        group = Adw.PreferencesGroup()

        # The cancel button is shared by the skills in this profile. Its
        # presence in the layout is the setting, including after undo/import.
        def target():
            return next((w for w in self.window.workspace_manager.iter_widgets()
                         if w.SPEC.id == widget.SPEC.cancel_target), None)

        toggle = add_switch_row(group, pgettext("Controller Widgets", "Enable Cancel Button"))
        toggle.set_active(target() is not None)

        def toggle_cancel(row, _prop):
            current = target()
            if row.get_active() and current is None:
                button = self.window.widget_factory.create_widget(widget.SPEC.cancel_target)
                if button is not None:
                    width, height = widget.screen_geometry.get_host_resolution()
                    self.window.create_widget_at_position(
                        button, clamp(.8 * width - button.width / 2, 0, width - button.width),
                        clamp((height - button.height) / 2, 0, height - button.height),
                    )
            elif not row.get_active() and current is not None:
                self.window.workspace_manager.delete_specific_widget(current)

        toggle.connect("notify::active", toggle_cancel)
        return group

    def _point_to_settings_button(self, popover: Gtk.Popover, widget) -> None:
        settings_button_rect = Gdk.Rectangle()
        bounds = widget.get_settings_button_bounds()
        settings_button_rect.x = bounds[0] + widget.x
        settings_button_rect.y = bounds[1] + widget.y
        settings_button_rect.width = bounds[2]
        settings_button_rect.height = bounds[3]
        popover.set_pointing_to(settings_button_rect)
        popover.set_position(Gtk.PositionType.BOTTOM)
