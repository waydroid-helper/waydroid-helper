import shlex
from gettext import gettext as _

from gi.repository import Gtk

from waydroid_helper.compat_widget import MessageDialog
from waydroid_helper.util.host import MissingHostComponents, check_host_components, host_app_file


def build_host_install_commands(archive: str) -> list[str]:
    return [
        f"sudo tar -xzf {shlex.quote(archive)} -C /",
        "sudo systemctl daemon-reload",
        "sudo systemctl try-restart waydroid-mount.service",
        "systemctl --user daemon-reload",
        "systemctl --user enable waydroid-monitor.service",
        "systemctl --user restart waydroid-monitor.service",
    ]


def show_host_install_dialog(parent, *, shared_folders=False):
    body = (
        _("Shared folders need the host mount and monitor services, and bindfs.")
        if shared_folders else _("This action needs the Waydroid Helper CLI on the host.")
    )
    dialog = MessageDialog(
        heading=_("Host components required"),
        body=body + "\n\n" + _(
            "Install waydroid-helper-host.tar.gz from this Flatpak, then try again. "
            "You can copy the commands to run in a host terminal. "
            "If your distribution manages Waydroid Helper, use its package manager."
        ),
        parent=parent,
    )
    dialog.add_response(Gtk.ResponseType.CLOSE, _("Close"))
    dialog.add_response(Gtk.ResponseType.APPLY, _("Copy Install Commands"))

    def on_response(_dialog, response):
        if response not in (Gtk.ResponseType.APPLY, Gtk.ResponseType.APPLY.value_nick):
            return
        archive = host_app_file("/app/share/waydroid-helper/waydroid-helper-host.tar.gz")
        commands = build_host_install_commands(archive)
        parent.get_clipboard().set(" &&\n".join(commands))

    dialog.connect("response", on_response)
    dialog.present()


async def require_host_components(parent, *, shared_folders=False):
    try:
        await check_host_components(shared_folders=shared_folders)
        return True
    except MissingHostComponents:
        show_host_install_dialog(parent, shared_folders=shared_folders)
    except (OSError, RuntimeError) as error:
        dialog = MessageDialog(
            heading=_("Could not check host components"), body=str(error), parent=parent
        )
        dialog.add_response(Gtk.ResponseType.CLOSE, _("Close"))
        dialog.present()
    return False
