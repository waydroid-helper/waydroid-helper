"""Browse extensions view modeled after mjakeman/extension-manager's exm-browse-page."""

from __future__ import annotations

from collections.abc import Callable
from gettext import gettext as _

from gi.repository import Adw, GLib, GObject, Gtk

from waydroid_helper.extensions.manager import ExtensionManager
from waydroid_helper.extensions.models import Category, Extension, ExtensionManagerState
from waydroid_helper.extensions.ui.extension_row import ExtensionRow
from waydroid_helper.ui.popovers import choice_factory


class BrowseView(Gtk.Box):
    """Search, filter by category & compatibility, and browse extensions cleanly."""

    __gtype_name__ = "WaydroidExtensionsBrowseView"

    def __init__(
        self,
        manager: ExtensionManager,
        *,
        on_open_detail: Callable[[str], None],
        on_retry: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_vexpand(True)
        self._manager = manager
        self._on_open_detail = on_open_detail
        self._on_retry = on_retry

        self._selected_category: str | None = None
        self._search_query: str = ""
        self._compatible_only: bool = False
        self._category_ids: list[str | None] = []
        self._updating_filters = False

        self._controls_clamp = Adw.Clamp(maximum_size=640, tightening_threshold=400)
        self._controls_clamp.set_margin_start(12)
        self._controls_clamp.set_margin_end(12)
        self._controls_clamp.set_margin_top(6)

        controls_box = Gtk.Box(spacing=6)
        self._search_entry = Gtk.SearchEntry(placeholder_text=_("Search extensions"))
        self._search_entry.set_hexpand(True)
        self._search_entry.connect("search-changed", self._on_search_changed)
        controls_box.append(self._search_entry)

        filters = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        filters.set_margin_start(8)
        filters.set_margin_end(8)
        filters.set_margin_top(8)
        filters.set_margin_bottom(8)
        category_label = Gtk.Label(label=_("Category"), xalign=0)
        filters.append(category_label)
        self._category = Gtk.DropDown(list_factory=choice_factory())
        self._category.connect("notify::selected", self._on_category_selected)
        filters.append(self._category)
        self._compat_check = Gtk.CheckButton(label=_("Compatible only"))
        self._compat_check.connect("toggled", self._on_compat_toggled)
        filters.append(self._compat_check)
        self._environment = Gtk.Label(xalign=0)
        self._environment.add_css_class("dim-label")
        filters.append(self._environment)

        popover = Gtk.Popover()
        popover.set_child(filters)
        self._filters = Gtk.MenuButton(label=_("Filters"), popover=popover)
        controls_box.append(self._filters)

        self._controls_clamp.set_child(controls_box)
        self.append(self._controls_clamp)

        # Results stack (results / empty / error).
        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.append(self._stack)

        self._results_holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._results_holder.set_vexpand(True)
        self._stack.add_named(self._results_holder, "results")

        empty_status = Adw.StatusPage()
        empty_status.set_icon_name("edit-find-symbolic")
        empty_status.set_title(_("No Matching Extensions"))
        empty_status.set_description(_("Try adjusting your search keywords or filters."))
        reset_btn = Gtk.Button(label=_("Clear Filters"))
        reset_btn.add_css_class("pill")
        reset_btn.set_halign(Gtk.Align.CENTER)
        reset_btn.connect("clicked", self._on_clear_filters)
        empty_status.set_child(reset_btn)
        self._stack.add_named(empty_status, "empty")

        self._error_status = Adw.StatusPage()
        self._error_status.set_icon_name("network-error-symbolic")
        self._error_status.set_title(_("Failed to Load Catalog"))
        self._error_status.set_description(_("Could not fetch the extension catalog."))
        if self._on_retry is not None:
            retry_btn = Gtk.Button(label=_("Retry"))
            manager.bind_property(
                "refreshing", retry_btn, "sensitive",
                GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.INVERT_BOOLEAN,
            )
            retry_btn.add_css_class("suggested-action")
            retry_btn.add_css_class("pill")
            retry_btn.set_halign(Gtk.Align.CENTER)
            retry_btn.connect("clicked", lambda _b: self._on_retry())
            self._error_status.set_child(retry_btn)
        self._stack.add_named(self._error_status, "error")

        self.rebuild()

    def _on_category_selected(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if not self._updating_filters:
            self._selected_category = self._category_ids[dropdown.get_selected()]
            self.rebuild_list()

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_query = entry.get_text().strip()
        self.rebuild_list()

    def _on_compat_toggled(self, check: Gtk.CheckButton) -> None:
        self._compatible_only = check.get_active()
        self.rebuild_list()

    def _on_clear_filters(self, _btn: Gtk.Button) -> None:
        self._search_entry.set_text("")
        self._search_query = ""
        self._compat_check.set_active(False)
        self._compatible_only = False
        self._selected_category = None
        self._category.set_selected(0)
        self.rebuild_list()

    def rebuild(self) -> None:
        if (
            self._manager.get_property("state") == ExtensionManagerState.ERROR
            and not self._manager.catalog.extensions
        ):
            self._controls_clamp.set_visible(False)
            self._error_status.set_description(
                self._manager.error_message or _("Could not fetch the extension catalog.")
            )
            self._stack.set_visible_child_name("error")
            return

        self._controls_clamp.set_visible(True)
        android = self._manager.current_android_version
        environment = " · ".join(filter(None, [f"Android {android}" if android else "", self._manager.arch]))
        self._environment.set_text(environment)
        self._environment.set_visible(bool(environment))
        categories = self._manager.get_categories()
        self._category_ids = [None, *(cat.id for cat in categories)]
        if self._selected_category not in self._category_ids:
            self._selected_category = None
        self._updating_filters = True
        self._category.set_model(Gtk.StringList.new([_("All"), *(cat.name for cat in categories)]))
        self._category.set_selected(self._category_ids.index(self._selected_category))
        self._updating_filters = False
        self.rebuild_list()

    def _make_row(
        self,
        ext: Extension,
        cat: Category | None,
        *,
        show_category: bool,
    ) -> ExtensionRow:
        eid = ext.id
        error = ""
        if ext.releases and not self._manager.recommend_release(ext):
            variant = self._manager.recommend_variant(ext)
            releases = ext.releases_for_variant(variant.id if variant else None)
            if releases:
                error = self._manager.check_compatibility(releases[0]).helper_error
        return ExtensionRow(
            extension=ext,
            category=cat,
            show_category=show_category,
            mode="browse",
            helper_error=error,
            on_activate=lambda target=eid: self._on_open_detail(target),
        )

    def rebuild_list(self) -> None:
        count = int(self._selected_category is not None) + int(self._compatible_only)
        self._filters.set_label(_("Filters ({0})").format(count) if count else _("Filters"))
        extensions = self._manager.get_extensions(
            category_id=self._selected_category,
            query=self._search_query,
            compatible_only=self._compatible_only,
        )
        if not extensions:
            self._stack.set_visible_child_name("empty")
            return

        child = self._results_holder.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._results_holder.remove(child)
            child = nxt

        prefs_page = Adw.PreferencesPage()
        prefs_page.set_vexpand(True)

        if self._selected_category is None and not self._search_query:
            # Group cleanly by category when browsing full catalog.
            by_cat: dict[str, list[Extension]] = {}
            for ext in extensions:
                by_cat.setdefault(ext.category, []).append(ext)

            for cat in self._manager.get_categories():
                cat_exts = by_cat.get(cat.id)
                if not cat_exts:
                    continue
                group = Adw.PreferencesGroup()
                group.set_title(GLib.markup_escape_text(cat.name))
                for ext in cat_exts:
                    group.add(self._make_row(ext, cat, show_category=False))
                prefs_page.add(group)
        else:
            group = Adw.PreferencesGroup()
            if self._selected_category is not None:
                cat_obj = self._manager.catalog.get_category(self._selected_category)
                if cat_obj is not None:
                    group.set_title(GLib.markup_escape_text(cat_obj.name))
            else:
                group.set_title(
                    GLib.markup_escape_text(
                        _("Search Results ({0})").format(len(extensions))
                    )
                )
            for ext in extensions:
                cat_obj = self._manager.catalog.get_category(ext.category)
                group.add(
                    self._make_row(
                        ext,
                        cat_obj,
                        show_category=(self._selected_category is None),
                    )
                )
            prefs_page.add(group)

        self._results_holder.append(prefs_page)
        self._stack.set_visible_child_name("results")
