"""Host integration for the self-distributed Flatpak."""

import asyncio
import configparser
import os
from pathlib import Path

FLATPAK = Path("/.flatpak-info").is_file()
APP_ID = "com.jaoushingan.WaydroidHelper"


class MissingHostComponents(Exception):
    pass


async def check_host_components(*, shared_folders=False):
    if not FLATPAK:
        return
    if shared_folders:
        probe = (
            "test -r /usr/share/dbus-1/system-services/id.waydro.Mount.service && "
            "systemctl --user cat waydroid-monitor.service >/dev/null && "
            "systemctl cat waydroid-mount.service >/dev/null"
        )
    else:
        probe = "test -x /usr/bin/waydroid-cli"
    policy = "/usr/share/polkit-1/actions/com.jaoushingan.WaydroidHelper.policy"
    proc = await asyncio.create_subprocess_exec(
        *host_command("sh", "-c", f"test -r {policy} && {probe} || echo missing"),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    if proc.returncode:
        raise RuntimeError(err.decode(errors="replace").strip())
    if out.strip() == b"missing":
        raise MissingHostComponents()


def host_command(*argv: str, env: dict[str, str] | None = None) -> list[str]:
    """Run with the host login environment, forwarding only explicit overrides.

    In particular, the sandbox's WAYLAND_DISPLAY may be a remapped name.
    Only the embedded session should override it with its shared Casilda socket.
    flatpak-spawn forwards standard streams (including the transaction's
    interactive acknowledgements) and terminates the child on disconnect.
    """
    if not FLATPAK:
        return list(argv)
    overrides = [f"--env={key}={value}" for key, value in (env or {}).items()]
    return ["flatpak-spawn", "--host", "--watch-bus", *overrides, "--", *argv]


def host_app_file(path: str) -> str:
    """Locate a read-only application resource for an unprivileged host process.

    Read the deployment bound to this instance. Resolving the currently active
    deployment instead can select different files if an update occurs mid-run.
    """
    if not FLATPAK:
        return path
    relative = Path(path).relative_to("/app")
    info = configparser.ConfigParser(interpolation=None)
    info.read("/.flatpak-info")
    return str(Path(info["Instance"]["app-path"]) / relative)


def host_selection(path: str) -> str:
    """Persist the host path when a file picker returns a document portal URI."""
    if FLATPAK and Path(path).is_relative_to(Path(os.environ["XDG_RUNTIME_DIR"]) / "doc"):
        # The portal exposes this attribute on authorized documents. The
        # host monitor can use the original directory even after GTK exits.
        try:
            return os.fsdecode(os.getxattr(path, "user.document-portal.host-path")).rstrip("\0")
        except OSError:
            # Older portals export the document using a persistent FUSE path.
            pass
    return path


def display_directory() -> Path:
    from gi.repository import GLib

    runtime = Path(GLib.get_user_runtime_dir())
    return runtime / "app" / APP_ID if FLATPAK else runtime


def host_data_dir() -> Path:
    from gi.repository import GLib

    # Android data and extension installation receipts describe the same
    # host instance across packaging formats. Flatpak preserves a relocated
    # host XDG directory in HOST_XDG_DATA_HOME while isolating its own cache.
    if FLATPAK:
        return Path(os.environ.get("HOST_XDG_DATA_HOME") or Path.home() / ".local/share")
    return Path(GLib.get_user_data_dir())


def host_config_dir() -> Path:
    from gi.repository import GLib

    if FLATPAK:
        return Path(os.environ.get("HOST_XDG_CONFIG_HOME") or Path.home() / ".config")
    return Path(GLib.get_user_config_dir())


def system_command(argv: list[str]) -> list[str]:
    if not FLATPAK:
        return argv
    cli = os.environ.get("WAYDROID_CLI_PATH")
    if argv[:2] == ["pkexec", cli]:
        # The authenticated executable must be the administrator-installed
        # helper, even for a user-installed or locally overridden Flatpak.
        return host_command("pkexec", "/usr/bin/waydroid-cli", *argv[2:])
    if argv[0] in ("waydroid", "systemctl"):
        return host_command(*argv)
    if argv[0] == cli and argv[1:2] == ["get_gpu_info"]:
        return host_command("/bin/bash", host_app_file(argv[0]), *argv[1:])
    return argv
