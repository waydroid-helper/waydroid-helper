"""Helper profile selection and editing on the embedded mapping canvas."""

from gettext import gettext as _

from gi.repository import Adw, GObject, Gtk

from waydroid_helper.controller.app.emulator_editor import EditorSession
from waydroid_helper.controller.app.emulator_preferences import add_hint_opacity
from waydroid_helper.controller.app.mapping_profiles import ProfileLibrary
from waydroid_helper.ui.popovers import choice_factory


class MappingPanel:
    def __init__(self, window, button) -> None:
        self.window = window
        self.button = button
        self.popover = button.get_popover()
        root = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            margin_top=8,
            margin_bottom=8,
            margin_start=8,
            margin_end=8,
        )
        root.set_size_request(295, -1)
        self.popover.set_child(root)
        self.tabs: Adw.ToggleGroup | Adw.ViewStack | None = None
        if len(ProfileLibrary.INPUTS) > 1:
            labels = (_("Keyboard and mouse"), _("Gamepad"))
            if hasattr(Adw, "ToggleGroup"):
                self.tabs = Adw.ToggleGroup(homogeneous=True)
                for kind, label in zip(ProfileLibrary.INPUTS, labels):
                    self.tabs.add(Adw.Toggle(name=kind, label=label))
                tab_signal = "notify::active-name"
                tab_getter = self.tabs.get_active_name
                root.append(self.tabs)
            else:
                self.tabs = Adw.ViewStack()
                for kind, label in zip(ProfileLibrary.INPUTS, labels):
                    self.tabs.add_titled(Gtk.Box(), kind, label)
                root.append(
                    Adw.ViewSwitcher(stack=self.tabs, policy=Adw.ViewSwitcherPolicy.WIDE)
                )
                root.append(self.tabs)
                tab_signal = "notify::visible-child-name"
                tab_getter = self.tabs.get_visible_child_name
        self.pages = Gtk.Stack(vhomogeneous=False)
        root.append(self.pages)
        self.empty = Adw.StatusPage(icon_name="document-new-symbolic")
        self.empty.add_css_class("compact")
        create = Gtk.Button(label=_("New profile"), halign=Gtk.Align.CENTER)
        create.add_css_class("suggested-action")
        create.connect(
            "clicked", lambda *_: self.act(lambda: window.edit_profile(new=True))
        )
        self.empty.set_child(create)
        self.pages.add_named(self.empty, "empty")

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.pages.add_named(body, "profiles")
        self.choices = Gtk.DropDown(list_factory=choice_factory())
        self.choice_handler = self.choices.connect("notify::selected", self._choose)
        body.append(self.choices)
        buttons = Gtk.Box(homogeneous=True, spacing=6)
        for name, callback in [
            (_("New profile"), lambda: window.edit_profile(new=True)),
            (_("Edit controls"), window.edit_profile),
            (_("Manage profiles"), window.open_profiles),
        ]:
            action = Gtk.Button(label=name)
            action.connect("clicked", lambda _, f=callback: self.act(f))
            buttons.append(action)
        body.append(buttons)
        hint_group = Adw.PreferencesGroup()
        body.append(hint_group)
        self.hints = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.hint_row = Adw.ActionRow(activatable_widget=self.hints, use_markup=False)
        self.hint_row.add_suffix(self.hints)
        hint_group.add(self.hint_row)
        window.bind_property(
            "hints-visible", self.hints, "active",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        opacity = add_hint_opacity(hint_group, _("Opacity"), window.preferences)
        self.hints.bind_property(
            "active", opacity, "sensitive", GObject.BindingFlags.SYNC_CREATE
        )
        if self.tabs is not None:
            self.tabs.connect(tab_signal, lambda *_: self.select(tab_getter()))
        self.popover.connect("show", lambda *_: self.refresh())

    def act(self, callback):
        self.button.popdown()
        callback()

    def select(self, kind):
        if kind and kind != self.window.profiles.kind:
            self.window.select_input(kind)
        self.refresh()

    def _choose(self, combo, _prop):
        index = combo.get_selected()
        if index < len(self.entries):
            try:
                self.window.profiles.apply(self.entries[index][0])
            except (ValueError, OSError) as error:
                self.window.show_notification(str(error))
                self.refresh()

    def refresh(self):
        workspace = self.window.profiles
        kind = workspace.kind
        if isinstance(self.tabs, Adw.ViewStack):
            self.tabs.set_visible_child_name(kind)
        elif self.tabs is not None:
            self.tabs.set_active_name(kind)
        library = workspace.library()
        self.entries = library.entries()
        self.empty.set_title(
            _("No gamepad profiles")
            if kind == "gamepad"
            else _("No keyboard and mouse profiles")
        )
        self.pages.set_visible_child_name("profiles" if self.entries else "empty")
        with self.choices.handler_block(self.choice_handler):
            self.choices.set_model(
                Gtk.StringList.new([name for _, name, _ in self.entries])
            )
            active = library.active()
            self.choices.set_selected(
                next(
                    (i for i, e in enumerate(self.entries) if e[0] == active),
                    Gtk.INVALID_LIST_POSITION,
                )
            )


class HelperEditor(EditorSession):
    """Edit Helper profiles on the existing mapping canvas."""

    def __init__(self, window):
        super().__init__(
            window,
            window.canvas,
            tool=(_("Rename"), "document-edit-symbolic", self.rename),
            cancel=lambda: window.finish_profile(False),
            save=lambda: window.finish_profile(True),
        )

    def mount(self):
        self.window.edit_shade.set_visible(True)

    def unmount(self):
        self.window.edit_shade.set_visible(False)
        # Removing a focused header button otherwise moves focus to a tab,
        # bypassing the canvas keyboard controller until the next click.
        self.window.focus_input()

    def has_control_at(self, x, y):
        return (
            self.window.swipe_placement is not None
            or self.window.workspace_manager.get_widget_at_position(x, y) is not None
        )

    def reset(self):
        self.window.clear_all_selections()

    def show_menu(self):
        width, height = self.window.screen_geometry.get_host_resolution()
        self.window.menu_manager.show_widget_creation_menu(width // 2, height // 2)

    def sync(self):
        edit = self.window.profiles.edit
        if edit:
            issue = self.window.check_bindings()
            self.header.title.set_text(issue or _("Editing profile · %s") % edit.name)
            self.header.title.set_tooltip_text(issue)
            self.header.save.set_sensitive(not issue and self.window.profiles.dirty())

    def rename(self):
        from waydroid_helper.controller.app.mapping_profiles_dialog import (
            ask_profile_text,
        )

        workspace = self.window.profiles
        edit = workspace.edit

        def update(name):
            if workspace.edit is edit:
                edit.name = name
                self.sync()

        ask_profile_text(self.window, _("Rename profile"), edit.name, update)

    def clear(self):
        self.window.clear_widgets()
        self.sync()
