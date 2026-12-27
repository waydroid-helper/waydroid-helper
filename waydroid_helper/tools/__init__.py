from typing import TYPE_CHECKING

from .monitor_service import start as start_monitor
from .mount_service import start as start_mount

if TYPE_CHECKING:
    from waydroid_helper.extensions import ExtensionManager, ExtensionManagerState

    PackageManager = ExtensionManager


def __getattr__(name: str):
    # Importing the extension manager starts the GUI log listener, which
    # would keep the monitor alive after its GLib main loop exits.
    if name in ("ExtensionManager", "PackageManager"):
        from waydroid_helper.extensions import ExtensionManager

        return ExtensionManager
    if name == "ExtensionManagerState":
        from waydroid_helper.extensions import ExtensionManagerState

        return ExtensionManagerState
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ExtensionManager",
    "ExtensionManagerState",
    "PackageManager",
    "start_monitor",
    "start_mount",
]
