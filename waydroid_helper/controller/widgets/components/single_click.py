#!/usr/bin/env python3
"""
单击按钮组件
一个圆形的半透明灰色按钮，支持单击操作
"""

from gettext import pgettext

from waydroid_helper.controller.widgets.spec import SPECS
from waydroid_helper.controller.android.input import AMotionEventAction
from waydroid_helper.controller.bindings import BindingRows
from waydroid_helper.controller.core import (
    ControllerRuntimeContext,
)
from waydroid_helper.controller.widgets.base.touch_control import emit_primary_touch
from waydroid_helper.controller.core.key_mapping import Activation
from waydroid_helper.controller.widgets.base.base_widget import BaseWidget


class SingleClick(BaseWidget):
    """单击按钮组件 - 圆形半透明按钮"""

    # 组件元数据
    EDIT_REGION_NAME = "按键映射"
    SPEC = SPECS["singleclick"]
    WIDGET_NAME = pgettext("Controller Widgets", "Single Click")
    PLACED_HINT = pgettext(
        "Controller Widgets",
        "Click the center and press the key or button that should tap here",
    )
    WIDGET_DESCRIPTION = pgettext(
        "Controller Widgets",
        "Simulate a click operation at a specific position.",
    )

    # 映射模式固定尺寸
    # MAPPING_MODE_WIDTH = 30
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
        binding_rows: BindingRows | None = None,
        *,
        runtime_context: ControllerRuntimeContext,
    ):
        # 初始化基类，传入默认按键
        super().__init__(
            x,
            y,
            50,
            50,
            pgettext("Controller Widgets", "Single Click"),
            text,
            binding_rows,
            min_width=25,
            min_height=25,
            runtime_context=runtime_context,
        )

    def on_key_triggered(self, event: "Activation") -> bool:
        return emit_primary_touch(
            self, AMotionEventAction.DOWN, self.pointer_id_manager.allocate(self), self.center
        )

    def on_key_released(self, event: "Activation") -> None:
        self.stop_gesture()

    def stop_gesture(self) -> None:
        pointer_id = self.pointer_id_manager.get_allocated_id(self)
        if pointer_id is None:
            return
        try:
            emit_primary_touch(self, AMotionEventAction.UP, pointer_id, self.center)
        finally:
            self.pointer_id_manager.release(self)
