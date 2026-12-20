# pyright: reportAny=false
# pyright: reportUnknownParameterType=false
# pyright: reportMissingParameterType=false
# pyright: reportUnknownArgumentType=false
# pyright: reportUnknownParameterType=false

import asyncio
from typing import Any

from .gpu_combo_row import GpuComboRow

import json
import os
import stat
from functools import partial
from gettext import gettext as _

from gi.repository import Adw, GLib, GObject, Gtk

from waydroid_helper.compat_widget import MessageDialog
from waydroid_helper.extensions.ui.confirmation import confirm_and_uninstall
from .infobar import InfoBar
from .popovers import choice_factory
from waydroid_helper.models import PropertyModel
from .host_integration import require_host_components
from waydroid_helper.util import Task, connect_weakly, logger, template
from waydroid_helper.util.host import package_data_dir
from waydroid_helper.waydroid import PropsState, Waydroid


@template(resource_path="/com/jaoushingan/WaydroidHelper/ui/PropsPage.ui")
class PropsPage(Gtk.Box):
    __gtype_name__: str = "PropsPage"

    items: dict[Any, Any]

    switch_1: Gtk.Switch = Gtk.Template.Child()
    switch_2: Gtk.Switch = Gtk.Template.Child()
    switch_3: Gtk.Switch = Gtk.Template.Child()
    switch_4: Gtk.Switch = Gtk.Template.Child()
    switch_5: Gtk.Switch = Gtk.Template.Child()
    entry_1: Gtk.Entry = Gtk.Template.Child()
    entry_2: Gtk.Entry = Gtk.Template.Child()
    entry_3: Gtk.Entry = Gtk.Template.Child()
    entry_4: Gtk.Entry = Gtk.Template.Child()
    entry_5: Gtk.Entry = Gtk.Template.Child()
    entry_6: Gtk.Entry = Gtk.Template.Child()
    switch_21: Gtk.Switch = Gtk.Template.Child()
    device_combo: Adw.ComboRow = Gtk.Template.Child()
    waydroid_switch_1: Gtk.Switch = Gtk.Template.Child()
    waydroid_switch_2: Gtk.Switch = Gtk.Template.Child()
    waydroid_entry_1: Gtk.Entry = Gtk.Template.Child()
    images_path_detect_btn: Gtk.Button = Gtk.Template.Child()
    gpu_combo_row: GpuComboRow = Gtk.Template.Child()
    overlay: Gtk.Overlay | None = None
    waydroid: Waydroid = GObject.Property(
        default=None, type=Waydroid
    )  # pyright:ignore[reportAssignmentType]
    reset_persist_prop_btn: Gtk.Button = Gtk.Template.Child()
    reset_privileged_prop_btn: Gtk.Button = Gtk.Template.Child()
    reset_waydroid_prop_btn: Gtk.Button = Gtk.Template.Child()

    def __init__(self, waydroid: Waydroid, *, extensions, **kargs):
        super().__init__(**kargs)

        with (package_data_dir() / "data/devices.json").open(encoding="utf-8") as f:
            self.items = json.load(f)

        self._extensions = extensions
        self._updating_gpu = False
        self.set_property("waydroid", waydroid)
        self.timeout_id: dict[str, int] = {}
        self._persist_entries = (
            self.entry_1, self.entry_2, self.entry_3, self.entry_4, self.entry_5, self.entry_6,
        )
        self._persist_switches = (
            self.switch_1, self.switch_2, self.switch_3, self.switch_4, self.switch_5,
        )
        self._config_switches = (self.waydroid_switch_1, self.waydroid_switch_2)
        self._init_bindings()

        # 初始化时先根据当前 images_path 做一次可视化校验
        self._update_images_path_visual_state(self.waydroid_entry_1)

        self.save_notification: InfoBar = InfoBar(
            label=_("Restart the session to apply the changes"),
            # cancel_callback=self.on_cancel_button_clicked,
            ok_callback=self.on_restart_button_clicked,
        )
        self.save_privileged_notification: InfoBar = InfoBar(
            label=_("Save and restart the container"),
            cancel_callback=self.on_restore_button_clicked,
            ok_callback=self.on_apply_button_clicked,
        )
        self.save_waydroid_notification: InfoBar = InfoBar(
            label=_("Save and restart the container"),
            cancel_callback=self.on_restore_waydroid_button_clicked,
            ok_callback=self.on_apply_waydroid_button_clicked,
        )

        self.save_waydroid_notification_upgrade: InfoBar = InfoBar(
            label=_("Save and restart the container"),
            cancel_callback=self.on_restore_waydroid_button_clicked,
            ok_callback=partial(self.on_apply_waydroid_button_clicked, upgrade=True),
        )

        model = Gtk.StringList.new(strings=list(self.items["index"].keys()))
        self.device_combo.set_list_factory(choice_factory())
        self.device_combo.set_model(model=model)

        self._notifications = (
            self.save_notification, self.save_privileged_notification,
            self.save_waydroid_notification, self.save_waydroid_notification_upgrade,
        )
        self._connect_controls()
        Task.create_task(self.init_extra())

    async def _init_gpu_combo_row(self):
        try:
            devices = await self.waydroid.get_gpu_info()
        except Exception as error:
            logger.warning("Could not enumerate host GPUs: %s", error)
            devices = []
        self._gpu_devices = devices
        self.gpu_combo_row.connect("notify::selected-item", self._gpu_selected)
        self.waydroid.subscribe_property("gpu", self._sync_gpu)
        manager = self._extensions.extension_manager
        connect_weakly(manager, "installed-changed", self._sync_gpu)
        connect_weakly(manager, "catalog-updated", self._sync_gpu)
        self._sync_gpu()

        details = Gtk.Button(icon_name="dialog-information-symbolic", valign=Gtk.Align.CENTER)
        details.add_css_class("flat")
        details.set_tooltip_text(_("Graphics details"))
        details.connect("clicked", lambda *_: Task.create_task(self._show_graphics_info()))
        self.gpu_combo_row.add_suffix(details)

    def _sync_gpu(self, *_args):
        manager = self._extensions.extension_manager
        providers = {
            ext.gpu_driver: ext for ext in manager.get_extensions()
            if ext.gpu_driver and manager.recommend_release(ext)
        }
        drivers = {ext.id: driver for driver, ext in providers.items()}
        self._graphics_package = next(
            (pkg for pkg in manager.list_installed() if pkg.gpu_driver or pkg.extension_id in drivers),
            None,
        )
        package = self._graphics_package
        active_driver = (package.gpu_driver or drivers.get(package.extension_id)) if package else None
        options = {}
        for path, driver, label in self._gpu_devices:
            provider = providers.get(driver)
            if package and active_driver == driver:
                name = provider.name if provider and provider.id == package.extension_id else package.package_name
                options.setdefault(package.extension_id, f"{label} · {name}")
            elif provider:
                options.setdefault(provider.id, f"{label} · {provider.name}")
            else:
                options[path] = label

        value = self.waydroid.waydroid_props.get_property("gpu") or ""
        if package:
            value = package.extension_id
            options.setdefault(value, _("GPU unavailable"))
            subtitle = _("Select a native GPU to uninstall the graphics extension.")
        elif any(provider.id in options for provider in providers.values()):
            subtitle = _("Selecting a GPU with an extension opens the installation dialog.")
        else:
            subtitle = _("Choose which GPU should be used by Waydroid")

        row = self.gpu_combo_row
        self._updating_gpu = True
        try:
            row.set_gpu_info(list(options.items()))
            row.set_subtitle(subtitle)
            if not row.set_selected_value(value):
                row.set_selected_value("")
        finally:
            self._updating_gpu = False

    def _gpu_selected(self, row, _spec):
        if self._updating_gpu or self.waydroid.waydroid_props.get_property("state") != PropsState.READY:
            return
        value = row.get_selected_value()
        manager = self._extensions.extension_manager
        package = self._graphics_package
        current = package.extension_id if package else self.waydroid.waydroid_props.get_property("gpu") or ""
        if value is None or value == current:
            return
        extension = manager.get_extension(value)
        if extension or package:
            label = row.get_selected_label()
            self._sync_gpu()
            if manager.is_busy():
                return
            if extension:
                release = manager.recommend_release(extension)
                if release:
                    page = self._extensions.open_detail_page(extension.id)
                    page.prompt_install(release.id)
            elif package:
                Task.create_task(confirm_and_uninstall(
                    self.get_root(), manager, package.extension_id,
                    message=_("Waydroid will switch to {0}. Open Android apps will close.").format(label),
                    config_changes={PropertyModel.find_property("gpu").nick: value},
                ))
            return
        self.waydroid.waydroid_props.set_property("gpu", value)
        self.set_reveal(self.save_waydroid_notification_upgrade, True)

    async def _show_graphics_info(self):
        package = self._graphics_package
        units = tuple(os.path.basename(p) for p in package.hooks.systemd_user.paths) if package else ()
        info = await self.waydroid.get_graphics_info(units)
        lines = [_("Vendor build: {0}").format(info.get("vendor") or _("Unknown"))]
        for field, label in (
            ("ro.hardware.egl", "EGL"),
            ("ro.hardware.vulkan", "Vulkan"),
            ("gralloc.gbm.device", _("Render node")),
        ):
            if info.get(field):
                lines.append(f"{label}: {info[field]}")
        for unit in units:
            if info.get(unit):
                lines.append(f"{unit}: {info[unit]}")
        if not info.get("ro.hardware.egl"):
            lines.append(_("Open Waydroid to see the active Android graphics settings."))
        dialog = MessageDialog(heading=_("Graphics details"), body="\n".join(lines), parent=self.get_root())
        dialog.add_response(Gtk.ResponseType.OK, _("OK"))
        dialog.present()

    async def init_extra(self):
        tasks = []
        update_device_combo_row = False

        # waydroid prop to selected
        def on_device_info_changed(*_args):
            nonlocal update_device_combo_row
            product_brand = self.waydroid.privileged_props.get_property(
                "ro-product-brand"
            )
            product_model = self.waydroid.privileged_props.get_property(
                "ro-product-model"
            )
            device = f"{product_brand} {product_model}"

            current = ""
            match self.device_combo.get_selected_item():
                case None:
                    current = ""
                case Gtk.StringObject() as item:
                    current = item.get_string()
                case _:
                    current = ""

            if device == current:
                return
            update_device_combo_row = True
            try:
                if device in self.items["index"].keys():
                    self.device_combo.set_selected(self.items["index"][device])
                else:
                    self.device_combo.set_selected(0)
            finally:
                update_device_combo_row = False

        def on_adw_combo_row_selected_item(
            comborow: Adw.ComboRow, GParamObject: GObject.ParamSpec
        ):
            """Handle combo box selection - now with simple state checking"""
            # Simple state check - no more complex connect/disconnect needed!
            if (
                self.waydroid.privileged_props.get_property("state") != PropsState.READY
                or update_device_combo_row
            ):
                return

            self.set_reveal(self.save_privileged_notification, True)
            match comborow.get_selected_item():
                case None:
                    logger.info("No device selected")
                    return
                case Gtk.StringObject() as selected_item:
                    self.waydroid.privileged_props.set_device_info(
                        self.items["devices"][
                            self.items["index"][selected_item.get_string()]
                        ]["properties"]
                    )
                case _:
                    return

        async def init_device_combo_row():
            self.device_combo.connect(
                "notify::selected-item", on_adw_combo_row_selected_item
            )
            on_device_info_changed()
            self.waydroid.subscribe_property("ro-product-brand", on_device_info_changed)
            self.waydroid.subscribe_property("ro-product-model", on_device_info_changed)

        tasks.append(self._init_gpu_combo_row())
        tasks.append(init_device_combo_row())
        await asyncio.gather(*tasks)

    def _init_bindings(self):
        # Apply the initial values before connecting edit handlers. SYNC_CREATE
        # may emit notify immediately, which must never schedule a write-back.
        flags = GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.BIDIRECTIONAL
        for entry in (*self._persist_entries, self.waydroid_entry_1):
            self.waydroid.bind(entry.get_name(), entry, "text", flags)
        for switch in (*self._persist_switches, self.switch_21, *self._config_switches):
            self.waydroid.bind(switch.get_name(), switch, "active", flags)

    def _connect_controls(self):
        self._groups = (
            (self.waydroid.persist_props,
             (*self._persist_entries, *self._persist_switches, self.reset_persist_prop_btn),
             None, None),
            (self.waydroid.privileged_props,
             (self.switch_21, self.device_combo, self.reset_privileged_prop_btn),
             _("Privileged properties in ERROR state, attempting recovery..."),
             self.waydroid.retry_load_privileged_properties),
            (self.waydroid.waydroid_props,
             (*self._config_switches, self.waydroid_entry_1, self.gpu_combo_row, self.reset_waydroid_prop_btn),
             _("Waydroid properties in ERROR state, attempting recovery..."),
             self.waydroid.retry_load_waydroid_properties),
        )
        # Pass only an index through the weak connection. Passing the controls
        # themselves would keep the page alive through their widget hierarchy.
        for index, (model, *_settings) in enumerate(self._groups):
            connect_weakly(model, "notify::state", self._sync_controls, index)
            self._sync_controls(model, None, index)

        for entry in self._persist_entries:
            connect_weakly(entry, "notify::text", self.on_persist_text_changed,
                           entry.get_name(), entry not in (self.entry_1, self.entry_2))
        for switch in self._persist_switches:
            connect_weakly(switch, "notify::active", self._on_persist_switch, switch.get_name())

        connect_weakly(self.switch_21, "notify::active", self._on_privileged_changed)
        for switch in self._config_switches:
            connect_weakly(switch, "notify::active", self._on_config_changed)
        connect_weakly(self.waydroid_entry_1, "notify::text", self._on_config_changed)
        connect_weakly(self.waydroid_entry_1, "notify::text", self._on_images_path_text_notify)

    def _sync_controls(self, model, _param, index):
        _, controls, message, retry = self._groups[index]
        state = model.get_property("state")
        for control in controls:
            control.set_sensitive(state == PropsState.READY)
        if state == PropsState.ERROR and retry is not None:
            logger.warning(message)
            self._show_error_notification(message)
            GLib.timeout_add_seconds(2, self._retry_if_needed, model, retry)

    @staticmethod
    def _retry_if_needed(model, retry) -> bool:
        if model.get_property("state") == PropsState.ERROR:
            Task.create_task(retry())
        return GLib.SOURCE_REMOVE

    def set_reveal(self, widget: InfoBar, reveal_child: bool):
        if reveal_child and not any(bar.get_reveal_child() for bar in self._notifications):
            if self.overlay:
                self.remove(self.overlay)
            self.overlay = Gtk.Overlay.new()
            self.append(self.overlay)
            self.overlay.set_child(widget)
            for bar in self._notifications:
                if bar is not widget:
                    self.overlay.add_overlay(bar)
        widget.set_reveal_child(reveal_child)

    def _on_privileged_changed(self, _control, _param):
        if self.waydroid.privileged_props.get_property("state") == PropsState.READY:
            self.set_reveal(self.save_privileged_notification, True)

    def _on_config_changed(self, _control, _param):
        if self.waydroid.waydroid_props.get_property("state") == PropsState.READY:
            self.set_reveal(self.save_waydroid_notification, True)

    def __on_persist_text_changed(self, entry: Gtk.Entry, name: str):
        _ = Task.create_task(self.waydroid.save_persist_prop(name))
        self.timeout_id.pop(name, None)

    def on_persist_text_changed(
        self, a: Gtk.Entry, b: GObject.ParamSpec, name: str, flag: bool = False
    ):
        """Handle persist text changes - now with simple state checking"""
        # Simple state check - no more complex connect/disconnect needed!
        if self.waydroid.persist_props.get_property("state") != PropsState.READY:
            return

        if self.timeout_id.get(name) is not None:
            GLib.source_remove(self.timeout_id[name])

        self.timeout_id[name] = GLib.timeout_add(
            1000, partial(self.__on_persist_text_changed, a, name)
        )
        if flag:
            self.set_reveal(self.save_notification, True)

    def _on_persist_switch(self, a: Gtk.Switch, b: GObject.ParamSpec, name: str):
        if self.waydroid.persist_props.get_property("state") != PropsState.READY:
            return

        self.set_reveal(self.save_notification, True)
        Task.create_task(self.waydroid.save_persist_prop(name))

    # def on_cancel_button_clicked(self, button):
    #     self.set_reveal(self.save_notification, False)
    # self.save_notification.set_reveal_child(False)

    def on_restart_button_clicked(self, button: Gtk.Button):
        # self.set_reveal(self.save_notification, False)
        # self.save_notification.set_reveal_child(False)
        Task.create_task(self.waydroid.restart_session())

    def on_restore_button_clicked(self, button: Gtk.Button):
        # self.set_reveal(self.save_privileged_notification, False)
        # self.save_privileged_notification.set_reveal_child(False)
        Task.create_task(self.waydroid.restore_privileged_props())

    def on_apply_button_clicked(self, button: Gtk.Button):
        Task.create_task(self._apply_host_change(
            self.waydroid.save_privileged_props, self.save_privileged_notification
        ))

    async def _apply_host_change(self, action, notice=None):
        if await require_host_components(self.get_root()):
            await action()
        elif notice is not None:
            self.set_reveal(notice, True)

    def on_restore_waydroid_button_clicked(self, button: Gtk.Button):
        # Restore waydroid config properties from file
        Task.create_task(self.waydroid.restore_waydroid_props())

    def on_apply_waydroid_button_clicked(
        self, button: Gtk.Button, upgrade: bool = False
    ):
        notice = self.save_waydroid_notification_upgrade if upgrade else self.save_waydroid_notification
        Task.create_task(self._apply_host_change(
            partial(self.waydroid.save_waydroid_props, upgrade=upgrade), notice
        ))

    @Gtk.Template.Callback()
    def on_reset_persist_clicked(self, button: Gtk.Button):
        Task.create_task(self.waydroid.reset_persist_props())

    @Gtk.Template.Callback()
    def on_reset_privileged_clicked(self, button: Gtk.Button):
        Task.create_task(self._apply_host_change(self.waydroid.reset_privileged_props))

    @Gtk.Template.Callback()
    def on_reset_waydroid_clicked(self, button: Gtk.Button):
        Task.create_task(self._apply_host_change(self.waydroid.reset_waydroid_props))

    @Gtk.Template.Callback()
    def on_images_path_detect_clicked(self, button: Gtk.Button):
        Task.create_task(self.waydroid.refresh_images_path())

    def _on_images_path_text_notify(self, entry: Gtk.Entry, pspec: GObject.ParamSpec):
        """notify::text handler dedicated to images_path validation."""
        self._update_images_path_visual_state(entry)

    def _update_images_path_visual_state(self, entry: Gtk.Entry):
        """
        Check whether the current images_path exists and update the
        entry's visual state (color/icon) accordingly.
        """
        text = entry.get_text().strip()

        exists = False
        if os.path.isdir(text):
            system_path = os.path.join(text, "system.img")
            vendor_path = os.path.join(text, "vendor.img")
            try:
                system_ok = os.path.isfile(system_path) or stat.S_ISBLK(os.stat(system_path).st_mode)
                vendor_ok = os.path.isfile(vendor_path) or stat.S_ISBLK(os.stat(vendor_path).st_mode)
                exists = system_ok and vendor_ok
            except OSError:
                exists = False

        style_context = entry.get_style_context()

        if exists:
            style_context.remove_class("error")
            entry.set_icon_from_icon_name(
                Gtk.EntryIconPosition.SECONDARY, None
            )
            entry.set_icon_tooltip_text(
                Gtk.EntryIconPosition.SECONDARY, None
            )
        else:
            style_context.add_class("error")
            entry.set_icon_from_icon_name(
                Gtk.EntryIconPosition.SECONDARY,
                "dialog-warning-symbolic",
            )
            entry.set_icon_tooltip_text(
                Gtk.EntryIconPosition.SECONDARY,
                _("Invalid images path"),
            )

    def _show_error_notification(self, message: str):
        """Show a temporary error notification to the user"""
        try:
            # Create a temporary InfoBar for error notification
            error_notification = InfoBar(
                label=message, ok_callback=lambda x: None  # Do nothing on OK
            )

            # Show the notification temporarily
            if self.overlay:
                self.overlay.add_overlay(error_notification)
                error_notification.set_reveal_child(True)

                # Auto-hide after 5 seconds
                GLib.timeout_add_seconds(
                    5, lambda: error_notification.set_reveal_child(False)
                )
        except Exception as e:
            logger.error(f"Failed to show error notification: {e}")
