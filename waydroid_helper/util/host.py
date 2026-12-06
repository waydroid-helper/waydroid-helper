"""Host integration for the self-distributed Flatpak."""

import asyncio
import configparser
import os
import re
import shlex
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

FLATPAK = Path("/.flatpak-info").is_file()
APP_ID = "com.jaoushingan.WaydroidHelper"
APPIMAGE_DIR = os.environ.get("WAYDROID_HELPER_APPDIR")
_SYSTEM_PATH = "/usr/bin:/bin"
_INTERPRETER_ENV = ("LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONPATH", "PYTHONHOME")
REQUIRED_MOUNT_METHODS = frozenset(
    {
        "ListMounts",
        "AddMount",
        "RemoveMount",
        "SetMounts",
        "BindMount",
        "Unmount",
        "GetCurrentUser",
        "GetVersion",
    }
)


class MissingHostComponents(Exception):
    pass


def app_version() -> str:
    env_version = os.environ.get("WAYDROID_HELPER_VERSION", "").strip()
    if env_version and not env_version.startswith("@"):
        return env_version
    try:
        from waydroid_helper.build_features import VERSION

        version = str(VERSION).strip()
        if version and not version.startswith("@"):
            return version
    except Exception:
        pass
    return ""


def _version_key(version: str) -> tuple[tuple[int, ...], int, str] | None:
    text = version.strip()
    if not text or text.startswith("@"):
        return None
    match = re.match(r"^(\d+(?:\.\d+)*)(?:[-+.]?(.*))?$", text)
    if not match:
        return None
    nums = [int(part) for part in match.group(1).split(".")]
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()
    suffix = (match.group(2) or "").strip()
    return tuple(nums), 1 if not suffix else 0, suffix


def _version_meets(found: str, required: str) -> bool:
    found_key = _version_key(found)
    if found_key is None:
        return False
    required_key = _version_key(required)
    if required_key is None:
        return True
    return found_key >= required_key


def _has_required_mount_methods(introspection_xml: str) -> bool:
    try:
        root = ET.fromstring(introspection_xml)
    except ET.ParseError:
        return False
    for iface in root.findall("interface"):
        if iface.attrib.get("name") == "id.waydro.Mount":
            methods = {m.attrib.get("name") for m in iface.findall("method")}
            return REQUIRED_MOUNT_METHODS.issubset(methods)
    return False


def _probe_mount_service(required_version: str) -> bool:
    import dbus

    bus = dbus.SystemBus(private=True)
    try:
        obj = bus.get_object("id.waydro.Mount", "/org/waydro/Mount")
        introspect = dbus.Interface(obj, "org.freedesktop.DBus.Introspectable")
        xml_data = str(introspect.Introspect(timeout=10))
        if not _has_required_mount_methods(xml_data):
            return False
        mount = dbus.Interface(obj, "id.waydro.Mount")
        return _version_meets(str(mount.GetVersion(timeout=10)), required_version)
    except dbus.DBusException:
        return False
    finally:
        bus.close()


async def check_host_components(*, shared_folders=False, seccomp_choice=False):
    if not FLATPAK:
        return
    required_version = app_version()
    policy = "/usr/share/polkit-1/actions/com.jaoushingan.WaydroidHelper.policy"
    if shared_folders:
        probe = (
            f"grep -q 'com.jaoushingan.WaydroidHelper.mount' {policy} && "
            "test -r /usr/share/dbus-1/system-services/id.waydro.Mount.service && "
            "systemctl --user cat waydroid-monitor.service >/dev/null 2>&1 && "
            "systemctl --user is-enabled waydroid-monitor.service >/dev/null 2>&1 && "
            "systemctl cat waydroid-mount.service >/dev/null 2>&1"
        )
    else:
        # Some 0.3.0 host packages accept the transaction but ignore its restore
        # field. Verify the capability before the UI relies on the user's choice.
        choice_probe = ""
        if seccomp_choice:
            choice_probe = "/usr/bin/waydroid-cli --supports-seccomp-restore-choice >/dev/null 2>&1 && "
        probe = (
            f"grep -q 'com.jaoushingan.WaydroidHelper.cli' {policy} && "
            "test -x /usr/bin/waydroid-cli && "
            f"{choice_probe}"
            'v=$(/usr/bin/waydroid-cli --version 2>/dev/null) && '
            'printf "%s\\n" "$v"'
        )
    proc = await asyncio.create_subprocess_exec(
        *host_command("sh", "-c", f"test -r {policy} && {probe} || echo missing"),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    if proc.returncode:
        raise RuntimeError(err.decode(errors="replace").strip())
    output = out.decode(errors="replace").strip()
    if output == "missing":
        raise MissingHostComponents()
    if shared_folders:
        if not await asyncio.to_thread(_probe_mount_service, required_version):
            raise MissingHostComponents()
    elif not _version_meets(output, required_version):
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
    from gi.repository import GLib

    # Android data and extension installation receipts describe the same
    # host instance across packaging formats. Flatpak preserves a relocated
    # host XDG directory in HOST_XDG_DATA_HOME while isolating its own cache.
    if FLATPAK:
        return Path(os.environ.get("HOST_XDG_DATA_HOME") or Path.home() / ".local/share")
    if APPIMAGE_DIR:
        env = host_environment()
        home = Path(env["HOME"]) if env.get("HOME") else Path.home()
        return Path(env.get("XDG_DATA_HOME") or home / ".local/share")
    return Path(GLib.get_user_data_dir())


def host_config_dir() -> Path:
    from gi.repository import GLib

    if FLATPAK:
        return Path(os.environ.get("HOST_XDG_CONFIG_HOME") or Path.home() / ".config")
    if APPIMAGE_DIR:
        env = host_environment()
        home = Path(env["HOME"]) if env.get("HOME") else Path.home()
        return Path(env.get("XDG_CONFIG_HOME") or home / ".config")
    return Path(GLib.get_user_config_dir())


def system_command(argv: list[str], env: dict[str, str] | None = None) -> list[str]:
    if not FLATPAK:
        return argv
    cli = os.environ.get("WAYDROID_CLI_PATH")
    if argv[:2] == ["pkexec", cli]:
        # The authenticated executable must be the administrator-installed
        # helper, even for a user-installed or locally overridden Flatpak.
        return host_command("pkexec", "/usr/bin/waydroid-cli", *argv[2:], env=env)
    if argv[0] in ("waydroid", "systemctl"):
        return host_command(*argv, env=env)
    if argv[0] == cli and argv[1:2] == ["get_gpu_info"]:
        return host_command("/bin/bash", host_app_file(argv[0]), *argv[1:], env=env)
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
