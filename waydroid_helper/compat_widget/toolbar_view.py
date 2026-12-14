"""Toolbar layout for libadwaita releases before and after 1.4."""

from gi.repository import Adw, Gtk

from . import ADW_VERSION


class _ToolbarBox(Gtk.Box):
    """Mirror the three slots used by the application on older desktops."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._top_bar = self._content = self._bottom_bar = None

    def set_content(self, content: Gtk.Widget | None) -> None:
        if self._content:
            self.remove(self._content)
        self._content = content
        if content:
            self.insert_child_after(content, self._top_bar)
            content.set_vexpand(True)

    def add_top_bar(self, widget: Gtk.Widget) -> None:
        if self._top_bar:
            self.remove(self._top_bar)
        self._top_bar = widget
        if widget:
            self.prepend(widget)

    def add_bottom_bar(self, widget: Gtk.Widget) -> None:
        if self._bottom_bar:
            self.remove(self._bottom_bar)
        self._bottom_bar = widget
        if widget:
            self.append(widget)


class ToolbarView(Adw.Bin):
    __gtype_name__ = "ToolbarView"

    @classmethod
    def new(cls):
        return cls()

    def __init__(self):
        super().__init__()
        self._toolbar_view = Adw.ToolbarView.new() if ADW_VERSION >= (1, 4, 0) else _ToolbarBox()
        self.set_child(self._toolbar_view)

    def set_content(self, content: Gtk.Widget | None = None) -> None:
        self._toolbar_view.set_content(content)

    def add_top_bar(self, widget: Gtk.Widget) -> None:
        self._toolbar_view.add_top_bar(widget)

    def add_bottom_bar(self, widget: Gtk.Widget) -> None:
        self._toolbar_view.add_bottom_bar(widget)


ToolbarView.set_css_name("compat-toolbarview")
