"""User-selected shortcuts from the embedded window's More menu."""

from dataclasses import dataclass
from gettext import gettext as _

from gi.repository import Gdk, Gio, GLib, Gtk

from waydroid_helper.util import connect_weakly


PREFERENCE = "emulator-titlebar-shortcuts"


@dataclass
class _Shortcut:
    icon: str
    button: Gtk.Widget
    external: bool | None


class TitlebarShortcuts:
    def __init__(self, settings):
        self.settings = settings
        self.shortcuts: dict[str, _Shortcut] = {}
        self.external = None
        self.box = Gtk.Box(spacing=4, homogeneous=True, valign=Gtk.Align.CENTER)
        # A long list must not raise the minimum width of the Android surface.
        self.widget = Gtk.ScrolledWindow(
            child=self.box,
            hscrollbar_policy=Gtk.PolicyType.EXTERNAL,
            vscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_width=True,
        )
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self._scroll)
        self.widget.add_controller(scroll)
        connect_weakly(settings, "changed::" + PREFERENCE, self._sync)

    def _scroll(self, controller, _dx, dy):
        adjustment = self.widget.get_hadjustment()
        if adjustment.get_upper() <= adjustment.get_page_size():
            return False
        if controller.get_unit() == Gdk.ScrollUnit.WHEEL:
            first = next(button for button in self.box if button.get_visible())
            dy *= first.get_allocation().width + self.box.get_spacing()
        adjustment.set_value(adjustment.get_value() + dy)
        return True

    def register(self, name, icon, button, *, external=None):
        self.shortcuts[name] = _Shortcut(icon, button, external)
        button.add_css_class("flat")
        button.add_css_class("emulator-tool")
        self.box.append(button)
        self._listen(button, name)

    def watch_menu(self, popover):
        self._listen(popover, None)

    def in_view(self, button):
        # Scrolled-out buttons remain mapped but cannot anchor a visible popup.
        if not button.get_mapped():
            return False
        ok, bounds = button.compute_bounds(self.widget)
        return (
            ok and bounds.get_x() >= 0
            and bounds.get_x() + bounds.get_width() <= self.widget.get_width()
        )

    def _listen(self, widget, name):
        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self._context_menu, name)
        widget.add_controller(click)

    def set_external(self, external):
        if self.external != external:
            self.external = external
            self._sync()

    def _sync(self, *_args):
        order = self.settings.get_strv(PREFERENCE)
        self.menu_icons = {}
        for name, shortcut in self.shortcuts.items():
            active = shortcut.external is None or shortcut.external == self.external
            if active:
                self.menu_icons[shortcut.icon] = name
            shortcut.button.set_visible(active and name in order)
        previous = None
        for name in dict.fromkeys(order):
            if name in self.shortcuts:
                button = self.shortcuts[name].button
                self.box.reorder_child_after(button, previous)
                previous = button
        self.widget.set_visible(any(button.get_visible() for button in self.box))

    def _shortcut_at(self, menu, x, y):
        # GTK recreates rows when a label or mapper changes. Look up the
        # current icon so the shortcut works in every locale.
        row = menu.pick(x, y, Gtk.PickFlags.DEFAULT)
        while row and row != menu and row.get_css_name() != "modelbutton":
            row = row.get_parent()
        if not row or row == menu or row.has_css_class("title"):
            return None
        icon = row.get_property("icon")
        if isinstance(icon, Gio.ThemedIcon):
            return self.menu_icons.get(icon.get_names()[0])
        return None

    def _change(self, _action, _parameter, name, pinned):
        order = [key for key in self.settings.get_strv(PREFERENCE) if key != name]
        if not pinned:
            order.append(name)
        if self.settings.set_strv(PREFERENCE, order) and not pinned:
            # Wait for the newly shown button to be allocated.
            button = self.shortcuts[name].button
            GLib.idle_add(self.widget.get_child().scroll_to, button, None)

    def _context_menu(self, gesture, _count, x, y, name):
        anchor = gesture.get_widget()
        if name is None:
            name = self._shortcut_at(anchor, x, y)
            if name is None:
                return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        pinned = name in self.settings.get_strv(PREFERENCE)
        label = _("Remove from title bar") if pinned else _("Add to title bar")
        menu = Gio.Menu()
        menu.append(label, "shortcut.change")
        popup = Gtk.PopoverMenu.new_from_model(menu)
        popup.set_has_arrow(False)
        popup.set_parent(anchor)
        if isinstance(anchor, Gtk.Popover):
            point = Gdk.Rectangle()
            point.x, point.y, point.width, point.height = int(x), int(y), 1, 1
            popup.set_pointing_to(point)
        else:
            anchor.set_has_tooltip(False)

        def closed(pop):
            pop.unparent()
            if not isinstance(anchor, Gtk.Popover):
                anchor.set_has_tooltip(True)

        popup.connect("closed", closed)

        actions = Gio.SimpleActionGroup()
        action = Gio.SimpleAction.new("change", None)
        action.set_enabled(self.settings.is_writable(PREFERENCE))
        action.connect("activate", self._change, name, pinned)
        actions.add_action(action)
        popup.insert_action_group("shortcut", actions)
        popup.popup()
