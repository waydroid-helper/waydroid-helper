import asyncio
import time
from gettext import pgettext
from typing import TYPE_CHECKING, Any

from waydroid_helper.controller.widgets.spec import SPECS
from waydroid_helper.controller.widgets.base import control_art as art

if TYPE_CHECKING:
    from waydroid_helper.controller.widgets.components.aim import Aim

from waydroid_helper.controller.android.input import (AMotionEventAction,
                                                      AMotionEventButtons)
from waydroid_helper.controller.bindings import BindingRows
from waydroid_helper.controller.core import (
    ControllerRuntimeContext,
    Event,
    EventType,
    KeyCombination,
)
from waydroid_helper.controller.core.camera_pan import DEFAULT_BATCH_INTERVAL_S
from waydroid_helper.controller.core.control_msg import InjectTouchEventMsg
from waydroid_helper.controller.core.key_mapping import Activation
from waydroid_helper.controller.widgets.base.base_widget import BaseWidget
from waydroid_helper.controller.widgets.config import (
    create_dropdown_config,
    create_slider_config,
    create_switch_config,
)
from waydroid_helper.util.log import logger
from waydroid_helper.util.numeric import clamp


class Fire(BaseWidget):
    MAPPING_MODE_WIDTH = 30
    MAPPING_MODE_HEIGHT = 30
    EDIT_REGION_NAME = "按键映射"
    SPEC = SPECS["fire"]
    WIDGET_NAME = pgettext("Controller Widgets", "Fire")
    PLACED_HINT = pgettext(
        "Controller Widgets",
        "Place this over the fire button, activate Aim, then click to fire",
    )
    WIDGET_DESCRIPTION = pgettext(
        "Controller Widgets",
        "Activate Aim to fire with the left or right mouse button. Choose the button in Fire settings.",
    )

    def __init__(
        self,
        x: int = 0,
        y: int = 0,
        width: int = 50,
        height: int = 50,
        text: str = "",
        binding_rows: BindingRows | None = None,
        *,
        runtime_context: ControllerRuntimeContext,
    ):
        # 初始化基类，传入默认按键
        super().__init__(
            x,
            y,
            50,
            50,
            pgettext("Controller Widgets", "Fire"),
            text,
            binding_rows,
            min_width=25,
            min_height=25,
            runtime_context=runtime_context,
        )
        self._aim: Aim | None = None
        self._drag_pos: tuple[float, float] | None = None
        self._drag_device_resolution: tuple[int, int] | None = None
        self._last_sent_drag_px: tuple[int, int] | None = None
        self._drag_shot_enabled = False
        self._drag_horizontal_sensitivity = 20.0
        self._drag_vertical_sensitivity = 20.0
        self._acc_dx = 0.0
        self._acc_dy = 0.0
        self._motion_timer: asyncio.TimerHandle | None = None
        self._last_motion_flush = 0.0
        self.event_bus.subscribe(EventType.AIM_TRIGGERED, self._on_aim_triggered, subscriber=self)
        self.event_bus.subscribe(EventType.AIM_RELEASED, self._on_aim_released, subscriber=self)
        self.setup_config()

    def _on_aim_triggered(self, event: Event[None]):
        self._aim = event.source

    def _on_aim_released(self, event: Event[None]):
        if self._aim is event.source:
            self._aim = None
            self.stop_gesture()

    def setup_config(self) -> None:
        """设置配置项"""
        # 添加鼠标按键选择配置
        mouse_button_config = create_dropdown_config(
            key="mouse_button",
            label=pgettext("Controller Widgets", "Mouse Button"),
            options=["left", "right"],
            option_labels={
                "left": pgettext("Controller Widgets", "Left Button"),
                "right": pgettext("Controller Widgets", "Right Button"),
            },
            value="left",
            description=pgettext(
                "Controller Widgets", "Choose which mouse button to simulate for firing"
            ),
        )
        drag_shot_config = create_switch_config(
            key="enable_drag_shot",
            label=pgettext("Controller Widgets", "Enable Drag Shot"),
            value=False,
            description=pgettext(
                "Controller Widgets",
                "Let Fire own pointer lock while firing, so mouse movement drags the fire touch point.",
            ),
        )
        horizontal_sensitivity_config = create_slider_config(
            key="drag_horizontal_sensitivity",
            label=pgettext("Controller Widgets", "Horizontal Sensitivity"),
            value=20,
            min_value=1,
            max_value=100,
            step=1,
            description=pgettext(
                "Controller Widgets", "Adjusts horizontal drag-shot movement"
            ),
            sensitive=False,
        )
        vertical_sensitivity_config = create_slider_config(
            key="drag_vertical_sensitivity",
            label=pgettext("Controller Widgets", "Vertical Sensitivity"),
            value=20,
            min_value=1,
            max_value=100,
            step=1,
            description=pgettext(
                "Controller Widgets", "Adjusts vertical drag-shot movement"
            ),
            sensitive=False,
        )
        
        self.add_config_item(mouse_button_config)
        self.add_config_item(drag_shot_config)
        self.add_config_item(horizontal_sensitivity_config)
        self.add_config_item(vertical_sensitivity_config)
        self.add_config_change_callback("mouse_button", self._on_mouse_button_changed)
        self.add_config_change_callback(
            "enable_drag_shot", self._on_enable_drag_shot_changed
        )
        self.add_config_change_callback(
            "drag_horizontal_sensitivity",
            self._on_drag_horizontal_sensitivity_changed,
        )
        self.add_config_change_callback(
            "drag_vertical_sensitivity", self._on_drag_vertical_sensitivity_changed
        )
        self.config_manager.connect(
            "confirmed", lambda config_manager: self._update_drag_config_sensitivity()
        )
        
    def _on_mouse_button_changed(self, key: str, value: str, restoring: bool) -> None:
        name = "Mouse_Right" if value == "right" else "Mouse_Left"
        self.set_binding("default", KeyCombination.from_names([name], self.key_registry))

    def _on_enable_drag_shot_changed(
        self, key: str, value: bool, restoring: bool
    ) -> None:
        self._drag_shot_enabled = bool(value)
        self._update_drag_config_sensitivity()

    def _on_drag_horizontal_sensitivity_changed(
        self, key: str, value: float, restoring: bool
    ) -> None:
        self._drag_horizontal_sensitivity = self._coerce_sensitivity(
            value, self._drag_horizontal_sensitivity, key
        )

    def _on_drag_vertical_sensitivity_changed(
        self, key: str, value: float, restoring: bool
    ) -> None:
        self._drag_vertical_sensitivity = self._coerce_sensitivity(
            value, self._drag_vertical_sensitivity, key
        )

    def _coerce_sensitivity(self, value: Any, fallback: float, key: str) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            logger.warning("Invalid Fire %s value %r; keeping %s", key, value, fallback)
            return fallback

    def _update_drag_config_sensitivity(self) -> None:
        enabled = bool(self.get_config_value("enable_drag_shot"))
        self._drag_shot_enabled = enabled
        config_manager = self.get_config_manager()
        config_manager.set_sensitive("drag_horizontal_sensitivity", enabled)
        config_manager.set_sensitive("drag_vertical_sensitivity", enabled)


    def draw_text_content(self, cr, width, height):
        art.mouse(cr, width / 2, height / 2, min(width, height) * .24,
                  self.get_config_value("mouse_button") == "right")

    def draw_mapping_mode_content(self, cr, width, height):
        art.mouse(cr, width / 2, height / 2, min(width, height) * .27,
                  self.get_config_value("mouse_button") == "right")

    def _clear_motion_queue(self) -> None:
        if self._motion_timer is not None:
            self._motion_timer.cancel()
            self._motion_timer = None
        self._acc_dx = 0.0
        self._acc_dy = 0.0

    def on_relative_pointer_motion(self, dx: float, dy: float) -> None:
        """Accumulate Fire-owned relative pointer movement while drag shot is active."""
        if self._drag_pos is None:
            return
        self._acc_dx += dx
        self._acc_dy += dy
        now = time.monotonic()
        elapsed = now - self._last_motion_flush
        if elapsed >= DEFAULT_BATCH_INTERVAL_S:
            self._flush_drag_motion(now)
        elif self._motion_timer is None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                self._flush_drag_motion(now)
                return
            self._motion_timer = loop.call_later(
                max(0.0, DEFAULT_BATCH_INTERVAL_S - elapsed),
                self._on_motion_timer,
            )

    def _on_motion_timer(self) -> None:
        self._motion_timer = None
        self._flush_drag_motion(time.monotonic())

    def _sync_drag_resolution(self, dev_w: int, dev_h: int) -> None:
        if self._drag_pos is None:
            return
        prev = self._drag_device_resolution
        if prev is not None and prev != (dev_w, dev_h) and prev[0] > 0 and prev[1] > 0:
            self._drag_pos = self._clamp_to_surface(
                self._drag_pos[0] * dev_w / prev[0],
                self._drag_pos[1] * dev_h / prev[1],
                dev_w,
                dev_h,
            )
            self._last_sent_drag_px = None
        self._drag_device_resolution = (dev_w, dev_h)

    def _flush_drag_motion(self, now: float) -> None:
        if self._drag_pos is None:
            self._clear_motion_queue()
            return
        dx_unaccel = self._acc_dx
        dy_unaccel = self._acc_dy
        self._acc_dx = 0.0
        self._acc_dy = 0.0
        self._last_motion_flush = now
        if dx_unaccel == 0.0 and dy_unaccel == 0.0:
            return

        w, h = self.screen_geometry.get_host_resolution()
        if w <= 0 or h <= 0:
            return
        dev_w, dev_h = self.screen_geometry.get_device_resolution_for_client(w, h)
        self._sync_drag_resolution(dev_w, dev_h)
        scale_x = dev_w / w
        scale_y = dev_h / h

        delta_x = dx_unaccel * self._drag_horizontal_sensitivity / 50.0 * scale_x
        delta_y = dy_unaccel * self._drag_vertical_sensitivity / 50.0 * scale_y

        new_x, new_y = self._clamp_to_surface(
            self._drag_pos[0] + delta_x,
            self._drag_pos[1] + delta_y,
            dev_w,
            dev_h,
        )
        self._drag_pos = (new_x, new_y)
        self._touch(AMotionEventAction.MOVE)

    def _clamp_to_surface(
        self, x: float, y: float, w: int, h: int
    ) -> tuple[float, float]:
        # Drag shot has no widget/radius limit; this clamp only keeps the
        # serialized touch coordinates inside the valid Android surface.
        if w > 0:
            x = clamp(x, 0.0, float(w - 1))
        if h > 0:
            y = clamp(y, 0.0, float(h - 1))
        return x, y

    def _touch(self, action: AMotionEventAction) -> bool:
        down = action == AMotionEventAction.DOWN
        up = action == AMotionEventAction.UP
        pool = self.pointer_id_manager
        pointer_id = pool.allocate(self) if down else pool.get_allocated_id(self)
        if pointer_id is None:
            return False

        w, h = self.screen_geometry.get_host_resolution()
        resolution = self.screen_geometry.get_device_resolution_for_client(w, h)
        if self._drag_pos is None:
            x, y = int(self.center_x), int(self.center_y)
        else:
            # Drag motion is already scaled and clamped in device pixels.
            self._sync_drag_resolution(*resolution)
            w, h = resolution
            x, y = round(self._drag_pos[0]), round(self._drag_pos[1])
            if action == AMotionEventAction.MOVE and self._last_sent_drag_px == (x, y):
                return True
            self._last_sent_drag_px = (x, y)
        primary = AMotionEventButtons.PRIMARY
        msg = InjectTouchEventMsg(
            action=action,
            pointer_id=pointer_id,
            position=(x, y, w, h),
            device_resolution=resolution,
            pressure=0.0 if up else 1.0,
            action_button=primary if down or up else 0,
            buttons=0 if up else primary,
        )
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg))
        if up:
            pool.release(self)
        return True

    def on_key_triggered(self, event: Activation) -> bool:
        if self._aim is None:
            return False
        if self._drag_shot_enabled:
            if not self._aim.suspend_for(self):
                return False
            w, h = self.screen_geometry.get_host_resolution()
            dev_w, dev_h = self.screen_geometry.get_device_resolution_for_client(w, h)
            self._drag_pos = self._clamp_to_surface(
                self.center_x * dev_w / w, self.center_y * dev_h / h, dev_w, dev_h
            )
            self._drag_device_resolution = (dev_w, dev_h)
            self._last_motion_flush = 0.0
        if self._touch(AMotionEventAction.DOWN):
            return True
        self.stop_gesture()
        return False

    def on_key_released(self, event: Activation) -> None:
        if self._drag_pos is not None:
            self._flush_drag_motion(time.monotonic())
        self.stop_gesture()

    def on_pointer_unlocked(self) -> None:
        # Losing the compositor lock ends the suspended camera session too.
        if self._aim:
            self._aim.stop_gesture()

    def stop_gesture(self) -> None:
        self._clear_motion_queue()
        self._touch(AMotionEventAction.UP)
        if self._drag_pos is not None:
            self._drag_pos = None
            self._drag_device_resolution = None
            self._last_sent_drag_px = None
            if self._aim:
                self._aim.resume_from(self)
            else:
                self.runtime_context.pointer.release(self)

    def on_delete(self) -> None:
        self.stop_gesture()
        super().on_delete()
