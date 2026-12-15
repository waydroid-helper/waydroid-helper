"""Edit the settings recorded at installation, even when the catalog is offline."""

from __future__ import annotations

from gettext import gettext as _

from gi.repository import Adw, GLib, GObject, Gtk, Pango

from waydroid_helper.compat_widget import Dialog, HeaderBar, MessageDialog, ToolbarView
from waydroid_helper.extensions.manager import ExtensionManager
from waydroid_helper.extensions.models import InstalledPackage
from waydroid_helper.extensions.settings import EnumSetting
from waydroid_helper.extensions.ui.confirmation import show_error
from waydroid_helper.ui.host_integration import show_host_install_dialog
from waydroid_helper.util import Task
from waydroid_helper.util.host import MissingHostComponents


def _choice_factory(*, popup: bool) -> Gtk.SignalListItemFactory:
    """Let long property values wrap instead of ellipsizing them at 20 characters."""
    def setup(_factory, item: Gtk.ListItem) -> None:
        box = Gtk.Box(spacing=6)
        box.append(Gtk.Label(
            xalign=0, hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
            max_width_chars=40,
        ))
        if popup:
            check = Gtk.Image.new_from_icon_name("object-select-symbolic")
            item.bind_property(
                "selected", check, "opacity", GObject.BindingFlags.SYNC_CREATE,
                lambda _binding, selected: float(selected),
            )
            box.append(check)
        item.set_child(box)

    def bind(_factory, item: Gtk.ListItem) -> None:
        item.get_child().get_first_child().set_text(item.get_item().get_string())

    factory = Gtk.SignalListItemFactory()
    factory.connect("setup", setup)
    factory.connect("bind", bind)
    return factory


def settings_button(manager: ExtensionManager, installed: InstalledPackage) -> Gtk.Button:
    def open_settings(button: Gtk.Button) -> None:
        parent = button.get_root()
        try:
            SettingsDialog(parent, manager, installed).present()
        except Exception as exc:
            show_error(parent, _("Could not open extension settings"), str(exc))

    button = Gtk.Button(icon_name="preferences-system-symbolic", valign=Gtk.Align.CENTER,
                        tooltip_text=_("Extension Settings"))
    button.add_css_class("flat")
    button.connect("clicked", open_settings)
    return button


class SettingsDialog(Dialog):
    __gtype_name__ = "WaydroidExtensionSettingsDialog"

    def __init__(self, parent: Gtk.Window, manager: ExtensionManager, installed: InstalledPackage):
        super().__init__(title=_("Extension Settings"), parent=parent, content_width=520,
                         content_height=min(520, 165 + 70 * len(installed.settings)))
        self._manager = manager
        self._installed = installed
        self._original = manager.read_settings(installed)
        self._rows: dict[str, Adw.ComboRow] = {}
        self._changes: dict[str, str] = {}
        self._saving = False

        view = ToolbarView()
        self.set_content(view)
        header = HeaderBar()
        view.add_top_bar(header)
        self._save = Gtk.Button(label=_("Save"), sensitive=False)
        self._save.add_css_class("suggested-action")
        self._save.connect("clicked", lambda button: button.get_ancestor(SettingsDialog)._on_save())
        header.pack_end(self._save)
        self.connect("close-request", lambda dialog: dialog._saving)

        page = Adw.PreferencesPage()
        view.set_content(page)
        group = Adw.PreferencesGroup()
        page.add(group)
        extension = manager.get_extension(installed.extension_id)
        variant = extension.get_variant(installed.variant) if extension and installed.variant else None
        name = extension.name if extension else installed.package_name
        if variant:
            name = variant.name
        group.set_title(GLib.markup_escape_text(f"{name} · {installed.version}"))
        selected_factory = _choice_factory(popup=False)
        menu_factory = _choice_factory(popup=True)
        for item in installed.settings:
            current = self._original[item.id]
            row = Adw.ComboRow(title=GLib.markup_escape_text(item.property))
            row.set_factory(selected_factory)
            row.set_list_factory(menu_factory)
            if item.subtitle:
                row.set_subtitle(GLib.markup_escape_text(item.subtitle))
            options = list(item.choices)
            if current in options:
                selected = options.index(current)
            else:
                # ComboRow selects its first entry if there is no matching value.
                selected = len(options)
                options.append(_("Not set") if current is None else _("Custom ({0})").format(current))
            row.set_model(Gtk.StringList.new(options))
            row.set_selected(selected)
            self._rows[item.id] = row
            group.add(row)
            row.connect("notify::selected", self._on_selection_changed, item)

        reset = Gtk.Button(label=_("Restore Defaults"), halign=Gtk.Align.END, margin_top=12)
        reset.add_css_class("flat")
        reset.connect("clicked", lambda button: button.get_ancestor(SettingsDialog)._on_reset())
        group.add(reset)

    @staticmethod
    def _on_selection_changed(row: Adw.ComboRow, _param, item: EnumSetting) -> None:
        row.get_ancestor(SettingsDialog)._on_selection(row, item)

    def _on_selection(self, row: Adw.ComboRow, item: EnumSetting) -> None:
        index = row.get_selected()
        value = item.choices[index] if index < len(item.choices) else None
        if value is not None and value != self._original[item.id]:
            self._changes[item.id] = value
        else:
            self._changes.pop(item.id, None)
        self._save.set_sensitive(bool(self._changes))

    def _on_reset(self) -> None:
        for item in self._installed.settings:
            default = self._installed.hooks.props[item.property]
            self._rows[item.id].set_selected(item.choices.index(default))

    def _on_save(self) -> None:
        if self._saving or not self._changes:
            return
        self._saving = True
        self.get_content().set_sensitive(False)
        Task.create_task(self._save_changes())

    async def _confirm_restart(self) -> bool:
        prompt = MessageDialog(
            heading=_("Restart Waydroid?"),
            body=_("Open Android apps will close."),
            parent=self.get_root(),
        )
        prompt.add_response(Gtk.ResponseType.CANCEL, _("Cancel"))
        prompt.add_response(Gtk.ResponseType.OK, _("Save and Restart"))
        prompt.set_default_response(Gtk.ResponseType.CANCEL)
        return await prompt.wait_response() == Gtk.ResponseType.OK

    async def _save_changes(self) -> None:
        try:
            saved = await self._manager.save_settings(
                self._installed, self._original, self._changes, confirm_restart=self._confirm_restart,
            )
        except MissingHostComponents:
            show_host_install_dialog(self.get_root())
            return
        except Exception as exc:
            show_error(self.get_root(), _("Could not save extension settings"), str(exc))
            return
        finally:
            self._saving = False
            self.get_content().set_sensitive(True)

        if saved:
            self.force_close()
