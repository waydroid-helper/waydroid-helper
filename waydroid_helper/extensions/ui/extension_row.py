"""Reusable ExtensionRow widget modeled after mjakeman/extension-manager's exm-extension-row."""

from __future__ import annotations

from collections.abc import Callable
from gettext import gettext as _

from gi.repository import Adw, Gio, GLib, Gtk

from waydroid_helper.extensions.models import Category, Extension, InstalledPackage, Release
from waydroid_helper.extensions.ui.styles import badge_strip


class ExtensionRow(Adw.ActionRow):
    """Consistent, activatable list row for Browse and Installed views."""

    __gtype_name__ = "WaydroidExtensionRow"

    def __init__(
        self,
        *,
        extension: Extension | None,
        category: Category | None = None,
        installed: InstalledPackage | None = None,
        update_release: Release | None = None,
        helper_error: str = "",
        settings: Gtk.Button | None = None,
        has_conflict: bool = False,
        is_compatible: bool = True,
        show_category: bool = False,
        mode: str = "browse",
        on_activate: Callable[[], None] | None = None,
        on_update: Callable[[], None] | None = None,
        on_uninstall: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self.set_activatable(on_activate is not None)
        self.set_title_lines(1)
        self.set_subtitle_lines(2)

        display_name = (
            extension.name
            if extension is not None
            else (installed.package_name if installed is not None else _("Unknown Extension"))
        )
        self.set_title(GLib.markup_escape_text(display_name))

        parts: list[str] = []
        badges: list[tuple[str, str]] = []
        if mode == "installed" and installed is not None:
            version = installed.version
            if update_release is not None:
                version = f"{version} → {update_release.version}"
            parts.append(version)
            if extension and installed.variant:
                variant = extension.get_variant(installed.variant)
                parts.append(variant.name if variant else installed.variant)
            if extension is None:
                parts.append(_("Unavailable in catalog"))
            if has_conflict:
                badges.append((_("Conflict"), "ext-pill-conflict"))
            if not is_compatible:
                badges.append((_("Incompatible"), "ext-pill-warning"))
        elif extension is not None:
            if show_category and category:
                parts.append(category.name)
            if extension.summary:
                parts.append(extension.summary)
        if helper_error:
            parts.append(helper_error)
            self.set_subtitle_lines(0)
        self.set_subtitle(GLib.markup_escape_text(" · ".join(parts)))

        if badges:
            strip = badge_strip(badges)
            strip.set_valign(Gtk.Align.CENTER)
            self.add_suffix(strip)
        if on_update:
            update = Gtk.Button(label=_("Update"), valign=Gtk.Align.CENTER)
            update.connect("clicked", lambda _button: on_update())
            self.add_suffix(update)
        if settings:
            self.add_suffix(settings)
        if on_uninstall:
            actions = Gio.SimpleActionGroup()
            uninstall = Gio.SimpleAction.new("uninstall", None)
            uninstall.connect("activate", lambda *_: on_uninstall())
            actions.add_action(uninstall)
            self.insert_action_group("extension", actions)
            menu = Gio.Menu()
            menu.append(_("Uninstall"), "extension.uninstall")
            more = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu,
                                  tooltip_text=_("More actions"), valign=Gtk.Align.CENTER)
            more.add_css_class("flat")
            self.add_suffix(more)
        if on_activate:
            if mode == "browse":
                self.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            self.connect("activated", lambda _row: on_activate())
