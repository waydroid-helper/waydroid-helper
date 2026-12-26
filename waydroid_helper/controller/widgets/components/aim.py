from __future__ import annotations

import asyncio
import time
from gettext import gettext as _, pgettext
from typing import TYPE_CHECKING, Any

from waydroid_helper.controller.widgets.spec import SPECS
from waydroid_helper.controller.bindings import BindingRows
from waydroid_helper.controller.core import (
    ControllerRuntimeContext,
    Event,
    EventType,
)
from waydroid_helper.controller.core.camera_pan import (
    CameraPanState,
    PanBounds,
)
from waydroid_helper.controller.widgets.base import control_art as art
from waydroid_helper.controller.widgets.base.pan_control import PanControl
from waydroid_helper.controller.widgets.config import (
    create_slider_config,
    create_switch_config,
)
from waydroid_helper.util.log import logger

if TYPE_CHECKING:
    from waydroid_helper.controller.core.key_mapping import Activation
    from waydroid_helper.controller.platform import PointerTarget
    from waydroid_helper.controller.widgets.base.base_widget import EditableRegion


class Aim(PanControl):
    MIN_WIDTH = MIN_HEIGHT = 80
    # The look area stays active for input but is visible only in the editor.
    HAS_MAPPING_HINT = False
    MAPPING_MODE_WIDTH = 40
    MAPPING_MODE_HEIGHT = 30
    SPEC = SPECS["aim"]
    WIDGET_NAME = pgettext("Controller Widgets", "Aim")
    PLACED_HINT = pgettext(
        "Controller Widgets",
        "Place this in the camera area and bind a key to activate mouse aiming",
    )
    WIDGET_DESCRIPTION = pgettext(
        "Controller Widgets",
        "FPS staple: drag to game's view area, pair with Fire for mouse-aim shooting. Resize box to match in-game rotation zone.",
    )

    # 固定圆形区域大小
    CIRCLE_SIZE = 50
    CIRCLE_RADIUS = 25
    ANCHOR_RADIUS = CIRCLE_RADIUS

    def __init__(
        self,
        x: int = 0,
        y: int = 0,
        width: int = 200,
        height: int = 150,
        text: str = "",
        binding_rows: BindingRows | None = None,
        *,
        runtime_context: ControllerRuntimeContext,
    ):
        super().__init__(
            x,
            y,
            width,
            height,
            text,
            binding_rows,
            runtime_context=runtime_context,
        )

        self._flush_timer: asyncio.TimerHandle | None = None
        self._flush_deadline: float | None = None
        self._idle_timer: asyncio.TimerHandle | None = None
        self._last_flush_time: float = 0.0

        # 配置
        self.setup_config()

        # 事件订阅
        self.event_bus.subscribe(
            EventType.ENTER_STARING, self._handle_enter_staring, subscriber=self
        )
        self.event_bus.subscribe(
            EventType.EXIT_STARING, self._handle_exit_staring, subscriber=self
        )

    def setup_config(self) -> None:
        """设置配置项"""
        sensitivity_config = create_slider_config(
            key="sensitivity",
            label=pgettext("Controller Widgets", "Sensitivity"),
            value=20,
            min_value=1,
            max_value=100,
            step=1,
            description=pgettext(
                "Controller Widgets", "Adjusts the sensitivity of aim movement"
            ),
        )
        reset_delay_config = create_slider_config(
            key="reset_delay_ms",
            label=pgettext("Controller Widgets", "Reset delay (ms)"),
            value=0,
            min_value=0,
            max_value=60,
            step=1,
            description=pgettext(
                "Controller Widgets",
                "Wait time between lifting and re-pressing the virtual finger at the boundary. Try 24 ms if camera movement stalls on reset.",
            ),
        )
        auto_release_config = create_switch_config(
            key="auto_release_on_idle",
            label=pgettext("Controller Widgets", "Release finger when idle"),
            value=False,
            description=pgettext(
                "Controller Widgets",
                "Automatically lift the virtual camera finger after the mouse stays still, returning it to the start point for the next move.",
            ),
        )
        idle_release_delay_config = create_slider_config(
            key="idle_release_delay_ms",
            label=pgettext("Controller Widgets", "Idle release delay (ms)"),
            value=300,
            min_value=50,
            max_value=2000,
            step=50,
            description=pgettext(
                "Controller Widgets",
                "Time to wait without mouse movement before lifting the virtual camera finger.",
            ),
            sensitive=False,
        )
        self.add_config_item(sensitivity_config)
        self.add_config_item(
            create_switch_config("hold_to_look", _("Hold to look around"), False)
        )
        self.add_config_item(reset_delay_config)
        self.add_config_item(auto_release_config)
        self.add_config_item(idle_release_delay_config)

        self.add_config_change_callback(
            "reset_delay_ms", self._on_reset_delay_changed
        )
        self.add_config_change_callback(
            "auto_release_on_idle", self._on_idle_release_config_changed
        )
        self.add_config_change_callback(
            "idle_release_delay_ms", self._on_idle_release_config_changed
        )
        self.config_manager.connect(
            "confirmed", lambda *_: self._sync_idle_release_config()
        )
        self._sync_idle_release_config()

    def _on_reset_delay_changed(self, key: str, value: float, restoring: bool) -> None:
        try:
            self._pan_session.set_reset_delay_ms(float(value))
        except (TypeError, ValueError):
            logger.warning("Invalid Aim reset_delay_ms value: %r", value)

    def _sync_idle_release_config(self) -> None:
        enabled = bool(self.get_config_value("auto_release_on_idle"))
        self.config_manager.set_sensitive("idle_release_delay_ms", enabled)
        if not enabled:
            self._cancel_idle_timer()
        elif self._pan_session.state == CameraPanState.CONTACT and self._flush_timer is None:
            self._schedule_idle_release()

    def _on_idle_release_config_changed(
        self, key: str, value: Any, restoring: bool
    ) -> None:
        self._sync_idle_release_config()

    def _cancel_flush_timer(self) -> None:
        if self._flush_timer is not None:
            self._flush_timer.cancel()
            self._flush_timer = None
        self._flush_deadline = None

    def _cancel_idle_timer(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _cancel_timers(self) -> None:
        self._cancel_flush_timer()
        self._cancel_idle_timer()

    def _idle_release_delay_s(self) -> float | None:
        if not self.get_config_value("auto_release_on_idle"):
            return None
        raw = self.get_config_value("idle_release_delay_ms")
        try:
            delay_ms = float(raw) if raw is not None else 300.0
        except (TypeError, ValueError):
            delay_ms = 300.0
        return max(0.05, delay_ms / 1000.0)

    def _schedule_idle_release(self) -> None:
        self._cancel_idle_timer()
        if self._pan_session.state != CameraPanState.CONTACT:
            return
        delay_s = self._idle_release_delay_s()
        if delay_s is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._idle_timer = loop.call_later(delay_s, self._on_idle_timer)

    def _on_idle_timer(self) -> None:
        self._idle_timer = None
        if not self.steering or self._flush_timer is not None:
            return
        self._pan_session.release_if_idle()

    def _schedule_pan_followup(self, delay_s: float) -> None:
        delay = max(0.0, float(delay_s))
        now = time.monotonic()
        deadline = now + delay
        if (
            self._flush_timer is not None
            and self._flush_deadline is not None
            and self._flush_deadline <= deadline + 1e-4
        ):
            return
        self._cancel_flush_timer()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._flush_deadline = deadline
        self._flush_timer = loop.call_later(delay, self._on_flush_timer)

    def _on_flush_timer(self) -> None:
        self._flush_timer = None
        self._flush_deadline = None
        self._run_flush()

    def _cancel_pan_followup(self) -> None:
        self._cancel_timers()

    def on_relative_pointer_motion(self, dx: float, dy: float) -> None:
        """Accumulate raw relative motion and drive the single pan scheduler."""
        if not self.steering:
            return

        bounds = self._current_pan_bounds()
        if bounds is None:
            return

        sensitivity = self.get_config_value("sensitivity")
        host_dx = dx * sensitivity / 50.0
        host_dy = dy * sensitivity / 50.0
        dev_dx, dev_dy = bounds.scale_delta(host_dx, host_dy)

        if not self._pan_session.add_delta(dev_dx, dev_dy, bounds):
            return

        self._cancel_idle_timer()

        if self._pan_session.state == CameraPanState.RESET_WAIT:
            # Wait for the active reset timer rather than cutting the delay short.
            return

        now = time.monotonic()
        elapsed = now - self._last_flush_time
        if (
            self._pan_session.state == CameraPanState.ARMED
            or elapsed >= self._pan_session.batch_interval_s
        ):
            self._run_flush(now=now, bounds=bounds)
        else:
            self._schedule_pan_followup(self._pan_session.batch_interval_s - elapsed)

    def _run_flush(
        self,
        *,
        now: float | None = None,
        bounds: PanBounds | None = None,
    ) -> None:
        if not self.steering:
            self._cancel_timers()
            return

        active_bounds = bounds if bounds is not None else self._current_pan_bounds()
        if active_bounds is None:
            return

        ts = time.monotonic() if now is None else now
        self._last_flush_time = ts
        result = self._pan_session.flush(ts, active_bounds)
        if result.needs_followup and result.followup_delay_s is not None:
            self._cancel_idle_timer()
            self._schedule_pan_followup(result.followup_delay_s)
        elif self._pan_session.state == CameraPanState.CONTACT:
            self._schedule_idle_release()
        else:
            self._cancel_idle_timer()

    def draw_widget_content(self, cr, width, height):
        ax, ay = self._anchor_local_coords_for_size(width, height)
        art.disc(cr, ax, ay, self.CIRCLE_RADIUS, art.BODY, art.OUTLINE)
        art.sights(cr, ax, ay, self.CIRCLE_RADIUS)

    def draw_selection_border(self, cr, width, height):
        ax, ay = self._anchor_local_coords_for_size(width, height)
        art.ring(cr, ax, ay, self.CIRCLE_RADIUS, self.is_selected)

    @property
    def steering(self) -> bool:
        return self._pan_session.state not in (CameraPanState.OFF, CameraPanState.SUSPENDED)

    def _handle_enter_staring(self, event: Event[None]) -> None:
        self._start_aim()

    def _handle_exit_staring(self, event: Event[None]) -> None:
        self.stop_gesture()

    def _start_aim(self) -> bool:
        if self._pan_session.state != CameraPanState.OFF:
            return True
        if not self.runtime_context.pointer.acquire(self):
            return False
        self._last_geometry = None
        self._last_flush_time = 0.0
        self._pan_session.arm()
        self.event_bus.emit(Event(EventType.AIM_TRIGGERED, self, None))
        return True

    def suspend_for(self, target: PointerTarget) -> bool:
        """Lift the camera contact while Fire uses the existing pointer lock."""
        if not self.runtime_context.pointer.transfer(self, target):
            return False
        self._cancel_timers()
        self._pan_session.suspend()
        return True

    def resume_from(self, target: PointerTarget) -> None:
        if self.runtime_context.pointer.transfer(target, self):
            self._last_flush_time = 0.0
            self._pan_session.resume()

    def on_key_triggered(self, event: Activation) -> bool:
        if self._pan_session.state == CameraPanState.OFF or self.get_config_value("hold_to_look"):
            return self._start_aim()
        self.stop_gesture()
        return True

    def on_key_released(self, event: Activation) -> None:
        if self.get_config_value("hold_to_look"):
            self.stop_gesture()

    def on_pointer_unlocked(self) -> None:
        self.stop_gesture()

    def stop_gesture(self) -> None:
        if self._pan_session.state == CameraPanState.OFF:
            return
        self._cancel_timers()
        self._pan_session.stop(send_up=True)
        self.runtime_context.pointer.release(self)
        self.event_bus.emit(Event(EventType.AIM_RELEASED, self, None))

    def get_editable_regions(self) -> list["EditableRegion"]:
        """获取可编辑区域列表 - 落点处 50*50 圆形区域为可编辑区域"""
        center_x, center_y = self._anchor_local_coords_for_size(
            self.width, self.height
        )
        circle_left = center_x - self.CIRCLE_RADIUS
        circle_top = center_y - self.CIRCLE_RADIUS

        return [
            {
                "id": "default",
                "name": "瞄准区域",
                "bounds": (
                    int(circle_left),
                    int(circle_top),
                    self.CIRCLE_SIZE,
                    self.CIRCLE_SIZE,
                ),
            }
        ]

    @property
    def mapping_anchor(self) -> tuple[float, float]:
        return self.center_x, self.center_y

    @property
    def center_x(self):
        """安全落点屏幕 X 坐标"""
        rx, _ = self._anchor_ratios()
        return self.x + self.width * rx

    @property
    def center_y(self):
        """安全落点屏幕 Y 坐标"""
        _, ry = self._anchor_ratios()
        return self.y + self.height * ry
