"""
核心模块
"""

from .event_bus import Event, EventType, EventBus
from .key_system import (
    Key,
    KeyCombination,
    KeyRegistry,
    KeySymbolResolver,
    KeyType,
)
from .runtime import (
    ControllerRuntimeContext,
    ScreenGeometry,
)
from .server import Server
from .utils import PointerIdManager

__all__ = [
    # 事件系统
    "EventBus",
    "Event",
    "EventType",
    # 按键系统
    "KeyCombination",
    "Key",
    "KeyType",
    "KeyRegistry",
    "KeySymbolResolver",
    "ControllerRuntimeContext",
    "ScreenGeometry",
    # 服务器
    "Server",
    "PointerIdManager",
]
