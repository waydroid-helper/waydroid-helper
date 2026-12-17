#!/usr/bin/env python3
"""
重复点击组件
一个圆形的半透明蓝色按钮，支持重复点击操作
"""

import asyncio
from waydroid_helper.controller.widgets.spec import SPECS
from waydroid_helper.controller.widgets.base import control_art as art
from enum import Enum
from gettext import gettext as _, pgettext

from waydroid_helper.controller.android.input import AMotionEventAction
from waydroid_helper.controller.core import (
    EventType,
    KeyCombination,
    ControllerRuntimeContext,
)
from waydroid_helper.controller.core.handler.event_handlers import InputEvent
from waydroid_helper.controller.widgets.base.touch_control import TouchControl, emit_primary_touch
from waydroid_helper.controller.core.key_system import bound_trigger
from waydroid_helper.controller.widgets.base.trigger_repeat import TriggerRepeat
from waydroid_helper.controller.widgets.config import (
    create_dropdown_config,
    create_text_config,
    create_switch_config,
)
from waydroid_helper.controller.widgets.decorators import Editable
from waydroid_helper.util.log import logger
from waydroid_helper.util.numeric import clamp


class OperatingMethod(Enum):
    """重复点击操作方式枚举"""

    LONG_PRESS_COMBO = "long_press_combo"
    CLICK_AFTER_BUTTON = "click_after_button"


@Editable
class RepeatedClick(TouchControl):
    """重复点击组件 - 圆形半透明蓝色按钮"""

    # 组件元数据
    EDIT_REGION_NAME = "按键映射"
    SPEC = SPECS["repeatedclick"]
    WIDGET_NAME = pgettext("Controller Widgets", "Repeated Click")
    PLACED_HINT = pgettext(
        "Controller Widgets",
        "Bind a key or button in the center, then use the arrows to adjust the repeat count or rate",
    )
    WIDGET_DESCRIPTION = pgettext(
        "Controller Widgets",
        "Simulate repeated click operations at a specific position.",
    )

    # 映射模式固定尺寸
    MIN_WIDTH = MIN_HEIGHT = 25
    MAPPING_MODE_HEIGHT = 30

    @property
    def MAPPING_MODE_WIDTH(self):
        return self._mapping_label_width()

    def __init__(
        self,
        x: int = 0,
        y: int = 0,
        width: int = 50,
        height: int = 50,
        text: str = "",
        default_keys: set[KeyCombination] | None = None,
        *,
        runtime_context: ControllerRuntimeContext,
    ):
        # 初始化基类，传入默认按键
        super().__init__(
            x,
            y,
            50,
            50,
            text,
            default_keys,
            runtime_context=runtime_context,
        )

        # 设置配置项
        self.setup_config()

        # 异步任务相关
        self._click_task: asyncio.Task[None] | None = None

        self.trigger_repeat = TriggerRepeat(self)

    def configure_editor(self, context):
        super().configure_editor(context)
        if context.kind != "gamepad":
            return
        if not self.get_config_manager().get_config("variable_rate"):
            self.add_config_item(create_switch_config(
                "variable_rate", _("Vary rate with trigger travel"), False,
                description=_("A soft pull starts at two taps per second. A full pull uses the configured rate."),
            ))
            self.event_bus.subscribe(EventType.GAMEPAD_TRIGGER, self._trigger_axis, subscriber=self)
        self._update_config_visibility()

    def prepare_settings(self):
        self._update_config_visibility()

    def _variable_trigger(self):
        if (self.get_config_value("variable_rate")
                and self.get_config_value("operating_method") == OperatingMethod.LONG_PRESS_COMBO.value):
            return bound_trigger(self.final_keys)
        return None

    def _trigger_axis(self, event):
        sample = event.data
        if self.mapping_mode and sample.name == self._variable_trigger():
            try:
                peak = clamp(int(self.get_config_value("clicks_per_second")), 1, 100)
            except (ValueError, TypeError):
                return
            self.trigger_repeat.update(sample.device, sample.travel, peak)

    def _count_key(self):
        if self.get_config_value("operating_method") == OperatingMethod.LONG_PRESS_COMBO.value:
            return "clicks_per_second"
        return "repeated_click_count"

    def get_edit_chrome_radius(self):
        return min(self.width, self.height) * .29

    def draw_selection_border(self, cr, width, height):
        art.ring(cr, width/2, height/2, self.get_edit_chrome_radius(), self.is_selected)

    def draw_widget_content(self, cr, width, height):
        art.disc(cr, width/2, height/2, self.get_edit_chrome_radius(), art.BODY, art.OUTLINE)
        for offset, label in ((-9, "▴"), (0, str(self.get_config_value(self._count_key()))), (9, "▾")):
            art.caption(cr, 6, height/2 + offset, label, 7)

    def adjust_at(self, x, y):
        dy = y - self.height / 2
        if x > 11 or not 5 <= abs(dy) <= 15:
            return False
        key = self._count_key()
        try:
            count = int(self.get_config_value(key))
        except (ValueError, TypeError):
            count = 20
        self.set_config_value(key, str(max(1, count + (1 if dy < 0 else -1))))
        self.queue_draw()
        return True

    async def _repeat_click(self, interval: float, remaining: int | None = None):
        w, h = self.screen_geometry.get_host_resolution()
        pointer_id = self.pointer_id_manager.allocate(self)
        if pointer_id is None:
            return

        loop = asyncio.get_running_loop()
        deadline = loop.time()
        try:
            # Cancellation is the single stop signal. A finite burst keeps
            # its click count after a delay, while a held key skips missed
            # deadlines so it never sends a burst of catch-up taps.
            while True:
                now = loop.time()
                if now - deadline >= interval:
                    deadline = now
                await self._send_click_sequence(w, h, pointer_id)
                if remaining is not None:
                    remaining -= 1
                    if remaining == 0:
                        break
                deadline += interval
                now = loop.time()
                earliest = now + 0.001
                if deadline < earliest:
                    if remaining is None:
                        deadline += (int((earliest - deadline) / interval) + 1) * interval
                    else:
                        deadline = now + interval
                await asyncio.sleep(deadline - now)
        except Exception:
            logger.exception("Repeated click failed")
        finally:
            self.pointer_id_manager.release(self)

    async def _send_click_sequence(
        self, root_width: int, root_height: int, pointer_id: int
    ) -> None:
        """发送一次完整的点击序列（DOWN + UP）"""
        size = root_width, root_height
        emit_primary_touch(self, AMotionEventAction.DOWN, pointer_id, self.center, size=size)
        # An IME transition can cancel this task between DOWN and UP.
        # Finish the same contact before the outer task recycles its pointer ID.
        try:
            await asyncio.sleep(0.001)
        finally:
            emit_primary_touch(self, AMotionEventAction.UP, pointer_id, self.center, size=size)

    def stop_gesture(self):
        self.trigger_repeat.stop()
        if self._click_task is not None:
            self._click_task.cancel()
            self._click_task = None

    def on_key_triggered(
        self,
        key_combination: KeyCombination | None = None,
        event: "InputEvent | None" = None,
    ) -> bool:
        if self._variable_trigger():
            return False
        self.stop_gesture()
        if self.get_config_value("operating_method") == OperatingMethod.LONG_PRESS_COMBO.value:
            try:
                rate = int(self.get_config_value("clicks_per_second") or "20")
            except ValueError:
                logger.warning("Invalid repeated click rate")
                return True
            self._click_task = asyncio.create_task(self._repeat_click(1 / clamp(rate, 1, 100)))
        return True

    def on_key_released(
        self,
        key_combination: KeyCombination | None = None,
        event: "InputEvent | None" = None,
    ) -> bool:
        if self._variable_trigger():
            return False
        self.stop_gesture()
        if self.get_config_value("operating_method") == OperatingMethod.CLICK_AFTER_BUTTON.value:
            try:
                count = int(self.get_config_value("repeated_click_count") or "20")
            except ValueError:
                logger.warning("Invalid repeated click count")
                return True
            self._click_task = asyncio.create_task(self._repeat_click(1 / 20, clamp(count, 1, 999)))
        return True

    def setup_config(self) -> None:
        """设置配置项"""

        # 操作方式配置
        operating_method_config = create_dropdown_config(
            key="operating_method",
            label=pgettext("Controller Widgets", "Operating Method"),
            options=[
                OperatingMethod.LONG_PRESS_COMBO.value,
                OperatingMethod.CLICK_AFTER_BUTTON.value,
            ],
            option_labels={
                OperatingMethod.LONG_PRESS_COMBO.value: pgettext(
                    "Controller Widgets", "Long-press combo"
                ),
                OperatingMethod.CLICK_AFTER_BUTTON.value: pgettext(
                    "Controller Widgets", "Click after button"
                ),
            },
            value=OperatingMethod.LONG_PRESS_COMBO.value,
            description=pgettext(
                "Controller Widgets",
                "Choose the operating method for repeated clicking",
            ),
        )

        # 每秒点击次数配置（长按连击模式）
        clicks_per_second_config = create_text_config(
            key="clicks_per_second",
            label=pgettext("Controller Widgets", "Number of clicks per second"),
            value="20",
            description=pgettext(
                "Controller Widgets",
                "Number of clicks to perform per second in long-press combo mode",
            ),
        )

        # 重复点击次数配置（按键后连击模式）
        repeated_click_count_config = create_text_config(
            key="repeated_click_count",
            label=pgettext("Controller Widgets", "Number of clicks"),
            value="20",
            description=pgettext(
                "Controller Widgets",
                "Number of repeated clicks to perform in click after button mode",
            ),
            visible=False,
        )

        # 添加配置项
        self.add_config_item(operating_method_config)
        self.add_config_item(clicks_per_second_config)
        self.add_config_item(repeated_click_count_config)

        # 添加配置变更回调
        self.add_config_change_callback(
            "operating_method", self._on_operating_method_changed
        )

    def _on_operating_method_changed(self, key: str, value: str, from_ui: bool) -> None:
        """操作方式配置变更回调"""
        self._update_config_visibility()

    def _update_config_visibility(self) -> None:
        """根据操作方式更新配置项的可见性"""
        operating_method = self.get_config_value("operating_method")
        config_manager = self.get_config_manager()

        config_manager.set_visible(
            "variable_rate",
            operating_method == OperatingMethod.LONG_PRESS_COMBO.value
            and bound_trigger(self.final_keys) in self.editing_context.available_triggers(),
        )

        config_manager.set_visible(
            "clicks_per_second",
            operating_method == OperatingMethod.LONG_PRESS_COMBO.value,
        )
        config_manager.set_visible(
            "repeated_click_count",
            operating_method == OperatingMethod.CLICK_AFTER_BUTTON.value,
        )
