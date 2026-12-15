"""Host integration for the self-distributed Flatpak."""

import asyncio
import configparser
import json
import os
import shlex
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .mount import call_mount_service
from .version import app_version, version_meets

FLATPAK = Path("/.flatpak-info").is_file()
APP_ID = "com.jaoushingan.WaydroidHelper"
APPIMAGE_DIR = os.environ.get("WAYDROID_HELPER_APPDIR")
_SYSTEM_PATH = "/usr/bin:/bin"
_INTERPRETER_ENV = ("LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONPATH", "PYTHONHOME")


class MissingHostComponents(Exception):
    pass


def cli_path() -> str:
    return os.environ.get("WAYDROID_CLI_PATH", "waydroid-cli")


def privileged_command(action: str, *args: str) -> list[str]:
    """Build argv before system_command selects the trusted host CLI in Flatpak."""
    return ["pkexec", cli_path(), action, *args]


def package_data_dir(*, fallback: Path | None = None) -> Path:
    return Path(os.getenv("PKGDATADIR") or fallback or Path("/usr/share") / project_name())


def project_name() -> str:
    return os.getenv("PROJECT_NAME", "waydroid-helper")


def app_cache_dir() -> Path:
    """Keep scratch files inside the app's writable environment in all packages."""
    from gi.repository import GLib

    return Path(os.getenv("XDG_CACHE_HOME") or GLib.get_user_cache_dir()) / project_name()


@contextmanager
def privileged_transaction(
    steps: list[dict[str, Any]], checkpoints: dict[int, str] | None = None, *, cache_dir: Path | None = None,
) -> Iterator[list[str]]:
    """Keep the transaction plan available until the host worker exits."""
    directory = cache_dir or app_cache_dir()
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", dir=directory) as plan:
        json.dump({"steps": steps, "checkpoints": checkpoints or {}}, plan)
        plan.flush()
        yield privileged_command("run_tx", plan.name)


def _probe_mount_service(required_version: str) -> bool:
    import dbus

    try:
        version = call_mount_service("GetVersion", timeout=10, introspect=False)
    except dbus.DBusException:
        return False
    return version_meets(str(version), required_version)


async def check_host_components(*, shared_folders=False):
    if not FLATPAK:
        return
    required_version = app_version()
    policy = "/usr/share/polkit-1/actions/com.jaoushingan.WaydroidHelper.policy"
    if shared_folders:
        probe = "systemctl --user is-enabled waydroid-monitor.service >/dev/null 2>&1"
    else:
        probe = 'v=$(/usr/bin/waydroid-cli --version 2>/dev/null) && printf "%s\\n" "$v"'
    from .subprocess_manager import SubprocessManager

    code, out, err = await SubprocessManager().run_bytes(
        host_command("sh", "-c", f"test -r {policy} && {probe} || echo missing"),
        system_path=False,
    )
    if code:
        raise RuntimeError(err.decode(errors="replace").strip())
    output = out.decode(errors="replace").strip()
    if output == "missing":
        raise MissingHostComponents()
    if shared_folders:
        if not await asyncio.to_thread(_probe_mount_service, required_version):
            raise MissingHostComponents()
    elif not version_meets(output, required_version):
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


def host_environment(
    overrides: dict[str, str] | None = None, *, system_path: bool = False
) -> dict[str, str]:
    """Environment for local host commands and the flatpak-spawn client."""
    env = os.environ.copy()
    if APPIMAGE_DIR:
        if "HOSTPATH" in env:
            env["PATH"] = env["HOSTPATH"]
        for key in ("HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
            host_key = f"HOST_{key}"
            if host_key in env:
                env[key] = env[host_key]
        portable_config = env.get("REAL_HOME") or env.get("REAL_XDG_CONFIG_HOME")
        if portable_config and env.get("GSETTINGS_BACKEND") == "keyfile":
            env.pop("GSETTINGS_BACKEND")

        app_prefix = f"{APPIMAGE_DIR}/"
        for key, value in list(env.items()):
            if key in ("PATH", "XDG_DATA_DIRS", "XDG_CONFIG_DIRS"):
                env[key] = os.pathsep.join(
                    entry for entry in value.split(os.pathsep)
                    if entry != APPIMAGE_DIR and not entry.startswith(app_prefix)
                )
            elif (
                key.startswith(("APPIMAGE_", "SHARUN_", "CROSS_LIBC_", "HOST_XDG_", "REAL_XDG_"))
                or key in (
                    "APPDIR", "APPIMAGE", "APPOFFSET", "ARGV0", "OWD", "URUNTIME",
                    "URUNTIME_DIR", "HOSTPATH", "HOST_HOME", "HOST_KERNEL_VERSION",
                    "REAL_HOME", "PATH_MAPPING",
                )
                or APPIMAGE_DIR in value
            ):
                del env[key]

    if system_path:
        path = f"{_SYSTEM_PATH}{os.pathsep}{env.get('PATH', '')}"
        env["PATH"] = os.pathsep.join(dict.fromkeys(filter(None, path.split(os.pathsep))))
        for key in _INTERPRETER_ENV:
            env.pop(key, None)
    env.update(overrides or {})
    return env


def adb_environment(overrides: dict[str, str] | None = None) -> dict[str, str]:
    if FLATPAK:
        return {**os.environ, **(overrides or {})}
    env = host_environment(overrides, system_path=True)
    if APPIMAGE_DIR and not shutil.which("adb", path=env["PATH"]):
        env["PATH"] += os.pathsep + str(Path(APPIMAGE_DIR) / "bin")
    return env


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
    # Android data and extension installation receipts describe the same
    # host instance across packaging formats.
    if FLATPAK or APPIMAGE_DIR:
        return Path(
            os.environ.get("HOST_XDG_DATA_HOME")
            or Path(os.environ.get("HOST_HOME") or Path.home()) / ".local/share"
        )

    from gi.repository import GLib

    return Path(GLib.get_user_data_dir())


def app_data_dir() -> Path:
    return host_data_dir() / project_name()


def waydroid_data_dir() -> Path:
    return host_data_dir() / "waydroid/data"


def android_media_dir(user: str) -> Path:
    return waydroid_data_dir() / "media" / user


def app_config_dir() -> Path:
    return host_config_dir() / project_name()


def host_config_dir() -> Path:
    if FLATPAK or APPIMAGE_DIR:
        return Path(
            os.environ.get("HOST_XDG_CONFIG_HOME")
            or Path(os.environ.get("HOST_HOME") or Path.home()) / ".config"
        )

    from gi.repository import GLib

    return Path(GLib.get_user_config_dir())


def system_command(argv: list[str], env: dict[str, str] | None = None) -> list[str]:
    if not FLATPAK:
        return argv
    if argv[:2] == ["pkexec", cli_path()]:
        # The authenticated executable must be the administrator-installed
        # helper, even for a user-installed or locally overridden Flatpak.
        return host_command("pkexec", "/usr/bin/waydroid-cli", *argv[2:], env=env)
    if argv[0] in ("waydroid", "systemctl"):
        return host_command(*argv, env=env)
    return argv


def build_script_command(
    executable_path: str,
    custom_command: str | None = None,
    *,
    flatpak: bool | None = None,
) -> str:
    """Build a shell command to execute a bundled or custom script.

    Under Flatpak, flatpak-spawn --host forwards the VTE PTY fds without
    assigning a controlling terminal, causing /dev/tty to return ENXIO and
    breaking sudo password prompts. Allocate a host PTY via util-linux `script`
    when available.
    """
    use_flatpak = FLATPAK if flatpak is None else flatpak
    if not use_flatpak:
        if custom_command:
            return custom_command
        return shlex.join(["/bin/bash", executable_path])

    host_cmd = custom_command or shlex.join(["/bin/bash", host_app_file(executable_path)])
    wrapper = (
        'if command -v script >/dev/null 2>&1; then '
        'exec script -qefc "$1" /dev/null; '
        'else exec /bin/bash -c "$1"; fi'
    )
    return shlex.join(
        host_command("/bin/sh", "-c", wrapper, "waydroid-script", host_cmd)
    )
