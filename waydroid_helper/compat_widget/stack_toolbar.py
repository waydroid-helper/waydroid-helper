"""Shared view switcher layout for the management window and instance page."""

from gi.repository import Adw, GObject, Gtk

from . import ADW_VERSION
from .header_bar import HeaderBar
from .toolbar_view import ToolbarView


class StackToolbar(ToolbarView):
    """Show the stack switcher in the header or at the bottom on narrow windows."""

    def __init__(self, title: str = ""):
        super().__init__()
        self.stack = Adw.ViewStack()
        self.header = HeaderBar()
        self._bottom = Adw.ViewSwitcherBar(stack=self.stack)
        self.set_content(self.stack)
        self.add_top_bar(self.header)
        self.add_bottom_bar(self._bottom)

        if ADW_VERSION >= (1, 4, 0):
            switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
            self._root_handler = self.connect("notify::root", self._install_breakpoint)
        else:
            self.header.set_property("centering-policy", Adw.CenteringPolicy.STRICT)
            switcher = Adw.ViewSwitcherTitle(stack=self.stack, title=title)
            switcher.bind_property(
                "title-visible", self._bottom, "reveal", GObject.BindingFlags.SYNC_CREATE
            )
        self.header.set_title_widget(switcher)

    @staticmethod
    def _install_breakpoint(toolbar, _param):
        # A navigation page is built before it has a window. Register only
        # once when rooted, since revisiting the same page can root it again.
        window = toolbar.get_root()
        if not window or not hasattr(window, "add_breakpoint"):
            return
        toolbar.disconnect(toolbar._root_handler)
        condition = Adw.BreakpointCondition.new_length(
            Adw.BreakpointConditionLengthType.MAX_WIDTH, 550, Adw.LengthUnit.PX
        )
        breakpoint = Adw.Breakpoint.new(condition)
        empty_title = GObject.Value()
        empty_title.init(GObject.TYPE_OBJECT)
        empty_title.set_object(None)
        breakpoint.add_setters(
            [toolbar._bottom, toolbar.header], ["reveal", "title-widget"], [True, empty_title]
        )
        window.add_breakpoint(breakpoint)

    def add_page(self, child: Gtk.Widget, name: str, title: str, icon: str) -> None:
        self.stack.add_titled(child, name, title).set_icon_name(icon)
