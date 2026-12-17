# pyright: reportUnknownArgumentType=false
from typing import Callable

from gi.repository import Gtk

from waydroid_helper.util import template


@template(resource_path="/com/jaoushingan/WaydroidHelper/ui/InfoBar.ui")
class InfoBar(Gtk.Revealer):
    __gtype_name__: str = "InfoBar"
    label: Gtk.Label = Gtk.Template.Child()
    cancel_button: Gtk.Button = Gtk.Template.Child()
    ok_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, label: str, cancel_callback:Callable[[Gtk.Button],None]|None=None, ok_callback:Callable[[Gtk.Button],None]|None=None):
        super().__init__()
        self.label.set_text(label)
        if cancel_callback:
            self.cancel_button.connect("clicked", cancel_callback)
        if ok_callback:
            self.ok_button.connect("clicked", ok_callback)

        self.cancel_button.connect_after("clicked", self._hide_bar)
        self.ok_button.connect_after("clicked", self._hide_bar)
        self.connect("notify::child-revealed", self._on_transition_finished)

        css_provider = Gtk.CssProvider()
        css_provider.load_from_data(  # pyright:ignore[reportUnknownMemberType]
            " .info { background-color: mix(@accent_bg_color, @window_bg_color, 0.3); } "
        )

        Gtk.StyleContext.add_provider_for_display(
            self.get_display(), css_provider, Gtk.STYLE_PROVIDER_PRIORITY_USER
        )

    def _hide_bar(self, _button):
        self.label.set_size_request(-1, -1)
        self.set_reveal_child(False)

    def _on_transition_finished(self, *_):
        # GtkRevealer reports completion even when animations are disabled.
        self.label.queue_resize()
        self.queue_resize()
