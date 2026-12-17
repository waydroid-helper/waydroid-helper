"""Cancellation targets placed over the game's cancel area."""

from waydroid_helper.controller.widgets.spec import SPECS
from waydroid_helper.controller.core import Event, EventType, KeyCombination
from waydroid_helper.controller.core.handler.event_handlers import InputEvent, InputEventType
from waydroid_helper.controller.widgets.base.cast_cancel_button import CastCancelButton


class CancelCasting(CastCancelButton):
    SPEC = SPECS["cancelcasting"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from waydroid_helper.controller.widgets.components.skill_casting import SkillCasting
        SkillCasting.cancel_button_widget["widget"] = self
        SkillCasting.cancel_button_config.value = True

    def on_key_triggered(
        self,
        key_combination: "KeyCombination | None" = None,
        event: "InputEvent | None" = None,
    ):
        """触发取消施法"""

        self.event_bus.emit(Event(EventType.CANCEL_CASTING, self, self.center))
        return True

    def on_delete(self):
        """组件被删除时的清理"""
        super().on_delete()
        
        from waydroid_helper.controller.widgets.components.skill_casting import SkillCasting
        SkillCasting.cancel_button_widget["widget"] = None
        SkillCasting.cancel_button_config.value = False


class GamepadCancelCasting(CastCancelButton):
    SPEC = SPECS["gamepadcancelcasting"]

    def on_key_triggered(self, key_combination=None, event=None):
        if (not self.mapping_mode or not event or event.event_type != InputEventType.KEY_PRESS
                or not event.right_stick or not key_combination or event.key not in key_combination):
            return False
        return event.right_stick.cancel_at(self.center_x, self.center_y)
