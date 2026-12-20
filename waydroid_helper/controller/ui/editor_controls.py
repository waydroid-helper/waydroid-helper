"""Shared GTK elements for control creation and settings."""

from collections.abc import Callable
from gettext import gettext as _

from gi.repository import Gtk


def control_menu_grid() -> tuple[Gtk.ScrolledWindow, Gtk.FlowBox]:
    """The creation menu uses the same grid for both emulator mappers."""
    scrolled = Gtk.ScrolledWindow()
    scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scrolled.set_max_content_height(300)
    scrolled.set_max_content_width(400)
    scrolled.set_propagate_natural_height(True)
    scrolled.set_propagate_natural_width(True)

    flow_box = Gtk.FlowBox()
    flow_box.set_orientation(Gtk.Orientation.HORIZONTAL)
    flow_box.set_selection_mode(Gtk.SelectionMode.NONE)
    flow_box.set_column_spacing(4)
    flow_box.set_row_spacing(4)
    flow_box.set_margin_top(8)
    flow_box.set_margin_bottom(8)
    flow_box.set_margin_start(8)
    flow_box.set_margin_end(8)
    flow_box.set_min_children_per_line(2)
    flow_box.set_max_children_per_line(4)
    scrolled.set_child(flow_box)
    return scrolled, flow_box


def control_button(label: str, icon: str, *, enabled: bool = True) -> Gtk.Button:
    button = Gtk.Button(sensitive=enabled)
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    image = Gtk.Image.new_from_icon_name(icon)
    image.set_pixel_size(24)
    content.append(image)
    content.append(
        Gtk.Label(
            label=label,
            wrap=True,
            justify=Gtk.Justification.CENTER,
        )
    )
    button.set_child(content)
    button.add_css_class("flat")
    button.set_size_request(82, 54)
    return button


class SettingsPanel(Gtk.Box):
    """Common spacing, heading and confirmation action for both sets of controls."""

    def __init__(self, title: str):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.set_size_request(250, -1)
        label = Gtk.Label(label=title, halign=Gtk.Align.CENTER)
        label.add_css_class("heading")
        self.append(label)

    def add_confirm(self, confirm: Callable[[], None]) -> None:
        button = Gtk.Button(label=_("OK"), halign=Gtk.Align.END)
        button.add_css_class("suggested-action")
        button.connect("clicked", lambda *_: confirm())
        self.append(button)
