"""GTK4 / Libadwaita UI components for the v2 extension manager."""

import gi

gi.require_versions({"Gtk": "4.0", "Adw": "1"})

from waydroid_helper.extensions.ui.browse_view import BrowseView
from waydroid_helper.extensions.ui.detail_page import ExtensionDetailPage
from waydroid_helper.extensions.ui.extension_row import ExtensionRow
from waydroid_helper.extensions.ui.extensions_page import ExtensionsPage
from waydroid_helper.extensions.ui.installed_view import InstalledView

__all__ = [
    "BrowseView",
    "ExtensionDetailPage",
    "ExtensionRow",
    "ExtensionsPage",
    "InstalledView",
]
