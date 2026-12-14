"""Forward independent touchscreen contacts to Android."""

from collections.abc import Callable, Hashable

from waydroid_helper.controller.android.input import AMotionEventAction as Motion
from waydroid_helper.controller.core.control_msg import InjectTouchEventMsg
from waydroid_helper.controller.core.event_bus import Event, EventType
from waydroid_helper.controller.core.runtime import ControllerRuntimeContext
from waydroid_helper.util.numeric import clamp


class TouchDefault:
    def __init__(
        self, context: ControllerRuntimeContext, is_only_touch: Callable[[int], bool] | None
    ):
        self._bus = context.event_bus
        self._geometry = context.screen_geometry
        self._pool = context.pointer_id_manager
        self._is_only_touch = is_only_touch
        self._contacts: dict[Hashable, InjectTouchEventMsg] = {}

    def reset(self) -> None:
        # The window resets the Android stream on disconnect, focus loss,
        # mode changes and display changes. Ignore late updates until DOWN.
        for sequence in self._contacts:
            self._pool.release((self, sequence))
        self._contacts.clear()

    def process(
        self, sequence: Hashable, action: Motion, position: tuple[int, int] | None
    ) -> None:
        previous = self._contacts.get(sequence)
        if action == Motion.DOWN:
            if previous is not None or position is None:
                return
            w, h = self._geometry.get_host_resolution()
            x, y = position
            if not (0 <= x < w and 0 <= y < h):
                return
            pointer = self._pool.allocate((self, sequence))
            if pointer is None:
                return
            resolution = self._geometry.get_device_resolution_for_client(w, h)
        else:
            if previous is None:
                return
            pointer = previous.pointer_id
            resolution = previous.device_resolution
            last_x, last_y, w, h = previous.position
            if position is not None:
                x, y = position
                if not (0 <= x < w and 0 <= y < h):
                    x = clamp(x, 0, w - 1)
                    y = clamp(y, 0, h - 1)
            else:
                x, y = last_x, last_y
            if action == Motion.MOVE and x == last_x and y == last_y:
                return
            # GTK cancels one sequence at a time. Android CANCEL would also
            # abort every other finger, including held keys and mouse drags.
            if action == Motion.CANCEL and (
                self._is_only_touch is None or not self._is_only_touch(pointer)
            ):
                action = Motion.UP

        ending = action in (Motion.UP, Motion.CANCEL)
        message = InjectTouchEventMsg(
            action, pointer, (x, y, w, h), resolution, 0.0 if ending else 1.0, 0, 0
        )
        if ending:
            del self._contacts[sequence]
            self._pool.release((self, sequence))
        else:
            self._contacts[sequence] = message
        self._bus.emit(
            Event(EventType.CONTROL_MSG, self, message, replaceable=action == Motion.MOVE)
        )
