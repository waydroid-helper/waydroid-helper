from gettext import pgettext

from waydroid_helper.controller.widgets.base import control_art as art

from waydroid_helper.controller.core import (
    ControllerRuntimeContext,
    KeyCombination,
)
from waydroid_helper.controller.widgets.base.base_widget import BaseWidget
from waydroid_helper.controller.widgets.decorators import Editable


@Editable
class CastCancelButton(BaseWidget):
    """取消施法按钮组件"""

    # 组件元数据
    EDIT_REGION_NAME = "按键映射"
    WIDGET_NAME = pgettext("Controller Widgets", "Cancel Casting")
    PLACED_HINT = pgettext(
        "Controller Widgets",
        "Place this over the game's cancel target and bind a key or button to cancel a cast",
    )
    WIDGET_DESCRIPTION = pgettext(
        "Controller Widgets",
        "Drag the key to the cancel casting position. While casting a spell, hold down the cancel cast button to cancel the cast.",
    )

    # 禁止通过右键菜单创建
    ALLOW_CONTEXT_MENU_CREATION = False

    # 映射模式固定尺寸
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
        default_keys: "set[KeyCombination] | None" = None,
        *,
        runtime_context: ControllerRuntimeContext,
    ):
        # 初始化基类
        super().__init__(
            x,
            y,
            50,
            50,
            pgettext("Controller Widgets", "Cancel Casting"),
            text,
            default_keys,
            min_width=25,
            min_height=25,
            runtime_context=runtime_context,
        )

    def draw_widget_content(self, cr, width, height):
        super().draw_widget_content(cr, width, height)
        art.caption(cr, width / 2, height * .76, "×", 10)

    def on_key_released(self, key_combination=None, event=None):
        """按键释放时不做任何操作"""
        return True
