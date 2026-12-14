"""A navigation page that can also be hosted in an older Adw.Leaflet."""

from gi.repository import Adw, GObject, Gtk

from . import ADW_VERSION

_NATIVE_PAGE = ADW_VERSION >= (1, 4, 0)
_BasePage = Adw.NavigationPage if _NATIVE_PAGE else Gtk.Box


class NavigationPage(_BasePage):
    __gtype_name__ = "NavigationPage"

    def __init__(
        self, child: Gtk.Widget | None = None, title: str = "", tag: str | None = None
    ):
        if _NATIVE_PAGE:
            super().__init__(child=child, title=title, tag=tag)
        else:
            super().__init__(name=tag, title=title)
            self._child = None
            self.set_child(child)

    @classmethod
    def new(cls, child: Gtk.Widget, title: str):
        return cls(child=child, title=title)

    @classmethod
    def new_with_tag(cls, child: Gtk.Widget, title: str, tag: str):
        return cls(child=child, title=title, tag=tag)

    if not _NATIVE_PAGE:
        title = GObject.Property(type=str, default="")

        def set_child(self, child: Gtk.Widget | None = None) -> None:
            if self._child:
                self.remove(self._child)
            self._child = child
            if child:
                self.append(child)
                child.set_vexpand(True)
                child.set_hexpand(True)

        def set_tag(self, tag: str) -> None:
            self.set_name(tag)

        def get_tag(self) -> str:
            return self.get_name()

        def get_title(self) -> str:
            return self.title
