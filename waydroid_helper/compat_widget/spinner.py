"""A spinner that starts immediately on all supported Adwaita versions."""

from typing import final

from gi.repository import Adw, Gtk

from . import ADW_VERSION


@final
class Spinner(Adw.Bin):
    __gtype_name__ = "Spinner"

    def __init__(self):
        super().__init__()
        if ADW_VERSION >= (1, 6, 0):
            self._spinner = Adw.Spinner.new()
        else:
            self._spinner = Gtk.Spinner(spinning=True)
        self.set_child(self._spinner)

    def set_spinning(self, spinning: bool) -> None:
        if isinstance(self._spinner, Gtk.Spinner):
            self._spinner.set_spinning(spinning)
        else:
            self._spinner.set_visible(spinning)

    def set_halign(self, align: Gtk.Align) -> None:
        self._spinner.set_halign(align)

    def set_valign(self, align: Gtk.Align) -> None:
        self._spinner.set_valign(align)

    def set_size_request(self, width: int, height: int) -> None:
        self._spinner.set_size_request(width, height)


Spinner.set_css_name("compat-spinner")
