"""Collect a single mouse stroke over the actual Android viewport."""

import math
import time

from gi.repository import Gdk, Gtk

from waydroid_helper.controller.widgets.base import control_art as art
from waydroid_helper.util.numeric import clamp


class SwipePlacement(Gtk.Widget):
    def __init__(self, completed, cancelled, endpoints_only=False):
        super().__init__(hexpand=True, vexpand=True, focusable=True, overflow=Gtk.Overflow.HIDDEN)
        self.cancelled = cancelled
        self.endpoints_only = endpoints_only
        self.completed = completed
        self.points = []
        self.set_cursor_from_name("crosshair")
        drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._update)
        drag.connect("drag-end", self._end)
        drag.connect("cancel", lambda *_: self._reset())
        self.add_controller(drag)

    def _reset(self):
        # A completion callback may keep the finished samples for replay.
        self.points = []
        self.queue_draw()

    def _point(self, x, y):
        return (
            clamp(x, 0, self.get_width() - 1),
            clamp(y, 0, self.get_height() - 1),
        )

    def _begin(self, gesture, x, y):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.origin = (x, y)
        self.started = time.monotonic()
        self.points = [self._point(x, y)]

    def _update(self, gesture, dx, dy):
        if not self.points:
            return
        point = self._point(self.origin[0] + dx, self.origin[1] + dy)
        if point != self.points[-1]:
            if self.endpoints_only:
                self.points[1:] = [point]
            else:
                self.points.append(point)
            self.queue_draw()

    def _end(self, gesture, dx, dy):
        self._update(gesture, dx, dy)
        # A closed loop can have identical endpoints. Measure travel from the
        # origin over all samples, so a click is rejected but a loop survives.
        if any(math.dist(self.points[0], p) >= 3 for p in self.points):
            self.completed(self.points, round((time.monotonic() - self.started) * 1000))
        self._reset()

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        art.snapshot_path(snapshot, self.points, 2)
