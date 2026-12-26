"""Cancellation targets placed over the game's cancel area."""

from waydroid_helper.controller.widgets.spec import SPECS
from waydroid_helper.controller.core import Event, EventType
from waydroid_helper.controller.core.key_mapping import Activation
from waydroid_helper.controller.widgets.base.cast_cancel_button import CastCancelButton


class CancelCasting(CastCancelButton):
    SPEC = SPECS["cancelcasting"]

    def on_key_triggered(self, event: "Activation"):
        """触发取消施法"""

        self.event_bus.emit(Event(EventType.CANCEL_CASTING, self, self.center))
        return True


class GamepadCancelCasting(CastCancelButton):
    SPEC = SPECS["gamepadcancelcasting"]

    def on_key_triggered(self, event: "Activation"):
        if not self.mapping_mode or not event.right_stick:
            return False
        return event.right_stick.cancel_at(self.center_x, self.center_y)
