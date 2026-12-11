import asyncio
import math
import time
from enum import Enum
from gettext import pgettext
from typing import TYPE_CHECKING, Any, cast

from waydroid_helper.controller.widgets.base import control_art as art

if TYPE_CHECKING:
    from cairo import Context, Surface
    from gi.repository import Gtk
    from waydroid_helper.controller.platform import PlatformBase
    from waydroid_helper.controller.widgets.base.base_widget import EditableRegion

from waydroid_helper.controller.android.input import (AMotionEventAction,
                                                      AMotionEventButtons)
from waydroid_helper.controller.core import (
    ControllerRuntimeContext,
    Event,
    EventType,
    KeyCombination,
)
from waydroid_helper.controller.core.camera_pan import DEFAULT_BATCH_INTERVAL_S
from waydroid_helper.controller.core.control_msg import InjectTouchEventMsg
from waydroid_helper.controller.core.handler.event_handlers import InputEvent
from waydroid_helper.controller.widgets.base.base_widget import BaseWidget
from waydroid_helper.controller.widgets.config import (
    create_dropdown_config,
    create_slider_config,
    create_switch_config,
)
from waydroid_helper.util.log import logger


class FireDragState(Enum):
    """Fire drag-shot pointer handoff state."""

    IDLE = "idle"
    ACTIVATING = "activating"
    ACTIVE = "active"
    RELEASING = "releasing"


class Fire(BaseWidget):
    MAPPING_MODE_WIDTH = 30
    MAPPING_MODE_HEIGHT = 30
    WIDGET_NAME = pgettext("Controller Widgets", "Fire")
    PLACED_HINT = pgettext(
        "Controller Widgets",
        "Place this over the fire button, activate Aim, then click to fire",
    )
    WIDGET_DESCRIPTION = pgettext(
        "Controller Widgets",
        "Commonly used in FPS games, add a button to the attack/fire button position, use the left mouse button to click, and must be used with the aim button. Note: Only supports left mouse button, cannot be modified, and won't work alone.",
    )

    def __init__(
        self,
        x: int = 0,
        y: int = 0,
        width: int = 50,
        height: int = 50,
        text: str = "",
        default_keys: set[KeyCombination]|None = None,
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
            set(
                [KeyCombination([runtime_context.key_registry.get_by_name("Mouse_Left")])]
            ),
            min_width=25,
            min_height=25,
            runtime_context=runtime_context,
        )
        self.aim_triggered: bool = False
        self._active_aim_source: Any | None = None
        self._drag_state: FireDragState = FireDragState.IDLE
        self._drag_state_lock = asyncio.Lock()
        self._drag_task: asyncio.Task[None] | None = None
        self._release_requested = False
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
        self.platform: "PlatformBase | None" = None
        self.event_bus.subscribe(EventType.AIM_TRIGGERED, self._on_aim_triggered, subscriber=self)
        self.event_bus.subscribe(EventType.AIM_RELEASED, self._on_aim_released, subscriber=self)
        self.event_bus.subscribe(
            EventType.CONTROL_DISCONNECTED,
            self._on_control_disconnected,
            subscriber=self,
        )
        
        self.setup_config()

    def _on_aim_triggered(self, event: Event[None]):
        """处理瞄准触发事件"""
        self.aim_triggered = True
        self._active_aim_source = event.source

    def _on_aim_released(self, event: Event[None]):
        """处理瞄准释放事件"""
        if self._active_aim_source is not None and event.source is not self._active_aim_source:
            return

        self.aim_triggered = False
        self._active_aim_source = None
        if self._drag_state in {FireDragState.ACTIVATING, FireDragState.ACTIVE}:
            asyncio.create_task(self._release_after_aim_released())
        elif self.pointer_id_manager.get_allocated_id(self) is not None:
            w, h = self.screen_geometry.get_host_resolution()
            self._send_touch_event(
                AMotionEventAction.UP,
                self.center_x,
                self.center_y,
                w,
                h,
                0.0,
                AMotionEventButtons.PRIMARY,
                0,
            )
        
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
        # Mapping ownership is injected with the widget runtime. The component
        # never reaches through its GTK root to discover application services.
        key_mapping_manager = self.runtime_context.key_mapping_service
        key_mapping_manager.unsubscribe(self)
        if value == "right":
            right_mouse_key = KeyCombination([self.key_registry.get_by_name("Mouse_Right")])
            self.final_keys = set([right_mouse_key])
            key_mapping_manager.subscribe(self, right_mouse_key)
        else:
            left_mouse_key = KeyCombination([self.key_registry.get_by_name("Mouse_Left")])
            self.final_keys = set([left_mouse_key])
            key_mapping_manager.subscribe(self, left_mouse_key)
        self.queue_draw()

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

    async def _get_drag_state(self) -> FireDragState:
        async with self._drag_state_lock:
            return self._drag_state

    async def _set_drag_state(self, new_state: FireDragState) -> None:
        async with self._drag_state_lock:
            self._drag_state = new_state

    async def _claim_drag_release(self) -> bool:
        async with self._drag_state_lock:
            if self._drag_state == FireDragState.ACTIVATING:
                self._release_requested = True
                return False
            if self._drag_state != FireDragState.ACTIVE:
                return False

            self._drag_state = FireDragState.RELEASING
            return True

    def _begin_drag_task(self) -> None:
        if self._drag_task and not self._drag_task.done():
            return

        # GTK press and release callbacks may run before the newly-created task
        # gets its first event-loop turn. Publish ACTIVATING synchronously so a
        # very fast release is recorded as a pending drag release instead of
        # falling through to the ordinary Fire UP path without a pointer id.
        self._drag_state = FireDragState.ACTIVATING
        self._release_requested = False
        self._drag_task = asyncio.create_task(self._activate_drag_shot())

    async def _wait_for_aim_handoff(
        self, event_type: EventType
    ) -> dict[str, Any] | None:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        payload: dict[str, Any] = {
            "owner": self,
            "target": self._active_aim_source,
            "future": future,
            "handled": False,
            "pointer_platform": self.platform,
        }

        self.event_bus.emit(Event(event_type, self, payload))
        if not payload["handled"]:
            return None

        try:
            if not await asyncio.wait_for(future, timeout=0.5):
                return None
            return payload
        except asyncio.TimeoutError:
            logger.warning("Timed out waiting for %s", event_type.value)
            return None

    def _request_aim_resume_without_wait(self) -> bool:
        payload: dict[str, Any] = {
            "owner": self,
            "target": self._active_aim_source,
            "handled": False,
            "pointer_platform": self.platform,
        }
        self.event_bus.emit(Event(EventType.AIM_RESUME_REQUEST, self, payload))
        return bool(payload["handled"])

    def _set_root_cursor(self, cursor_name: str) -> None:
        root = self.get_root()
        if root:
            root = cast("Gtk.Window", root)
            root.set_cursor_from_name(cursor_name)

    def _adopt_pointer_session_for_drag(self, pointer_platform: Any) -> bool:
        """Route an already-locked Aim pointer session to Fire.

        The Wayland locked-pointer object belongs to the overlay surface rather
        than to an individual widget. Reusing it avoids an unlock/relock cycle
        and therefore prevents the compositor from restoring the hardware
        cursor during drag-shot activation.
        """
        if pointer_platform is None:
            logger.warning("Fire did not receive Aim's active pointer session")
            return False

        if not self.pointer_input_ownership.acquire(self):
            logger.warning("Cannot lock pointer for Fire because pointer input is busy")
            return False

        self.platform = pointer_platform
        self.platform.set_relative_pointer_callback(self.on_relative_pointer_motion)
        self.platform.set_pointer_unlocked_callback(self._on_platform_pointer_unlocked)
        self._set_root_cursor("none")
        logger.debug("Fire adopted Aim's existing pointer session")
        return True

    def _unlock_pointer_for_drag(self) -> None:
        """Destroy the shared physical pointer session after Fire is done."""
        try:
            if self.platform is not None:
                self.platform.set_relative_pointer_callback(None)
                self.platform.set_pointer_unlocked_callback(None)
                self.platform.unlock_pointer()
        finally:
            if self.pointer_input_ownership.release(self):
                self._set_root_cursor("default")

    def _on_platform_pointer_unlocked(self) -> None:
        if self._drag_state in {FireDragState.ACTIVATING, FireDragState.ACTIVE}:
            logger.debug("Compositor unlocked Fire drag-shot pointer; exiting aiming session")
            asyncio.create_task(self._release_after_compositor_unlock())

    async def _release_after_compositor_unlock(self) -> None:
        if not await self._claim_drag_release():
            return
        await self._cleanup_drag_shot(
            touch_down_sent=True,
            pointer_locked=True,
            aim_suspended=False,
            flush_pending=False,
        )
        await self._set_drag_state(FireDragState.IDLE)
        # Aim is still SUSPENDED until it learns the shared lock was revoked.
        self.event_bus.emit(Event(EventType.EXIT_STARING, self, None))

    def _on_control_disconnected(self, event: Event[Any]) -> None:
        self._clear_motion_queue()
        self.pointer_id_manager.release(self)
        self._last_sent_drag_px = None

    def _clear_motion_queue(self) -> None:
        if self._motion_timer is not None:
            self._motion_timer.cancel()
            self._motion_timer = None
        self._acc_dx = 0.0
        self._acc_dy = 0.0

    def on_relative_pointer_motion(
        self, dx: float, dy: float, dx_unaccel: float, dy_unaccel: float
    ) -> None:
        """Accumulate Fire-owned relative pointer movement while drag shot is active."""
        if self._drag_state != FireDragState.ACTIVE or self._drag_pos is None:
            return
        self._acc_dx += dx_unaccel
        self._acc_dy += dy_unaccel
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

    def _flush_drag_motion(self, now: float, *, force: bool = False) -> None:
        if (not force and self._drag_state != FireDragState.ACTIVE) or self._drag_pos is None:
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
        px, py = round(new_x), round(new_y)
        if self._last_sent_drag_px == (px, py):
            return
        if self._send_device_touch_event(
            AMotionEventAction.MOVE,
            px,
            py,
            dev_w,
            dev_h,
            1.0,
            0,
            AMotionEventButtons.PRIMARY,
        ):
            self._last_sent_drag_px = (px, py)

    def _clamp_to_surface(
        self, x: float, y: float, w: int, h: int
    ) -> tuple[float, float]:
        # Drag shot has no widget/radius limit; this clamp only keeps the
        # serialized touch coordinates inside the valid Android surface.
        if w > 0:
            x = max(0.0, min(float(w - 1), x))
        if h > 0:
            y = max(0.0, min(float(h - 1), y))
        return x, y

    async def _activate_drag_shot(self) -> None:
        """Own Fire press, Aim suspension, and pointer lock as one transaction."""
        touch_down_sent = False
        pointer_locked = False
        aim_suspended = False

        try:
            handoff = await self._wait_for_aim_handoff(EventType.AIM_SUSPEND_REQUEST)
            if handoff is None:
                logger.warning("Fire drag shot could not suspend active Aim")
                await self._set_drag_state(FireDragState.IDLE)
                return

            aim_suspended = True
            handoff_platform = handoff.get("pointer_platform")
            if not self.aim_triggered:
                # Aim exited during the handoff after transferring ownership to
                # Fire. Bind the handed-off platform so cleanup destroys the
                # physical constraint instead of leaking it.
                if handoff_platform is not None:
                    self.platform = handoff_platform
                await self._cleanup_drag_shot(
                    touch_down_sent=False,
                    pointer_locked=True,
                    aim_suspended=False,
                    flush_pending=False,
                )
                await self._set_drag_state(FireDragState.IDLE)
                return

            if not self._adopt_pointer_session_for_drag(handoff_platform):
                await self._cleanup_drag_shot(
                    touch_down_sent=False,
                    pointer_locked=False,
                    aim_suspended=aim_suspended,
                    flush_pending=False,
                )
                await self._set_drag_state(FireDragState.IDLE)
                return

            pointer_locked = True
            w, h = self.screen_geometry.get_host_resolution()
            dev_w, dev_h = self.screen_geometry.get_device_resolution_for_client(w, h)
            start_x = (self.center_x * dev_w / w) if w > 0 else float(self.center_x)
            start_y = (self.center_y * dev_h / h) if h > 0 else float(self.center_y)
            self._drag_pos = self._clamp_to_surface(start_x, start_y, dev_w, dev_h)
            self._drag_device_resolution = (dev_w, dev_h)
            self._last_motion_flush = 0.0
            px, py = round(self._drag_pos[0]), round(self._drag_pos[1])
            touch_down_sent = self._send_device_touch_event(
                AMotionEventAction.DOWN,
                px,
                py,
                dev_w,
                dev_h,
                1.0,
                AMotionEventButtons.PRIMARY,
                AMotionEventButtons.PRIMARY,
            )
            if touch_down_sent:
                self._last_sent_drag_px = (px, py)
            if not touch_down_sent:
                await self._cleanup_drag_shot(
                    touch_down_sent=False,
                    pointer_locked=pointer_locked,
                    aim_suspended=aim_suspended,
                )
                await self._set_drag_state(FireDragState.IDLE)
                return

            await self._set_drag_state(FireDragState.ACTIVE)
            if self._release_requested:
                await self._release_drag_shot()

        except asyncio.CancelledError:
            await self._cleanup_drag_shot(
                touch_down_sent=touch_down_sent,
                pointer_locked=pointer_locked,
                aim_suspended=aim_suspended,
            )
            await self._set_drag_state(FireDragState.IDLE)
            raise
        except Exception:
            logger.exception("Failed to activate Fire drag shot")
            await self._cleanup_drag_shot(
                touch_down_sent=touch_down_sent,
                pointer_locked=pointer_locked,
                aim_suspended=aim_suspended,
            )
            await self._set_drag_state(FireDragState.IDLE)

    async def _release_drag_shot(self) -> bool:
        if not await self._claim_drag_release():
            state = await self._get_drag_state()
            if state == FireDragState.ACTIVATING:
                return True
            return False

        await self._cleanup_drag_shot(
            touch_down_sent=True,
            pointer_locked=True,
            aim_suspended=True,
            flush_pending=True,
        )
        await self._set_drag_state(FireDragState.IDLE)
        return True

    async def _release_after_aim_released(self) -> None:
        if not await self._claim_drag_release():
            return
        await self._cleanup_drag_shot(
            touch_down_sent=True,
            pointer_locked=True,
            aim_suspended=False,
            flush_pending=False,
        )
        await self._set_drag_state(FireDragState.IDLE)

    async def _cleanup_drag_shot(
        self,
        *,
        touch_down_sent: bool,
        pointer_locked: bool,
        aim_suspended: bool,
        flush_pending: bool = False,
    ) -> None:
        """Release Fire resources before asking Aim to reclaim pointer lock."""
        if flush_pending and touch_down_sent and self._drag_pos is not None:
            if self._motion_timer is not None:
                self._motion_timer.cancel()
                self._motion_timer = None
            self._flush_drag_motion(time.monotonic(), force=True)
        else:
            self._clear_motion_queue()

        if touch_down_sent and self._drag_pos is not None:
            w, h = self.screen_geometry.get_host_resolution()
            dev_w, dev_h = self.screen_geometry.get_device_resolution_for_client(w, h)
            self._sync_drag_resolution(dev_w, dev_h)
            px, py = (
                self._last_sent_drag_px
                if self._last_sent_drag_px is not None
                else (round(self._drag_pos[0]), round(self._drag_pos[1]))
            )
            self._send_device_touch_event(
                AMotionEventAction.UP,
                px,
                py,
                dev_w,
                dev_h,
                0.0,
                AMotionEventButtons.PRIMARY,
                0,
            )

        self._drag_pos = None
        self._drag_device_resolution = None
        self._last_sent_drag_px = None

        if pointer_locked and aim_suspended and self.platform is not None:
            self.platform.set_relative_pointer_callback(None)
            self.platform.set_pointer_unlocked_callback(None)
        elif pointer_locked:
            self._unlock_pointer_for_drag()

        if aim_suspended:
            resumed = await self._wait_for_aim_handoff(EventType.AIM_RESUME_REQUEST)
            if resumed is None:
                logger.warning("Fire drag shot ended but Aim did not resume")
                self._unlock_pointer_for_drag()

    def _send_device_touch_event(
        self,
        action: AMotionEventAction,
        px: int,
        py: int,
        dev_w: int,
        dev_h: int,
        pressure: float,
        action_button: AMotionEventButtons | int,
        buttons: AMotionEventButtons | int,
    ) -> bool:
        if action == AMotionEventAction.DOWN:
            pointer_id = self.pointer_id_manager.allocate(self)
        else:
            pointer_id = self.pointer_id_manager.get_allocated_id(self)

        if pointer_id is None:
            logger.warning("Fire could not find a pointer id for %s", action.name)
            return False

        msg = InjectTouchEventMsg(
            action=action,
            pointer_id=pointer_id,
            position=(px, py, dev_w, dev_h),
            device_resolution=(dev_w, dev_h),
            pressure=pressure,
            action_button=action_button,
            buttons=buttons,
        )
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg))

        if action == AMotionEventAction.UP:
            self.pointer_id_manager.release(self)
        return True

    def _send_touch_event(
        self,
        action: AMotionEventAction,
        x: float,
        y: float,
        w: int,
        h: int,
        pressure: float,
        action_button: AMotionEventButtons | int,
        buttons: AMotionEventButtons | int,
    ) -> bool:
        if action == AMotionEventAction.DOWN:
            pointer_id = self.pointer_id_manager.allocate(self)
        else:
            pointer_id = self.pointer_id_manager.get_allocated_id(self)

        if pointer_id is None:
            logger.warning("Fire could not find a pointer id for %s", action.name)
            return False

        msg = InjectTouchEventMsg(
            action=action,
            pointer_id=pointer_id,
            position=(int(x), int(y), w, h),
            device_resolution=self.screen_geometry.get_device_resolution_for_client(w, h),
            pressure=pressure,
            action_button=action_button,
            buttons=buttons,
        )
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg))

        if action == AMotionEventAction.UP:
            self.pointer_id_manager.release(self)
        return True

    def on_key_triggered(
        self,
        key_combination: KeyCombination | None = None,
        event: "InputEvent | None" = None,
    ) -> bool:
        """当映射的按键被触发时的行为 - 模拟点击效果（按键按下）"""
        if not self.aim_triggered:
            return False

        if self._drag_shot_enabled:
            if self._drag_state != FireDragState.IDLE:
                return True
            self._begin_drag_task()
            return True

        x, y = self.center_x, self.center_y
        w, h = self.screen_geometry.get_host_resolution()
        return self._send_touch_event(
            AMotionEventAction.DOWN,
            x,
            y,
            w,
            h,
            1.0,
            AMotionEventButtons.PRIMARY,
            AMotionEventButtons.PRIMARY,
        )

    def on_key_released(
        self,
        key_combination: KeyCombination | None = None,
        event: "InputEvent | None" = None,
    ):
        """当映射的按键被弹起时的行为 - 模拟释放效果（按键弹起）"""
        if self._drag_shot_enabled:
            state = self._drag_state
            if state in {FireDragState.ACTIVATING, FireDragState.ACTIVE}:
                asyncio.create_task(self._release_drag_shot())
            # Drag-shot owns the complete press lifecycle. Even if activation
            # ended before this callback arrived, the release must not fall
            # through to the ordinary Fire path and emit an unmatched UP.
            return True

        if not self.aim_triggered:
            return False
        x, y = self.center_x, self.center_y
        w, h = self.screen_geometry.get_host_resolution()
        return self._send_touch_event(
            AMotionEventAction.UP,
            x,
            y,
            w,
            h,
            0.0,
            AMotionEventButtons.PRIMARY,
            0,
        )

    def cleanup(self) -> None:
        """Cancel pending drag-shot work before widget destruction."""
        if self._drag_task and not self._drag_task.done():
            self._drag_task.cancel()
        self._clear_motion_queue()
        self._force_release_touch_and_pointer_lock()

    def stop_gesture(self) -> None:
        if self._drag_task and not self._drag_task.done():
            self._drag_task.cancel()
        self._clear_motion_queue()
        self._force_release_touch_and_pointer_lock(resume_aim=False)

    def on_delete(self):
        self.cleanup()
        super().on_delete()

    def _force_release_touch_and_pointer_lock(self, *, resume_aim=True) -> None:
        pointer_id = self.pointer_id_manager.get_allocated_id(self)
        if pointer_id is not None:
            w, h = self.screen_geometry.get_host_resolution()
            if self._drag_pos is not None or self._last_sent_drag_px is not None:
                dev_w, dev_h = self.screen_geometry.get_device_resolution_for_client(w, h)
                self._sync_drag_resolution(dev_w, dev_h)
                px, py = (
                    self._last_sent_drag_px
                    if self._last_sent_drag_px is not None
                    else (round(self._drag_pos[0]), round(self._drag_pos[1]))
                )
                self._send_device_touch_event(
                    AMotionEventAction.UP,
                    px,
                    py,
                    dev_w,
                    dev_h,
                    0.0,
                    AMotionEventButtons.PRIMARY,
                    0,
                )
            else:
                self._send_touch_event(
                    AMotionEventAction.UP,
                    self.center_x,
                    self.center_y,
                    w,
                    h,
                    0.0,
                    AMotionEventButtons.PRIMARY,
                    0,
                )

        if self._drag_state != FireDragState.IDLE:
            if resume_aim and self.aim_triggered and self._active_aim_source is not None and self.platform is not None:
                self.platform.set_relative_pointer_callback(None)
                self.platform.set_pointer_unlocked_callback(None)
                if not self._request_aim_resume_without_wait():
                    self._unlock_pointer_for_drag()
            else:
                self._unlock_pointer_for_drag()
            self._drag_state = FireDragState.IDLE
            self._drag_pos = None
            self._drag_device_resolution = None
            self._last_sent_drag_px = None

    def get_editable_regions(self) -> list["EditableRegion"]:
        """获取可编辑区域列表 - 支持多区域编辑的widget应重写此方法"""
        return [
            {
                "id": "default",
                "name": "按键映射",
                "bounds": (0, 0, self.width, self.height),
                "get_keys": lambda: self.final_keys.copy(),
                "set_keys": lambda keys: setattr(
                    self, "final_keys", set(keys) if keys else set()
                ),
            }
        ]

    @property
    def center_x(self):
        return self.x + self.width / 2

    @property
    def center_y(self):
        return self.y + self.height / 2
