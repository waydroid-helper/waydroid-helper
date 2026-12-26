"""Play timed multi-finger paths in the geometry of a placed mapping control."""

from bisect import bisect_right
import math
import time
from gettext import gettext as _

from gi.repository import GLib

from waydroid_helper.controller.android.input import AMotionEventAction as Motion
from waydroid_helper.controller.widgets.base import control_art as art
from waydroid_helper.controller.widgets.base.touch_control import TouchControl
from waydroid_helper.controller.widgets.config import create_slider_config


class TimedGesture(TouchControl):
    DEFAULT_DURATION = 300

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timer = 0
        self.wheel_direction: str | None = None
        self.next_notch = None
        self.add_config_item(
            create_slider_config(
                "duration",
                _("Gesture duration (ms)"),
                self.DEFAULT_DURATION,
                16,
                3000,
                1,
            )
        )

    def draw_widget_content(self, cr, width, height):
        super().draw_widget_content(cr, width, height)
        cr.set_source_rgba(0.56, 0.87, 1, 0.98)
        for path in self.paths(False):
            art.guide(
                cr, [(7 + x * (width - 14), 7 + y * (height - 14)) for x, y in path]
            )

    def paths(self, reverse):
        raise NotImplementedError

    def on_key_triggered(self, event):
        wheel = event.key.is_wheel
        if wheel and self.timer and self.wheel_direction == event.key.name:
            # Real wheels can report several notches in one frame. Restarting
            # at the origin for every notch would cancel the stroke before a
            # MOVE reaches Android. Queue at most one more complete stroke.
            self.next_notch = event
            return True
        self.stop_gesture()
        self.wheel_direction = event.key.name if wheel else None
        reverse = event.row == "reverse"
        self.tracks = []
        for track in self.paths(reverse):
            points = [
                (self.x + x * self.width, self.y + y * self.height) for x, y in track
            ]
            # Parameterize by distance so densely sampled corners in a drawn
            # stroke do not slow down compared to a long straight segment.
            lengths = [0.0]
            for start, end in zip(points, points[1:]):
                lengths.append(lengths[-1] + math.dist(start, end))
            self.tracks.append((points, lengths))
        origins = [points[0] for points, _ in self.tracks]
        if len(origins) == 2:
            started = self.touch_pair(Motion.DOWN, *origins)
        else:
            started = all(self.touch(finger, Motion.DOWN, *origin) for finger, origin in enumerate(origins))
        if not started:
            self.stop_gesture()
            return False
        self.next_vertices = [1] * len(self.tracks)
        pause_ms = self.get_config_value("pause") or 0
        self.duration_ms = self.get_config_value("duration")
        self.started = time.monotonic() + pause_ms / 1000
        self.last_update = self.started
        source = GLib.timeout_source_new(16)
        source.set_callback(self._advance)
        source.set_ready_time(GLib.get_monotonic_time() + round((pause_ms + 16) * 1000))
        self.timer = source.attach(None)
        return True

    def _advance(self, *_):
        now = time.monotonic()
        # Keep the remaining path paced after a busy frame. Crossed vertices
        # still reach Android before the interpolated sample.
        self.started += max(0, now - self.last_update - 0.05)
        self.last_update = now
        fraction = min(
            1,
            max(
                0,
                (now - self.started)
                * 1000
                / self.duration_ms,
            ),
        )
        positions = []
        at_endpoint = True
        for finger, (points, lengths) in enumerate(self.tracks):
            distance = fraction * lengths[-1]
            i = min(len(points) - 2, bisect_right(lengths, distance) - 1)
            # GTK frame deadlines can skip several recorded vertices. Deliver
            # crossed vertices in order before interpolating the current MOVE,
            # otherwise a short turn or a reversal disappears during playback.
            while self.next_vertices[finger] <= i:
                self.touch(finger, Motion.MOVE, *points[self.next_vertices[finger]])
                self.next_vertices[finger] += 1
            portion = (
                (distance - lengths[i]) / (lengths[i + 1] - lengths[i])
                if lengths[i + 1] > lengths[i]
                else 1
            )
            x, y = points[i]
            nx, ny = points[i + 1]
            position = round(x + (nx - x) * portion), round(y + (ny - y) * portion)
            positions.append(position)
            if i != len(points) - 2 or position != (round(nx), round(ny)):
                at_endpoint = False
        # Reserve the last pixel for the release frame. Android can retain
        # an extrapolated position across repeated stationary MOVE samples.
        if at_endpoint and fraction < 1:
            return GLib.SOURCE_CONTINUE
        if len(positions) == 2:
            self.touch_pair(Motion.MOVE, *positions)
        else:
            for finger, position in enumerate(positions):
                self.touch(finger, Motion.MOVE, *position)
        if fraction == 1:
            self.timer = 0
            pending = self.next_gesture()
            self.stop_gesture()
            if pending is not None:
                self.on_key_triggered(pending)
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def next_gesture(self):
        return self.next_notch

    def stop_gesture(self):
        self.next_notch = None
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        super().stop_gesture()
