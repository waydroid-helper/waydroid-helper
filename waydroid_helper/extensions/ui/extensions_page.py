"""Main ExtensionsPage integrating Installed and Browse views (mjakeman/extension-manager style)."""

from __future__ import annotations

from gettext import gettext as _
from typing import TYPE_CHECKING, Any, final

from gi.repository import Adw, GObject, Gtk

from waydroid_helper.compat_widget import NavigationView, Spinner
from waydroid_helper.extensions.manager import ExtensionManager
from waydroid_helper.extensions.models import ExtensionManagerState, Release
from waydroid_helper.extensions.ui.browse_view import BrowseView
from waydroid_helper.extensions.ui.confirmation import confirm_and_uninstall
from waydroid_helper.extensions.ui.detail_page import ExtensionDetailPage
from waydroid_helper.extensions.ui.installed_view import InstalledView
from waydroid_helper.extensions.ui.styles import ensure_extension_styles
from waydroid_helper.util import Task, connect_weakly

if TYPE_CHECKING:
    from waydroid_helper.waydroid import Waydroid


@final
class ExtensionsPage(Gtk.Box):
    """Top-level Extensions tab page with Installed/Browse segmented switcher."""

    __gtype_name__ = "ExtensionsPage"

    waydroid: Any = GObject.Property(default=None, type=object)

    def __init__(
        self,
        waydroid: "Waydroid | Any",
        navigation_view: NavigationView,
        *,
        manager: ExtensionManager | None = None,
        **kwargs,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0, **kwargs)
        ensure_extension_styles()

        self._navigation_view = navigation_view
        self.set_property("waydroid", waydroid)
        self._updating_switcher = False

        self.extension_manager = manager or ExtensionManager(waydroid=waydroid)

        # Outer stack: loading / ready (catalog load errors stay scoped inside BrowseView).
        self._outer_stack = Gtk.Stack()
        self._outer_stack.set_vexpand(True)
        self._outer_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._overlay = Adw.ToastOverlay(child=self._outer_stack)
        self.append(self._overlay)
        self._pending_result: bool | None = None
        self._toast: Adw.Toast | None = None
        self.connect("map", self._show_refresh_result)
        connect_weakly(self.extension_manager, "refresh-finished", self._on_refresh_finished)
        connect_weakly(self.extension_manager, "notify::refreshing", self._on_refresh_started)

        # 1. Loading view.
        loading_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        loading_box.set_halign(Gtk.Align.CENTER)
        loading_box.set_valign(Gtk.Align.CENTER)
        spinner = Spinner()
        spinner.set_size_request(48, 48)
        loading_box.append(spinner)
        loading_lbl = Gtk.Label(label=_("Loading Extensions..."))
        loading_lbl.add_css_class("dim-label")
        loading_box.append(loading_lbl)
        self._outer_stack.add_named(loading_box, "loading")

        # 2. Ready view: centered inline segmented switcher (Installed | Browse) + inner stack.
        ready_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        ready_box.set_vexpand(True)

        switcher_clamp = Adw.Clamp()
        switcher_clamp.set_maximum_size(640)
        switcher_clamp.set_margin_top(6)
        switcher_clamp.set_margin_bottom(6)
        switcher_clamp.set_margin_start(12)
        switcher_clamp.set_margin_end(12)

        switcher_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        switcher_bar.set_halign(Gtk.Align.CENTER)
        switcher_bar.add_css_class("linked")

        self._installed_toggle = Gtk.ToggleButton(label=_("Installed"))
        self._installed_toggle.set_size_request(100, -1)
        self._installed_toggle.connect("toggled", self._on_tab_toggled, "installed")

        self._browse_toggle = Gtk.ToggleButton(label=_("Browse"))
        self._browse_toggle.set_size_request(100, -1)
        self._browse_toggle.connect("toggled", self._on_tab_toggled, "browse")

        switcher_bar.append(self._installed_toggle)
        switcher_bar.append(self._browse_toggle)
        switcher_clamp.set_child(switcher_bar)
        ready_box.append(switcher_clamp)

        self._inner_stack = Gtk.Stack()
        self._inner_stack.set_vexpand(True)
        self._inner_stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        ready_box.append(self._inner_stack)

        self._installed_view = InstalledView(
            self.extension_manager,
            on_open_detail=self.open_detail_page,
            on_switch_to_browse=lambda: self._select_tab("browse"),
            on_quick_update=self._on_quick_update,
            on_quick_uninstall=self._on_quick_uninstall,
        )
        self._browse_view = BrowseView(
            self.extension_manager,
            on_open_detail=self.open_detail_page,
            on_retry=lambda: Task.create_task(self.refresh()),
        )

        self._inner_stack.add_named(self._installed_view, "installed")
        self._inner_stack.add_named(self._browse_view, "browse")

        self._outer_stack.add_named(ready_box, "ready")
        self._outer_stack.set_visible_child_name("loading")

        # Default initial tab: Browse (or Installed if user already has extensions once loaded).
        self._initial_tab_chosen = False
        self._select_tab("browse")

        connect_weakly(self.extension_manager, "notify::state", self._on_manager_state_changed)
        connect_weakly(self.extension_manager, "catalog-updated", self._on_data_changed)
        connect_weakly(self.extension_manager, "installed-changed", self._on_data_changed)

        # Sync if already initialized synchronously.
        self._sync_state()

    def _select_tab(self, tab_name: str) -> None:
        self._updating_switcher = True
        try:
            self._installed_toggle.set_active(tab_name == "installed")
            self._browse_toggle.set_active(tab_name == "browse")
            self._inner_stack.set_visible_child_name(tab_name)
        finally:
            self._updating_switcher = False

    def _on_tab_toggled(self, button: Gtk.ToggleButton, tab_name: str) -> None:
        if self._updating_switcher:
            return
        if not button.get_active():
            if self._inner_stack.get_visible_child_name() == tab_name:
                self._updating_switcher = True
                button.set_active(True)
                self._updating_switcher = False
            return
        self._select_tab(tab_name)

    def _update_tab_labels(self) -> None:
        count = len(self.extension_manager.installed)
        if count > 0:
            label = _("Installed ({0})").format(count)
            self._installed_toggle.set_label(label)
        else:
            self._installed_toggle.set_label(_("Installed"))

    def _sync_state(self) -> None:
        state = self.extension_manager.get_property("state")
        if state in (ExtensionManagerState.UNINITIALIZED, ExtensionManagerState.LOADING):
            self._outer_stack.set_visible_child_name("loading")
            return

        self._update_tab_labels()
        self._installed_view.rebuild()
        self._browse_view.rebuild()
        if not self._initial_tab_chosen:
            self._initial_tab_chosen = True
            if self.extension_manager.installed:
                self._select_tab("installed")
            else:
                self._select_tab("browse")
        self._outer_stack.set_visible_child_name("ready")

    def _on_manager_state_changed(
        self, _mgr: ExtensionManager, _pspec: GObject.ParamSpec
    ) -> None:
        self._sync_state()

    def _on_data_changed(self, _mgr: ExtensionManager) -> None:
        if self.extension_manager.get_property("state") in (
            ExtensionManagerState.READY,
            ExtensionManagerState.ERROR,
        ):
            self._update_tab_labels()
            self._installed_view.rebuild()
            self._browse_view.rebuild()

    def open_detail_page(self, extension_id: str) -> ExtensionDetailPage:
        tag = f"ext-detail-{extension_id}"
        for page in self._navigation_view.get_navigation_stack():
            if page.get_tag() == tag and isinstance(page, ExtensionDetailPage):
                return page
        page = ExtensionDetailPage(extension_id, self.extension_manager)
        page.set_tag(tag)
        self._navigation_view.push(page)
        return page

    def _on_quick_update(self, extension_id: str, release: Release) -> None:
        page = self.open_detail_page(extension_id)
        page.prompt_install(release.id)

    def _on_quick_uninstall(self, extension_id: str) -> None:
        Task.create_task(
            confirm_and_uninstall(self.get_root(), self.extension_manager, extension_id)
        )

    def _on_refresh_started(self, manager: ExtensionManager, _pspec) -> None:
        if manager.refreshing:
            self._pending_result = None
            if self._toast is not None:
                self._toast.dismiss()
                self._toast = None

    def _on_refresh_finished(self, _manager: ExtensionManager, success: bool) -> None:
        # Instance details preload this page while another tab is visible.
        # Start the toast timeout only when the user can actually see it.
        self._pending_result = success
        if self.get_mapped():
            self._show_refresh_result()

    def _show_refresh_result(self, *_args) -> None:
        success = self._pending_result
        if success is None:
            return
        self._pending_result = None
        if success:
            title = _("Extension list is up to date")
        elif self.extension_manager.state == ExtensionManagerState.READY:
            title = _("Update failed. Showing the saved list.")
        else:
            title = _("Could not update the extension list")

        toast = Adw.Toast.new(title)
        toast.set_timeout(3 if success else 7)
        if not success:
            toast.set_button_label(_("Retry"))
            connect_weakly(toast, "button-clicked", self._retry_refresh)
        self._toast = toast
        self._overlay.add_toast(toast)

    def _retry_refresh(self, _toast: Adw.Toast) -> None:
        Task.create_task(self.refresh())

    async def refresh(self) -> None:
        await self.extension_manager.refresh_catalog()
