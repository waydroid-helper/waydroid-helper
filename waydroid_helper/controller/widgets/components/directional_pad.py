from __future__ import annotations

import asyncio
from enum import Enum
from gettext import gettext as _, pgettext
from typing import TYPE_CHECKING

from waydroid_helper.controller.widgets.spec import SPECS
from waydroid_helper.controller.widgets.base import control_art as art

from waydroid_helper.controller.core.key_mapping import Activation

if TYPE_CHECKING:
    from cairo import Context, Surface
    from waydroid_helper.controller.widgets.base.base_widget import EditableRegion

from waydroid_helper.controller.android.input import AMotionEventAction
from waydroid_helper.controller.bindings import BindingRows
from waydroid_helper.controller.core import (
    ControllerRuntimeContext,
)
from waydroid_helper.controller.widgets.base.touch_control import PositionedTouchControl
from waydroid_helper.controller.core.event_bus import Event, EventType
from waydroid_helper.controller.core.utils import timed_steps
from waydroid_helper.util.numeric import clamp
from waydroid_helper.controller.widgets.config import (
    create_dropdown_config,
    create_slider_config,
)
from waydroid_helper.util.log import logger

class MovementMode(Enum):
    SMOOTH = "smooth"
    INSTANT = "instant"
    PAN = "pan"


class DirectionalPad(PositionedTouchControl):
    """方向键组件"""

    CENTER_MAPPING_HINT = True
    MAPPING_MODE_WIDTH = 80
    MAPPING_MODE_HEIGHT = 80
    SPEC = SPECS["directionalpad"]
    WIDGET_NAME = pgettext("Controller Widgets", "Directional Pad")
    PLACED_HINT = pgettext(
        "Controller Widgets",
        "Place the pad over the movement wheel, then click a direction to change its key",
    )
    WIDGET_DESCRIPTION = pgettext(
        "Controller Widgets",
        "Drag and place it onto the game's movement wheel to control walking direction. After assigning keys, drag the dotted frame to resize the button; make sure the blue frame of the directional pad matches the size of the game wheel.",
    )

    def __init__(
        self,
        x: int = 0,
        y: int = 0,
        width: int = 150,
        height: int = 150,
        text: str = "",
        binding_rows: BindingRows | None = None,
        *,
        runtime_context: ControllerRuntimeContext,
    ):
        super().__init__(
            x,
            y,
            min(width, height),
            min(width, height),
            pgettext("Controller Widgets", "Directional Pad"),
            text,
            binding_rows,
            min_width=60,
            min_height=60,
            runtime_context=runtime_context,
        )
        self.pressed_directions: dict[str, bool] = {
            direction: False for direction in self.SPEC.rows
        }

        self._joystick_active = False
        self._current_position = self.center

        # region 异步移动系统
        self._movement_task: asyncio.Task[None] | None = None

        # 移动参数
        self._move_interval: float = 0.02  # 20ms in seconds
        self._move_steps_total: int = 6

        movement_mode_config = create_dropdown_config(
            key="movement_mode",
            label=pgettext("Controller Widgets", "Operating Method"),
            options=[mode.value for mode in MovementMode],
            option_labels={
                MovementMode.PAN.value: _("Camera pan"),
                MovementMode.SMOOTH.value: pgettext(
                    "Controller Widgets", "Slide control"
                ),
                MovementMode.INSTANT.value: pgettext(
                    "Controller Widgets", "Click control"
                ),
            },
            value=MovementMode.SMOOTH.value,
            description=pgettext(
                "Controller Widgets",
                "Adjusts the operating method of the directional pad",
            ),
        )
        self.add_config_item(movement_mode_config)
        self.add_config_item(
            create_slider_config("pan_speed", _("Camera speed (%)"), 100, 10, 400)
        )
        self.config_manager.set_visible("pan_speed", False)
        self.add_config_change_callback("movement_mode", lambda key, value, restoring: self.set_movement_mode(value))
        self.swipehold_radius_factor = 1.0

        self.event_bus.subscribe(EventType.SWIPEHOLD_RADIUS, self.on_swipehold_radius_changed, subscriber=self)
    
    def on_swipehold_radius_changed(self, event: Event[float]):
        """滑动半径系数设置"""
        self.swipehold_radius_factor = event.data

        if any(self.pressed_directions.values()):
            self._update_gesture()

    def set_movement_params(self, interval: int, max_steps: int):
        """设置平滑移动的参数"""
        self._move_interval = interval / 1000.0  # 转换为秒
        self._move_steps_total = max_steps

    def set_movement_mode(self, mode: str):
        self.config_manager.set_visible("pan_speed", mode == MovementMode.PAN.value)
        if any(self.pressed_directions.values()):
            # A slide may already have reached the click target. Finish that
            # contact before applying the new mode to the still-held keys.
            self._release_touch()
            self._update_gesture()

    async def _pan_camera(self, target):
        # A keyboard direction represents velocity. Integrate elapsed time so
        # a delayed UI frame cannot turn a held key into a large camera jump.
        loop = asyncio.get_running_loop()
        period = 0.016
        last = loop.time()
        deadline = last + period
        cx, cy = self.center
        while self._joystick_active and target != self.center:
            await asyncio.sleep(max(0, deadline - loop.time()))
            now = loop.time()
            missed = int(max(0, now - deadline) / period)
            deadline += (missed + 1) * period
            step = min(now - last, 0.05) * self.get_config_value("pan_speed") / 50
            last = now
            x = self._current_position[0] + (target[0] - cx) * step
            y = self._current_position[1] + (target[1] - cy) * step
            self._current_position = (
                clamp(x, self.x, self.x + self.width),
                clamp(y, self.y, self.y + self.height),
            )
            self._emit_touch_event(AMotionEventAction.MOVE)
            if self._current_position != (x, y):
                self._emit_touch_event(AMotionEventAction.UP)
                self._current_position = self.center
                self._emit_touch_event(AMotionEventAction.DOWN)

    def __del__(self):
        """清理异步任务"""
        self._cancel_movement_task()

    def _cancel_movement_task(self) -> None:
        """取消当前的移动任务"""
        if self._movement_task and not self._movement_task.done():
            self._movement_task.cancel()
            self._movement_task = None

    def _get_target_position(self) -> tuple[float, float]:
        """根据当前按键状态获取目标位置"""
        # Opposite directions cancel, including three- and four-key chords.
        # Cardinal motion uses the full width or height. Diagonal motion stays
        # on the inscribed circle, matching the original layout on non-square pads.
        keys = self.pressed_directions
        dx = keys["right"] - keys["left"]
        dy = keys["down"] - keys["up"]
        rx, ry = self.width / 2, self.height / 2
        if dx and dy:
            rx = ry = 0.7071 * min(rx, ry)
        factor = self.swipehold_radius_factor
        return self.center_x + dx * rx * factor, self.center_y + dy * ry * factor

    def _press_at(self, position: tuple[float, float]) -> bool:
        if self.pointer_id_manager.allocate(self) is None:
            return False
        self._joystick_active = True
        self._current_position = position
        self._emit_touch_event(AMotionEventAction.DOWN)
        return True

    def _release_touch(self) -> None:
        if self._joystick_active:
            self._emit_touch_event(AMotionEventAction.UP)
            self.pointer_id_manager.release(self)
            self._joystick_active = False
            self._current_position = self.center

    def _update_gesture(self) -> bool:
        self._cancel_movement_task()
        target = self._get_target_position()
        mode = self.get_config_value("movement_mode")
        if mode == MovementMode.INSTANT.value:
            # Even a single MOVE from the center is a drag. Each click stays
            # at its DOWN position until the direction or radius changes.
            # Opposite keys lift the finger but keep both keys held so that
            # releasing either one can press the remaining direction again.
            if self._joystick_active and self._current_position == target:
                return True
            self._release_touch()
            return target == self.center or self._press_at(target)

        starting = not self._joystick_active
        if starting and not self._press_at(self.center):
            return False
        if mode == MovementMode.PAN.value:
            self._movement_task = asyncio.create_task(self._pan_camera(target))
        elif starting:
            self._movement_task = asyncio.create_task(self._smooth_move_to(target))
        else:
            self._current_position = target
            self._emit_touch_event(AMotionEventAction.MOVE)
        return True

    async def _smooth_move_to(self, target: tuple[float, float]) -> None:
        start_x, start_y = self._current_position
        target_x, target_y = target
        try:
            async for progress in timed_steps(self._move_steps_total, self._move_interval):
                self._current_position = (
                    start_x + (target_x - start_x) * progress,
                    start_y + (target_y - start_y) * progress,
                )
                if self._joystick_active:
                    self._emit_touch_event(AMotionEventAction.MOVE)
        except Exception:
            logger.exception("DirectionalPad smooth movement failed")

    def stop_gesture(self) -> None:
        self._cancel_movement_task()
        self._release_touch()
        for direction in self.pressed_directions:
            self.pressed_directions[direction] = False

    @staticmethod
    def _button_centers(x: float, y: float, distance: float) -> dict[str, tuple[float, float]]:
        return {
            "up": (x, y - distance),
            "down": (x, y + distance),
            "left": (x - distance, y),
            "right": (x + distance, y),
        }

    def get_editable_regions(self) -> list[EditableRegion]:
        radius = min(self.width, self.height) / 2 - 8
        inner = radius * 0.3
        size = (radius - inner) / 2
        centers = self._button_centers(self.width / 2, self.height / 2, (radius + inner) / 2)
        return [
            {
                "id": direction,
                "name": f"{direction}方向",
                "bounds": (int(x - size), int(y - size), int(size * 2), int(size * 2)),
            }
            for direction, (x, y) in centers.items()
        ]

    def draw_text_content(self, cr: "Context[Surface]", width: int, height: int):
        """重写文本绘制 - 显示按键映射信息"""

    def draw_mapping_mode_background(self, cr, width, height):
        art.disc(cr, width/2, height/2, min(width, height)/2 - 2, art.HINT)

    def draw_mapping_mode_content(
        self, cr: "Context[Surface]", width: int, height: int
    ):
        """映射模式下的内容绘制 - 只显示四个方向的按键文字"""
        center_x = width / 2
        center_y = height / 2
        radius = min(width, height) / 2 - 2  # 减少边距
        inner_radius = radius * 0.3
        button_radius = (radius + inner_radius) / 2
        art.disc(cr, center_x, center_y, radius * 0.22, art.BODY)
        art.compass(cr, center_x, center_y, inner_radius + 1)

        centers = self._button_centers(center_x, center_y, button_radius)
        for direction, (x, y) in centers.items():
            key = next(iter(self.binding_rows[direction]), None)

            # 只绘制按键文字，不绘制按钮背景和边框
            key_text = key.format_keycap(self.key_registry.keycap_labels) if key else "?"

            # 根据按键长度调整字体大小
            if len(key_text) <= 1:
                size = 10
            elif len(key_text) <= 3:
                size = 8
            else:
                size = 6
            art.caption(cr, x, y, key_text, size, (1, 1, 1, 0.9))

    def on_key_triggered(self, event: Activation) -> bool:
        self.pressed_directions[event.row] = True
        if not self._update_gesture():
            self.pressed_directions[event.row] = False
            return False
        return True

    def on_key_released(self, event: Activation) -> None:
        self.pressed_directions[event.row] = False
        if any(self.pressed_directions.values()):
            self._update_gesture()
        else:
            self.stop_gesture()

    def draw_widget_content(self, cr, width, height):
        x, y, radius = width / 2, height / 2, min(width, height) / 2 - 6
        art.direction_pad(cr, x, y, radius)

    def on_delete(self):
        """清理资源"""
        self.stop_gesture()
        return super().on_delete()
