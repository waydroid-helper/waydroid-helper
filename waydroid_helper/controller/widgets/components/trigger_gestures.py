"""Touch gestures controlled by the absolute position of an analog trigger."""

from bisect import bisect_left, bisect_right
from gettext import gettext as _
from math import dist

from waydroid_helper.controller.widgets.spec import SPECS
from waydroid_helper.controller.android.input import AMotionEventAction as Motion
from waydroid_helper.controller.widgets.base import control_art as art
from waydroid_helper.controller.widgets.base.draw_overlay import snapshot_artwork
from waydroid_helper.controller.widgets.base.trigger_path import TriggerPath
from waydroid_helper.controller.widgets.base.trigger_thresholds import TriggerThresholds
from waydroid_helper.controller.widgets.config import create_slider_config
from waydroid_helper.util.numeric import clamp


class TriggerSlider(TriggerPath):
    SPEC = SPECS["triggerslider"]
    WIDGET_NAME = _("Trigger slider")
    WIDGET_DESCRIPTION = _("Squeeze or release a trigger to drag in either direction along the drawn path.")
    PLACEMENT_HINT = _("Draw the slider path, then squeeze the trigger to bind it")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.add_config_item(create_slider_config("deadzone", _("Dead zone (%)"), 4, 0, 40))

    def _move(self, point):
        if self.contacts[0] != tuple(map(round, point)):
            self.touch(0, Motion.MOVE, *point)

    def apply_travel(self, travel):
        deadzone = self.get_config_value("deadzone") / 100
        fraction = max(0.0, travel - deadzone) / (1 - deadzone)
        if not self.contacts:
            if fraction == 0:
                return
            self.points = [(self.x + px * self.width, self.y + py * self.height)
                           for px, py in self.placed_points()]
            if not self.touch(0, Motion.DOWN, *self.points[0]):
                return
            self.lengths = [0.0]
            for start, end in zip(self.points, self.points[1:]):
                self.lengths.append(self.lengths[-1] + dist(start, end))
            self.previous = 0.0

        # Traverse every crossed bend in either direction, even if a device
        # jumps across several vertices in one sample. Binary search keeps
        # slow, precise moves independent of the size of the recorded path.
        offset = fraction * self.lengths[-1]
        if offset >= self.previous:
            crossed = range(bisect_right(self.lengths, self.previous), bisect_left(self.lengths, offset))
        else:
            crossed = range(bisect_left(self.lengths, self.previous) - 1,
                            bisect_right(self.lengths, offset) - 1, -1)
        for index in crossed:
            self._move(self.points[index])
        index = min(len(self.points) - 2, bisect_right(self.lengths, offset) - 1)
        span = self.lengths[index + 1] - self.lengths[index]
        t = (offset - self.lengths[index]) / span if span else 0
        x, y = self.points[index]
        nx, ny = self.points[index + 1]
        self._move((x + (nx - x) * t, y + (ny - y) * t))
        self.previous = offset
        if fraction == 0:
            self.stop_gesture()


class DualStageTrigger(TriggerPath):
    SPEC = SPECS["dualstagetrigger"]
    DEFAULT_TRIGGER = "Pad_LT"
    WIDGET_NAME = _("Dual-stage trigger")
    WIDGET_DESCRIPTION = _("Hold the first point on a soft pull and add the second point on a full pull.")
    PLACEMENT_HINT = _("Drag from the soft-pull target to the full-pull target, then squeeze the trigger")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.add_config_item(TriggerThresholds("thresholds", _("Trigger thresholds"), value=[25, 85]))

    def set_recorded_path(self, points, duration, canvas_width, canvas_height):
        return super().set_recorded_path([points[0], points[-1]], duration, canvas_width, canvas_height)

    def draw_widget_content(self, cr, width, height):
        super().draw_widget_content(cr, width, height)
        # Use the side opposite the first contact. Reserve one disc diameter
        # on the left for its label when the screen clips the control.
        x, y = self.keycap_center
        above = self.placed_points()[0][1] * height <= y
        art.caption(cr, max(18, x - 10), y + (8 if above else -8), "2", 8)

    def snapshot_editor(self, snapshot):
        super().snapshot_editor(snapshot)
        # Distant contacts need only two small textures when the guide is hidden.
        snapshot_artwork(self, snapshot, self._draw_first_target)

    def _draw_first_target(self, cr, width, height):
        px, py = self.placed_points()[0]
        point = (px * width, py * height)
        x = clamp(point[0], 10, width - 10)
        y = clamp(point[1], 10, height - 10)

        # Reserve the keycap and its two buttons as a single rectangle.
        # Move only the label, keeping the recorded contact at the line tip.
        cx, cy = self.keycap_center
        left = cx - self.KEYCAP_HALF_WIDTH - 10
        sx, sy, sw, sh = self.get_settings_button_bounds()
        right = sx + sw + 10
        top = self.get_delete_button_bounds()[1] - 10
        bottom = sy + sh + 10
        if left < x < right and top < y < bottom:
            edges = [(left, y), (right, y), (x, top), (x, bottom)]
            x, y = min(
                ((u, v) for u, v in edges if 10 <= u <= width - 10 and 10 <= v <= height - 10),
                key=lambda pos: dist(point, pos),
                default=(9, 9 if point[1] <= cy else height - 9),
            )

        distance = dist(point, (x, y))
        if distance > 9:
            cr.set_source_rgb(0.45, 0.86, 1)
            cr.set_line_width(1)
            cr.move_to(x + 9 * (point[0] - x) / distance, y + 9 * (point[1] - y) / distance)
            cr.line_to(*point)
            cr.stroke()
            art.disc(cr, *point, 2, (0.45, 0.86, 1, 1))
        art.disc(cr, x, y, 9, art.BODY, art.OUTLINE)
        art.caption(cr, x, y, "1", 10)

    def apply_travel(self, travel):
        percent = travel * 100
        thresholds = self.get_config_value("thresholds")
        # Release the deep stage before its prerequisite. A three-point
        # hysteresis band prevents chatter around either activation threshold.
        for finger in (1, 0):
            if finger in self.contacts and percent <= max(0, thresholds[finger] - 3):
                self.touch(finger, Motion.UP, *self.contacts[finger])
        for finger, threshold in enumerate(thresholds):
            if finger not in self.contacts and percent >= threshold:
                px, py = self.placed_points()[finger]
                if not self.touch(finger, Motion.DOWN, self.x + px * self.width, self.y + py * self.height):
                    break
