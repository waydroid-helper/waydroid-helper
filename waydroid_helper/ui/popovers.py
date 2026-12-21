"""Shared layout for scrollable popovers and drop-down choices."""

from collections.abc import Callable

from gi.repository import GObject, Gtk, Pango


def scrolled_content(
    child: Gtk.Widget, *, max_height: int, max_width: int = -1, natural_width: bool = True
) -> Gtk.ScrolledWindow:
    # The overlay scrollbar expands to 24 logical pixels on hover. Keep the
    # margins inside the viewport so the scrollbar sits beside the controls.
    child.set_margin_start(24)
    child.set_margin_end(24)
    child.set_margin_top(8)
    child.set_margin_bottom(8)
    return Gtk.ScrolledWindow(
        child=child,
        hscrollbar_policy=Gtk.PolicyType.NEVER,
        propagate_natural_width=natural_width,
        propagate_natural_height=True,
        max_content_width=max_width,
        max_content_height=max_height,
    )


def choice_factory(
    *, popup: bool = True, get_text: Callable = Gtk.StringObject.get_string
) -> Gtk.SignalListItemFactory:
    """Let long choices wrap and keep the selection mark clear of the scrollbar."""

    def setup(_factory, item: Gtk.ListItem) -> None:
        label = Gtk.Label(
            xalign=0,
            hexpand=True,
            wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
            max_width_chars=40,
        )
        item.bind_property(
            "item",
            label,
            "label",
            GObject.BindingFlags.SYNC_CREATE,
            lambda _binding, value: get_text(value) if value is not None else "",
        )
        if not popup:
            item.set_child(label)
            return

        # A short selection such as "All" can make a drop-down very narrow.
        label.set_width_chars(20)
        box = Gtk.Box(spacing=6, margin_end=8)
        box.append(label)
        check = Gtk.Image.new_from_icon_name("object-select-symbolic")
        item.bind_property(
            "selected",
            check,
            "opacity",
            GObject.BindingFlags.SYNC_CREATE,
            lambda _binding, selected: float(selected),
        )
        box.append(check)
        item.set_child(box)

    factory = Gtk.SignalListItemFactory()
    factory.connect("setup", setup)
    return factory
