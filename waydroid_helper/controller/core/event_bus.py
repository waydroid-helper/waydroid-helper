#!/usr/bin/env python3
"""
事件总线模块
提供事件驱动的组件通信和状态管理
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Generic, TypeVar

from waydroid_helper.util.log import logger

# 事件数据类型
T = TypeVar("T")


class EventType(str, Enum):
    """事件类型 - 字符串枚举，便于日志、序列化和跨模块传递"""

    # aim 事件
    AIM_TRIGGERED = "aim-triggered"  # 瞄准触发
    AIM_RELEASED = "aim-released"  # 瞄准释放

    # ControlMsg
    CONTROL_MSG = "control-msg"  # 控制消息
    CONTROL_CONNECTED = "control-connected"
    CONTROL_DISCONNECTED = "control-disconnected"  # 控制连接断开
    CONTROL_DISPLAY_CHANGED = "control-display-changed"
    CONTROL_TOUCH_IDLE = "control-touch-idle"

    # 宏命令事件
    MACRO_RELEASE_ALL = "macro-release-all"  # 宏命令释放所有

    # 控件事件
    DELETE_WIDGET = "delete-widget"  # 删除组件
    SETTINGS_WIDGET = "settings-widget"  # 设置组件
    WIDGET_SELECTION_OVERLAY = "widget-selection-overlay"  # 组件选中覆盖层显示

    PLAY_RECORDING = "play-recording"
    COPY_RECORDING = "copy-recording"
    GAMEPAD_TRIGGER = "gamepad-trigger"
    GAMEPAD_STICK = "gamepad-stick"
    CANCEL_CASTING = "cancel-casting"  # 取消施法事件
    MASK_CLICKED = "mask-clicked"  # 遮罩层点击事件，传递点击坐标
    ENTER_STARING = "enter-staring"  # 进入瞄准模式
    EXIT_STARING = "exit-staring"  # 退出瞄准模式
    SWIPEHOLD_RADIUS = "swipehold-radius"  # 滑动半径设置


@dataclass(frozen=True, slots=True)
class GamepadTrigger:
    device: object
    name: str
    travel: float | None  # None cancels in place on focus loss or disconnect.
    analog: bool = True


@dataclass(frozen=True, slots=True)
class MaskPoint:
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class CircleProjection:
    circle_radius: float
    tilt_angle: float
    camera_fov: float
    origin_x: float
    origin_y: float


@dataclass(slots=True)
class Event(Generic[T]):
    type: EventType
    source: Any
    data: T
    replaceable: bool = field(default=False, kw_only=True)


@dataclass(frozen=True, slots=True)
class _Subscription:
    handler: Callable[[Event[Any]], None]
    subscriber: object | None


class EventBus:
    """Per-window notifications and outgoing control messages."""

    def __init__(self) -> None:
        self._subscriptions: dict[EventType, tuple[_Subscription, ...]] = {}

    def subscribe(
        self,
        event_type: EventType,
        handler: Callable[[Event[Any]], None],
        *,
        subscriber: object | None = None,
    ) -> None:
        # A subscriber may leave while a notification is being delivered.
        previous = self._subscriptions.get(event_type, ())
        self._subscriptions[event_type] = (*previous, _Subscription(handler, subscriber))

    def emit(self, event: Event[Any]) -> None:
        for subscription in self._subscriptions.get(event.type, ()):
            try:
                subscription.handler(event)
            except Exception:
                logger.exception("Failed to deliver %s to %r", event.type.value, subscription.handler)

    def unsubscribe(self, event_type: EventType, handler: Callable[[Event[Any]], None]) -> None:
        """Remove all registrations of a callback, including bound methods."""
        self._remove(event_type, lambda info: info.handler == handler)

    def unsubscribe_by_subscriber(self, subscriber: object) -> None:
        for event_type in tuple(self._subscriptions):
            self._remove(event_type, lambda info: info.subscriber is subscriber)

    def _remove(self, event_type: EventType, matches: Callable[[_Subscription], bool]) -> None:
        handlers = self._subscriptions.get(event_type, ())
        kept = tuple(info for info in handlers if not matches(info))
        if kept:
            self._subscriptions[event_type] = kept
        else:
            self._subscriptions.pop(event_type, None)
