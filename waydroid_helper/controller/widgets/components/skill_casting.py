#!/usr/bin/env python3
"""
技能释放按钮组件
一个圆形的半透明灰色按钮，支持技能释放操作
"""

import asyncio
import math
from enum import Enum
from gettext import pgettext
from typing import TYPE_CHECKING

from waydroid_helper.controller.core.utils import timed_steps
from waydroid_helper.controller.widgets.base import control_art as art

from waydroid_helper.controller.widgets.components.cancel_casting import \
    CancelCasting
from waydroid_helper.util.log import logger
from gi.repository import Gtk

if TYPE_CHECKING:
    from waydroid_helper.controller.widgets.base.base_widget import EditableRegion

from waydroid_helper.controller.android.input import (AMotionEventAction,
                                                      AMotionEventButtons)
from waydroid_helper.controller.core import (
    ControllerRuntimeContext,
    Event,
    EventType,
    KeyCombination,
)
from waydroid_helper.controller.core.control_msg import InjectTouchEventMsg
from waydroid_helper.controller.core.handler.event_handlers import (
    InputEvent,
    InputEventType,
)
from waydroid_helper.controller.widgets.base.base_widget import BaseWidget
from waydroid_helper.controller.widgets.config import (create_dropdown_config,
                                                       create_slider_config,
                                                       create_switch_config)
from waydroid_helper.controller.widgets.decorators import (Editable, Resizable,
                                                           ResizableDecorator)

class SkillState(Enum):
    """技能释放状态枚举"""

    INACTIVE = "inactive"  # 未激活
    MOVING = "moving"  # 移动中（向目标位置移动）
    ACTIVE = "active"  # 激活状态（可以瞬移）
    LOCKED = "locked"  # 锁定状态（手动释放模式）
    CANCELING = "canceling"  # 取消施法移动状态


class CastTiming(Enum):
    """施法时机枚举"""

    ON_RELEASE = "on_release"  # 松开释放
    IMMEDIATE = "immediate"  # 立即释放
    MANUAL = "manual"  # 手动释放


@Editable
@Resizable(resize_strategy=ResizableDecorator.RESIZE_CENTER)
class SkillCasting(BaseWidget):
    """技能释放按钮组件 - 圆形半透明按钮"""

    # 组件元数据
    WIDGET_NAME = pgettext("Controller Widgets", "Skill Casting")
    PLACED_HINT = pgettext(
        "Controller Widgets",
        "Place this over the skill button, bind a key and aim with the mouse",
    )
    WIDGET_DESCRIPTION = pgettext(
        "Controller Widgets",
        "Commonly used when using the characters' skills, click and cooperate with the mouse to release skills.",
    )

    # 映射模式固定尺寸
    MAPPING_MODE_HEIGHT = 30

    cancel_button_widget = {"widget": None}
    cancel_button_config = create_switch_config(
        key="enable_cancel_button",
        label=pgettext("Controller Widgets", "Enable Cancel Button"),
        value=False,
        description=pgettext(
            "Controller Widgets",
            "Enable a cancel casting button that can interrupt ongoing skill casting",
        ),
    )

    @property
    def MAPPING_MODE_WIDTH(self):
        """根据文字长度计算映射模式宽度，与draw_mapping_mode_background的逻辑保持一致"""
        if self.text:
            # 估算文字宽度：对于12px的Arial字体
            # 英文数字字符平均约7-8px，为保险起见用8px
            # 中文字符约12px，这里简化统一按8px估算（略保守）
            estimated_text_width = len(self.text) * 8

            # 加上左右内边距 (padding_x = 8 * 2 = 16)
            padding_x = 8
            rect_width = estimated_text_width + 2 * padding_x

            # 确保最小宽度 24，与draw_mapping_mode_background一致
            rect_width = max(rect_width, 24)

            # 为了保险起见，再加4px缓冲，确保不会被截断
            return rect_width + 4
        else:
            # 无文字时的默认宽度，与draw_mapping_mode_background的default保持一致
            return 24 + 4  # 24是最小宽度，+4是缓冲

    def __init__(
        self,
        x: int = 0,
        y: int = 0,
        width: int = 150,
        height: int = 150,
        text: str = "",
        default_keys: set[KeyCombination] | None = None,
        *,
        runtime_context: ControllerRuntimeContext,
    ):
        # 初始化基类，传入默认按键
        super().__init__(
            x,
            y,
            min(width, height),
            min(width, height),
            pgettext("Controller Widgets", "Skill Casting"),
            text,
            default_keys,
            min_width=25,
            min_height=25,
            runtime_context=runtime_context,
        )

        self._skill_state = SkillState.INACTIVE
        self._cursor_position = (0, 0)
        self._current_position = (self.center_x, self.center_y)
        self._current_task: asyncio.Task[None] | None = None
        self._key_released_during_moving = False
        self._cancel_target_position: tuple[float, float] | None = None
        self._move_interval = 0.02
        self._move_steps_total = 6

        # 设置配置项
        self.setup_config()
        self._install_radius_drag()

        # 监听选中状态变化，用于圆形绘制通知
        self.connect("notify::is-selected", self._on_selection_changed)

        self.event_bus.subscribe(EventType.MOUSE_MOTION, self._on_mouse_motion, subscriber=self)
        self.event_bus.subscribe(EventType.CANCEL_CASTING, self._on_cancel_casting, subscriber=self)

    @property
    def is_reentrant(self) -> bool:
        return self.get_config_value("cast_timing") == CastTiming.IMMEDIATE.value

    def _on_mouse_motion(self, event: Event[InputEvent]) -> None:
        position = event.data.position
        if position is None:
            return
        # Every placed skill sees the same cursor stream. Remember the latest
        # position for the next press, but only project it while steering a
        # live contact. A timed move keeps the target captured at key-down.
        self._cursor_position = position
        if self._skill_state in (SkillState.ACTIVE, SkillState.LOCKED):
            self._current_position = self._map_circle_to_circle(*position)
            self._emit_touch_event(AMotionEventAction.MOVE, replaceable=True)

    def on_key_triggered(
        self, key_combination: KeyCombination | None = None, event: InputEvent | None = None
    ) -> bool:
        if event is None or event.event_type != InputEventType.KEY_PRESS:
            return False
        if self._skill_state == SkillState.LOCKED:
            self.stop_gesture()
        elif self._skill_state == SkillState.INACTIVE:
            target = self._map_circle_to_circle(*self._cursor_position)
            if self.pointer_id_manager.allocate(self) is None:
                return False
            # GTK may deliver the release before the event loop starts the
            # movement task. Commit the state and DOWN together so a short
            # press still receives exactly one UP at the end of the move.
            self._skill_state = SkillState.MOVING
            self._current_position = (self.center_x, self.center_y)
            self._emit_touch_event(AMotionEventAction.DOWN)
            self._current_task = asyncio.create_task(self._move_to_target(target))
        return True

    def on_key_released(
        self, key_combination: KeyCombination | None = None, event: InputEvent | None = None
    ) -> bool:
        if self._skill_state == SkillState.ACTIVE:
            self.stop_gesture()
        elif self._skill_state == SkillState.MOVING:
            self._key_released_during_moving = True
        return True

    def _on_cancel_casting(self, event: Event) -> None:
        target = (event.data["x"], event.data["y"])
        if self._skill_state == SkillState.MOVING:
            # Finish the initial stroke before moving to the cancel button.
            self._cancel_target_position = target
        elif self._skill_state in (SkillState.ACTIVE, SkillState.LOCKED):
            self._skill_state = SkillState.CANCELING
            self._current_task = asyncio.create_task(self._move_to_target(target))

    async def _move_to_target(self, target: tuple[float, float]) -> None:
        try:
            await self._smooth_move_to_target(target)
            if self._cancel_target_position is not None:
                self._skill_state = SkillState.CANCELING
                await self._smooth_move_to_target(self._cancel_target_position)

            if self._skill_state != SkillState.CANCELING:
                timing = self.get_config_value("cast_timing")
                if timing == CastTiming.MANUAL.value:
                    self._skill_state = SkillState.LOCKED
                elif timing == CastTiming.ON_RELEASE.value and not self._key_released_during_moving:
                    self._skill_state = SkillState.ACTIVE
        except Exception:
            logger.exception("SkillCasting movement failed")

        # stop_gesture() owns external cancellation and releases synchronously.
        # CancelledError must bypass this block so an old task can never lift
        # the next gesture if the user presses again before it unwinds.
        self._current_task = None
        if self._skill_state in (SkillState.MOVING, SkillState.CANCELING):
            self.stop_gesture()

    async def _smooth_move_to_target(self, target: tuple[float, float]):
        start_x, start_y = self._current_position
        target_x, target_y = target
        async for progress in timed_steps(self._move_steps_total, self._move_interval):
            self._current_position = (
                start_x + (target_x - start_x) * progress,
                start_y + (target_y - start_y) * progress,
            )
            self._emit_touch_event(AMotionEventAction.MOVE)

        # Give the final aim sample its full dwell before an immediate release.
        await self.runtime_context.wait_for_control()
        await asyncio.sleep(self._move_interval)

    def stop_gesture(self) -> None:
        if self._skill_state == SkillState.INACTIVE:
            return
        if self._current_task is not None:
            self._current_task.cancel()
            self._current_task = None
        self._emit_touch_event(AMotionEventAction.UP)
        self.pointer_id_manager.release(self)
        self._skill_state = SkillState.INACTIVE
        self._key_released_during_moving = False
        self._cancel_target_position = None

    def on_delete(self) -> None:
        self.stop_gesture()
        super().on_delete()

    def setup_config(self) -> None:
        """设置配置项"""

        # 添加圆半径配置（世界空间半径，而非屏幕像素）
        circle_radius_config = create_slider_config(
            key="circle_radius",
            label=pgettext("Controller Widgets", "Casting Radius"),
            value=5.0,
            min_value=1.0,
            max_value=12.0,
            step=0.1,
            description=pgettext(
                "Controller Widgets",
                "Radius of the ground-circle in world space used for perspective mapping",
            ),
        )

        # 相机俯仰角（tilt）
        tilt_angle_config = create_slider_config(
            key="tilt_angle",
            label=pgettext("Controller Widgets", "Camera Tilt"),
            value=45.0,
            min_value=8.0,
            max_value=85.0,
            step=0.5,
            description=pgettext(
                "Controller Widgets",
                "Camera tilt angle for perspective circle mapping",
            ),
        )

        # 垂直视野（FOV）
        camera_fov_config = create_slider_config(
            key="camera_fov",
            label=pgettext("Controller Widgets", "Vertical FOV"),
            value=36.0,
            min_value=20.0,
            max_value=120.0,
            step=0.5,
            description=pgettext(
                "Controller Widgets",
                "Vertical field of view used in the perspective projection",
            ),
        )

        # 地面原点在屏幕上的位置，使用百分比（0~100）
        origin_x_config = create_slider_config(
            key="origin_x",
            label=pgettext("Controller Widgets", "Origin X"),
            value=50.0,
            min_value=0.0,
            max_value=100.0,
            step=0.1,
            description=pgettext(
                "Controller Widgets",
                "Horizontal position of ground origin on screen",
            ),
        )

        origin_y_config = create_slider_config(
            key="origin_y",
            label=pgettext("Controller Widgets", "Origin Y"),
            value=50.0,
            min_value=0.0,
            max_value=100.0,
            step=0.1,
            description=pgettext(
                "Controller Widgets",
                "Vertical position of ground origin on screen",
            ),
        )

        # 添加施法时机配置
        cast_timing_config = create_dropdown_config(
            key="cast_timing",
            label=pgettext("Controller Widgets", "Cast Timing"),
            options=[
                CastTiming.ON_RELEASE.value,
                CastTiming.IMMEDIATE.value,
                CastTiming.MANUAL.value,
            ],
            option_labels={
                CastTiming.ON_RELEASE.value: pgettext(
                    "Controller Widgets", "On Release"
                ),
                CastTiming.IMMEDIATE.value: pgettext("Controller Widgets", "Immediate"),
                CastTiming.MANUAL.value: pgettext("Controller Widgets", "Manual"),
            },
            value=CastTiming.ON_RELEASE.value,
            description=pgettext(
                "Controller Widgets",
                "Determines when the skill casting ends: On Release (default), Immediate (auto-release after moving), or Manual (sticky mode)",
            ),
        )

        # 添加取消施法按钮配置

        self.add_config_item(circle_radius_config)
        self._radius_config = circle_radius_config
        self.add_config_item(tilt_angle_config)
        self.add_config_item(camera_fov_config)
        self.add_config_item(origin_x_config)
        self.add_config_item(origin_y_config)
        self.add_config_item(cast_timing_config)
        self.add_config_item(self.cancel_button_config)

        for key in ("circle_radius", "tilt_angle", "camera_fov", "origin_x", "origin_y"):
            self.add_config_change_callback(key, self._on_projection_changed)
        self.add_config_change_callback(
            "enable_cancel_button", self._on_cancel_button_config_changed
        )

    def _on_projection_changed(self, key, value, restoring):
        self._update_circle_if_selected()
        if key == "circle_radius":
            self.queue_draw()

    def _on_cancel_button_config_changed(self, key, value, restoring):
        if not restoring:
            if value:
                self._enable_cancel_button()
            else:
                self._disable_cancel_button()

    def _enable_cancel_button(self):
        """启用取消施法按钮"""
        if self.cancel_button_widget["widget"] is not None:
            return

        w, h = self.screen_geometry.get_host_resolution()
        # 发送事件通知window创建取消按钮
        create_data = {
            "widget": CancelCasting(runtime_context=self.runtime_context),
            "x": 0.8 * w,
            "y": h / 2,
        }

        self.event_bus.emit(Event(EventType.CREATE_WIDGET, self, create_data))
        self.cancel_button_widget["widget"] = create_data["widget"]

    def _disable_cancel_button(self):
        """禁用取消施法按钮"""
        if self.cancel_button_widget["widget"] is None:
            return

        # 发送事件通知window删除取消按钮
        self.event_bus.emit(
            Event(EventType.DELETE_WIDGET, self, self.cancel_button_widget["widget"])
        )
        self.cancel_button_widget["widget"] = None

    def _update_circle_if_selected(self):
        """如果当前组件被选中，更新圆形绘制"""
        if self.is_selected:
            circle_data = {
                "widget_id": id(self),
                "widget_type": "skill_casting",
                "circle_radius": self.get_config_value("circle_radius"),
                "tilt_angle": self.get_config_value("tilt_angle"),
                "camera_fov": self.get_config_value("camera_fov"),
                "origin_x": self.get_config_value("origin_x"),
                "origin_y": self.get_config_value("origin_y"),
                "action": "show",
            }
            self.event_bus.emit(Event(EventType.WIDGET_SELECTION_OVERLAY, self, circle_data))

    def _on_selection_changed(self, widget, pspec):
        """当选中状态变化时的回调"""
        if self.is_selected:
            # 发送显示圆形的事件
            circle_data = {
                "widget_id": id(self),
                "widget_type": "skill_casting",
                "circle_radius": self.get_config_value("circle_radius"),
                "tilt_angle": self.get_config_value("tilt_angle"),
                "camera_fov": self.get_config_value("camera_fov"),
                "origin_x": self.get_config_value("origin_x"),
                "origin_y": self.get_config_value("origin_y"),
                "action": "show",
            }
            self.event_bus.emit(Event(EventType.WIDGET_SELECTION_OVERLAY, self, circle_data))
        else:
            # 发送隐藏圆形的事件
            circle_data = {
                "widget_id": id(self),
                "widget_type": "skill_casting",
                "action": "hide",
            }
            self.event_bus.emit(Event(EventType.WIDGET_SELECTION_OVERLAY, self, circle_data))

    def get_edit_chrome_radius(self):
        return max(5, min(24, min(self.width, self.height) / 2 - 4))

    def _radius_track(self):
        """Leave the center and resize handles usable in small saved layouts."""
        x = self.width / 2 - self.get_edit_chrome_radius() - 15
        if x < 13:
            return None
        half = min(28, self.height / 3)
        return x, self.height / 2 - half, self.height / 2 + half

    def _install_radius_drag(self):
        # Claim only presses on the scale. Ordinary drags and keycap clicks
        # must continue to reach the shared workspace interaction handlers.
        drag = Gtk.GestureDrag(button=1)
        drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

        def begin(gesture, x, y):
            track = self._radius_track()
            if (
                self.mapping_mode or not track
                or abs(x - track[0]) > 10
                or not track[1] - 5 <= y <= track[2] + 5
            ):
                gesture.set_state(Gtk.EventSequenceState.DENIED)
                return
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._set_radius_at(y)

        def update(gesture, dx, dy):
            valid, _, start_y = gesture.get_start_point()
            if valid and gesture.is_recognized():
                self._set_radius_at(start_y + dy)

        drag.connect("drag-begin", begin)
        drag.connect("drag-update", update)
        self.add_controller(drag)

    def _set_radius_at(self, y):
        _, top, bottom = self._radius_track()
        cfg = self._radius_config
        fraction = max(0, min(1, (bottom - y) / (bottom - top)))
        value = cfg.min_value + fraction * (cfg.max_value - cfg.min_value)
        self.set_config_value(cfg.key, round(round(value / cfg.step) * cfg.step, 1))

    def _draw_radius_track(self, cr):
        track = self._radius_track()
        if not track:
            return
        x, top, bottom = track
        cfg = self._radius_config
        value = float(cfg.value)
        fraction = (value - cfg.min_value) / (cfg.max_value - cfg.min_value)
        knob = bottom - fraction * (bottom - top)
        cr.set_line_width(2)
        for start, end, color in ((top, knob, art.OUTLINE), (knob, bottom, (0.02, 0.77, 1, 1))):
            cr.set_source_rgba(*color)
            cr.move_to(x, start)
            cr.line_to(x, end)
            cr.stroke()
        art.rounded(cr, x - 11, knob - 6, 22, 12, 2)
        cr.set_source_rgba(1, 1, 1, 0.94)
        cr.fill()
        art.caption(cr, x, knob, f"{value:g}", 8, (0.12, 0.14, 0.19, 1))

    def draw_selection_border(self, cr, width, height):
        art.ring(cr, width / 2, height / 2, self.get_edit_chrome_radius(), self.is_selected)

    def draw_widget_content(self, cr, width, height):
        # Keep the key legible independently of the configured cast radius.
        # The selected range still follows the original projection and resize
        # geometry, which is also used by the runtime touch calculation.
        x, y, radius = width / 2, height / 2, self.get_edit_chrome_radius()
        art.disc(cr, x, y, radius, art.BODY, art.OUTLINE)
        art.disc(cr, x, y, radius * .74, (.16, .26, .32, .78))
        art.disc(cr, x, y, radius * .48, (.2, .34, .40, .66))
        self._draw_radius_track(cr)
        if self.is_selected:
            cr.set_source_rgba(.6, .85, 1, .65)
            cr.set_line_width(1)
            # The slider caption leaves a current point. Start the range circle
            # separately so Cairo does not connect that point to the arc.
            cr.new_sub_path()
            cr.arc(x, y, max(radius, min(x, y) - 4), 0, math.tau)
            cr.stroke()

    def _map_circle_to_circle(
        self, mouse_x: float, mouse_y: float
    ) -> tuple[float, float]:
        """
        使用透视投影，将屏幕上的坐标映射到地面圆（世界空间）上，
        再将该圆上的点归一化映射到技能按钮自身的圆形范围内。

        参考 `perspective_circle_static.html` 中的 screenToWorld + 归一化逻辑：
        - 世界平面：X 轴向右，Z 轴向前，Y=0 为地面
        - 相机绕 X 轴俯仰 tilt_angle，垂直视野 camera_fov
        - (origin_x, origin_y) 定义地面原点在屏幕上的位置（归一化 0~1）
        """
        # 获取窗口分辨率
        window_width, window_height = self.screen_geometry.get_host_resolution()
        if window_width <= 0 or window_height <= 0:
            return (self.center_x, self.center_y)

        # 读取透视相关配置
        radius_world = float(self.get_config_value("circle_radius") or 5.0)
        tilt_deg = float(self.get_config_value("tilt_angle") or 45.0)
        fov_deg = float(self.get_config_value("camera_fov") or 36.0)
        origin_x_percent = float(self.get_config_value("origin_x") or 50.0)
        origin_y_percent = float(self.get_config_value("origin_y") or 50.0)
        origin_x_ratio = origin_x_percent / 100.0
        origin_y_ratio = origin_y_percent / 100.0

        # 屏幕上的地面原点（像素）
        origin_sx = origin_x_ratio * window_width
        origin_sy = origin_y_ratio * window_height

        # 垂直 FOV -> 焦距（以窗口高度为参考）
        if fov_deg <= 0 or fov_deg >= 180:
            fov_deg = 36.0
        fov_rad = math.radians(fov_deg)
        focal = (window_height / 2.0) / math.tan(fov_rad / 2.0)

        # 相机到原点的距离 L：保持常量，避免被半径缩放抵消屏幕效果
        # 对齐 HTML demo：默认半径 5、距离约 13.66
        cam_dist = 13.66

        tilt_rad = math.radians(tilt_deg)

        # 将屏幕坐标反投影到地面 (Y=0) 上的世界坐标 (wx, wz)
        sx_n = (mouse_x - origin_sx) / focal
        sy_n = (origin_sy - mouse_y) / focal

        denom = math.sin(tilt_rad) - sy_n * math.cos(tilt_rad)
        if abs(denom) < 1e-7:
            # 退化情况，直接返回技能按钮中心
            return (self.center_x, self.center_y)

        wz = sy_n * cam_dist / denom
        depth = cam_dist + wz * math.cos(tilt_rad)
        wx = sx_n * depth

        # 世界空间中，地面圆心固定为 (0, 0)
        dx = wx
        dz = wz
        dist = math.hypot(dx, dz)

        widget_center_x = self.center_x
        widget_center_y = self.center_y
        widget_radius = self.width / 2.0

        if dist <= 1e-6 or radius_world <= 0 or widget_radius <= 0:
            return (widget_center_x, widget_center_y)

        # 归一化到 [0, 1]，超过圆半径则截断到边界
        ratio_world = min(1.0, dist / radius_world)
        nx = dx / dist * ratio_world
        nz = dz / dist * ratio_world

        # 将世界归一化坐标映射到 widget 自身的圆形范围
        # 注意：世界中的 +Z 在屏幕上是“向上”（参考 perspective_circle_static.html 的 top view），
        # 所以这里要对 Y 轴取反，保证方向一致。
        target_x = widget_center_x + nx * widget_radius
        target_y = widget_center_y - nz * widget_radius

        return (target_x, target_y)

    def _emit_touch_event(
        self, action: AMotionEventAction, *, replaceable: bool = False
    ) -> None:
        pos = self._current_position
        w, h = self.screen_geometry.get_host_resolution()
        device_resolution = self.screen_geometry.get_device_resolution_for_client(w, h)
        pressure = 1.0 if action != AMotionEventAction.UP else 0.0
        buttons = AMotionEventButtons.PRIMARY if action != AMotionEventAction.UP else 0
        pointer_id = self.pointer_id_manager.get_allocated_id(self)
        if pointer_id is None:
            return

        msg = InjectTouchEventMsg(
            action=action,
            pointer_id=pointer_id,
            position=(int(pos[0]), int(pos[1]), w, h),
            device_resolution=device_resolution,
            pressure=pressure,
            action_button=AMotionEventButtons.PRIMARY,
            buttons=buttons,
        )
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg, replaceable=replaceable))

    def get_editable_regions(self) -> list["EditableRegion"]:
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
