"""Header controls for the embedded Android display."""

import re
from gettext import gettext as _

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from waydroid_helper.compat_widget import Spinner
from waydroid_helper.controller.android.keycodes import AKeyCode
from waydroid_helper.util.adb_helper import device_command
from waydroid_helper.util.task import Task
from waydroid_helper.controller.app.emulator_tabs import EmulatorTabs
from waydroid_helper.controller.app.emulator_titlebar import TitlebarShortcuts
from waydroid_helper.controller.app.mapping_panel import MappingPanel
from waydroid_helper.controller.shortcuts import Shortcut


def icon_button(icon, label, action):
    button = Gtk.Button(icon_name=icon, tooltip_text=label, focus_on_click=False)
    button.add_css_class("emulator-tool")
    button.connect("clicked", lambda *_: action())
    return button


def _set_menu_label(menu, index, label):
    # Keep the action and icon when replacing a translated or shortcut label.
    if menu.get_item_attribute_value(index, "label", None).get_string() == label:
        return
    item = Gio.MenuItem.new_from_model(menu, index)
    item.set_label(label)
    menu.remove(index)
    menu.insert_item(index, item)


def _show_menu_icons(widget):
    # GtkPopoverMenu creates the model's images but hides them on text rows.
    # Leave the back button on each submenu page alone.
    if widget.has_css_class("title"):
        return
    if isinstance(widget, Gtk.Image) and widget.get_gicon():
        widget.set_margin_end(8)
        widget.set_visible(True)
        # Keep submenu arrows aligned at the far edge of the row.
        for sibling in widget.get_parent():
            if isinstance(sibling, Gtk.Label):
                sibling.set_hexpand(True)
    for child in widget:
        _show_menu_icons(child)


class MenuRow(Gtk.Button):
    def __init__(self, icon, label, action, shortcut=None):
        super().__init__()
        self.add_css_class("flat")
        content = Gtk.Box(spacing=10)
        content.append(Gtk.Image(icon_name=icon))
        self.caption = Gtk.Label(label=label, xalign=0, hexpand=True)
        content.append(self.caption)
        if shortcut:
            hint = Gtk.Label(label=shortcut)
            hint.add_css_class("dim-label")
            content.append(hint)
        self.set_child(content)
        self.connect("clicked", lambda *_: action())


class EmulatorToolbar:
    def __init__(self, window, adb):
        self.adb = adb
        self.header = Adw.HeaderBar(show_start_title_buttons=False)
        self.widget = Gtk.WindowHandle()
        row = window.editors.toolbar
        row.add_css_class("emulator-header")
        start_controls = Gtk.WindowControls(side=Gtk.PackType.START)
        start_controls.bind_property(
            "empty",
            start_controls,
            "visible",
            GObject.BindingFlags.INVERT_BOOLEAN | GObject.BindingFlags.SYNC_CREATE,
        )
        row.append(start_controls)
        self.window = window
        self.header.add_css_class("flat")
        self.tabs = EmulatorTabs(
            lambda: window.send_key(AKeyCode.AKEYCODE_HOME), window.task_action
        )
        if hasattr(self.header, "set_show_title"):
            self.header.set_show_title(False)
        else:
            self.header.set_title_widget(Gtk.Box())
        # AdwHeaderBar bounds its title and action groups to their natural
        # width. Give the scrolling tab bar the remaining space directly, and
        # keep native window dragging and decorations on both sides.
        row.append(self.tabs.bar)
        self.pins = TitlebarShortcuts(window.preferences)
        row.append(self.pins.widget)
        # With only end controls, HeaderBar reserves a matching empty start
        # group in its natural width. Clamp it to the controls' measured minimum.
        controls = Adw.Clamp(child=self.header, maximum_size=0, tightening_threshold=0)
        controls.set_halign(Gtk.Align.END)
        row.append(controls)

        self._menu_boxes: dict[Gtk.MenuButton, Gtk.Box] = {}
        self.more = self._menu("view-more-horizontal-symbolic", _("More"))
        self.fullscreen_button = icon_button(
            "view-fullscreen-symbolic", _("Fullscreen"), window.toggle_fullscreen
        )
        self.header.pack_end(self.fullscreen_button)
        self.header.pack_end(self.more)
        self.back = icon_button(
            "android-back-symbolic",
            _("Android Back"),
            lambda: window.send_key(AKeyCode.AKEYCODE_BACK),
        )
        self.header.pack_end(self.back)

        self.volume = self._menu("audio-volume-high-symbolic", _("Volume"))
        self.header.pack_end(self.volume)
        self.volume_slider = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0, 15, 1
        )
        self.volume_slider.set_draw_value(True)
        self.volume_slider.set_digits(0)
        self.volume_slider.set_sensitive(False)
        self._menu_boxes[self.volume].append(self.volume_slider)
        self.volume_handler = self.volume_slider.connect(
            "value-changed", self._set_volume
        )
        self.volume_timeout = 0
        self.volume.get_popover().connect(
            "show", lambda *_: window.run_device_action(self._read_volume)
        )
        self.volume.get_popover().connect("notify::visible", self.sync_visibility)
        for icon, label, code in (
            ("audio-volume-high-symbolic", _("Volume up"), AKeyCode.AKEYCODE_VOLUME_UP),
            (
                "audio-volume-low-symbolic",
                _("Volume down"),
                AKeyCode.AKEYCODE_VOLUME_DOWN,
            ),
            ("audio-volume-muted-symbolic", _("Mute"), AKeyCode.AKEYCODE_VOLUME_MUTE),
        ):
            self._row(self.volume, icon, label, lambda key=code: window.send_key(key))

        self.mapping = self._menu("mapping-keyboard-symbolic", _("Key mapping"))
        self.xtmapper = icon_button(
            "mapping-keyboard-symbolic", _("Edit XtMapper controls"), window.xtmapper.edit
        )
        self.xt_progress = Spinner()
        self.xt_progress.set_size_request(16, 16)
        self.xt_progress.set_halign(Gtk.Align.CENTER)
        self.xt_progress.set_valign(Gtk.Align.CENTER)
        self.mapping_panel = MappingPanel(window, self.mapping)
        self.widget.set_child(window.editors.stack)
        self._build_more_menu()
        self.sync_mode()

    def set_compact(self, compact):
        if self.tabs.compact == compact:
            return
        self.window.editors.set_compact(compact)
        # Both actions remain in More. Give their space to the scrolling tab
        # strip and its picker so resizing never adds a row above Android.
        self.back.set_visible(not compact)
        self.fullscreen_button.set_visible(not compact)
        if compact:
            self.header.add_css_class("compact")
        else:
            self.header.remove_css_class("compact")
        self.tabs.set_compact(compact)

    async def _read_volume(self):
        data = await device_command(
            self.adb.serial,
            "shell",
            "cmd",
            "media_session",
            "volume",
            "--stream",
            "3",
            "--get",
        )
        match = re.search(rb"volume is (\d+) in range \[(\d+)\.\.(\d+)\]", data)
        self.volume_slider.set_sensitive(bool(match))
        if match:
            current, lower, upper = map(int, match.groups())
            with self.volume_slider.handler_block(self.volume_handler):
                self.volume_slider.set_range(lower, upper)
                self.volume_slider.set_value(current)

    def _set_volume(self, slider):
        if self.volume_timeout:
            GLib.source_remove(self.volume_timeout)

        def change():
            self.volume_timeout = 0
            self.window.run_device_action(
                lambda: device_command(
                    self.adb.serial,
                    "shell",
                    "cmd",
                    "media_session",
                    "volume",
                    "--stream",
                    "3",
                    "--set",
                    str(round(slider.get_value())),
                )
            )
            return GLib.SOURCE_REMOVE

        self.volume_timeout = GLib.timeout_add(100, change)

    def _build_more_menu(self):
        window = self.window
        tools = window.tools
        actions = Gio.SimpleActionGroup()
        helper = Gio.Menu()
        recording = Gio.Menu()
        external = Gio.Menu()
        self._helper_actions: list[Gio.SimpleAction] = []
        self._xtmapper_actions: list[Gio.SimpleAction] = []
        window.insert_action_group("emulator", actions)
        self._shortcut_items: list[tuple[Gio.Menu, int, str, Shortcut]] = []
        self.menu_event = None
        mapper_mode = {helper: False, external: True}

        def action(menu, name, title, callback, shortcut=None, *, icon=None, button=None):
            entry = Gio.SimpleAction.new(name, None)
            entry.connect("activate", lambda *_: callback())
            actions.add_action(entry)
            if menu is helper or menu is recording:
                self._helper_actions.append(entry)
            elif menu is external:
                self._xtmapper_actions.append(entry)
            if shortcut:
                self._shortcut_items.append((menu, menu.get_n_items(), title, shortcut))
            item = Gio.MenuItem.new(title, "emulator." + name)
            if icon:
                item.set_icon(Gio.ThemedIcon.new(icon))
                if button is None:
                    button = Gtk.Button(
                        icon_name=icon, tooltip_text=title, focus_on_click=False,
                        action_name="emulator." + name,
                    )
                self.pins.register(name, icon, button, external=mapper_mode.get(menu))
            menu.append_item(item)
            return button

        def submenu(menu, name, title, model, icon):
            item = Gio.MenuItem.new_submenu(title, model)
            item.set_icon(Gio.ThemedIcon.new(icon))
            menu.append_item(item)
            button = Gtk.MenuButton(icon_name=icon, tooltip_text=title, menu_model=model)
            self._setup_menu_button(button)
            self.pins.register(name, icon, button, external=mapper_mode.get(menu))

        navigation = Gio.Menu()
        for name, title, key in (
            ("back", _("Back"), AKeyCode.AKEYCODE_BACK),
            ("recent", _("Recent apps"), AKeyCode.AKEYCODE_APP_SWITCH),
            ("home", _("Android Home"), AKeyCode.AKEYCODE_HOME),
        ):
            action(navigation, name, title, lambda k=key: window.send_key(k))

        management = Gio.Menu()
        action(
            management, "fullscreen", _("Fullscreen"), window.toggle_fullscreen, Shortcut.FULLSCREEN
        )
        action(
            management,
            "system-menu",
            _("System window menu (Always on Top)"),
            self._system_window_menu,
        )
        action(management, "mini", _("Mini mode"), window.toggle_mini)
        action(
            management,
            "rotate",
            _("Rotate screen"),
            lambda: window.run_device_action(tools.rotate),
        )
        action(management, "restore", _("Restore window size"), window.restore_size)

        action(
            external, "xtmapper-edit", _("Edit XtMapper controls"), window.xtmapper.edit,
            Shortcut.EDIT, icon="emulator-key-mapping-symbolic", button=self.xtmapper,
        )
        action(
            external, "xtmapper", _("Open XtMapper"), window.xtmapper.open,
            icon="system-run-symbolic",
        )
        action(
            helper, "mapping", _("Key mapping"), self._open_mapping,
            icon="emulator-key-mapping-symbolic", button=self.mapping,
        )
        ime_index = helper.get_n_items()
        ime_button = action(
            helper, "desktop-ime", _("Set up desktop input method…"), window.ime_setup.configure,
            icon="emulator-desktop-ime-symbolic",
        )
        action(
            helper, "profiles", _("Manage profiles"), window.open_profiles,
            icon="emulator-manage-profiles-symbolic",
        )

        action(
            recording,
            "capture-input",
            _("Start or stop input recording"),
            window.recorder.toggle,
        )
        action(
            recording,
            "play-input",
            _("Play or stop recording"),
            lambda: window.run_device_action(window.recorder.play),
        )
        action(recording, "import-input", _("Import recording"), window.recorder.load)
        action(recording, "export-input", _("Export recording"), window.recorder.export)
        submenu(helper, "recording", _("Input recording"), recording, "emulator-input-recording-symbolic")

        model = Gio.Menu()
        action(
            model, "location", _("Virtual location"), lambda: Task.create_task(tools.virtual_location()),
            icon="emulator-virtual-location-symbolic",
        )

        utilities = Gio.Menu()
        action(utilities, "screenshot", _("Screenshot"), tools.screenshot)
        action(
            utilities,
            "record",
            _("Start or stop screen recording"),
            tools.toggle_record,
        )
        action(utilities, "install", _("Install APK"), tools.install_apk)
        action(utilities, "volume", _("Volume"), self.volume.popup)
        sharing = Gio.Menu()
        for name, title in (
            ("host", _("Open computer shared folder")),
            ("android", _("Open Android shared folder")),
            ("settings", _("Change shared folders")),
        ):
            action(
                sharing,
                "shared-" + name,
                title,
                lambda side=name: tools.shared_folders(side),
            )
        utilities.append_submenu(_("Shared folders"), sharing)
        submenu(model, "tools", _("More tools"), utilities, "emulator-more-tools-symbolic")
        action(
            model, "settings", _("Device settings"), window.open_device_settings,
            icon="emulator-device-settings-symbolic",
        )

        support = Gio.Menu()
        base = "https://github.com/waydroid-helper/waydroid-helper"
        action(
            support,
            "guide",
            _("User guide"),
            lambda: Gtk.show_uri(window, base + "#readme", 0),
        )
        action(
            support,
            "diagnostics",
            _("Device diagnostics"),
            lambda: window.run_device_action(tools.diagnostics),
        )
        action(
            support,
            "feedback",
            _("Report an issue"),
            lambda: Gtk.show_uri(window, base + "/issues", 0),
        )
        submenu(model, "help", _("Help center"), support, "emulator-help-center-symbolic")
        action(
            model, "restart", _("Restart device"), window.request_restart,
            icon="emulator-restart-device-symbolic",
        )
        # A popover keeps its submenu pages when a section is removed.
        # Switch complete models so the recording page is never added twice.
        common = Gio.Menu()
        submenu(
            common, "navigation", _("Android navigation"), navigation,
            "emulator-android-navigation-symbolic",
        )
        submenu(
            common, "window", _("Window management"), management,
            "emulator-window-management-symbolic",
        )
        self.helper_menu = Gio.Menu()
        self.xtmapper_menu = Gio.Menu()
        for menu, section in ((self.helper_menu, helper), (self.xtmapper_menu, external)):
            menu.append_section(None, common)
            menu.append_section(None, section)
            menu.append_section(None, model)
        popover = Gtk.PopoverMenu.new_from_model(self.helper_menu)
        self.more.set_popover(popover)
        self._setup_menu_button(self.more)
        self.pins.watch_menu(popover)

        def ime_label():
            return (
                _("Turn off desktop input method")
                if window.ime_setup.enabled else _("Set up desktop input method…")
            )

        def prepare_menu(popover):
            _set_menu_label(helper, ime_index, ime_label())
            _show_menu_icons(popover)

        def ime_tooltip(_button, _x, _y, _keyboard, tooltip):
            tooltip.set_text(ime_label())
            return True

        popover.connect("show", prepare_menu)
        ime_button.connect("query-tooltip", ime_tooltip)

    def _setup_menu_button(self, button):
        popover = button.get_popover()
        popover.add_css_class("emulator-more-menu")
        self._restore_input_after_menu(button)
        click = Gtk.GestureClick()
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect(
            "pressed",
            lambda gesture, *_: setattr(
                self, "menu_event", gesture.get_current_event()
            ),
        )
        popover.add_controller(click)

    def _open_mapping(self):
        if self.pins.in_view(self.mapping):
            self.mapping.popup()
            return
        # If the shortcut was removed or scrolled out of view, use More.
        popover = self.mapping_panel.popover
        self.mapping.set_popover(None)
        popover.set_parent(self.more)

        def restore(panel):
            panel.disconnect(handler)
            panel.unparent()
            self.mapping.set_popover(panel)

        handler = popover.connect("closed", restore)
        popover.popup()

    def _system_window_menu(self):
        # xdg-shell lets the compositor decide and persist the stacking policy.
        # Pass the original user event so the native window menu gets a valid
        # seat serial. Its Always on Top choice also reflects the real state.
        if not self.menu_event or not self.window.get_surface().show_window_menu(
            self.menu_event
        ):
            self.window.show_notification(
                _("Open the title bar’s system menu to change window stacking.")
            )
        self.menu_event = None

    def sync_shortcuts(self):
        shortcuts = self.window.shortcuts
        self.fullscreen_button.set_tooltip_text(shortcuts.caption(Shortcut.FULLSCREEN))
        self.xtmapper.set_tooltip_text(shortcuts.caption(Shortcut.EDIT, _("Edit XtMapper controls")))
        self.mapping_panel.hint_row.set_title(shortcuts.caption(Shortcut.HINTS))
        for menu, index, title, action in self._shortcut_items:
            _set_menu_label(menu, index, shortcuts.caption(action, title))

    def sync_visibility(self, *_args):
        # The volume shortcut needs a mapped anchor even in fullscreen.
        self.widget.set_visible(
            not self.window.is_fullscreen()
            or self.window.editors.current is not None
            or self.volume.get_popover().get_visible()
        )

    def sync_mode(self):
        external = self.window.xtmapper.active
        editing = self.window.editors.current is not None
        available = not self.window.xtmapper.busy and not editing
        self.pins.set_external(external)
        self.mapping.set_sensitive(available)
        self.xtmapper.set_sensitive(available)
        busy = external and self.window.xtmapper.busy
        if busy != (self.xtmapper.get_child() is self.xt_progress):
            self.xt_progress.set_spinning(busy)
            if busy:
                self.xtmapper.set_child(self.xt_progress)
            else:
                self.xtmapper.set_icon_name("mapping-keyboard-symbolic")
        popover = self.more.get_popover()
        menu = self.xtmapper_menu if external else self.helper_menu
        if popover.get_menu_model() is not menu:
            popover.set_menu_model(menu)
        for action in self._xtmapper_actions:
            action.set_enabled(external and available)
        for action in self._helper_actions:
            action.set_enabled(not external and available)
        icon = f"mapping-{self.window.profiles.kind}-symbolic"
        if self.mapping.get_icon_name() != icon:
            self.mapping.set_icon_name(icon)
        self.sync_visibility()
        if not editing and self.mapping_panel.popover.get_visible():
            self.mapping_panel.refresh()

    def _restore_input_after_menu(self, button):
        popover = button.get_popover()

        def restore_focus():
            # GtkMenuButton restores its toggle's focus after the closed signal.
            # Wait until that transfer finishes. A dialog or an editor that
            # already took focus must retain it.
            focus = self.window.get_focus()
            if (not popover.get_mapped() and focus is not None
                    and (focus is button or focus.is_ancestor(button))):
                self.window.focus_input()
            return GLib.SOURCE_REMOVE

        popover.connect("closed", lambda *_: GLib.idle_add(restore_focus))

    def _menu(self, icon, label):
        button = Gtk.MenuButton(icon_name=icon, tooltip_text=label)
        button.add_css_class("emulator-tool")
        popover = Gtk.Popover()
        popover.add_css_class("menu")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_size_request(205, -1)
        popover.set_child(box)
        button.set_popover(popover)
        self._restore_input_after_menu(button)
        self._menu_boxes[button] = box
        return button

    def _row(self, menu, icon, label, callback, shortcut=None):
        def activate():
            menu.popdown()
            self.window.focus_input()
            callback()

        item = MenuRow(icon, label, activate, shortcut)
        self._menu_boxes[menu].append(item)
        return item
