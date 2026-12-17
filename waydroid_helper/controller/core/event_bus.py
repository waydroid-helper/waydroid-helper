#!/usr/bin/env python3
"""
事件总线模块
提供事件驱动的组件通信和状态管理
"""

from asyncio import Future
from dataclasses import dataclass, field
from enum import Enum
from time import time
from typing import TYPE_CHECKING, Any, Callable, Generic, TypeVar

from waydroid_helper.util.log import logger

if TYPE_CHECKING:
    from waydroid_helper.controller.platform import PlatformBase
    from waydroid_helper.controller.widgets.base import BaseWidget

# 事件数据类型
T = TypeVar("T")


class EventType(str, Enum):
    """事件类型 - 字符串枚举，便于日志、序列化和跨模块传递"""

    # 系统事件
    MODE_CHANGED = "mode-changed"  # 模式改变

    # aim 事件
    AIM_TRIGGERED = "aim-triggered"  # 瞄准触发
    AIM_RELEASED = "aim-released"  # 瞄准释放
    AIM_SUSPEND_REQUEST = "aim-suspend-request"  # 临时让渡瞄准指针锁
    AIM_RESUME_REQUEST = "aim-resume-request"  # 恢复临时让渡的瞄准指针锁

    # ControlMsg
    CONTROL_MSG = "control-msg"  # 控制消息
    CONTROL_CONNECTED = "control-connected"
    CONTROL_DISCONNECTED = "control-disconnected"  # 控制连接断开
    CONTROL_DISPLAY_CHANGED = "control-display-changed"

    # 宏命令事件
    MACRO_KEY_PRESSED = "macro-key-pressed"  # 宏命令按键按下
    MACRO_KEY_RELEASED = "macro-key-released"  # 宏命令按键释放
    MACRO_RELEASE_ALL = "macro-release-all"  # 宏命令释放所有

    # 自定义事件（组件可以定义自己的事件）
    CUSTOM = "custom"  # 自定义事件基类
    CREATE_WIDGET = "create-widget"  # 创建组件
    DELETE_WIDGET = "delete-widget"  # 删除组件
    SETTINGS_WIDGET = "settings-widget" # 设置组件
    WIDGET_SELECTION_OVERLAY = "widget-selection-overlay"  # 组件选中覆盖层显示

    PLAY_RECORDING = "play-recording"
    COPY_RECORDING = "copy-recording"
    GAMEPAD_TRIGGER = "gamepad-trigger"
    GAMEPAD_STICK = "gamepad-stick"
    MOUSE_MOTION = "mouse-motion"  # 鼠标移动事件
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


@dataclass(slots=True)
class AimHandoff:
    """The receiver claims the request during emit, then completes it asynchronously.

    The pointer backend travels with ownership in both directions. An immediate
    resume on teardown needs only the claim, so it carries no completion future.
    """

    owner: object
    target: object | None
    pointer_platform: "PlatformBase | None"
    future: Future[bool] | None = None
    handled: bool = False

    def claim(self, receiver: object) -> bool:
        if self.handled or (self.target is not None and self.target is not receiver):
            return False
        self.handled = True
        return True

    def complete(self, success: bool) -> None:
        if self.future is not None and not self.future.done():
            self.future.set_result(success)


@dataclass(frozen=True, slots=True)
class WidgetPlacement:
    widget: "BaseWidget"
    x: float
    y: float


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


@dataclass
class HandlerInfo:
    """处理器信息"""
    handler_id: int
    handler: Callable[["Event[Any]"], None]
    priority: int = 0
    filter_func: Callable[["Event[Any]"], bool] | None = None
    subscriber: Any = None


@dataclass
class Event(Generic[T]):
    """事件基类"""

    type: EventType  # 事件类型
    source: Any  # 事件源
    data: T  # 事件数据
    timestamp: float = field(default_factory=time)
    replaceable: bool = field(default=False, kw_only=True)


class EventBus:
    """事件总线 - 实例内纯 Python 发布/订阅"""

    def __init__(self):
        self._handler_info: dict[EventType, tuple[HandlerInfo, ...]] = {}
        self._next_handler_id = 1

    def subscribe(
        self,
        event_type: EventType,
        handler: Callable[[Event[Any]], None],
        filter: Callable[[Event[Any]], bool] | None = None,
        priority: int = 0,
        subscriber: Any = None,
    ) -> None:
        """
        订阅事件
        :param event_type: 事件类型
        :param handler: 处理函数
        :param filter: 可选的事件过滤器
        :param priority: 处理优先级
        :param subscriber: 订阅者对象（用于批量取消订阅）
        """
        info = HandlerInfo(self._next_handler_id, handler, priority, filter, subscriber)
        self._next_handler_id += 1

        # Publish a new snapshot only when subscriptions change. A callback
        # may subscribe or unsubscribe during dispatch without changing the
        # current iteration. Python's stable sort preserves ties in arrival order.
        handlers = (*self._handler_info.get(event_type, ()), info)
        self._handler_info[event_type] = tuple(sorted(handlers, key=lambda h: -h.priority))

    def emit(self, event: Event[Any]) -> None:
        """Dispatch to a stable snapshot of subscribers in priority order."""
        for handler_info in self._handler_info.get(event.type, ()):
            try:
                if handler_info.filter_func and not handler_info.filter_func(event):
                    continue
                handler_info.handler(event)
            except Exception:
                logger.exception(
                    "Failed to handle event %s with handler #%s",
                    event.type.value,
                    handler_info.handler_id,
                )

    def unsubscribe(
        self, event_type: EventType, handler: Callable[[Event[Any]], None]
    ) -> bool:
        """Remove all registrations of a callback, including bound methods."""
        return bool(self._remove(event_type, lambda info: info.handler == handler))

    def unsubscribe_by_subscriber(self, subscriber: Any) -> int:
        if subscriber is None:
            return 0
        return sum(
            self._remove(event_type, lambda info: info.subscriber is subscriber)
            for event_type in tuple(self._handler_info)
        )

    def _remove(self, event_type: EventType, matches: Callable[[HandlerInfo], bool]) -> int:
        handlers = self._handler_info.get(event_type, ())
        kept = tuple(info for info in handlers if not matches(info))
        if kept:
            self._handler_info[event_type] = kept
        else:
            self._handler_info.pop(event_type, None)
        return len(handlers) - len(kept)

    def clear(self) -> None:
        """清空所有订阅"""
        self._handler_info.clear()
        self._next_handler_id = 1
