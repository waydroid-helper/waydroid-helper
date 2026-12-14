from __future__ import annotations

import asyncio
import math
import time
from enum import Enum
from gettext import gettext as _, pgettext
from typing import TYPE_CHECKING, Any

from waydroid_helper.util.task import Task
from waydroid_helper.controller.android.input import (
    AMotionEventAction,
    AMotionEventButtons,
)
from waydroid_helper.controller.core import (
    ControllerRuntimeContext,
    Event,
    EventType,
    KeyCombination,
)
from waydroid_helper.controller.core.camera_pan import (
    CameraPanSession,
    CameraPanState,
    DEFAULT_BATCH_INTERVAL_S,
    PanBounds,
)
from waydroid_helper.controller.core.control_msg import InjectTouchEventMsg
from waydroid_helper.controller.platform import get_platform
from waydroid_helper.controller.widgets import BaseWidget
from waydroid_helper.controller.widgets.base import control_art as art
from waydroid_helper.controller.widgets.base.pan_anchor import PanAnchorMixin
from waydroid_helper.controller.widgets.config import (
    create_slider_config,
    create_switch_config,
)
from waydroid_helper.controller.widgets.decorators import (
    Editable,
    Resizable,
    ResizableDecorator,
)
from waydroid_helper.util.log import logger

if TYPE_CHECKING:
    from waydroid_helper.controller.core.handler import InputEvent
    from waydroid_helper.controller.platform import PlatformBase
    from waydroid_helper.controller.widgets.base.base_widget import EditableRegion


class AimState(Enum):
    """瞄准状态枚举"""

    IDLE = "idle"  # 空闲状态
    AIMING = "aiming"  # 瞄准状态
    MOVING = "moving"  # 兼容旧状态名
    SUSPENDED = "suspended"  # 逻辑仍激活，但指针锁临时让渡给 Fire


@Editable
@Resizable(resize_strategy=ResizableDecorator.RESIZE_NORMAL)
class Aim(PanAnchorMixin, BaseWidget):
    # The look area stays active for input but is visible only in the editor.
    HAS_MAPPING_HINT = False
    MAPPING_MODE_WIDTH = 40
    MAPPING_MODE_HEIGHT = 30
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
    # PyGObject registers virtual methods from the concrete class dictionary.
    do_contains = PanAnchorMixin.contains_pan_anchor
    ANCHOR_RADIUS = CIRCLE_RADIUS

    def __init__(
        self,
        x: int = 0,
        y: int = 0,
        width: int = 200,
        height: int = 150,
        text: str = "",
        default_keys: set[KeyCombination] | None = None,
        *,
        runtime_context: ControllerRuntimeContext,
    ):
        super().__init__(
            x,
            y,
            width,
            height,
            pgettext("Controller Widgets", "Aim"),
            text,
            default_keys,
            min_width=80,
            min_height=80,
            runtime_context=runtime_context,
        )

        # 状态管理
        self._state: AimState = AimState.IDLE
        self._state_lock = asyncio.Lock()

        # 平台相关
        self.platform: "PlatformBase | None" = None

        # 单调度器触控状态机与定时器
        self._aim_task: asyncio.Task[None] | None = None
        self._flush_timer: asyncio.TimerHandle | None = None
        self._flush_deadline: float | None = None
        self._idle_timer: asyncio.TimerHandle | None = None
        self._last_flush_time: float = 0.0
        self._pan_session = CameraPanSession(
            emit_down=self._emit_pan_down,
            emit_move=self._emit_pan_move,
            emit_up=self._emit_pan_up,
            release_local_pointer=self._release_local_pointer,
            on_reset_up_sent=self._schedule_reset_after_up_flush,
            batch_interval_s=DEFAULT_BATCH_INTERVAL_S,
            reset_delay_ms=0.0,
        )

        # 配置
        self.setup_config()

        # 事件订阅
        self.event_bus.subscribe(
            EventType.ENTER_STARING, self._handle_enter_staring, subscriber=self
        )
        self.event_bus.subscribe(
            EventType.EXIT_STARING, self._handle_exit_staring, subscriber=self
        )
        self.event_bus.subscribe(
            EventType.AIM_SUSPEND_REQUEST,
            self._handle_aim_suspend_request,
            subscriber=self,
        )
        self.event_bus.subscribe(
            EventType.AIM_RESUME_REQUEST,
            self._handle_aim_resume_request,
            subscriber=self,
        )
        self.event_bus.subscribe(
            EventType.CONTROL_DISCONNECTED,
            self._handle_control_disconnected,
            subscriber=self,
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
        self._setup_pan_anchor()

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
        elif (
            self._state == AimState.AIMING
            and self._pan_session.state == CameraPanState.CONTACT
            and self._flush_timer is None
        ):
            self._schedule_idle_release()

    def _on_idle_release_config_changed(
        self, key: str, value: Any, restoring: bool
    ) -> None:
        self._sync_idle_release_config()

    async def _set_state(self, new_state: AimState) -> None:
        """安全地设置状态"""
        async with self._state_lock:
            if self._state != new_state:
                self._state = new_state

    async def _get_state(self) -> AimState:
        """安全地获取状态"""
        async with self._state_lock:
            return self._state

    def _complete_aim_control_request(self, data: Any, success: bool) -> None:
        """Complete an optional Future carried by a Fire/Aim handoff request."""
        if not isinstance(data, dict):
            return

        future = data.get("future")
        if isinstance(future, asyncio.Future) and not future.done():
            future.set_result(success)

    def _claim_aim_control_request(
        self, event: Event[Any], required_state: AimState
    ) -> dict[str, Any] | None:
        """Claim a synchronous handoff request before the async state change runs."""
        data = event.data
        if not isinstance(data, dict):
            logger.warning("Ignoring malformed Aim control request: %r", data)
            return None

        if data.get("handled"):
            return None

        target = data.get("target")
        if target is not None and target is not self:
            return None

        if self._state != required_state:
            return None

        data["handled"] = True
        return data

    def _lock_pointer_for_aiming(self) -> bool:
        """Install Aim as the current relative-pointer owner."""
        root = self.get_root()
        if root is None:
            logger.warning("Cannot lock pointer for Aim because root window is missing")
            return False

        if not self.platform:
            self.platform = get_platform(root)

        if not self.platform:
            logger.warning("Cannot lock pointer for Aim because no platform is available")
            return False

        if not self.pointer_input_ownership.acquire(self):
            logger.warning("Cannot lock pointer for Aim because pointer input is busy")
            return False

        self.platform.set_relative_pointer_callback(self.on_relative_pointer_motion)
        self.platform.set_pointer_unlocked_callback(self._on_platform_pointer_unlocked)
        if not self.platform.lock_pointer():
            self.platform.set_relative_pointer_callback(None)
            self.platform.set_pointer_unlocked_callback(None)
            if self.pointer_input_ownership.release(self):
                self._set_root_cursor("default")
            logger.warning("Platform refused to lock pointer for Aim")
            return False

        self._set_root_cursor("none")
        return True

    def _unlock_pointer_for_aiming(self, *, release_ownership: bool = True) -> None:
        """Destroy Aim's physical lock and optionally end logical capture."""
        try:
            if self.platform:
                self.platform.set_relative_pointer_callback(None)
                self.platform.set_pointer_unlocked_callback(None)
                self.platform.unlock_pointer()
        finally:
            if release_ownership and self.pointer_input_ownership.release(self):
                self._set_root_cursor("default")

    def _on_platform_pointer_unlocked(self) -> None:
        """Tear down active Aim input if the compositor revokes pointer lock."""
        if self._state != AimState.AIMING:
            return
        logger.debug("Compositor unlocked Aim pointer; exiting aiming state")
        self._cancel_timers()
        self._pan_session.stop(send_up=True)
        try:
            self._aim_task = asyncio.create_task(self._exit_aiming_state())
        except RuntimeError:
            self._state = AimState.IDLE
            self._unlock_pointer_for_aiming()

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
        if (
            self._state != AimState.AIMING
            or self._pan_session.state != CameraPanState.CONTACT
        ):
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
        if self._state != AimState.AIMING or self._flush_timer is not None:
            return
        self._pan_session.release_if_idle()

    def _schedule_flush(self, delay_s: float) -> None:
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

    def on_relative_pointer_motion(
        self, dx: float, dy: float, dx_unaccel: float, dy_unaccel: float
    ) -> None:
        """Accumulate raw relative motion and drive the single pan scheduler."""
        if self._state != AimState.AIMING:
            return

        bounds = self._current_pan_bounds()
        if bounds is None:
            return

        sensitivity = self.get_config_value("sensitivity")
        host_dx = dx_unaccel * sensitivity / 50.0
        host_dy = dy_unaccel * sensitivity / 50.0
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
            self._schedule_flush(self._pan_session.batch_interval_s - elapsed)

    def _run_flush(
        self,
        *,
        now: float | None = None,
        bounds: PanBounds | None = None,
    ) -> None:
        if self._state != AimState.AIMING:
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
            self._schedule_flush(result.followup_delay_s)
        elif self._pan_session.state == CameraPanState.CONTACT:
            self._schedule_idle_release()
        else:
            self._cancel_idle_timer()

    def _schedule_reset_after_up_flush(self, generation: int) -> bool:
        scheduler = self.runtime_context.schedule_after_control_barrier
        if scheduler is None:
            return False

        def on_flushed() -> None:
            if self._state != AimState.AIMING:
                return
            delay_s = self._pan_session.notify_up_flushed(generation, time.monotonic())
            if delay_s is not None:
                self._schedule_flush(delay_s)

        return bool(scheduler(on_flushed))

    def _emit_pan_down(self, px: int, py: int, dev_w: int, dev_h: int) -> bool:
        pointer_id = self.pointer_id_manager.allocate(self)
        if pointer_id is None:
            return False

        msg = InjectTouchEventMsg(
            action=AMotionEventAction.DOWN,
            pointer_id=pointer_id,
            position=(px, py, dev_w, dev_h),
            device_resolution=(dev_w, dev_h),
            pressure=1.0,
            action_button=AMotionEventButtons.PRIMARY,
            buttons=AMotionEventButtons.PRIMARY,
        )
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg))
        return True

    def _emit_pan_move(self, px: int, py: int, dev_w: int, dev_h: int) -> bool:
        pointer_id = self.pointer_id_manager.get_allocated_id(self)
        if pointer_id is None:
            return False

        msg = InjectTouchEventMsg(
            action=AMotionEventAction.MOVE,
            pointer_id=pointer_id,
            position=(px, py, dev_w, dev_h),
            device_resolution=(dev_w, dev_h),
            pressure=1.0,
            action_button=0,
            buttons=AMotionEventButtons.PRIMARY,
        )
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg))
        return True

    def _emit_pan_up(self, px: int, py: int, dev_w: int, dev_h: int) -> None:
        pointer_id = self.pointer_id_manager.get_allocated_id(self)
        if pointer_id is None:
            return

        msg = InjectTouchEventMsg(
            action=AMotionEventAction.UP,
            pointer_id=pointer_id,
            position=(px, py, dev_w, dev_h),
            device_resolution=(dev_w, dev_h),
            pressure=0.0,
            action_button=AMotionEventButtons.PRIMARY,
            buttons=0,
        )
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg))
        self.pointer_id_manager.release(self)

    def _release_local_pointer(self) -> None:
        self.pointer_id_manager.release(self)

    def _handle_control_disconnected(self, event: Event[Any]) -> None:
        self._cancel_timers()
        self._pan_session.on_disconnect()

    def draw_widget_content(self, cr, width, height):
        ax, ay = self._anchor_local_coords_for_size(width, height)
        if self.is_selected:
            art.range_guides(cr, width, height, anchor=(ax, ay))
        elif self.is_hovered:
            cr.set_source_rgba(0.85, 0.91, 0.98, 0.28)
            cr.set_line_width(1)
            cr.rectangle(2, 2, width - 4, height - 4)
            cr.stroke()
        art.disc(cr, ax, ay, self.CIRCLE_RADIUS, art.BODY, art.OUTLINE)
        art.sights(cr, ax, ay, self.CIRCLE_RADIUS)

    def draw_selection_border(self, cr, width, height):
        ax, ay = self._anchor_local_coords_for_size(width, height)
        art.ring(cr, ax, ay, self.CIRCLE_RADIUS, self.is_selected)

    def _handle_enter_staring(self, event: Event[Any]) -> None:
        """处理进入瞄准事件 - 创建异步任务"""
        if self._aim_task and not self._aim_task.done():
            return

        self._aim_task = asyncio.create_task(self._enter_aiming_state())

    def _handle_exit_staring(self, event: Event[Any]) -> None:
        """处理退出瞄准事件 - 同步取消待发触控并异步完成退出"""
        self._cancel_timers()
        if self._aim_task and not self._aim_task.done():
            self._aim_task.cancel()

        self._aim_task = asyncio.create_task(self._exit_aiming_state())

    def _handle_aim_suspend_request(self, event: Event[Any]) -> None:
        """处理 Fire drag shot 请求的 Aim 临时让渡"""
        request = self._claim_aim_control_request(event, AimState.AIMING)
        if request is None:
            return

        if self._aim_task and not self._aim_task.done():
            logger.warning("Ignoring Aim suspend request while a state transition is running")
            request["handled"] = False
            self._complete_aim_control_request(request, False)
            return

        self._cancel_timers()
        self._aim_task = asyncio.create_task(self._suspend_aim_for_request(request))

    def _handle_aim_resume_request(self, event: Event[Any]) -> None:
        """处理 Fire drag shot 结束后的 Aim 恢复请求"""
        request = self._claim_aim_control_request(event, AimState.SUSPENDED)
        if request is None:
            return

        if self._aim_task and not self._aim_task.done():
            logger.warning("Ignoring Aim resume request while a state transition is running")
            request["handled"] = False
            self._complete_aim_control_request(request, False)
            return

        self._aim_task = asyncio.create_task(self._resume_aim_for_request(request))

    async def _enter_aiming_state(self) -> None:
        """异步进入瞄准状态"""
        try:
            current_state = await self._get_state()
            if current_state != AimState.IDLE:
                return

            await self._set_state(AimState.AIMING)
            self._last_geometry = None
            self._last_flush_time = 0.0
            self._pan_session.arm()

            if not self._lock_pointer_for_aiming():
                self._pan_session.stop(send_up=False)
                await self._set_state(AimState.IDLE)
                return

            self.event_bus.emit(Event(type=EventType.AIM_TRIGGERED, source=self, data=None))

        except Exception as e:
            logger.error(f"Failed to enter aiming state: {e}")
            self._cancel_timers()
            self._pan_session.stop(send_up=False)
            await self._set_state(AimState.IDLE)

    async def _suspend_aim_for_request(self, request: dict[str, Any]) -> None:
        """Temporarily release Aim's pointer ownership for Fire drag shot."""
        try:
            current_state = await self._get_state()
            if current_state != AimState.AIMING:
                self._complete_aim_control_request(request, False)
                return

            await self._set_state(AimState.SUSPENDED)
            self._cancel_timers()
            self._pan_session.suspend()

            next_owner = request.get("owner")
            if next_owner is None or not self.pointer_input_ownership.transfer(
                self, next_owner
            ):
                await self._set_state(AimState.AIMING)
                self._pan_session.resume()
                self._complete_aim_control_request(request, False)
                return

            if self.platform is None:
                await self._set_state(AimState.IDLE)
                self._pan_session.stop(send_up=False)
                self.pointer_input_ownership.release(next_owner)
                self._set_root_cursor("default")
                self._complete_aim_control_request(request, False)
                return

            self.platform.set_relative_pointer_callback(None)
            self.platform.set_pointer_unlocked_callback(None)
            request["pointer_platform"] = self.platform
            logger.debug("Aim handed its active pointer session to %s", type(next_owner).__name__)
            self._complete_aim_control_request(request, True)

        except asyncio.CancelledError:
            self._complete_aim_control_request(request, False)
            raise
        except Exception:
            logger.exception("Failed to suspend Aim for drag shot")
            self._cancel_timers()
            self._pan_session.stop(send_up=True)
            await self._set_state(AimState.IDLE)
            self.event_bus.emit(Event(type=EventType.AIM_RELEASED, source=self, data=None))
            self._complete_aim_control_request(request, False)

    async def _resume_aim_for_request(self, request: dict[str, Any]) -> None:
        """Restore Aim pointer ownership after Fire drag shot ends."""
        try:
            current_state = await self._get_state()
            if current_state != AimState.SUSPENDED:
                self._complete_aim_control_request(request, False)
                return

            previous_owner = request.get("owner")
            if previous_owner is None or not self.pointer_input_ownership.transfer(
                previous_owner, self
            ):
                self._pan_session.stop(send_up=False)
                await self._set_state(AimState.IDLE)
                self.event_bus.emit(
                    Event(type=EventType.AIM_RELEASED, source=self, data=None)
                )
                self._complete_aim_control_request(request, False)
                return

            pointer_platform = request.get("pointer_platform")
            if pointer_platform is None:
                self._pan_session.stop(send_up=False)
                self.pointer_input_ownership.release(self)
                self._set_root_cursor("default")
                await self._set_state(AimState.IDLE)
                self.event_bus.emit(
                    Event(type=EventType.AIM_RELEASED, source=self, data=None)
                )
                self._complete_aim_control_request(request, False)
                return

            await self._set_state(AimState.AIMING)
            self._last_flush_time = 0.0
            self._pan_session.resume()
            self.platform = pointer_platform
            self.platform.set_relative_pointer_callback(self.on_relative_pointer_motion)
            self.platform.set_pointer_unlocked_callback(
                self._on_platform_pointer_unlocked
            )
            self._set_root_cursor("none")
            logger.debug("Aim resumed the existing pointer session from %s", type(previous_owner).__name__)

            self._complete_aim_control_request(request, True)

        except asyncio.CancelledError:
            self._complete_aim_control_request(request, False)
            raise
        except Exception:
            logger.exception("Failed to resume Aim after drag shot")
            self._cancel_timers()
            self._pan_session.stop(send_up=True)
            await self._set_state(AimState.IDLE)
            self.event_bus.emit(Event(type=EventType.AIM_RELEASED, source=self, data=None))
            self._complete_aim_control_request(request, False)

    async def _exit_aiming_state(self) -> None:
        """异步退出瞄准状态"""
        try:
            current_state = await self._get_state()
            if current_state == AimState.IDLE:
                return

            await self._set_state(AimState.IDLE)
            self._cancel_timers()
            self._pan_session.stop(send_up=True)

            # While SUSPENDED, Fire owns the shared physical pointer lock and
            # releases it after receiving AIM_RELEASED. Tearing it down here
            # would pull the lock out from under an active Fire drag shot.
            if current_state != AimState.SUSPENDED:
                self._unlock_pointer_for_aiming()

            self.event_bus.emit(Event(type=EventType.AIM_RELEASED, source=self, data=None))

        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Failed to exit aiming state")

    def on_key_triggered(
        self,
        key_combination: KeyCombination | None = None,
        event: "InputEvent | None" = None,
    ) -> bool:
        """当映射的按键被触发时的行为 - 瞄准触发"""
        if key_combination:
            used_key = str(key_combination)
        elif self.final_keys:
            used_key = str(next(iter(self.final_keys)))
        else:
            used_key = "未知按键"

        if self.get_config_value("hold_to_look"):
            Task.create_task(self._enter_aiming_state())
            return True

        Task.create_task(self._handle_key_triggered(used_key))
        return True

    async def _handle_key_triggered(self, used_key: str) -> None:
        """异步处理按键触发"""
        try:
            current_state = await self._get_state()

            if current_state == AimState.IDLE:
                await self._enter_aiming_state()
            else:
                await self._exit_aiming_state()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Failed to handle Aim trigger for %s", used_key)

    def on_key_released(
        self,
        key_combination: KeyCombination | None = None,
        event: "InputEvent|None" = None,
    ) -> bool:
        if self.get_config_value("hold_to_look"):
            Task.create_task(self._exit_aiming_state())
        return True

    def stop_gesture(self) -> None:
        """Immediately halt any active virtual camera contact or pending reset."""
        self._cancel_timers()
        self._pan_session.on_geometry_changed()

    def cleanup(self) -> None:
        """清理资源"""
        self._cancel_timers()
        if self._aim_task and not self._aim_task.done():
            self._aim_task.cancel()
            self._aim_task = None

        previous_state = self._state
        self._state = AimState.IDLE
        self._pan_session.stop(send_up=True)
        if previous_state == AimState.AIMING:
            self._unlock_pointer_for_aiming()
        if previous_state != AimState.IDLE:
            self.event_bus.emit(Event(type=EventType.AIM_RELEASED, source=self, data=None))

    def on_delete(self) -> None:
        self.cleanup()
        super().on_delete()

    def __del__(self) -> None:
        """析构函数 - 确保资源被清理"""
        try:
            self.cleanup()
        except Exception:
            logger.exception("Failed to cleanup Aim during destruction")

    def get_editable_regions(self) -> list["EditableRegion"]:
        """获取可编辑区域列表 - 落点处 50*50 圆形区域为可编辑区域"""
        center_x, center_y = self._anchor_local_coords_for_size(
            self.width, self.height
        )
        circle_left = center_x - self.CIRCLE_RADIUS
        circle_top = center_y - self.CIRCLE_RADIUS

        return [
            {
                "id": "aim_center",
                "name": "瞄准区域",
                "bounds": (
                    int(circle_left),
                    int(circle_top),
                    self.CIRCLE_SIZE,
                    self.CIRCLE_SIZE,
                ),
                "get_keys": lambda: self.final_keys.copy(),
                "set_keys": lambda keys: setattr(
                    self, "final_keys", set(keys) if keys else set()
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
