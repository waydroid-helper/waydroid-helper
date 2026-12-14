"""Shared helpers. Importing a pure utility must not start the GUI log process."""

from typing import TYPE_CHECKING

from .abx_reader import AbxReader
from .subprocess_manager import SubprocessError, SubprocessJob, SubprocessManager
from .task import Task
from .template import template
from .weak_ref import connect_weakly

if TYPE_CHECKING:
    from .adb_helper import AdbHelper
    from .log import logger


def __getattr__(name: str):
    # The launcher selects its process role before the first logger is needed.
    # Path, version and geometry helpers are also used outside a GUI session.
    if name == "logger":
        from .log import logger

        return logger
    if name == "AdbHelper":
        from .adb_helper import AdbHelper

        return AdbHelper
    raise AttributeError(name)


__all__ = [
    "logger",
    "SubprocessError",
    "SubprocessJob",
    "SubprocessManager",
    "Task",
    "connect_weakly",
    "template",
    "AbxReader",
    "AdbHelper",
]
