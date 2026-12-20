"""Unified ExtensionDetailPage modeled after mjakeman/extension-manager's exm-detail-view."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from gettext import gettext as _

from gi.repository import Adw, GLib, GObject, Gtk, Pango

from waydroid_helper.compat_widget import (
    ADW_VERSION,
    HeaderBar,
    NavigationPage,
    ToolbarView,
)
from waydroid_helper.extensions.manager import ExtensionManager
from waydroid_helper.extensions.models import (
    Extension,
    ExtensionManagerState,
    HOOK_PHASES,
    OperationKind,
    OperationPlan,
    Release,
    Variant,
)
from waydroid_helper.extensions.ui.confirmation import (
    confirm_and_uninstall,
    confirm_operation,
    show_error,
)
from waydroid_helper.extensions.ui.settings_dialog import settings_button
from waydroid_helper.extensions.ui.styles import badge_strip, create_badge, create_banner, wrapped_label
from waydroid_helper.util import Task, connect_weakly, logger
from waydroid_helper.util.weak_ref import WeakCallback
from waydroid_helper.ui.host_integration import show_host_install_dialog
from waydroid_helper.ui.popovers import choice_factory
from waydroid_helper.util.host import MissingHostComponents


def _format_timestamp(ts: int) -> str:
    if ts <= 0:
        return ""
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    except (OSError, OverflowError, ValueError):
        return ""


def _clear_box(box: Gtk.Box) -> None:
    child = box.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        box.remove(child)
        child = nxt


def _describe_hook_step(step: dict) -> str:
    parts: list[str] = []
    for action, args in step.items():
        if action == "cp_to_data" and isinstance(args, dict):
            parts.append(f"{action}: {args.get('src', '')} -> {args.get('dest', '')}")
        elif isinstance(args, list):
            preview = ", ".join(str(x) for x in args[:3])
            if len(args) > 3:
                preview += f" (+{len(args) - 3})"
            parts.append(f"{action}: {preview}")
        else:
            parts.append(f"{action}: {args}")
    return "; ".join(parts)


class ExtensionDetailPage(NavigationPage):
    """Unified detail page with variant selector, historical versions, conflict banners, and live logs."""

    __gtype_name__ = "WaydroidExtensionDetailPage"

    def __init__(self, extension_id: str, manager: ExtensionManager) -> None:
        ext = manager.get_extension(extension_id)
        title = ext.name if ext is not None else extension_id
        super().__init__(title=title)

        self._extension_id = extension_id
        self._manager = manager
        self._manager_connections: list[WeakCallback] = []
        self._notice_messages: list[str] = []
        self._install_pending = False

        # Determine initial variant & release selection.
        self._selected_variant_id: str | None = None
        self._selected_release_id: str | None = None
        self._variants_order: list[Variant] = []
        self._variant_labels: list[str] = []
        self._init_default_selection()

        # Page chrome (compat_widget HeaderBar + ToolbarView for Adw < 1.4 compatibility).
        toolbar_view = ToolbarView.new()
        header_bar = HeaderBar()
        toolbar_view.add_top_bar(header_bar)

        self._prefs_page = Adw.PreferencesPage()
        self._prefs_page.set_vexpand(True)
        toolbar_view.set_content(self._prefs_page)
        self.set_child(toolbar_view)

        self._hero_group = Adw.PreferencesGroup()
        self._hero_holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._hero_group.add(self._hero_holder)
        self._prefs_page.add(self._hero_group)

        self._banners_group = Adw.PreferencesGroup()
        self._banners_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._banners_group.add(self._banners_box)
        self._prefs_page.add(self._banners_group)

        # Progress & execution log group (kept persistent while logs stream).
        self._progress_group = Adw.PreferencesGroup()
        self._progress_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._progress_card.add_css_class("card")
        self._progress_card.add_css_class("ext-hero-card")

        self._progress_label = Gtk.Label(label="")
        self._progress_label.set_xalign(0.0)
        self._progress_label.set_wrap(True)
        self._progress_label.add_css_class("heading")
        self._progress_card.append(self._progress_label)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_show_text(False)
        self._progress_card.append(self._progress_bar)

        self._log_expander = Gtk.Expander(label=_("Execution Logs"))
        log_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            overlay_scrolling=False,
            min_content_height=150,
            max_content_height=260,
        )

        self._log_buffer = Gtk.TextBuffer()
        self._log_view = Gtk.TextView(buffer=self._log_buffer)
        self._log_view.set_editable(False)
        self._log_view.set_cursor_visible(False)
        self._log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self._log_view.add_css_class("ext-log-view")
        log_scroll.set_child(self._log_view)
        self._log_expander.set_child(log_scroll)
        self._progress_card.append(self._log_expander)

        self._progress_group.add(self._progress_card)
        self._progress_group.set_visible(False)
        self._prefs_page.add(self._progress_group)

        # Dynamic sections rebuilt on selection / installed changes.
        self._variant_group = Adw.PreferencesGroup(title=GLib.markup_escape_text(_("Variant")))
        self._prefs_page.add(self._variant_group)
        self._variant_row: Adw.ComboRow | None = None
        self._versions_group = Adw.PreferencesGroup()
        self._prefs_page.add(self._versions_group)
        self._version_list: Gtk.ListBox | None = None
        self._meta_group: Adw.PreferencesGroup | None = None

        self._connect_manager_signals()
        connect_weakly(self, "notify::parent", self._on_parent_changed)
        if ADW_VERSION >= (1, 4, 0):
            connect_weakly(self, "hidden", self._on_page_hidden)
            connect_weakly(self, "showing", self._on_page_showing)

        self._restore_active_operation_state()
        self._rebuild_all_sections()

    def _extension(self) -> Extension | None:
        return self._manager.get_extension(self._extension_id)

    def _selected_release(self) -> Release | None:
        ext = self._extension()
        if ext is None:
            return None
        if self._selected_release_id:
            rel = ext.get_release(self._selected_release_id)
            if rel is not None:
                return rel
        recommended = self._manager.recommend_release(ext, self._selected_variant_id)
        if recommended:
            return recommended
        # Keep blocked releases inspectable even when none can be recommended.
        releases = ext.releases_for_variant(self._selected_variant_id)
        return releases[0] if releases else None

    def _init_default_selection(self) -> None:
        ext = self._extension()
        if ext is None:
            return

        inst = self._manager.get_installed(ext.id)
        if ext.has_variants:
            if inst is not None and inst.variant and ext.get_variant(inst.variant):
                self._selected_variant_id = inst.variant
            else:
                rec_var = self._manager.recommend_variant(ext)
                self._selected_variant_id = rec_var.id if rec_var else ext.variants[0].id
        else:
            self._selected_variant_id = None

        # Default to recommended (latest compatible) release for the selected variant.
        rec_rel = self._manager.recommend_release(ext, self._selected_variant_id)
        self._selected_release_id = rec_rel.id if rec_rel else None

    def _connect_manager_signals(self) -> None:
        if self._manager_connections:
            return
        bindings = [
            ("catalog-updated", self._on_catalog_or_installed_changed),
            ("installed-changed", self._on_catalog_or_installed_changed),
            ("operation-started", self._on_operation_started),
            ("operation-progress", self._on_operation_progress),
            ("operation-log", self._on_operation_log),
            ("operation-completed", self._on_operation_completed),
            ("operation-failed", self._on_operation_failed),
        ]
        for sig, cb in bindings:
            self._manager_connections.append(connect_weakly(self._manager, sig, cb))

    def _disconnect_manager_signals(self) -> None:
        for connection in self._manager_connections:
            connection.disconnect()
        self._manager_connections.clear()

    def _on_parent_changed(self, _widget: Gtk.Widget, _pspec: GObject.ParamSpec) -> None:
        if self.get_parent() is None:
            self._disconnect_manager_signals()
        elif not self._manager_connections:
            self._connect_manager_signals()
            self._restore_active_operation_state()
            self._rebuild_all_sections()

    def _on_page_hidden(self, _page: NavigationPage) -> None:
        self._disconnect_manager_signals()

    def _on_page_showing(self, _page: NavigationPage) -> None:
        if not self._manager_connections:
            self._connect_manager_signals()
            self._restore_active_operation_state()
            self._rebuild_all_sections()

    def prompt_install(self, release_id: str) -> None:
        ext = self._extension()
        release = ext.get_release(release_id) if ext else None
        if release is None:
            return
        self._selected_variant_id = release.variant
        self._selected_release_id = release_id
        self._rebuild_all_sections()
        if not self._manager.check_compatibility(release).helper_error:
            Task.create_task(self._confirm_and_install(release_id))

    def _restore_active_operation_state(self) -> None:
        logs = self._manager.get_operation_logs(self._extension_id)
        if logs:
            self._log_buffer.set_text("\n".join(logs) + "\n")
        active = self._manager.active_operation
        self._progress_group.set_visible(bool(logs) or bool(active and active[0] == self._extension_id))
        last_progress = self._manager.get_last_progress(self._extension_id)
        if last_progress:
            stage, message, fraction = last_progress
            self._progress_label.set_text(message)
            self._progress_bar.set_fraction(fraction)
            self._log_expander.set_expanded(stage == "failed")

    def _append_log_line(self, line: str) -> None:
        end_iter = self._log_buffer.get_end_iter()
        self._log_buffer.insert(end_iter, line + "\n")
        mark = self._log_buffer.get_insert()
        self._log_view.scroll_mark_onscreen(mark)

    # --- Manager signal handlers ---

    def _on_catalog_or_installed_changed(self, _mgr: ExtensionManager) -> None:
        if self._selected_release_id is None:
            self._init_default_selection()
        self._rebuild_all_sections()

    def _on_operation_started(
        self, _mgr: ExtensionManager, ext_id: str, _rel_id: str, _kind: str
    ) -> None:
        if ext_id == self._extension_id:
            self._notice_messages.clear()
            self._log_buffer.set_text("")
            self._progress_bar.set_fraction(0.0)
            self._progress_label.set_text(_("Preparing..."))
            self._progress_group.set_visible(True)
        self._rebuild_versions_group()

    def _on_operation_progress(
        self,
        _mgr: ExtensionManager,
        ext_id: str,
        _rel_id: str,
        _stage: str,
        message: str,
        fraction: float,
    ) -> None:
        if ext_id != self._extension_id:
            return
        self._progress_group.set_visible(True)
        self._progress_label.set_text(message)
        self._progress_bar.set_fraction(fraction)

    def _on_operation_log(self, _mgr: ExtensionManager, ext_id: str, line: str) -> None:
        if ext_id != self._extension_id:
            return
        self._append_log_line(line)

    def _on_operation_completed(
        self,
        _mgr: ExtensionManager,
        ext_id: str,
        _rel_id: str,
        kind: str,
        notices_json: str,
    ) -> None:
        if ext_id == self._extension_id:
            self._progress_bar.set_fraction(1.0)
            if kind == OperationKind.UNINSTALL.value:
                self._progress_label.set_text(_("Uninstallation completed"))
            else:
                self._progress_label.set_text(_("Installation completed"))
            try:
                self._notice_messages = list(json.loads(notices_json))
            except Exception:
                self._notice_messages = []
        self._rebuild_all_sections()

    def _on_operation_failed(
        self, _mgr: ExtensionManager, ext_id: str, _rel_id: str, error_msg: str
    ) -> None:
        if ext_id == self._extension_id:
            self._progress_label.set_text(_("Operation failed: {0}").format(error_msg))
            self._log_expander.set_expanded(True)
        self._rebuild_all_sections()

    # --- Section builders ---

    def _rebuild_all_sections(self) -> None:
        self._rebuild_hero()
        self._rebuild_banners()
        self._rebuild_variant_group()
        self._rebuild_versions_group()
        self._rebuild_meta_group()

    def _rebuild_hero(self) -> None:
        _clear_box(self._hero_holder)
        ext = self._extension()
        if ext is None:
            if self._manager.state in (ExtensionManagerState.UNINITIALIZED, ExtensionManagerState.LOADING):
                self._hero_holder.append(wrapped_label(_("Loading Extensions...")))
            else:
                message = self._manager.error_message or _("This extension is unavailable in the current catalog.")
                self._hero_holder.append(wrapped_label(message))
                retry = Gtk.Button(label=_("Refresh catalog"), halign=Gtk.Align.CENTER)
                retry.connect("clicked", self._refresh_catalog)
                self._hero_holder.append(retry)
            return
        self.set_property("title", ext.name)

        inst = self._manager.get_installed(ext.id)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("card")
        card.add_css_class("ext-hero-card")
        self._hero_holder.append(card)

        top_row = Gtk.Box(spacing=8)
        name = wrapped_label(ext.name)
        name.set_hexpand(True)
        name.add_css_class("title-2")
        top_row.append(name)
        if ext.homepage:
            home = Gtk.LinkButton.new_with_label(ext.homepage, _("Homepage"))
            home.add_css_class("ext-hero-link")
            home.set_tooltip_text(ext.homepage)
            home.set_valign(Gtk.Align.CENTER)
            top_row.append(home)
        card.append(top_row)
        if ext.summary:
            summary = wrapped_label(ext.summary)
            summary.add_css_class("dim-label")
            card.append(summary)
        category = self._manager.catalog.get_category(ext.category)
        tags = [(category.name, "ext-pill-muted")] if category else []
        tags.extend((f"#{tag}", "ext-pill-muted") for tag in ext.tags
                    if category is None or tag.casefold() != category.name.casefold())
        if tags:
            card.append(badge_strip(tags))
        if inst:
            card.add_css_class("has-installed-row")
            card.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL, margin_top=6))
            # Keep the same vertical rhythm when there is no settings button.
            line = Gtk.Box(spacing=10, height_request=34)
            line.append(create_badge(_("Installed"), "ext-pill-installed"))
            version = inst.version
            variant = ext.get_variant(inst.variant) if inst.variant else None
            if variant:
                version = f"{version} · {variant.name}"
            line.append(Gtk.Label(
                label=version, xalign=0, hexpand=True, valign=Gtk.Align.CENTER,
                ellipsize=Pango.EllipsizeMode.MIDDLE, tooltip_text=version,
            ))
            if inst.settings:
                line.append(settings_button(self._manager, inst))
            card.append(line)

    def _refresh_catalog(self, button: Gtk.Button) -> None:
        async def refresh():
            button.set_sensitive(False)
            await self._manager.refresh_catalog()
            self._rebuild_hero()

        Task.create_task(refresh())

    def _on_install_clicked(self, _button: Gtk.Button, release_id: str) -> None:
        self.prompt_install(release_id)

    def _on_uninstall(self, _button: Gtk.Button) -> None:
        Task.create_task(
            confirm_and_uninstall(self.get_root(), self._manager, self._extension_id)
        )

    def _rebuild_banners(self) -> None:
        _clear_box(self._banners_box)
        ext = self._extension()
        if ext is None:
            self._banners_group.set_visible(False)
            return

        has_any = False

        # 1. Post-operation notices from AUR-style hooks.
        for notice in self._notice_messages:
            self._banners_box.append(
                create_banner(
                    icon_name="dialog-information-symbolic",
                    title=_("Post-Operation Notice"),
                    body=notice,
                    tone_class="ext-banner-info",
                )
            )
            has_any = True

        # 2. Conflict warning banner (shown upfront before user even clicks Install).
        conflicts = self._manager.detect_conflicts(ext)
        if conflicts:
            lines = []
            for c in conflicts:
                reason_str = ", ".join(c.reasons)
                lines.append(
                    _("{0} ({1}) — conflicts on: {2}").format(
                        c.display_name, c.installed_version, reason_str
                    )
                )
            body = "\n".join(lines) + "\n" + _(
                "Installing this extension will uninstall the conflicting extension(s) first."
            )
            self._banners_box.append(
                create_banner(
                    icon_name="dialog-error-symbolic",
                    title=_("Conflicts with Installed Extension"),
                    body=body,
                    tone_class="ext-banner-error",
                )
            )
            has_any = True

        # 3. Compatibility warning banner for the currently selected release.
        selected_rel = self._selected_release()
        if selected_rel is not None:
            compat = self._manager.check_compatibility(selected_rel)
            if not compat.is_compatible:
                title = (
                    _("Incompatible Helper version")
                    if compat.helper_error else _("Compatibility Warning ({0})").format(selected_rel.version)
                )
                self._banners_box.append(
                    create_banner(
                        icon_name="dialog-warning-symbolic",
                        title=title,
                        body="\n".join(compat.messages),
                        tone_class="ext-banner-warning",
                    )
                )
                has_any = True

        self._banners_group.set_visible(has_any)

    def _rebuild_variant_group(self) -> None:
        if self._variant_row is not None:
            self._variant_group.remove(self._variant_row)
            self._variant_row = None
        ext = self._extension()
        self._variant_group.set_visible(bool(ext and ext.has_variants))
        if ext is None or not ext.has_variants:
            self._variants_order = []
            self._variant_labels = []
            return

        self._variants_order = list(ext.variants)
        inst = self._manager.get_installed(ext.id)
        labels = []
        idx = 0
        for i, variant in enumerate(self._variants_order):
            marks = []
            if inst and inst.variant == variant.id:
                marks.append(_("Installed"))
            if not self._manager.has_compatible_release(ext, variant.id):
                marks.append(_("Incompatible"))
            elif variant.recommended:
                marks.append(_("Recommended"))
            labels.append(f"{variant.name} ({', '.join(marks)})" if marks else variant.name)
            if variant.id == self._selected_variant_id:
                idx = i
        self._variant_labels = labels
        combo = Adw.ComboRow(
            title=GLib.markup_escape_text(labels[idx]),
            model=Gtk.StringList.new(labels),
            list_factory=choice_factory(),
        )
        combo.set_use_subtitle(True)
        combo.set_selected(idx)
        combo.set_subtitle(GLib.markup_escape_text(self._variants_order[idx].description))
        connect_weakly(combo, "notify::selected-item", self._on_variant_selected)
        self._variant_group.add(combo)
        self._variant_row = combo

    def _on_variant_selected(self, combo: Adw.ComboRow, _pspec: GObject.ParamSpec) -> None:
        idx = combo.get_selected()
        if idx < 0 or idx >= len(self._variants_order):
            return
        variant = self._variants_order[idx]
        combo.set_title(GLib.markup_escape_text(self._variant_labels[idx]))
        combo.set_subtitle(GLib.markup_escape_text(variant.description))
        if variant.id == self._selected_variant_id:
            return
        self._selected_variant_id = variant.id
        ext = self._extension()
        if ext is not None:
            rec_rel = self._manager.recommend_release(ext, variant.id)
            self._selected_release_id = rec_rel.id if rec_rel else None
        self._rebuild_banners()
        self._rebuild_versions_group()
        self._rebuild_meta_group()

    def _rebuild_versions_group(self) -> None:
        if self._version_list is not None:
            self._versions_group.remove(self._version_list)
            self._version_list = None
        ext = self._extension()
        releases = ext.releases_for_variant(self._selected_variant_id) if ext else []
        self._versions_group.set_visible(bool(releases))
        if not releases or ext is None:
            return
        self._versions_group.set_title(
            GLib.markup_escape_text(_("Available Versions ({0})").format(len(releases)))
        )
        version_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        version_list.add_css_class("boxed-list")
        selected = self._selected_release()
        inst = self._manager.get_installed(ext.id)
        busy = self._manager.is_busy() or self._install_pending
        for i, rel in enumerate(releases):
            row = Gtk.ListBoxRow(activatable=True)
            content = Gtk.Box(spacing=10, margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)
            info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)
            title = Gtk.Box(spacing=6)
            if selected and rel.id == selected.id:
                tick = Gtk.Image.new_from_icon_name("object-select-symbolic")
                tick.add_css_class("accent")
                title.append(tick)
            title.append(wrapped_label(rel.version))
            info.append(title)
            parts = [
                _("Android {0}").format(", ".join(rel.android_versions)) if rel.android_versions else _("Any Android"),
                ", ".join(rel.arch) or _("Any Arch"), _format_timestamp(rel.created_at), rel.release_notes,
            ]
            subtitle = wrapped_label(" · ".join(filter(None, parts)))
            subtitle.add_css_class("caption")
            subtitle.add_css_class("dim-label")
            info.append(subtitle)
            is_installed = bool(inst and inst.release_id == rel.id)
            badges = []
            if i == 0:
                badges.append((_("Latest"), "ext-pill-update"))
            if is_installed:
                badges.append((_("Installed"), "ext-pill-installed"))
            compat = self._manager.check_compatibility(rel)
            compatible = compat.is_compatible
            if compat.helper_error and rel != selected:
                warning = wrapped_label(compat.helper_error)
                warning.add_css_class("warning")
                info.append(warning)
            if not compatible:
                badges.append((_("Incompatible"), "ext-pill-warning"))
            if badges:
                info.append(badge_strip(badges))
            content.append(info)

            plan = self._manager.plan_install(ext.id, rel.id)
            labels = {
                OperationKind.INSTALL: _("Install"), OperationKind.UPGRADE: _("Update"),
                OperationKind.DOWNGRADE: _("Downgrade"), OperationKind.SWITCH_VARIANT: _("Switch"),
                OperationKind.REINSTALL: _("Reinstall"),
            }
            button = Gtk.Button(label=labels[plan.kind])
            if i == 0 and compatible and not is_installed:
                button.add_css_class("suggested-action")
            connect_weakly(button, "clicked", self._on_install_clicked, rel.id)
            button.set_sensitive(not busy and not compat.helper_error)
            button.set_valign(Gtk.Align.CENTER)
            content.append(button)
            if is_installed:
                uninstall = Gtk.Button(label=_("Uninstall"), valign=Gtk.Align.CENTER)
                uninstall.add_css_class("destructive-action")
                uninstall.set_sensitive(not busy)
                connect_weakly(uninstall, "clicked", self._on_uninstall)
                content.append(uninstall)
            row.set_child(content)
            version_list.append(row)
        connect_weakly(version_list, "row-activated", self._on_release_row_activated,
                       tuple(rel.id for rel in releases))
        self._versions_group.add(version_list)
        self._version_list = version_list

    def _on_release_row_activated(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow, ids: tuple[str, ...]) -> None:
        release_id = ids[row.get_index()]
        if release_id != self._selected_release_id:
            self._selected_release_id = release_id
            self._rebuild_banners()
            self._rebuild_versions_group()
            self._rebuild_meta_group()

    def _rebuild_meta_group(self) -> None:
        if self._meta_group is not None:
            self._prefs_page.remove(self._meta_group)
            self._meta_group = None

        ext = self._extension()
        rel = self._selected_release()
        if ext is None:
            return

        group = Adw.PreferencesGroup(title=GLib.markup_escape_text(_("Details & Hooks")))

        # Full description row.
        desc_text = ext.description or ext.summary
        if rel is not None and rel.description and rel.description != desc_text:
            desc_text = f"{desc_text}\n\n{rel.description}" if desc_text else rel.description
        if desc_text:
            desc_row = Adw.ActionRow()
            desc_row.set_title(GLib.markup_escape_text(_("Description")))
            desc_row.set_subtitle(GLib.markup_escape_text(desc_text))
            desc_row.set_subtitle_lines(0)
            group.add(desc_row)

        # Compatibility summary row.
        if rel is not None:
            compat_row = Adw.ActionRow()
            compat_row.set_title(GLib.markup_escape_text(_("Compatibility")))
            android_str = (
                ", ".join(rel.android_versions) if rel.android_versions else _("All")
            )
            arch_str = ", ".join(rel.arch) if rel.arch else _("All")
            compat_row.set_subtitle(
                GLib.markup_escape_text(
                    _("Android: {0}  ·  Architecture: {1}").format(android_str, arch_str)
                )
            )
            group.add(compat_row)

        # Provides & Conflicts row.
        if ext.provides or ext.conflicts:
            rel_row = Adw.ActionRow()
            rel_row.set_title(GLib.markup_escape_text(_("Package Relations")))
            pieces: list[str] = []
            if ext.provides:
                pieces.append(_("Provides: {0}").format(", ".join(ext.provides)))
            if ext.conflicts:
                pieces.append(_("Conflicts: {0}").format(", ".join(ext.conflicts)))
            rel_row.set_subtitle(GLib.markup_escape_text("  ·  ".join(pieces)))
            group.add(rel_row)

        # Props inspector (expandable).
        if rel is not None and rel.hooks.props:
            props_exp = Adw.ExpanderRow()
            props_exp.set_title(
                GLib.markup_escape_text(
                    _("Waydroid Properties ({0})").format(len(rel.hooks.props))
                )
            )
            props_exp.set_subtitle(
                GLib.markup_escape_text(
                    _("System properties applied automatically during installation")
                )
            )
            for key, val in rel.hooks.props.items():
                prop_row = Adw.ActionRow()
                prop_row.set_title(GLib.markup_escape_text(key))
                prop_row.set_subtitle(GLib.markup_escape_text(val))
                props_exp.add_row(prop_row)
            group.add(props_exp)

        # Lifecycle hooks inspector (expandable).
        if rel is not None:
            active_phases = rel.hooks.active_phases()
            if active_phases:
                hooks_exp = Adw.ExpanderRow()
                hooks_exp.set_title(
                    GLib.markup_escape_text(
                        _("Lifecycle Hooks ({0})").format(", ".join(active_phases))
                    )
                )
                hooks_exp.set_subtitle(
                    GLib.markup_escape_text(
                        _("Declarative pre/post operations executed with scoped privileges")
                    )
                )
                for phase in HOOK_PHASES:
                    steps = rel.hooks.phase_steps(phase)
                    if not steps:
                        continue
                    phase_row = Adw.ActionRow()
                    phase_row.set_title(GLib.markup_escape_text(phase))
                    summary = "\n".join(_describe_hook_step(s) for s in steps)
                    phase_row.set_subtitle(GLib.markup_escape_text(summary))
                    phase_row.set_subtitle_lines(0)
                    hooks_exp.add_row(phase_row)
                group.add(hooks_exp)

        self._prefs_page.add(group)
        self._meta_group = group

    # --- Dialogs & Actions ---

    async def _confirm_and_install(self, release_id: str) -> None:
        if self._install_pending or self._manager.is_busy():
            return
        self._install_pending = True
        self._rebuild_versions_group()
        try:
            plan = await self._manager.prepare_install(self._extension_id, release_id)
            if not self.get_mapped():
                return
            restore = await self._confirm_install(plan)
            if restore is not None:
                await self._manager.install_release(
                    self._extension_id,
                    release_id,
                    restore_seccomp=restore,
                    confirmed_plan=plan,
                )
        except MissingHostComponents:
            if self.get_mapped():
                show_host_install_dialog(self.get_root())
        except Exception as exc:
            logger.error(f"Install failed: {exc}")
            if self.get_mapped():
                show_error(self.get_root(), _("Installation Failed"), str(exc))
        finally:
            self._install_pending = False
            self._rebuild_versions_group()

    async def _confirm_install(self, plan: OperationPlan) -> tuple[str, ...] | None:
        assert plan.target_release is not None
        rel = plan.target_release

        # Build ONE clear consolidated confirmation message.
        body_parts: list[str] = []
        if plan.kind == OperationKind.INSTALL:
            heading = _("Install {0}").format(plan.extension.name)
            confirm_label = _("Install")
            body_parts.append(
                _("Install {0} version {1}?").format(plan.extension.name, rel.version)
            )
        elif plan.kind == OperationKind.UPGRADE:
            heading = _("Update {0}").format(plan.extension.name)
            confirm_label = _("Update")
            prev = plan.existing_installed.version if plan.existing_installed else ""
            body_parts.append(
                _("Update {0} from {1} to {2}?").format(
                    plan.extension.name, prev, rel.version
                )
            )
        elif plan.kind == OperationKind.DOWNGRADE:
            heading = _("Downgrade {0}").format(plan.extension.name)
            confirm_label = _("Downgrade")
            prev = plan.existing_installed.version if plan.existing_installed else ""
            body_parts.append(
                _("Downgrade {0} from {1} to {2}?").format(
                    plan.extension.name, prev, rel.version
                )
            )
        elif plan.kind == OperationKind.SWITCH_VARIANT:
            heading = _("Switch Variant")
            confirm_label = _("Switch")
            body_parts.append(
                _("Switch {0} to {1} ({2})?").format(
                    plan.extension.name, rel.variant or "", rel.version
                )
            )
        else:
            heading = _("Reinstall {0}").format(plan.extension.name)
            confirm_label = _("Reinstall")
            body_parts.append(
                _("Reinstall {0} version {1}?").format(plan.extension.name, rel.version)
            )

        if plan.compatibility and not plan.compatibility.is_compatible:
            body_parts.append(
                "⚠️ " + _("Compatibility warning:") + "\n" + "\n".join(plan.compatibility.messages)
            )

        if plan.conflicts_to_remove:
            conflict_names = ", ".join(
                f"{c.display_name} ({c.installed_version})" for c in plan.conflicts_to_remove
            )
            body_parts.append(
                "⚠️ "
                + _("The following conflicting extension(s) will be uninstalled first:")
                + f"\n{conflict_names}"
            )

        if rel.hooks.seccomp_allow:
            syscalls = ", ".join(rel.hooks.seccomp_allow)
            body_parts.append(
                "⚠️ "
                + _(
                    "This extension relaxes Waydroid's seccomp filter to allow additional system calls:"
                )
                + f"\n{syscalls}"
            )

        user_units = rel.hooks.systemd_user.paths
        if user_units:
            body_parts.append(
                "⚠️ "
                + _(
                    "This extension registers the systemd user units below. "
                    "They can start automatically and run code on the host as your user."
                )
                + "\n" + "\n".join(user_units)
            )

        return await confirm_operation(
            self.get_root(),
            heading,
            "\n\n".join(body_parts),
            confirm_label,
            destructive=bool(plan.conflicts_to_remove or user_units),
            release_candidates=self._manager.seccomp_release_candidates(plan),
        )
