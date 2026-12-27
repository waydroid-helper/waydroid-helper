"""Device settings and adaptive navigation for the embedded emulator."""

from gettext import gettext as _

from gi.repository import Adw, Gtk

from waydroid_helper.build_features import GAMEPAD
from waydroid_helper.compat_widget import Dialog, ToolbarView
from waydroid_helper.controller.app.emulator_display import DisplaySettingsPage
from waydroid_helper.controller.app.emulator_preferences import ShortcutRow
from waydroid_helper.controller.shortcuts import Shortcut, XTMAPPER_SHORTCUTS
from waydroid_helper.ui.mapper_input_rows import add_mapper_input_rows
from waydroid_helper.util import connect_weakly


class InputSettingsPage(Adw.PreferencesPage):
    def __init__(self, settings, mapper, defaults, shortcuts):
        super().__init__()
        self.mapper = mapper
        group = Adw.PreferencesGroup()
        self.add(group)
        self._descriptions = (
            _("Runs on the desktop and maps keyboard, mouse and gamepad input to touch gestures.")
            if GAMEPAD
            else _("Runs on the desktop and maps keyboard and mouse input to touch gestures."),
            _("Runs in Android and maps keyboard and mouse input to touch gestures."),
        )
        self.choice = Adw.ComboRow(
            title=_("Key mapper"),
            subtitle=self._descriptions[0],
            model=Gtk.StringList.new(["Waydroid Helper", "XtMapper"]),
            use_markup=False,
        )
        group.add(self.choice)
        self.open = Adw.ActionRow(
            title=_("Open XtMapper"),
            activatable=True,
        )
        self.open.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        self.open.connect("activated", lambda *_: mapper.open())
        group.add(self.open)

        self.helper_input = Adw.PreferencesGroup(title="Waydroid Helper")
        self.helper_input.add(self._passthrough_row(settings))
        add_mapper_input_rows(self.helper_input, defaults)
        self.add(self.helper_input)

        commands = Adw.PreferencesGroup(title=_("Window shortcuts"))
        self.add(commands)
        self.reset_shortcuts = Gtk.Button(label=_("Reset to defaults"))
        self.reset_shortcuts.add_css_class("flat")
        self.reset_shortcuts.connect("clicked", lambda *_: shortcuts.reset())
        commands.set_header_suffix(self.reset_shortcuts)
        self.shortcut_rows = {
            action: ShortcutRow(action.title, shortcuts, action, shortcuts.assign)
            for action in shortcuts.actions
        }
        for row in self.shortcut_rows.values():
            commands.add(row)
        connect_weakly(shortcuts, "changed", self._update_shortcuts)
        self._update_shortcuts(shortcuts)
        self.choice.connect("notify::selected", self._selected)
        self.sync()

    def _update_shortcuts(self, shortcuts):
        self.open.set_subtitle(
            _("To edit controls here, open a game and press %s.") % shortcuts.label(Shortcut.EDIT)
        )
        self.reset_shortcuts.set_sensitive(
            any(shortcuts.bindings[action] != action.default for action in shortcuts.actions)
        )

    @staticmethod
    def _passthrough_row(settings) -> Adw.ActionRow:
        switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        settings.bind("emulator-input-passthrough", switch, "active", 0)
        passthrough = Adw.ActionRow(
            title=_("Pass through unmapped keys and mouse events"),
            subtitle=_(
                "Send unbound input through Wayland. Profiles with bindings use scrcpy for left "
                "clicks so dragging and mapped touches work together. Recording also uses scrcpy."
            ),
            activatable_widget=switch,
        )
        passthrough.add_suffix(switch)
        return passthrough

    def _selected(self, row, _spec):
        selected = row.get_selected()
        row.set_subtitle(self._descriptions[selected])
        if not self._syncing:
            self.mapper.select(selected == 1)

    def sync(self):
        mapper = self.mapper
        self._syncing = True
        if not mapper.busy:
            self.choice.set_selected(int(mapper.active))
        self._syncing = False
        available = mapper.available
        self.choice.set_sensitive(available)
        self.helper_input.set_visible(not mapper.active)
        for action, row in self.shortcut_rows.items():
            row.set_sensitive(not mapper.active or action in XTMAPPER_SHORTCUTS)
        self.open.set_visible(mapper.active)
        self.open.set_sensitive(available)


def performance_page(settings):
    page = Adw.PreferencesPage()
    group = Adw.PreferencesGroup()
    page.add(group)
    values = ("auto", "gl", "vulkan")
    row = Adw.ComboRow(
        title=_("Window renderer"),
        subtitle=_("The window renderer takes effect the next time you open the emulator."),
        model=Gtk.StringList.new([_("Automatic"), "OpenGL", "Vulkan"]),
    )
    key = "emulator-window-renderer"
    row.set_selected(values.index(settings.get_string(key)))
    row.connect("notify::selected",
                lambda row, _: settings.set_string(key, values[row.get_selected()]))
    group.add(row)
    return page


class DeviceSettings(Dialog):
    def __init__(self, parent, preferences, *, restart=None):
        super().__init__(
            title=_("Device settings"), parent=parent, content_width=820, content_height=540
        )
        self.preferences = preferences
        self.restart = restart
        # A transient GTK window can unmap before its final reference is
        # released. Clear the owner's reference as soon as it disappears.
        self.connect("unmap" if isinstance(self, Gtk.Window) else "closed", self._closed)

        self.stack = Adw.ViewStack()
        self.display = DisplaySettingsPage(preferences, self._restart)
        self.input = InputSettingsPage(
            preferences, parent.xtmapper, parent.config.mapper_input, parent.shortcuts
        )
        self._handler = preferences.connect("changed::emulator-display-mode", self.display.settings_changed)
        theme = Gtk.IconTheme.get_for_display(self.get_display())
        for child, name, title, symbolic, fallback in (
            (performance_page(preferences), "performance", _("Performance"),
             "power-profile-performance-symbolic", "utilities-system-monitor"),
            (self.display, "display", _("Display"), "video-display-symbolic", "video-display"),
            (self.input, "input", _("Input"),
             "input-keyboard-symbolic", "input-keyboard"),
        ):
            page = self.stack.add_titled(child, name, title)
            page.set_icon_name(symbolic if theme.has_icon(symbolic) else fallback)

        if hasattr(Adw, "ViewSwitcherSidebar"):
            self.set_content(self._split_view())
        else:
            # Older libadwaita versions expose the same stack and pages
            # through their native tab switcher.
            toolbar = ToolbarView()
            header = Adw.HeaderBar()
            header.set_title_widget(Adw.ViewSwitcher(stack=self.stack))
            toolbar.add_top_bar(header)
            toolbar.set_content(self.stack)
            self.set_content(toolbar)

    def _split_view(self):
        def pane(widget, title):
            toolbar = Adw.ToolbarView()
            toolbar.add_top_bar(Adw.HeaderBar())
            toolbar.set_content(widget)
            return Adw.NavigationPage.new(toolbar, title)

        sidebar = Adw.ViewSwitcherSidebar(stack=self.stack)
        content = pane(self.stack, _("Performance"))
        split = Adw.NavigationSplitView(
            sidebar=pane(sidebar, self.get_title()), content=content,
            min_sidebar_width=160, max_sidebar_width=220,
        )
        def update_title(stack, _):
            content.set_title(stack.get_page(stack.get_visible_child()).get_title())

        self.stack.connect("notify::visible-child", update_title)
        # Activation also fires for the already selected page, so a user
        # returning to the narrow navigation list can reopen the same page.
        sidebar.connect("activated", lambda *_: split.set_show_content(True))
        compact = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 600sp"))
        compact.add_setter(split, "collapsed", True)
        compact.add_setter(sidebar, "mode", Adw.SidebarMode.PAGE)
        self.set_size_request(320, 200)
        self.add_breakpoint(compact)
        return split

    def _restart(self):
        if self.restart and self.restart():
            self.close()

    def _closed(self, *_args):
        if self._handler:
            self.preferences.disconnect(self._handler)
            self._handler = None
