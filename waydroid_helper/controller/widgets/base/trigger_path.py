"""Bindings and contact lifetime for paths driven by physical trigger travel."""

from gettext import gettext as _

from waydroid_helper.controller.core.key_system import bound_trigger
from waydroid_helper.controller.core.event_bus import EventType
from waydroid_helper.controller.widgets.base.placed_path import PlacedPath
from waydroid_helper.controller.widgets.base.touch_control import TouchControl


class TriggerPath(PlacedPath, TouchControl):
    PLACED_HINT = _(
        "Squeeze the trigger you want to bind to this path"
    )

    def do_contains(self, x, y):
        # PyGObject installs virtual methods from the GObject class dictionary.
        # A plain Python mixin alone would leave the entire path rectangle clickable.
        return self.path_contains(x, y)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.device = None
        self.event_bus.subscribe(EventType.GAMEPAD_TRIGGER, self._axis, subscriber=self)

    def _axis(self, event):
        sample = event.data
        if not self.mapping_mode or not sample.analog or sample.name != bound_trigger(self.binding_rows["default"]):
            return
        if self.device is not None and self.device != sample.device:
            return
        if sample.travel is None:
            # Losing focus or unplugging the owner cancels at the current point.
            # Replaying a slider's return path here could activate other targets.
            self.stop_gesture()
            return
        self.apply_travel(sample.travel)
        self.device = sample.device if self.contacts else None

    def stop_gesture(self):
        super().stop_gesture()
        self.device = None

    def apply_travel(self, travel):
        raise NotImplementedError
