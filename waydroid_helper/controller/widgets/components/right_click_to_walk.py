#!/usr/bin/env python3
import math
import time
from enum import Enum
from gettext import pgettext

from gi.repository import GLib

from waydroid_helper.controller.widgets.base import control_art as art

from waydroid_helper.controller.android.input import (AMotionEventAction,
                                                      AMotionEventButtons)
from waydroid_helper.controller.core import (
    ControllerRuntimeContext,
    Event,
    EventType,
    KeyCombination,
)
from waydroid_helper.controller.core.control_msg import InjectTouchEventMsg
from waydroid_helper.controller.core.handler.event_handlers import (
    InputEvent,
    InputEventType,
)
from waydroid_helper.controller.widgets.base.base_widget import BaseWidget
from waydroid_helper.controller.widgets.decorators import (Resizable,
                                                           ResizableDecorator)

class JoystickState(Enum):
    """摇杆状态枚举"""
    INACTIVE = "inactive"      # 未激活
    MOVING = "moving"          # 移动中（向边界移动）
    HOLDING = "holding"        # 在边界保持中


@Resizable(resize_strategy=ResizableDecorator.RESIZE_CENTER)
class RightClickToWalk(BaseWidget):
    """Right click widget for work or context menu actions"""

    CENTER_MAPPING_HINT = True
    MAPPING_MODE_WIDTH = 30
    MAPPING_MODE_HEIGHT = 30
    WIDGET_NAME = pgettext("Controller Widgets", "Right Click to Walk")
    PLACED_HINT = pgettext(
        "Controller Widgets",
        "Place this over the movement wheel, then right-click to walk toward the pointer",
    )
    WIDGET_DESCRIPTION = pgettext(
        "Controller Widgets",
        "Add to the game's movement wheel: hold and drag to steer, single-click to auto-walk to cursor. Ideal for MOBAs.",
    )

    def __init__(
        self,
        x: int = 0,
        y: int = 0,
        width: int = 150,
        height: int = 150,
        text: str = "",
        default_keys: set[KeyCombination] | None = None,
        *,
        runtime_context: ControllerRuntimeContext,
    ):
        super().__init__(
            x,
            y,
            min(width, height),
            min(width, height),
            pgettext("Controller Widgets", "Right Click to Walk"),
            text,
            min_width=25,
            min_height=25,
            runtime_context=runtime_context,
        )
        if default_keys is None:
            mouse_right_key = self.key_registry.get_by_name("Mouse_Right")
            default_keys = {KeyCombination([mouse_right_key])} if mouse_right_key else set()

        self.set_default_keys(default_keys)
 
        self.event_bus.subscribe(EventType.MOUSE_MOTION, self._on_mouse_motion, subscriber=self)

        # 摇杆状态管理
        self._joystick_state: JoystickState = JoystickState.INACTIVE
        self._current_position: tuple[float, float] = (x + width / 2, y + height / 2)
        self._target_position: tuple[float, float] = (x + width / 2, y + height / 2)
        self.is_reentrant: bool = True

        # 平滑移动系统
        self._timer_interval: int = 20  # ms
        self._move_steps_total: int = 6
        self._move_steps_count: int = 0
        self._move_started: float = 0
        self._move_timer: int | None = None

        # 点按/长按检测
        self._key_press_start_time: float = 0.0
        self._long_press_threshold: float = 0.3  # 300ms 区分点按和长按
        self._key_is_currently_pressed: bool = False  # 跟踪右键是否仍然按下

        # 边界保持系统
        self._hold_timer: int | None = None
        self._max_hold_duration: float = 5.0  # 最大保持时间

        # 距离检测
        self._mouse_distance_from_center: float = 0.0

    def draw_widget_content(self, cr, width, height):
        x, y, r = width / 2, height / 2, min(width, height) / 2 - 6
        art.disc(cr, x, y, r, art.BODY, art.OUTLINE)
        art.disc(cr, x, y, r * .76, (.08, .09, .12, .52), art.OUTLINE, 1)
        art.compass(cr, x, y, r * .57)
        art.mouse(cr, x, y, min(15, r * .28), True)

    def draw_text_content(self, cr, width, height):
        pass

    def draw_mapping_mode_content(self, cr, width, height):
        art.mouse(cr, width / 2, height / 2, min(width, height) * .27, True)

    def _start_smooth_move_to_boundary(self):
        """开始平滑移动到边界"""
        self._joystick_state = JoystickState.MOVING
        self._move_steps_count = 0
        self._move_started = time.monotonic()
        self._move_timer = GLib.timeout_add(
            self._timer_interval, self._update_smooth_move
        )

    def _update_smooth_move(self) -> bool:
        """平滑移动的定时器回调"""
        elapsed_ms = (time.monotonic() - self._move_started) * 1000
        step = min(self._move_steps_total, max(
            self._move_steps_count + 1, int(elapsed_ms / self._timer_interval)
        ))
        progress = (step - self._move_steps_count) / (
            self._move_steps_total - self._move_steps_count
        )
        x, y = self._current_position
        target_x, target_y = self._target_position
        self._current_position = (x + (target_x - x) * progress, y + (target_y - y) * progress)
        self._move_steps_count = step
        self._emit_touch_event(AMotionEventAction.MOVE)
        if step < self._move_steps_total:
            return GLib.SOURCE_CONTINUE
        self._move_timer = None
        self._on_reached_boundary()
        return GLib.SOURCE_REMOVE

    def _on_reached_boundary(self):
        """到达边界时的处理"""
        self._joystick_state = JoystickState.HOLDING
        
        # 如果是点按模式且用户已经松开右键，立即开始保持计时
        if not self._key_is_currently_pressed:
            self._start_hold_timer()

    def _start_hold_timer(self):
        """开始保持计时器"""
        # 清除之前的计时器（如果有）
        if self._hold_timer:
            GLib.source_remove(self._hold_timer)
            self._hold_timer = None
        
        width, height = self.screen_geometry.get_host_resolution()
        distance = self._mouse_distance_from_center
        fraction = min(1.0, 2 * distance / math.hypot(width, height))
        duration = max(0.5, self._max_hold_duration * fraction)
        self._hold_timer = GLib.timeout_add(int(duration * 1000), self._on_hold_timeout)

    def _on_hold_timeout(self) -> bool:
        """保持时间到达后的回调"""
        self._hold_timer = None
        self.stop_gesture()
        return GLib.SOURCE_REMOVE

    def stop_gesture(self):
        if self._joystick_state == JoystickState.INACTIVE:
            return
        self._emit_touch_event(AMotionEventAction.UP)
        self._joystick_state = JoystickState.INACTIVE
        if self._move_timer:
            GLib.source_remove(self._move_timer)
            self._move_timer = None
        if self._hold_timer:
            GLib.source_remove(self._hold_timer)
            self._hold_timer = None
        self.pointer_id_manager.release(self)

    def on_delete(self):
        self.stop_gesture()
        super().on_delete()

    def _emit_touch_event(
        self, action: AMotionEventAction, *, replaceable: bool = False
    ):
        pos = self._current_position
        w, h = self.screen_geometry.get_host_resolution()
        device_resolution = self.screen_geometry.get_device_resolution_for_client(w, h)
        pressure = 1.0 if action != AMotionEventAction.UP else 0.0
        buttons = AMotionEventButtons.PRIMARY if action != AMotionEventAction.UP else 0
        pointer_id = self.pointer_id_manager.get_allocated_id(self)
        if pointer_id is None:
            return

        msg = InjectTouchEventMsg(
            action=action,
            pointer_id=pointer_id,
            position=(int(pos[0]), int(pos[1]), w, h),
            device_resolution=device_resolution,
            pressure=pressure,
            action_button=AMotionEventButtons.PRIMARY,
            buttons=buttons,
        )
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg, replaceable=replaceable))

    def _update_target(self, position: tuple[int, int]) -> None:
        width, height = self.screen_geometry.get_host_resolution()
        dx, dy = position[0] - width / 2, position[1] - height / 2
        distance = math.hypot(dx, dy)
        self._mouse_distance_from_center = distance
        scale = self.width / (2 * distance) if distance else 0
        self._target_position = (self.center_x + dx * scale, self.center_y + dy * scale)

    def _on_mouse_motion(self, event: Event[InputEvent]) -> None:
        if self._joystick_state == JoystickState.INACTIVE or event.data.position is None:
            return
        self._update_target(event.data.position)
        # During the initial stroke the timer interpolates toward this target.
        # Once at the rim we can steer directly without restarting the hold.
        if self._joystick_state == JoystickState.HOLDING:
            self._current_position = self._target_position
            self._emit_touch_event(AMotionEventAction.MOVE, replaceable=True)

    def on_key_triggered(
        self,
        key_combination: KeyCombination | None = None,
        event: InputEvent | None = None,
    ) -> bool:
        if event is None or event.event_type != InputEventType.MOUSE_PRESS or event.position is None:
            return False
        if self._joystick_state == JoystickState.INACTIVE and self.pointer_id_manager.allocate(self) is None:
            return False

        self._key_press_start_time = time.monotonic()
        self._key_is_currently_pressed = True
        self._update_target(event.position)
        if self._joystick_state == JoystickState.INACTIVE:
            self._current_position = (self.center_x, self.center_y)
            self._emit_touch_event(AMotionEventAction.DOWN)
            self._start_smooth_move_to_boundary()
        elif self._joystick_state == JoystickState.HOLDING:
            if self._hold_timer:
                GLib.source_remove(self._hold_timer)
                self._hold_timer = None
            self._current_position = self._target_position
            self._emit_touch_event(AMotionEventAction.MOVE)
        return True

    def on_key_released(
        self,
        key_combination: KeyCombination | None = None,
        event: InputEvent | None = None,
    ) -> bool:
        if self._joystick_state == JoystickState.INACTIVE:
            return True
        self._key_is_currently_pressed = False
        if time.monotonic() - self._key_press_start_time >= self._long_press_threshold:
            self.stop_gesture()
        elif self._joystick_state == JoystickState.HOLDING:
            self._start_hold_timer()
        return True

    @property
    def center_x(self):
        return self.x + self.width / 2

    @property
    def center_y(self):
        return self.y + self.height / 2
