# pyright: reportAny=false
# pyright: reportAttributeAccessIssue=false,reportUnknownArgumentType=false,reportUnknownMemberType=false

"""
Clean Model Layer for Waydroid Helper

This module implements a clean separation between data models and business logic,
eliminating the complex signal management issues in the original implementation.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

import enum
from typing import Any
from functools import partial
from gettext import gettext as _

from gi.repository import GObject

from waydroid_helper.util import logger


class ModelState(enum.IntEnum):
    """State of a model component"""
    UNINITIALIZED = 1
    LOADING = 2
    READY = 3
    ERROR = 4


class SessionState(enum.IntEnum):
    """Waydroid session state"""
    LOADING = 0x01
    UNINITIALIZED = 0x02
    STOPPED = 0x04
    RUNNING = 0x08
    CONNECTED = 0x10


class PropertyCategory (enum.IntEnum):
    """Type of a property"""
    PRIVILEGED = 1
    PERSIST = 2
    WAYDROID = 3

def _str_to_bool(s: str) -> bool:
    """Convert string to boolean"""
    s = s.strip().lower()
    return s in ("true", "1", "yes", "on")

def _bool_to_str(b: bool, flag: int = 0) -> str:
    """Convert boolean to string with different formats"""
    if flag == 0:
        return "True" if b else "False"
    elif flag == 1:
        return "true" if b else "false"
    elif flag == 2:
        return "1" if b else "0"
    return str(b)

class CategorizedProperty(GObject.Property):
    """A GObject property with the conversion rules for its storage backend."""

    def __init__(self, *, category: PropertyCategory, transform_in=None, transform_out=str, **kwargs):
        super().__init__(**kwargs)
        self.category = category
        self.transform_in = transform_in or (lambda value: value)
        self.transform_out = transform_out


class PropertyModel(GObject.Object):
    """
    Clean property model that holds property state without circular dependencies.
    
    This model:
    - Holds the current state of all properties
    - Emits signals when properties change
    - Validates property changes
    - Has no knowledge of UI or SDK layers
    """
    
    state = GObject.Property(type=object)  # For persist props
    privileged_state = GObject.Property(type=object)  # For privileged props
    waydroid_state = GObject.Property(type=object)  # For waydroid config props
    boot_completed = GObject.Property(type=bool, default=False)
    multi_windows = CategorizedProperty(
        type=bool,
        default=False,
        nick="persist.waydroid.multi_windows",
        # blurb=_("Enable window integration with the desktop"),
        category=PropertyCategory.PERSIST,
        transform_in=_str_to_bool,
        transform_out=partial(_bool_to_str, flag=1),
   )
    cursor_on_subsurface = CategorizedProperty(
        type=bool,
        default=False,
        nick="persist.waydroid.cursor_on_subsurface",
        # blurb=_("Workaround for showing the cursor in multi_windows mode on some compositors"),
        category=PropertyCategory.PERSIST,
        transform_in=_str_to_bool,
        transform_out=partial(_bool_to_str, flag=1),
    )
    invert_colors = CategorizedProperty(
        type=bool,
        default=False,
        nick="persist.waydroid.invert_colors",
        # blurb=_("Swaps the color space from RGBA to BGRA"),
        category=PropertyCategory.PERSIST,
        transform_in=_str_to_bool,
        transform_out=partial(_bool_to_str, flag=1),
    )
    suspend = CategorizedProperty(
        type=bool,
        default=False,
        nick="persist.waydroid.suspend",
        # blurb=_("Let the Waydroid container sleep when no apps are active"),
        category=PropertyCategory.PERSIST,
        transform_in=_str_to_bool,
        transform_out=partial(_bool_to_str, flag=1),
    )
    uevent = CategorizedProperty(
        type=bool,
        default=False,
        nick="persist.waydroid.uevent",
        # blurb=_("Allow android direct access to hotplugged devices"),
        category=PropertyCategory.PERSIST,
        transform_in=_str_to_bool,
        transform_out=partial(_bool_to_str, flag=1),
    )
    fake_touch = CategorizedProperty(
        type=str,
        default="",
        nick="persist.waydroid.fake_touch",
        # blurb=_("Interpret mouse inputs as touch inputs"),
        category=PropertyCategory.PERSIST,
    )
    
    fake_wifi = CategorizedProperty(
        type=str,
        default="",
        nick="persist.waydroid.fake_wifi",
        # blurb=_("Make the Apps appear as if connected to WiFi"),
        category=PropertyCategory.PERSIST,
    )

    height_padding = CategorizedProperty(
        type=str,
        default="",
        nick="persist.waydroid.height_padding",
        # blurb=_("Adjust height padding"),
        category=PropertyCategory.PERSIST,
    )
    
    width_padding = CategorizedProperty(
        type=str,
        default="",
        nick="persist.waydroid.width_padding",
        # blurb=_("Adjust width padding"),
        category=PropertyCategory.PERSIST,
    )
    
    height = CategorizedProperty(
        type=str,
        default="",
        nick="persist.waydroid.height",
        # blurb=_("Used for user to override desired resolution"),
        category=PropertyCategory.PERSIST,
    )
    
    width = CategorizedProperty(
        type=str,
        default="",
        nick="persist.waydroid.width",
        # blurb=_("Used for user to override desired resolution"),
        category=PropertyCategory.PERSIST,
    )

    qemu_hw_mainkeys = CategorizedProperty(
        type=bool,
        default=False,
        nick="qemu.hw.mainkeys",
        # blurb=_("Hide navbar"),
        category=PropertyCategory.PRIVILEGED,
        transform_in=_str_to_bool,
        transform_out=partial(_bool_to_str, flag=2),
    )

    ro_product_brand = CategorizedProperty(
        type=str,
        default="",
        nick="ro.product.brand",
        # blurb=_("Brand of the product"),
        category=PropertyCategory.PRIVILEGED,
    )

    ro_product_manufacturer = CategorizedProperty(
        type=str,
        default="",
        nick="ro.product.manufacturer",
        # blurb=_("Manufacturer of the product"),
        category=PropertyCategory.PRIVILEGED,
    )
    
    ro_product_model = CategorizedProperty(
        type=str,
        default="",
        nick="ro.product.model",
        # blurb=_("Model of the product"),
        category=PropertyCategory.PRIVILEGED,
    )
    
    ro_product_device = CategorizedProperty(
        type=str,
        default="",
        nick="ro.product.device",
        # blurb=_("Device of the product"),
        category=PropertyCategory.PRIVILEGED,
    )

    mount_overlays = CategorizedProperty(
        type=bool,
        default=True,
        nick="mount_overlays",
        # blurb=_("Enable overlay mounting"),
        category=PropertyCategory.WAYDROID,
        transform_in=_str_to_bool,
        transform_out=partial(_bool_to_str, flag=0),
    )
    
    auto_adb = CategorizedProperty(
        type=bool,
        default=False,
        nick="auto_adb",
        # blurb=_("Enable automatic ADB connection"),
        category=PropertyCategory.WAYDROID,
        transform_in=_str_to_bool,
        transform_out=partial(_bool_to_str, flag=0),
    )

    images_path = CategorizedProperty(
        type=str,
        default="/var/lib/waydroid/images",
        nick="images_path",
        # blurb=_("Path to Waydroid images"),
        category=PropertyCategory.WAYDROID,
    )

    gpu = CategorizedProperty(
        type=str,
        default="",
        nick="drm_device",
        # blurb=_("Choose which GPU should be used by Waydroid"),
        category=PropertyCategory.WAYDROID,
    )

    # GTK exposes canonical hyphenated names while Python callers also use
    # underscores. Index the declared descriptors once, keeping GTK's property
    # order when enumerating the settings in a category.
    _definitions = {
        name: prop for name, prop in locals().items() if isinstance(prop, CategorizedProperty)
    }

    def __init__(self):
        super().__init__()
        self.set_property("state", ModelState.UNINITIALIZED)
        self.set_property("privileged-state", ModelState.UNINITIALIZED)
        self.set_property("waydroid-state", ModelState.UNINITIALIZED)

    def _definition(self, name: str) -> CategorizedProperty | None:
        return self._definitions.get(name.replace("-", "_"))

    def get_property_raw_value(self, name: str) -> Any:
        definition = self._definition(name)
        if definition is None:
            logger.warning("Unknown property: %s", name)
            return None
        return definition.transform_out(self.get_property(name))

    def set_property_raw_value(self, name: str, raw_value: str) -> bool:
        definition = self._definition(name)
        if definition is None:
            logger.warning("Unknown property: %s", name)
            return False
        self.set_property(name, definition.transform_in(raw_value))
        return True

    def properties_in(self, category: PropertyCategory):
        return [
            prop for prop in self.list_properties()
            if (definition := self._definition(prop.name)) and definition.category == category
        ]

    def get_persist_properties(self):
        return self.properties_in(PropertyCategory.PERSIST)

    def get_privileged_properties(self):
        return self.properties_in(PropertyCategory.PRIVILEGED)

    def get_waydroid_properties(self):
        return self.properties_in(PropertyCategory.WAYDROID)

    def reset_to_defaults(self, category: PropertyCategory):
        for prop in self.properties_in(category):
            self.set_property(prop.name, prop.get_default_value())


class SessionModel(GObject.Object):
    """
    Model for Waydroid session state.
    
    This model:
    - Tracks session state (running, stopped, etc.)
    - Emits signals when session state changes
    - Has no knowledge of UI or SDK layers
    """
    
    state = GObject.Property(type=object)
    # FIXME why android version is here?
    android_version = GObject.Property(type=str, default="")
    
    def __init__(self):
        super().__init__()
        # self._change_listeners: Set[Callable[[SessionState], None]] = set()
        self.set_property("state", SessionState.LOADING)
    
    def set_session_state(self, new_state: SessionState):
        """Set session state and emit change signal if different"""
        old_state = self.get_property("state")
        if old_state != new_state:
            self.set_property("state", new_state)
