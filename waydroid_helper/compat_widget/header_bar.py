# pyright: reportUnknownMemberType=false
# pyright: reportUnknownParameterType=false
# pyright: reportMissingParameterType=false
# pyright: reportRedeclaration=false
# pyright: reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false
# pyright: reportAny=false
# pyright: reportMissingSuperCall=false
# pyright: reportCallIssue=false

# from typing import override
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, GObject, Gtk

from .navigation_page import NavigationPage
from .navigation_view import NavigationView

GTK_VERSION = Gtk.get_major_version(), Gtk.get_minor_version(), Gtk.get_micro_version()
ADW_VERSION = Adw.get_major_version(), Adw.get_minor_version(), Adw.get_micro_version()
GLIB_VERSION = GLib.MAJOR_VERSION, GLib.MINOR_VERSION, GLib.MICRO_VERSION


class HeaderBarMeta(type(GObject.Object)):
    def __new__(mcs, name, bases, attrs):
        # final class
        for base in bases:
            if isinstance(base, HeaderBarMeta):
                raise TypeError(
                    "type '{0}' is not an acceptable base type".format(base.__name__)
                )

        def __init__(self):
            super(self.__class__, self).__init__()
            self._header = Adw.HeaderBar.new()
            self._header.bind_property(
                "title-widget",
                self,
                "title-widget",
                GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.BIDIRECTIONAL,
            )

            self._header.bind_property(
                "centering-policy",
                self,
                "centering-policy",
                GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.BIDIRECTIONAL,
            )
            self.set_layout_manager(Gtk.BinLayout())
            self._header.set_parent(self)
            if ADW_VERSION < (1, 4, 0):
                self._back_button = None

            self.connect("destroy", on_destroy)

        def __getattr__(self, name):
            return getattr(self._header, name)

        def on_destroy(widget):
            child = widget.get_first_child()
            if child is not None:
                child.unparent()

        def do_unroot(self):
            if ADW_VERSION < (1, 4, 0) and self._back_button is not None:
                self._header.remove(self._back_button)
                self._back_button = None
            Gtk.Widget.do_unroot(self)

        if ADW_VERSION >= (1, 4, 0):

            def do_root(self):
                Gtk.Widget.do_root(self)

        else:

            def do_root(self):
                Gtk.Widget.do_root(self)
                page = self.get_ancestor(NavigationPage)
                view = self.get_ancestor(NavigationView)
                if page and view:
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

        @classmethod
        def new(cls):
            return HeaderBar()

        attrs["__init__"] = __init__
        attrs["__getattr__"] = __getattr__
        attrs["do_unroot"] = do_unroot
        attrs["do_root"] = do_root
        attrs["new"] = new

        return super().__new__(mcs, name, bases, attrs)


class HeaderBar(Gtk.Widget, metaclass=HeaderBarMeta):
    __gtype_name__: str = "HeaderBar"
    title_widget: GObject.Property = GObject.Property(type=Gtk.Widget, default=None)
    centering_policy: GObject.Property = GObject.Property(
        type=Adw.CenteringPolicy, default=Adw.CenteringPolicy.LOOSE
    )

    def __init__(self):
        pass

    def __getattr__(self, name):
        pass

    # @override
    def do_unroot(self):
        pass

    # @override
    def do_root(self):
        pass



HeaderBar.set_css_name("compat-headerbar")
