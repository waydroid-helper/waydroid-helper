import asyncio
import os
import re
from enum import IntEnum
from pathlib import Path, PurePosixPath

import dbus
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gettext import gettext as _

from gi.repository import Adw, Gio, GObject, Gtk

from waydroid_helper.compat_widget import MessageDialog, SharedFolderDialog
from waydroid_helper.host_integration import (
    require_host_components,
    show_host_install_dialog,
)
from waydroid_helper.util import SubprocessManager, logger
from waydroid_helper.util.host import FLATPAK, host_config_dir

MOUNT_BUS_NAME = "id.waydro.Mount"
MOUNT_OBJECT_PATH = "/org/waydro/Mount"
MOUNT_INTERFACE_NAME = "id.waydro.Mount"
POLKIT_DBUS_TIMEOUT = 300


def _extract_android_user_id(target: str) -> str | None:
    if not target or "\0" in target:
        return None
    parts = PurePosixPath(os.path.abspath(target)).parts
    for idx in range(2, len(parts) - 4):
        if parts[idx : idx + 3] == ("waydroid", "data", "media"):
            candidate = parts[idx + 3]
            if candidate.isascii() and candidate.isdigit():
                return candidate
    return None


def _call_mount_service(method_name: str, *args, timeout: float = 25.0):
    bus = dbus.SystemBus(private=True)
    try:
        obj = bus.get_object(MOUNT_BUS_NAME, MOUNT_OBJECT_PATH)
        iface = dbus.Interface(obj, MOUNT_INTERFACE_NAME)
        method = getattr(iface, method_name)
        return method(*args, timeout=timeout)
    finally:
        bus.close()


def _format_dbus_error(error: Exception) -> str:
    if isinstance(error, dbus.DBusException):
        message = error.get_dbus_message()
        if message:
            return str(message)
    return str(error)


def _is_unknown_method_error(error: Exception) -> bool:
    return (
        isinstance(error, dbus.DBusException)
        and error.get_dbus_name() == "org.freedesktop.DBus.Error.UnknownMethod"
    )


def _extract_env_var(env_string: str, var_name: str) -> str | None:
    pattern = rf'Environment="{var_name}=(.*?)"'
    match = re.search(pattern, env_string)
    if match:
        return match.group(1)
    return None


def _parse_legacy_override_content(content: str) -> list[tuple[str, str]]:
    source_str = _extract_env_var(content, "SOURCE")
    target_str = _extract_env_var(content, "TARGET")
    if not source_str or not target_str:
        return []
    pairs: list[tuple[str, str]] = []
    for raw_source, raw_target in zip(source_str.split(":"), target_str.split(":")):
        if raw_source and raw_target:
            pairs.append(
                (os.path.expanduser(raw_source), os.path.expanduser(raw_target))
            )
    return pairs


def _strip_legacy_override_vars(content: str) -> str | None:
    """Remove SOURCE/TARGET lines; return None if no custom directives remain."""
    remaining: list[str] = []
    has_custom_directives = False
    for line in content.splitlines():
        stripped = line.strip()
        if re.fullmatch(r'Environment="(?:SOURCE|TARGET)=.*"', stripped):
            continue
        remaining.append(line)
        if stripped and stripped != "[Service]" and not stripped.startswith(("#", ";")):
            has_custom_directives = True
    if not has_custom_directives:
        return None
    return "\n".join(remaining) + "\n"


class SharedFolder(GObject.Object):
    def __init__(self, source: str, target: str):
        super().__init__()
        self.source: str = source
        self.target: str = target


class SharedFolderRow(Adw.ActionRow):
    __gsignals__ = {  # pyright: ignore[reportUnannotatedClassAttribute]
        "removed": (GObject.SignalFlags.RUN_FIRST, None, (SharedFolder,))
    }

    def __init__(self, folder: SharedFolder):
        super().__init__()

        self.folder: SharedFolder = folder
        self.set_title(folder.source)
        self.set_subtitle(folder.target)

        button = Gtk.Button(icon_name="user-trash-symbolic")
        button.add_css_class("flat")
        button.connect("clicked", self._on_delete_button_clicked)
        self.add_suffix(button)

    def _on_delete_button_clicked(self, button: Gtk.Button):
        self.emit("removed", self.folder)


class SharedFoldersState(IntEnum):
    UNINITIALIZED = 0
    INITIALIZED = 1


class SharedFoldersWidget(Adw.PreferencesGroup):
    __gtype_name__: str = "SharedFoldersWidget"
    __gsignals__ = {  # pyright: ignore[reportUnannotatedClassAttribute]
        "updated": (GObject.SignalFlags.RUN_FIRST, None, ())
    }

    def __init__(self):
        super().__init__()
        self.state: SharedFoldersState = SharedFoldersState.UNINITIALIZED
        self.set_title(_("Shared Folders"))
        self.listbox: Gtk.ListBox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.listbox.add_css_class("boxed-list")
        self.add(self.listbox)

        self.add_button: Gtk.Button = Gtk.Button()
        self.add_button.set_icon_name("list-add-symbolic")
        self.add_button.add_css_class("flat")
        self.add_button.connect("clicked", self._on_add_button_clicked)

        self.list_store: Gio.ListStore = Gio.ListStore.new(SharedFolder)  # pyright: ignore[reportUnknownMemberType]
        self.list_store.connect("items-changed", self._on_list_updated)

        self.listbox.bind_model(self.list_store, self._create_shared_folder_row)
        self.listbox.append(self.add_button)

        self._legacy_pairs: list[tuple[str, str]] = []
        self._migration_row: Adw.ActionRow | None = None
        self._subprocess: SubprocessManager = SubprocessManager()

        asyncio.create_task(self.load_mounts())

    def _legacy_override_path(self) -> str:
        drop_in_dir = (
            host_config_dir() / "systemd/user" / "waydroid-monitor.service.d"
        )
        return os.path.join(drop_in_dir, "override.conf")

    def _show_error(self, heading: str, body: str) -> None:
        dialog = MessageDialog(
            heading=heading,
            body=body,
            parent=self.get_root(),
        )
        dialog.add_response(Gtk.ResponseType.OK, _("OK"))
        dialog.present()

    def _handle_service_error(self, action_message: str, error: Exception) -> None:
        logger.error(f"{action_message}: {error}")
        if _is_unknown_method_error(error):
            if FLATPAK:
                show_host_install_dialog(self.get_root(), shared_folders=True)
            else:
                self._show_error(
                    _("Mount service update required"),
                    _(
                        "The running waydroid-mount.service is outdated. "
                        "Restart it with 'sudo systemctl restart waydroid-mount.service' and try again."
                    ),
                )
            return
        self._show_error(
            _("Error"),
            f"{action_message}:\n\n{_format_dbus_error(error)}",
        )

    def _on_add_button_clicked(self, button: Gtk.Button):
        asyncio.create_task(self._add_folder())

    async def _add_folder(self):
        if not await require_host_components(self.get_root(), shared_folders=True):
            return
        self.dialog: SharedFolderDialog = SharedFolderDialog(parent=self.get_root())
        self.dialog.connect("saved", self._on_dialog_saved)  # pyright: ignore[reportUnknownMemberType]
        self.dialog.present()

    def _on_dialog_saved(self, dialog: SharedFolderDialog, source: str, target: str):
        asyncio.create_task(self._save_folder(source, target))
        return True

    async def _mount_if_active_user(self, pairs: list[tuple[str, str]]) -> None:
        if not pairs:
            return
        try:
            current_user = str(
                await asyncio.to_thread(_call_mount_service, "GetCurrentUser")
            ).strip()
        except Exception as e:
            logger.debug(f"Could not query current Waydroid user: {e}")
            return
        if not current_user:
            return
        uid = dbus.UInt32(os.getuid())
        gid = dbus.UInt32(os.getgid())
        for source, target in pairs:
            android_uid = _extract_android_user_id(os.path.realpath(target))
            if android_uid != current_user:
                continue
            try:
                result = await asyncio.to_thread(
                    _call_mount_service, "BindMount", source, target, uid, gid
                )
                if int(result["returncode"]) != 0:
                    logger.warning(
                        f"Immediate mount for {source} -> {target} failed: {result['stderr']}"
                    )
            except Exception as e:
                logger.warning(f"Immediate mount for {source} -> {target} failed: {e}")

    async def _save_folder(self, source: str, target: str):
        expanded_source = os.path.expanduser(source)
        expanded_target = os.path.expanduser(target)
        try:
            result = await asyncio.to_thread(
                _call_mount_service,
                "AddMount",
                expanded_source,
                expanded_target,
                timeout=POLKIT_DBUS_TIMEOUT,
            )
        except Exception as e:
            self._handle_service_error(
                _("Failed to add shared folder"),
                e,
            )
            return

        saved_source = str(result.get("source", expanded_source))
        saved_target = str(result.get("target", expanded_target))
        await self._refresh_mounts_from_service()
        await self._mount_if_active_user([(saved_source, saved_target)])

    def _set_list_items(self, pairs: list[tuple[str, str]]) -> None:
        self.list_store.remove_all()
        for source, target in pairs:
            self.list_store.append(SharedFolder(source, target))
        self._on_list_updated(None, 0, 0, 0)

    async def _refresh_mounts_from_service(self) -> list[tuple[str, str]]:
        raw_mounts = await asyncio.to_thread(_call_mount_service, "ListMounts")
        pairs = [(str(source), str(target)) for source, target in raw_mounts]
        self._set_list_items(pairs)
        return pairs

    def _clear_migration_row(self) -> None:
        if self._migration_row is not None:
            self.remove(self._migration_row)
            self._migration_row = None
        self._legacy_pairs = []

    def _show_migration_row(self, legacy_pairs: list[tuple[str, str]]) -> None:
        self._clear_migration_row()
        self._legacy_pairs = legacy_pairs
        row = Adw.ActionRow()
        row.set_title(_("Legacy shared folders found"))
        row.set_subtitle(
            _(
                "Authorize once to migrate {count} existing shared folder(s) to the system mount service."
            ).format(count=len(legacy_pairs))
        )
        button = Gtk.Button(label=_("Migrate"))
        button.add_css_class("suggested-action")
        button.set_valign(Gtk.Align.CENTER)
        button.connect("clicked", self._on_migrate_clicked)
        row.add_suffix(button)
        self._migration_row = row
        self.add(row)

    def _on_migrate_clicked(self, button: Gtk.Button) -> None:
        asyncio.create_task(self._migrate_legacy_folders())

    async def _cleanup_legacy_override_file(self) -> None:
        drop_in_file = Path(self._legacy_override_path())
        if not drop_in_file.exists():
            return
        try:
            content = await asyncio.to_thread(drop_in_file.read_text, encoding="utf-8")
            cleaned = _strip_legacy_override_vars(content)
            if cleaned is None:
                await asyncio.to_thread(drop_in_file.unlink)
            else:
                await asyncio.to_thread(
                    drop_in_file.write_text, cleaned, encoding="utf-8"
                )
        except OSError as e:
            logger.warning(f"Failed to clean up legacy override.conf: {e}")

    async def _migrate_legacy_folders(self) -> None:
        if not self._legacy_pairs:
            return
        if not await require_host_components(self.get_root(), shared_folders=True):
            return

        merged: list[tuple[str, str]] = []
        seen_targets: set[str] = set()
        for i in range(self.list_store.get_n_items()):
            item = self.list_store.get_item(i)
            if isinstance(item, SharedFolder):
                merged.append((item.source, item.target))
                seen_targets.add(os.path.realpath(item.target))
        for source, target in self._legacy_pairs:
            canon_target = os.path.realpath(target)
            if canon_target not in seen_targets:
                merged.append((source, target))
                seen_targets.add(canon_target)

        try:
            result = await asyncio.to_thread(
                _call_mount_service,
                "SetMounts",
                merged,
                timeout=POLKIT_DBUS_TIMEOUT,
            )
            if int(result.get("returncode", 0)) != 0:
                detail = str(result.get("stderr") or "").strip() or _(
                    "Mount service returned exit code {code}."
                ).format(code=int(result["returncode"]))
                raise RuntimeError(detail)
        except Exception as e:
            self._handle_service_error(
                _("Failed to migrate legacy shared folders"),
                e,
            )
            try:
                await self._refresh_mounts_from_service()
            except Exception:
                pass
            return

        migrated_pairs = await self._refresh_mounts_from_service()
        self._clear_migration_row()
        await self._cleanup_legacy_override_file()
        await self._mount_if_active_user(migrated_pairs)

    async def _check_legacy_override(
        self, authorized_pairs: list[tuple[str, str]]
    ) -> None:
        drop_in_file = Path(self._legacy_override_path())
        if not drop_in_file.exists():
            return
        try:
            content = await asyncio.to_thread(drop_in_file.read_text, encoding="utf-8")
        except OSError as e:
            logger.warning(f"Failed to read legacy override.conf: {e}")
            return

        legacy_pairs = _parse_legacy_override_content(content)
        if not legacy_pairs:
            return

        authorized_canon = {
            (os.path.realpath(s), os.path.realpath(t)) for s, t in authorized_pairs
        }
        pending = [
            (s, t)
            for s, t in legacy_pairs
            if (os.path.realpath(s), os.path.realpath(t)) not in authorized_canon
        ]
        if pending:
            self._show_migration_row(pending)

    async def load_mounts(self):
        monitor_service_name = "waydroid-monitor.service"
        mount_service_name = "waydroid-mount.service"
        if not FLATPAK:
            try:
                await self._subprocess.submit(
                    f"systemctl --user list-unit-files {monitor_service_name}"
                ).get()
                await self._subprocess.submit(
                    f"systemctl list-unit-files {mount_service_name}"
                ).get()
            except Exception:
                logger.error(
                    f"Could not find {monitor_service_name} or {mount_service_name}"
                )
                self.hide()
                return

        authorized_pairs: list[tuple[str, str]] = []
        try:
            authorized_pairs = await self._refresh_mounts_from_service()
        except Exception as e:
            logger.warning(f"Failed to query configured mounts: {e}")
            self._on_list_updated(None, 0, 0, 0)
        else:
            await self._check_legacy_override(authorized_pairs)

        self.state = SharedFoldersState.INITIALIZED

    def restart_service(self):
        async def _restart_service():
            if not await require_host_components(self.get_root(), shared_folders=True):
                return
            try:
                await self._subprocess.submit(
                    "systemctl --user daemon-reload", shell=False
                ).get()
                await self._subprocess.submit(
                    "systemctl --user restart waydroid-monitor.service",
                    shell=False,
                ).get()
            except Exception as e:
                logger.error(e)

        asyncio.create_task(_restart_service())

    def _create_shared_folder_row(self, item: SharedFolder) -> SharedFolderRow:
        row = SharedFolderRow(item)
        row.connect("removed", self._on_folder_removed)
        return row

    def _on_folder_removed(self, row: SharedFolderRow, folder: SharedFolder):
        asyncio.create_task(self._remove_folder(folder))

    async def _remove_folder(self, folder: SharedFolder):
        if not await require_host_components(self.get_root(), shared_folders=True):
            return
        try:
            result = await asyncio.to_thread(
                _call_mount_service,
                "RemoveMount",
                folder.source,
                folder.target,
                timeout=POLKIT_DBUS_TIMEOUT,
            )
            if int(result.get("returncode", 0)) != 0:
                detail = str(result.get("stderr") or "").strip() or _(
                    "Mount service returned exit code {code}."
                ).format(code=int(result["returncode"]))
                raise RuntimeError(detail)
        except Exception as e:
            self._handle_service_error(
                _("Failed to remove shared folder {target}").format(
                    target=folder.target
                ),
                e,
            )
            try:
                await self._refresh_mounts_from_service()
            except Exception:
                pass
            return

        for i in range(self.list_store.get_n_items()):
            match self.list_store.get_item(i):
                case SharedFolder() as item if (
                    item.source == folder.source and item.target == folder.target
                ):
                    self.list_store.remove(i)
                    break
                case _:
                    continue

    def _on_list_updated(
        self,
        model: Gio.ListModel | None,
        position: int = 0,
        removed: int = 0,
        added: int = 0,
    ):
        if self.list_store.get_n_items() == 0:
            self.set_description(
                _(
                    "Use the button below to add your first shared folder. "
                    + "For file sharing to work, you need to have "
                    + "<a href='https://bindfs.org/'>bindfs</a> installed."
                )
            )
        else:
            self.set_description(None)
