"""Installed extensions view modeled after mjakeman/extension-manager's exm-installed-page."""

from __future__ import annotations

from collections.abc import Callable
from gettext import gettext as _

from gi.repository import Adw, Gtk

from waydroid_helper.extensions.manager import ExtensionManager
from waydroid_helper.extensions.models import InstalledPackage, Release
from waydroid_helper.extensions.ui.extension_row import ExtensionRow
from waydroid_helper.extensions.ui.settings_dialog import settings_button


class InstalledView(Gtk.Box):
    """Lists installed extensions, available updates, and quick uninstall/update actions."""

    __gtype_name__ = "WaydroidExtensionsInstalledView"

    def __init__(
        self,
        manager: ExtensionManager,
        *,
        on_open_detail: Callable[[str], None],
        on_switch_to_browse: Callable[[], None],
        on_quick_update: Callable[[str, Release], None],
        on_quick_uninstall: Callable[[str], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_vexpand(True)
        self._manager = manager
        self._on_open_detail = on_open_detail
        self._on_switch_to_browse = on_switch_to_browse
        self._on_quick_update = on_quick_update
        self._on_quick_uninstall = on_quick_uninstall

        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.append(self._stack)

        # Empty status page.
        empty_status = Adw.StatusPage()
        empty_status.set_icon_name("addon-symbolic")
        empty_status.set_title(_("No Extensions Installed"))
        empty_status.set_description(
            _(
                "Browse available extensions to install ARM translation, Google Apps, "
                "MicroG, root managers, launchers, and more."
            )
        )
        browse_btn = Gtk.Button(label=_("Browse Extensions"))
        browse_btn.add_css_class("suggested-action")
        browse_btn.add_css_class("pill")
        browse_btn.set_halign(Gtk.Align.CENTER)
        browse_btn.connect("clicked", lambda _b: self._on_switch_to_browse())
        empty_status.set_child(browse_btn)
        self._stack.add_named(empty_status, "empty")

        self._content_holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._content_holder.set_vexpand(True)
        self._stack.add_named(self._content_holder, "list")

        self.rebuild()

    def rebuild(self) -> None:
        installed_items: list[InstalledPackage] = self._manager.list_installed()
        if not installed_items:
            self._stack.set_visible_child_name("empty")
            return

        # Clear previous preferences page.
        child = self._content_holder.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._content_holder.remove(child)
            child = nxt

        prefs_page = Adw.PreferencesPage()
        prefs_page.set_vexpand(True)

        updates = {ext.id: rel for ext, _pkg, rel in self._manager.list_updatable(include_blocked=True)}
        group = Adw.PreferencesGroup()

        def sort_key(pkg: InstalledPackage) -> tuple[bool, str]:
            ext = self._manager.get_extension(pkg.extension_id)
            name = ext.name if ext else pkg.package_name
            return pkg.extension_id not in updates, name.casefold()

        for pkg in sorted(installed_items, key=sort_key):
            ext = self._manager.get_extension(pkg.extension_id)
            update_rel = updates.get(pkg.extension_id)
            update_error = self._manager.check_compatibility(update_rel).helper_error if update_rel else ""
            installed_rel = ext.get_release(pkg.release_id) if ext else None
            is_compat = installed_rel is None or self._manager.check_compatibility(installed_rel).is_compatible

            ext_id = pkg.extension_id
            row = ExtensionRow(
                extension=ext,
                installed=pkg,
                update_release=update_rel,
                helper_error=update_error,
                settings=settings_button(self._manager, pkg) if pkg.settings else None,
                is_compatible=is_compat,
                has_conflict=bool(ext and self._manager.detect_conflicts(ext)),
                mode="installed",
                on_activate=(lambda eid=ext_id: self._on_open_detail(eid)) if ext else None,
                on_update=(
                    (lambda eid=ext_id, rel=update_rel: self._on_quick_update(eid, rel))
                    if update_rel is not None and not update_error
                    else None
                ),
                on_uninstall=lambda eid=ext_id: self._on_quick_uninstall(eid),
            )
            group.add(row)

        prefs_page.add(group)
        self._content_holder.append(prefs_page)
        self._stack.set_visible_child_name("list")
