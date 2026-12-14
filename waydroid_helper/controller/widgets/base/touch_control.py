"""Shared drawing and contact lifetime for controls that synthesize gestures."""

from waydroid_helper.controller.android.input import AMotionEventAction, AMotionEventButtons
from waydroid_helper.controller.core.control_msg import InjectTouchEventMsg, TouchDownGroup, TouchMoveFrame
from waydroid_helper.controller.core.event_bus import Event, EventType
from waydroid_helper.controller.widgets.base.base_widget import BaseWidget
from waydroid_helper.util.numeric import clamp


def emit_primary_touch(
    control: BaseWidget,
    action: AMotionEventAction,
    pointer_id: int | None,
    position: tuple[float, float],
    *,
    size: tuple[int, int] | None = None,
    replaceable: bool = False,
) -> bool:
    """Send a primary-button touch for a contact already owned by the caller.

    The caller decides when to acquire and recycle its ID. A repeating click
    reserves one ID for the burst, while macros reserve one per position. In
    particular, an unmatched release must never allocate a new pointer.
    """
    if pointer_id is None:
        return False
    w, h = size or control.screen_geometry.get_host_resolution()
    x, y = position
    up = action == AMotionEventAction.UP
    message = InjectTouchEventMsg(
        action=action,
        pointer_id=pointer_id,
        position=(int(x), int(y), w, h),
        device_resolution=control.screen_geometry.get_device_resolution_for_client(w, h),
        pressure=0.0 if up else 1.0,
        action_button=AMotionEventButtons.PRIMARY,
        buttons=0 if up else AMotionEventButtons.PRIMARY,
    )
    control.event_bus.emit(Event(EventType.CONTROL_MSG, control, message, replaceable=replaceable))
    return True


class PositionedTouchControl(BaseWidget):
    """A control whose single contact follows a moving point in host coordinates."""

    _current_position: tuple[float, float]

    def _emit_touch_event(
        self, action: AMotionEventAction, position: tuple[float, float] | None = None,
        *, replaceable: bool = False,
    ) -> None:
        emit_primary_touch(
            self, action, self.pointer_id_manager.get_allocated_id(self),
            self._current_position if position is None else position, replaceable=replaceable,
        )


class TouchControl(BaseWidget):
    MIN_WIDTH = MIN_HEIGHT = 32
    MAPPING_MODE_WIDTH = 68
    MAPPING_MODE_HEIGHT = 36

    def __init__(
        self,
        x=0,
        y=0,
        width=100,
        height=100,
        text="",
        default_keys=None,
        *,
        runtime_context
    ):
        super().__init__(
            x,
            y,
            width,
            height,
            self.WIDGET_NAME,
            text,
            default_keys,
            min_width=self.MIN_WIDTH,
            min_height=self.MIN_HEIGHT,
            runtime_context=runtime_context,
        )
        self.contacts = {}

    def touch(self, finger, action, x, y, *, replaceable=False):
        message = self._prepare_touch(finger, action, x, y, replaceable=replaceable)
        if message is None:
            return False
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, message, replaceable=replaceable))
        return True

    def touch_pair(self, action, first, second):
        left = self._prepare_touch(0, action, *first)
        if left is None:
            return False
        right = self._prepare_touch(1, action, *second)
        if right is None:
            if action == AMotionEventAction.DOWN:
                self.contacts.pop(0)
                self.pointer_id_manager.release((self, 0))
            return False
        message = (
            TouchDownGroup((left, right)) if action == AMotionEventAction.DOWN
            else TouchMoveFrame((left, right))
        )
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, message))
        return True

    def _prepare_touch(self, finger, action, x, y, *, replaceable=False):
        # Each finger owns a distinct pool slot until its final UP. A MOVE or
        # cleanup after pool exhaustion must never create a new Android contact.
        w, h = self.screen_geometry.get_host_resolution()
        x, y = clamp(round(x), 0, w - 1), clamp(round(y), 0, h - 1)
        if replaceable and action == AMotionEventAction.MOVE and self.contacts.get(finger) == (x, y):
            return None
        owner = (self, finger)
        pointer = self.pointer_id_manager.get_allocated_id(owner)
        if action == AMotionEventAction.DOWN:
            if pointer is not None:
                return None
            pointer = self.pointer_id_manager.allocate(owner)
        if pointer is None:
            return None
        up = action == AMotionEventAction.UP
        message = InjectTouchEventMsg(
            action,
            pointer,
            (x, y, w, h),
            self.screen_geometry.get_device_resolution_for_client(w, h),
            0.0 if up else 1.0,
            0,
            0 if up else 1,
        )
        if up:
            self.contacts.pop(finger, None)
            self.pointer_id_manager.release(owner)
        else:
            self.contacts[finger] = (x, y)
        return message

    def stop_gesture(self):
        for finger, position in list(self.contacts.items()):
            self.touch(finger, AMotionEventAction.UP, *position)

    def set_mapping_mode(self, mapping_mode):
        if not mapping_mode:
            self.stop_gesture()
        super().set_mapping_mode(mapping_mode)

    def on_delete(self):
        self.stop_gesture()
        super().on_delete()
