"""Confirmation dialogs shared by extension operation entry points."""

from __future__ import annotations

import asyncio
from gettext import gettext as _

from gi.repository import Gtk

from waydroid_helper.compat_widget import MessageDialog
from waydroid_helper.extensions.manager import ExtensionManager
from waydroid_helper.host_integration import show_host_install_dialog
from waydroid_helper.util import logger
from waydroid_helper.util.host import MissingHostComponents


async def confirm_operation(
    parent: Gtk.Window | None,
    heading: str,
    body: str,
    confirm_label: str,
    *,
    destructive: bool,
    release_candidates: tuple[str, ...],
) -> tuple[str, ...] | None:
    if release_candidates:
        question = _(
            "After this operation, no installed extension will need these system calls. "
            "Keep allowing them in Waydroid or restore their previous seccomp restrictions?"
        )
        body += "\n\n" + question + "\n" + ", ".join(release_candidates)

    dialog = MessageDialog(heading=heading, body=body, parent=parent)
    dialog.add_response(Gtk.ResponseType.CANCEL, _("Cancel"))
    if release_candidates:
        dialog.add_response(Gtk.ResponseType.OK, _("Keep Allowed"))
        dialog.add_response(Gtk.ResponseType.APPLY, _("Restore Restrictions"))
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
    else:
        dialog.add_response(Gtk.ResponseType.OK, confirm_label)
        dialog.set_response_appearance(
            Gtk.ResponseType.OK,
            "destructive-action" if destructive else "suggested-action",
        )
        dialog.set_default_response(
            Gtk.ResponseType.CANCEL if destructive else Gtk.ResponseType.OK
        )

    future: asyncio.Future[tuple[str, ...] | None] = asyncio.get_running_loop().create_future()

    def on_response(_dialog: MessageDialog, response: Gtk.ResponseType | str) -> None:
        # GTK sends numeric response IDs; Libadwaita sends their nicknames.
        # Pass only the names shown in this dialog so that later changes to the
        # installation plan cannot implicitly authorize restoring other rules.
        if response in (Gtk.ResponseType.OK, Gtk.ResponseType.OK.value_nick):
            choice = ()
        elif release_candidates and response in (
            Gtk.ResponseType.APPLY, Gtk.ResponseType.APPLY.value_nick
        ):
            choice = release_candidates
        else:
            choice = None
        if not future.done():
            future.set_result(choice)

    dialog.connect("response", on_response)
    dialog.present()
    return await future


def show_error(parent: Gtk.Window | None, heading: str, message: str) -> None:
    dialog = MessageDialog(heading=heading, body=message, parent=parent)
    dialog.add_response(Gtk.ResponseType.OK, _("OK"))
    dialog.present()


async def confirm_and_uninstall(
    parent: Gtk.Window | None, manager: ExtensionManager, extension_id: str,
    *, message: str = "", config_changes: dict[str, str] | None = None,
) -> None:
    if manager.is_busy() or manager.get_installed(extension_id) is None:
        return
    try:
        plan = manager.plan_uninstall(extension_id)
        assert plan.existing_installed is not None
        name = plan.extension.name
        body = _("Do you want to uninstall {0} ({1})?").format(
            name, plan.existing_installed.version
        )
        if message:
            body += "\n\n" + message
        user_units = plan.existing_installed.hooks.systemd_user.paths
        if user_units:
            body += (
                "\n\n" + _("Uninstallation stops and unregisters the systemd user units below.")
                + "\n" + "\n".join(user_units)
            )
        restore = await confirm_operation(
            parent,
            _("Uninstall {0}").format(name),
            body,
            _("Uninstall"),
            destructive=True,
            release_candidates=manager.seccomp_release_candidates(plan),
        )
        if restore is not None:
            await manager.uninstall_extension(
                extension_id, restore_seccomp=restore, config_changes=config_changes
            )
    except MissingHostComponents:
        show_host_install_dialog(parent)
    except Exception as exc:
        logger.error(f"Uninstall failed for {extension_id}: {exc}")
        show_error(parent, _("Uninstallation Failed"), str(exc))
