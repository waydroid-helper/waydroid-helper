"""Host support for a window's relative pointer."""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gi.repository import Gtk
    from . import WindowPointer


class PlatformBase(ABC):
    def __init__(self, widget: "Gtk.Window", pointer: "WindowPointer"):
        self.widget = widget
        self.pointer = pointer

    def prepare(self) -> None:
        """Initialize resources that require a mapped surface."""

    @abstractmethod
    def cleanup(self) -> None: ...

    @abstractmethod
    def lock_pointer(self) -> bool: ...

    @abstractmethod
    def unlock_pointer(self) -> bool: ...
