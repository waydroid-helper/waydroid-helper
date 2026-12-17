"""Editable camera anchor shared by mouse aim and analog camera controls."""

import math

from waydroid_helper.controller.core.camera_pan import PanBounds
from waydroid_helper.controller.core.utils import is_point_in_rect
from waydroid_helper.controller.widgets.base import control_art as art
from waydroid_helper.controller.widgets.base.decorator_contracts import ResizeAnchor
from waydroid_helper.controller.widgets.config import create_slider_config
from waydroid_helper.util.numeric import clamp


class PanAnchorMixin(ResizeAnchor):
    """Keep the editable knob inside the widget and the touch anchor proportional."""

    ANCHOR_CENTER_SNAP_PX = 4.0
    ANCHOR_RADIUS: float

    def _setup_pan_anchor(self, pan_session, cancel_followup) -> None:
        # Register both interactions together. The knob and the resize handles
        # must refer to the same proportional anchor throughout a drag.
        self.resize_anchor = self
        self.sub_handle = self
        self._reset_pan_geometry = pan_session.on_geometry_changed
        self._cancel_anchor_followup = cancel_followup
        self._anchor_drag_offset = (0.0, 0.0)
        self._resize_anchor_screen = None
        self._last_geometry = None
        for axis in ("x", "y"):
            name = f"anchor_{axis}"
            self.add_config_item(create_slider_config(
                name, f"Anchor {axis.upper()}", 0.5, 0.0, 1.0, 0.001, visible=False,
            ))
            self.add_config_change_callback(name, self._on_anchor_changed)

    def _on_anchor_changed(self, *_args):
        self.queue_draw()

    def _is_look_mode(self) -> bool:
        return True

    def _radius(self, width, height):
        return self.ANCHOR_RADIUS

    def _anchor_ratio(self, name: str) -> float:
        try:
            return clamp(float(self.get_config_value(name)), 0.0, 1.0)
        except (TypeError, ValueError):
            return 0.5

    def _anchor_ratios(self) -> tuple[float, float]:
        return self._anchor_ratio("anchor_x"), self._anchor_ratio("anchor_y")

    def _anchor_axis(self, position: float, length: float, snap: bool = False) -> float:
        center = length / 2
        margin = min(float(self.ANCHOR_RADIUS), center)
        position = clamp(position, margin, length - margin)
        if snap and abs(position - center) <= self.ANCHOR_CENTER_SNAP_PX:
            return center
        return position

    def _anchor_local_coords_for_size(self, width, height):
        rx, ry = self._anchor_ratios()
        return self._anchor_axis(width * rx, width), self._anchor_axis(height * ry, height)

    @property
    def anchor_local_x(self):
        if not self._is_look_mode():
            return self.width / 2.0
        return self._anchor_local_coords_for_size(self.width, self.height)[0]

    @property
    def anchor_local_y(self):
        if not self._is_look_mode():
            return self.height / 2.0
        return self._anchor_local_coords_for_size(self.width, self.height)[1]

    def snapshot_editor(self, snapshot):
        # Draw the range behind the knob without rasterizing the whole pan area.
        if self._is_look_mode() and (self.is_selected or self.is_hovered):
            width, height = self.get_width(), self.get_height()
            anchor = self._anchor_local_coords_for_size(width, height)
            art.snapshot_range_guides(snapshot, width, height, anchor, self.is_selected)
        super().snapshot_editor(snapshot)

    def get_resize_handle_anchor(self, width, height):
        if not self._is_look_mode():
            return width / 2.0, height / 2.0
        return self._anchor_local_coords_for_size(width, height)

    def contains_pan_anchor(self, x, y):
        """In camera-pan mode, leave the pan rectangle transparent until selected."""
        if self.mapping_mode:
            return False
        width = self.get_width() or self.width
        height = self.get_height() or self.height
        if not self._is_look_mode() or self.is_selected:
            return is_point_in_rect(x, y, 0, 0, width, height)
        ax, ay = self._anchor_local_coords_for_size(width, height)
        if math.hypot(x - ax, y - ay) <= self._radius(width, height):
            return True
        return self.is_point_in_delete_button(x, y) or self.is_point_in_settings_button(
            x, y
        )

    def _set_anchor_local_coords(self, local_x, local_y, *, snap_center=False):
        if self.width <= 0 or self.height <= 0:
            return
        ax = self._anchor_axis(float(local_x), self.width, snap_center)
        ay = self._anchor_axis(float(local_y), self.height, snap_center)
        self.set_config_value("anchor_x", ax / self.width)
        self.set_config_value("anchor_y", ay / self.height)

    def on_resize_started(self):
        # Always resize relative to the original screen position. Incremental
        # clamping at a narrow edge would otherwise permanently move the anchor
        # when the user drags the edge back out in the same gesture.
        if not self._is_look_mode():
            self._resize_anchor_screen = None
            return
        rx, ry = self._anchor_ratios()
        self._resize_anchor_screen = (
            self.x + self.width * rx,
            self.y + self.height * ry,
        )

    def on_resize_finished(self):
        self._resize_anchor_screen = None

    def on_bounds_resized(self, old_x, old_y, old_width, old_height):
        if not self._is_look_mode() or self.width <= 0 or self.height <= 0:
            return
        if self._resize_anchor_screen is not None:
            screen_ax, screen_ay = self._resize_anchor_screen
        else:
            rx, ry = self._anchor_ratios()
            screen_ax = old_x + old_width * rx
            screen_ay = old_y + old_height * ry
        self._set_anchor_local_coords(screen_ax - self.x, screen_ay - self.y)

    def hit_test_sub_handle(self, x, y):
        if self.mapping_mode or not self._is_look_mode():
            return None
        if self.is_point_in_delete_button(x, y) or self.is_point_in_settings_button(
            x, y
        ):
            return None
        ax, ay = self._anchor_local_coords_for_size(self.width, self.height)
        if math.hypot(x - ax, y - ay) <= self._radius(self.width, self.height):
            return "anchor"
        return None

    def start_sub_handle_drag(self, handle_id, x, y):
        if handle_id != "anchor" or not self._is_look_mode():
            return
        ax, ay = self._anchor_local_coords_for_size(self.width, self.height)
        self._anchor_drag_offset = (ax - x, ay - y)

    def handle_sub_handle_motion(self, local_x, local_y):
        if not self._is_look_mode():
            return
        ox, oy = self._anchor_drag_offset
        self._set_anchor_local_coords(
            local_x + ox, local_y + oy, snap_center=True
        )

    def finish_sub_handle_drag(self):
        self._anchor_drag_offset = (0.0, 0.0)

    def _look_button_bounds(self, angle):
        return self._edit_controls.bounds_at_angle(
            self.width, self.height, angle, self._radius(self.width, self.height),
            center=self._anchor_local_coords_for_size(self.width, self.height),
        )

    def get_delete_button_bounds(self):
        if not self._is_look_mode():
            return super().get_delete_button_bounds()
        return self._look_button_bounds(-math.pi / 4)

    def get_settings_button_bounds(self):
        if not self._is_look_mode():
            return super().get_settings_button_bounds()
        return self._look_button_bounds(math.pi / 4)

    def _current_pan_bounds(self) -> PanBounds | None:
        host_w, host_h = self.screen_geometry.get_host_resolution()
        if host_w <= 0 or host_h <= 0:
            return None
        dev_w, dev_h = self.screen_geometry.get_device_resolution_for_client(
            host_w, host_h
        )
        geometry = ((host_w, host_h), (dev_w, dev_h))
        if self._last_geometry is not None and self._last_geometry != geometry:
            self._cancel_anchor_followup()
            self._reset_pan_geometry()
        self._last_geometry = geometry

        # Use the stored proportional anchor directly for Android touch
        # injection so layout scaling never shifts the touch start point inward
        # toward the knob's drawing margin.
        ratio_x, ratio_y = self._anchor_ratios()
        return PanBounds.from_host_rect(
            self.x,
            self.y,
            self.width,
            self.height,
            ratio_x,
            ratio_y,
            (host_w, host_h),
            (dev_w, dev_h),
        )
