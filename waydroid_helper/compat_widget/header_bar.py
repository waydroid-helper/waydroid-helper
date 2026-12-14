"""Header bar with a manual back button for legacy navigation views."""

from gi.repository import Adw, GObject, Gtk

from . import ADW_VERSION
from .navigation_page import NavigationPage
from .navigation_view import NavigationView


class HeaderBar(Adw.Bin):
    __gtype_name__ = "HeaderBar"
    title_widget = GObject.Property(type=Gtk.Widget, default=None)
    centering_policy = GObject.Property(
        type=Adw.CenteringPolicy, default=Adw.CenteringPolicy.LOOSE
    )

    @classmethod
    def new(cls):
        return cls()

    def __init__(self):
        super().__init__()
        self._header = Adw.HeaderBar.new()
        self.set_child(self._header)
        self._back_button = None
        for prop in ("title-widget", "centering-policy"):
            self._header.bind_property(
                prop, self, prop,
                GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.BIDIRECTIONAL,
            )

    def __getattr__(self, name):
        header = self.__dict__.get("_header")
        if header is None:
            raise AttributeError(name)
        return getattr(header, name)

    if ADW_VERSION < (1, 4, 0):
        def do_root(self):
            Adw.Bin.do_root(self)
            page = self.get_ancestor(NavigationPage)
            view = self.get_ancestor(NavigationView)
            if not page or not view:
                return
            stack = view.get_navigation_stack()
            if stack and stack[0] != page:
                back = Gtk.Button(icon_name="go-previous-symbolic")
                back.add_css_class("flat")
                back.connect("clicked", lambda button: button.get_ancestor(NavigationView).pop())
                self._header.pack_start(back)
                self._back_button = back
            if not self._header.get_title_widget():
                title = Gtk.Label(label=page.get_title())
                title.add_css_class("heading")
                self._header.set_title_widget(title)

        def do_unroot(self):
            if self._back_button is not None:
                self._header.remove(self._back_button)
                self._back_button = None
            Adw.Bin.do_unroot(self)


HeaderBar.set_css_name("compat-headerbar")
