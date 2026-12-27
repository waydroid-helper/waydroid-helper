"""GLib compatibility for the host services and the application."""

import gi

try:
    gi.require_version("GLibUnix", "2.0")
    from gi.repository.GLibUnix import signal_add as unix_signal_add
except (ValueError, ImportError):
    # Before GLib 2.88, GLibUnix may be absent or lack signal_add.
    from gi.repository.GLib import unix_signal_add

__all__ = ["unix_signal_add"]
