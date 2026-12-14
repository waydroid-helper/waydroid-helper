"""Shared D-Bus contract and Android media paths for the GUI and host services."""

import os
from pathlib import PurePosixPath

MOUNT_BUS_NAME = "id.waydro.Mount"
MOUNT_OBJECT_PATH = "/org/waydro/Mount"
MOUNT_INTERFACE_NAME = "id.waydro.Mount"


def mount_interface(bus, **options):
    import dbus

    obj = bus.get_object(MOUNT_BUS_NAME, MOUNT_OBJECT_PATH, **options)
    return dbus.Interface(obj, MOUNT_INTERFACE_NAME)


def call_mount_service(method_name: str, *args, timeout: float = 25.0, introspect: bool = True):
    """Use a private connection for each call dispatched to a worker thread."""
    import dbus

    bus = dbus.SystemBus(private=True)
    try:
        interface = mount_interface(bus, introspect=introspect)
        return getattr(interface, method_name)(*args, timeout=timeout)
    finally:
        bus.close()


def extract_waydroid_media_parts(
    target: str,
) -> tuple[str, str, tuple[str, ...]] | None:
    """Return (xdg_data_dir, android_uid, relative_parts) for a Waydroid media target."""
    if not target or "\0" in target or not target.startswith("/"):
        return None
    parts = PurePosixPath(target).parts
    # Minimum structure: ('/', '<dir>', ..., 'waydroid', 'data', 'media', '<uid>', '<subdir>')
    for idx in range(2, len(parts) - 4):
        if parts[idx : idx + 3] == ("waydroid", "data", "media"):
            android_uid = parts[idx + 3]
            rel_parts = parts[idx + 4 :]
            if (
                android_uid.isascii()
                and android_uid.isdigit()
                and rel_parts
                and all(p not in ("", ".", "..") for p in rel_parts)
            ):
                prefix_dir = str(PurePosixPath(*parts[:idx]))
                return prefix_dir, android_uid, rel_parts
    return None


def extract_android_user_id(path: str) -> str | None:
    # UI and monitor inputs may be relative. Only normalize for these callers.
    # The mount service must check the original absolute path independently.
    if not path or "\0" in path:
        return None
    parts = extract_waydroid_media_parts(os.path.abspath(path))
    return parts[1] if parts else None
