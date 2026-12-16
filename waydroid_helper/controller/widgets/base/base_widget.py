#!/usr/bin/env python3
"""
基础组件类
提供可拖动、可调整大小的组件基类
"""

from __future__ import annotations

from gettext import gettext as _
from typing import TYPE_CHECKING, Any, Callable, TypeVar, TypedDict, cast

import gi

from waydroid_helper.controller.core.runtime import ControllerRuntimeContext

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Gdk, GObject, Gtk

from waydroid_helper.controller.core import Event, EventType, KeyCombination
from waydroid_helper.controller.core.utils import is_point_in_rect
from waydroid_helper.controller.widgets.base import control_art as art
from waydroid_helper.controller.widgets.base.edit_controls import (
    EditControls,
)
from waydroid_helper.controller.widgets.base.edit_interaction import EditControlInteraction
from waydroid_helper.controller.widgets.base.decorator_contracts import (
    EditableWidgetBehavior,
    ResizableWidgetBehavior,
    WidgetDecoratorBehavior,
)
from waydroid_helper.controller.widgets.base.draw_overlay import snapshot_artwork
from waydroid_helper.controller.widgets.base.mode_layout import WidgetModeLayout
from waydroid_helper.controller.widgets.config import (
    ConfigManager,
    create_switch_config,
    create_text_config,
)

if TYPE_CHECKING:
    from cairo import Context, Surface
    from waydroid_helper.controller.core.handler import InputEvent
    from waydroid_helper.controller.widgets.config import ConfigItem
from cairo import FontSlant, FontWeight
from waydroid_helper.util.numeric import clamp

WidgetBehaviorT = TypeVar("WidgetBehaviorT", bound=WidgetDecoratorBehavior)


class EditableRegion(TypedDict):
    """可编辑区域类型定义"""

    id: str
    name: str
    bounds: tuple[int, int, int, int]
    get_keys: Callable[[], set[KeyCombination]]
    set_keys: Callable[[set[KeyCombination]], None]


class BaseWidget(Gtk.Widget):
    """基础可拖动调整大小组件"""

    # 组件元数据 - 子类可以覆盖这些属性
    WIDGET_NAME = "Base Widget"
    EDIT_REGION_NAME: str | None = None
    WIDGET_DESCRIPTION = "Base widget, providing basic drag and select functionality"
    # Use the control description unless the editor has a more specific next step.
    PLACED_HINT: str | None = None
    WIDGET_VERSION = "1.3"

    # 映射模式固定尺寸 - 子类可以覆盖这些值
    MAPPING_MODE_WIDTH = 50  # 默认映射模式宽度
    MAPPING_MODE_HEIGHT = 50  # 默认映射模式高度
    HAS_MAPPING_HINT = True
    CENTER_MAPPING_HINT = False

    # 按键映射特性 - 子类可以覆盖这个值
    IS_REENTRANT = False  # 是否支持可重入（长按重复触发），默认不支持
    ALLOW_CONTEXT_MENU_CREATION = True  # 是否允许通过右键菜单创建

    SETTINGS_PANEL_AUTO_HIDE = True

    # 定义GObject属性
    __gtype_name__ = "BaseWidget"

    # 将is_selected设为可观察的属性
    is_selected = GObject.Property(type=bool, default=False)

    # 添加mapping_mode属性，用于控制绘制样式
    mapping_mode = GObject.Property(type=bool, default=False)

    def __init__(
        self,
        x:int=0,
        y:int=0,
        width:int=150,
        height:int=100,
        title:str="Component",
        text:str="",
        default_keys:set[KeyCombination]|None=None,
        min_width:int=100,
        min_height:int=100,
        *,
        runtime_context: ControllerRuntimeContext,
    ):
        super().__init__()

        # 基础属性
        self.original_width:int = width  # 保存原始尺寸
        self.original_height:int = height
        self.title:str = title
        self.text:str = text  # 显示文本，独立于按键映射

        # 编辑模式下的坐标也是业务实际使用的坐标
        self.x:int = x  # 编辑模式下x坐标
        self.y:int = y  # 编辑模式下y坐标
        self.width:int = width  # 编辑模式下宽度
        self.height:int = height  # 编辑模式下高度

        self.min_width:int = min_width
        self.min_height:int = min_height

        # 按键映射属性
        self.final_keys: set[KeyCombination] = (
            set(default_keys) if default_keys else set()
        )  # 最终保存的按键组合集合

        # 交互状态
        self.is_hovered = False
        self.hover_region = None
        self.capture_preview = None
        self.capture_region = None
        self.caret_visible = False
        self.is_dragging:bool = False
        self.drag_start_x:int = 0
        self.drag_start_y:int = 0
        self._skip_delayed_bring_to_front: bool = False

        # 设置大小
        self.set_size_request(width, height)

        self._edit_controls = EditControls()
        self._mode_layout = WidgetModeLayout()
        self._widget_behaviors: dict[
            type[WidgetDecoratorBehavior],
            WidgetDecoratorBehavior,
        ] = {}

        # 添加事件控制器
        self.setup_event_controllers()

        # The composition root owns every runtime dependency. Widgets must not
        # create isolated event buses, geometry, key registries, or pointer ID
        # managers because those objects coordinate state across all widgets in
        # the same controller window.
        self.runtime_context = runtime_context
        self.screen_geometry = runtime_context.screen_geometry
        event_bus = runtime_context.event_bus
        pointer_id_manager = runtime_context.pointer_id_manager
        key_registry = runtime_context.key_registry

        self._edit_interaction = EditControlInteraction(
            self._edit_controls,
            on_delete=lambda host: event_bus.emit(
                Event(EventType.DELETE_WIDGET, host, host)
            ),
            on_settings=lambda host, auto_hide: event_bus.emit(
                Event(EventType.SETTINGS_WIDGET, host, auto_hide)
            ),
        )
        self.config_manager = ConfigManager(event_bus)
        self.event_bus = event_bus
        self.pointer_id_manager = pointer_id_manager
        self.pointer_input_ownership = runtime_context.pointer_input_ownership
        self.key_registry = key_registry

    def enable_hint_settings(self):
        if not self.HAS_MAPPING_HINT:
            return
        self.add_config_item(
            create_switch_config("show_hint", _("Show control hint"), True)
        )
        self.add_config_item(
            create_text_config("hint_note", _("Hint label"), "", max_length=40)
        )
        self.add_config_change_callback("show_hint", lambda *_: self.queue_draw())
        self.add_config_change_callback("hint_note", self.refresh_mapping_hint)

    def _set_root_cursor(self, cursor_name: str) -> None:
        root = self.get_root()
        if root:
            root = cast("Gtk.Window", root)
            root.set_cursor_from_name(cursor_name)

    def _mapping_label_width(self) -> int:
        # Reserve eight pixels per character, eight for each horizontal pad
        # and four pixels of overflow room for wider glyphs.
        return max(24, len(self.text or "") * 8 + 16) + 4

    @property
    def mapping_anchor(self) -> tuple[float, float]:
        return self.x + self.width / 2, self.y + self.height / 2

    @property
    def mapping_start_x(self) -> float:
        return self._mapping_hint_position()[0]

    @property
    def mapping_start_y(self) -> float:
        return self._mapping_hint_position()[1]

    def _mapping_hint_position(self) -> tuple[float, float]:
        width, height = self.MAPPING_MODE_WIDTH, self.MAPPING_MODE_HEIGHT
        x, y = self.mapping_anchor
        if self.CENTER_MAPPING_HINT or not self.HAS_MAPPING_HINT:
            return x - width / 2, y - height / 2

        # A point binding labels its target from the lower right. GTK positions
        # the entire widget, which also includes transparent padding. Use
        # the painted badge bounds so switching to a longer key or a custom
        # note never puts that padding between the target and its label.
        badge_w, badge_h = self._mapping_badge_size(width, height)
        view_w, view_h = self.screen_geometry.get_host_resolution()
        if view_w > 0:
            x = clamp(x, 0, view_w - badge_w)
        if view_h > 0:
            y = clamp(y, 0, view_h - badge_h)
        return x - (width - badge_w) / 2, y - (height - badge_h) / 2

    def refresh_mapping_hint(self, *_):
        # A profile can restore its note and recorded endpoint after GTK has
        # already placed the widget in mapping mode.
        if self.mapping_mode:
            self._mode_layout.place_mapping_hint(self)
        self.queue_draw()

    @property
    def center_x(self) -> float:
        return self.x + self.width / 2

    @property
    def center_y(self) -> float:
        return self.y + self.height / 2

    @property
    def center(self) -> tuple[float, float]:
        return self.center_x, self.center_y

    def set_default_keys(self, default_keys: set[KeyCombination] | None):
        self.final_keys = set(default_keys or ())

    def register_widget_behavior(
        self,
        contract: type[WidgetBehaviorT],
        behavior: WidgetBehaviorT,
    ) -> None:
        """Install a decorator behavior behind BaseWidget's stable hooks.

        Decorators used to monkey-patch public methods onto each widget
        instance. Keeping the behavior in this registry gives app-layer code a
        single, explicit surface while still allowing decorators to own their
        feature-specific state.
        """
        if not isinstance(behavior, contract):
            raise TypeError(
                f"{type(behavior).__name__} does not implement "
                f"{contract.__name__}"
            )
        self._widget_behaviors[contract] = behavior

    def get_widget_behavior(
        self,
        contract: type[WidgetBehaviorT],
    ) -> WidgetBehaviorT | None:
        behavior = self._widget_behaviors.get(contract)
        if behavior is None:
            return None
        return cast(WidgetBehaviorT, behavior)

    def supports_editing_interaction(self) -> bool:
        return self.get_widget_behavior(EditableWidgetBehavior) is not None

    def should_keep_editing_on_click(self, x: float, y: float) -> bool:
        behavior = self.get_widget_behavior(EditableWidgetBehavior)
        if behavior is None:
            return False
        return behavior.should_keep_editing_on_click(x, y)

    def cancel_editing(self) -> None:
        behavior = self.get_widget_behavior(EditableWidgetBehavior)
        if behavior is not None:
            behavior.cancel_editing()

    def get_captured_keys(self) -> set[KeyCombination]:
        behavior = self.get_widget_behavior(EditableWidgetBehavior)
        if behavior is None:
            return set()
        return behavior.get_captured_keys()

    def supports_resizing(self) -> bool:
        return self.get_widget_behavior(ResizableWidgetBehavior) is not None

    def check_resize_direction(self, x: float, y: float) -> str | None:
        behavior = self.get_widget_behavior(ResizableWidgetBehavior)
        if behavior is None:
            return None
        return behavior.check_resize_direction(x, y)

    def start_resize(self, x: float, y: float, resize_direction: str) -> None:
        behavior = self.get_widget_behavior(ResizableWidgetBehavior)
        if behavior is not None:
            behavior.start_resize(x, y, resize_direction)

    def is_resizing(self) -> bool:
        behavior = self.get_widget_behavior(ResizableWidgetBehavior)
        if behavior is None:
            return False
        return behavior.is_resizing()

    def on_resize_release(self) -> None:
        behavior = self.get_widget_behavior(ResizableWidgetBehavior)
        if behavior is not None:
            behavior.on_resize_release()

    def handle_resize_motion(self, global_x: float, global_y: float) -> None:
        behavior = self.get_widget_behavior(ResizableWidgetBehavior)
        if behavior is not None:
            behavior.handle_resize_motion(global_x, global_y)

    def get_layout_key_mappings(self) -> set[KeyCombination]:
        return set(self.final_keys)

    def set_text_if_empty(self, text: str) -> bool:
        if self.text:
            return False
        self.text = text
        return True

    def mark_skip_delayed_bring_to_front(self) -> None:
        self._skip_delayed_bring_to_front = True

    def should_skip_delayed_bring_to_front(self) -> bool:
        return self._skip_delayed_bring_to_front

    def clear_skip_delayed_bring_to_front(self) -> None:
        self._skip_delayed_bring_to_front = False

    def add_config_item(self, config_item: "ConfigItem") -> None:
        """添加配置项"""
        self.config_manager.add_config(config_item)

    def get_config_manager(self) -> ConfigManager:
        """获取配置管理器"""
        return self.config_manager

    def set_config_value(self, key: str, value: Any) -> bool:
        """设置配置值"""
        return self.config_manager.set_value(key, value)

    def get_config_value(self, key: str) -> Any:
        """获取配置值"""
        return self.config_manager.get_value(key)

    def add_config_change_callback(self, key: str, callback: Callable[[str, Any, bool], None]) -> None:
        """添加配置变更回调"""
        self.config_manager.add_change_callback(key, callback)

    def setup_event_controllers(self):
        """设置基础事件控制器 - 只处理widget特定的事件"""
        # 使组件可获得焦点（用于键盘事件）
        self.set_focusable(True)

        # 添加删除按钮的鼠标事件控制器
        self._motion_controller = Gtk.EventControllerMotion.new()
        self._motion_controller.connect("motion", self._on_motion)
        self._motion_controller.connect("leave", self._on_leave)
        # click
        self._click_controller = Gtk.GestureClick.new()
        self._click_controller.set_button(Gdk.BUTTON_PRIMARY)  # 只处理左键
        self._click_controller.connect("pressed", self._on_clicked)
        self.add_controller(self._motion_controller)
        self.add_controller(self._click_controller)

    def _on_clicked(self, controller, n_press, x, y):
        """处理删除按钮的点击事件"""
        if not self.mapping_mode and (self.adjust_at(x, y) or self._edit_interaction.handle_click(self, x, y)):
            controller.set_state(Gtk.EventSequenceState.CLAIMED)
            return True
        return False

    def adjust_at(self, x, y):
        return False

    def _on_motion(self, controller, x, y):
        """处理删除按钮的鼠标移动事件"""
        if self.mapping_mode:
            return
        region = self.get_region_at_position(x, y)
        ident = region["id"] if region else None
        if not self.is_hovered or self.hover_region != ident:
            self.is_hovered = True
            self.hover_region = ident
            self.queue_draw()
        self._edit_interaction.handle_motion(self, x, y)

    def _on_leave(self, controller):
        """处理鼠标离开删除按钮事件"""
        if self.is_hovered:
            self.is_hovered = False
            self.hover_region = None
            self.queue_draw()
        self._edit_interaction.handle_leave(self)

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        # Omit invisible hints before creating a render node. A transparent
        # bitmap still costs a texture and a blend over the moving guest.
        # Keeping the widget allocated preserves input and target geometry.
        if self.mapping_mode:
            if self.HAS_MAPPING_HINT and self.get_config_value("show_hint") is not False:
                snapshot_artwork(self, snapshot, self._draw_hint)
            return
        self.snapshot_editor(snapshot)

    def snapshot_editor(self, snapshot: Gtk.Snapshot) -> None:
        snapshot_artwork(self, snapshot, self._draw_editor)
        if self.is_selected:
            resize = self.get_widget_behavior(ResizableWidgetBehavior)
            if resize is not None:
                resize.snapshot_handles(snapshot)

    def _draw_hint(self, cr, width: int, height: int) -> None:
        note = self.get_config_value("hint_note")
        if note:
            # Fit the custom hint into the existing mapping badge. The
            # control's Android target geometry is independent of the text.
            badge_w, badge_h = self._mapping_badge_size(width, height)
            art.rounded(
                cr, (width - badge_w) / 2, (height - badge_h) / 2, badge_w, badge_h, 8
            )
            cr.set_source_rgba(.16, .17, .18, .80)
            cr.fill()
            from gi.repository import Pango, PangoCairo

            layout = self.create_pango_layout(note)
            layout.set_width(width * Pango.SCALE)
            layout.set_alignment(Pango.Alignment.CENTER)
            layout.set_ellipsize(Pango.EllipsizeMode.END)
            cr.set_source_rgb(1, 1, 1)
            cr.move_to(0, max(0, (height - layout.get_pixel_size()[1]) / 2))
            PangoCairo.show_layout(cr, layout)
        else:
            self.draw_mapping_mode(cr, width, height)

    def _draw_editor(self, cr: Context[Surface], width: int, height: int) -> None:
        self.draw_widget_content(cr, width, height)
        if self.supports_editing_interaction():
            from waydroid_helper.controller.widgets.base import binding_art
            for region in self.get_editable_regions():
                binding_art.paint(self, cr, region)
        else:
            self.draw_text_content(cr, width, height)
        self.draw_selection_indicators(cr, width, height)

    def draw_widget_content(self, cr, width, height):
        art.disc(cr, width / 2, height / 2, min(width, height)/2 - 6,
                 art.BODY, art.OUTLINE)

    def draw_text_content(self, cr:'Context[Surface]', width:int, height:int)->None:
        """绘制文本内容 - 公共逻辑"""
        if self.text:
            raise NotImplementedError("子类必须实现draw_text_content方法")
        elif hasattr(self, "title") and self.title and self.title != "组件":
            # 如果没有text但有标题，绘制标题
            cr.set_source_rgba(0, 0, 0, 1)
            cr.select_font_face("Arial", FontSlant.NORMAL, FontWeight.BOLD)
            cr.set_font_size(12)
            text_extents = cr.text_extents(self.title)
            x = (width - text_extents.width) / 2
            y = (height + text_extents.height) / 2
            cr.move_to(x, y)
            cr.show_text(self.title)

    def draw_selection_indicators(self, cr:'Context[Surface]', width:int, height:int):
        """绘制选择状态指示器"""
        if self.is_selected or self.is_hovered:
            self.draw_selection_border(cr, width, height)
            self._edit_controls.draw(self, cr)

    def draw_selection_border(self, cr, width, height):
        art.ring(cr, width / 2, height / 2, min(width, height)/2 - 6, self.is_selected)

    def draw_mapping_mode(self, cr:'Context[Surface]', width:int, height:int)->None:
        """映射模式下的精简绘制"""
        # 绘制统一的背景
        self.draw_mapping_mode_background(cr, width, height)

        # 调用子类的映射模式内容绘制
        self.draw_mapping_mode_content(cr, width, height)

    def _mapping_badge_size(self, width, height):
        if self.get_config_value("hint_note"):
            return width - 2, height - 2
        return min(width - 2, max(18, len(self.text or "") * 8 + 10)), min(height - 2, 20)

    def draw_mapping_mode_background(self, cr, width, height):
        cap_width, cap_height = self._mapping_badge_size(width, height)
        art.rounded(cr, (width-cap_width)/2, (height-cap_height)/2,
                    cap_width, cap_height, cap_height/2)
        cr.set_source_rgba(*art.HINT)
        cr.fill()

    def draw_mapping_mode_content(self, cr, width, height):
        text = self.text or ""
        labels = self.key_registry.keycap_labels
        if labels:
            # Layouts store a portable caption alongside the binding. Translate
            # generated captions at paint time so custom text and profile files
            # survive switching between controllers.
            for combo in self.final_keys:
                if text == combo.display_text:
                    text = combo.format_keycap(labels)
                    break
        art.caption(cr, width / 2, height / 2, text, 11)

    def set_selected(self, selected: bool)->None:
        """设置选择状态"""
        self.is_selected = selected
        self.queue_draw()

    def set_mapping_mode(self, mapping_mode: bool)->None:
        """设置映射模式"""
        self._mode_layout.set_mapping_mode(self, mapping_mode)

    def get_widget_bounds(self):
        """获取widget的边界信息"""
        return self._mode_layout.get_widget_bounds(self)

    def draw_delete_button(self, cr:'Context[Surface]'):
        """绘制删除按钮"""
        self._edit_controls.draw_delete_button(self, cr)

    def draw_settings_button(self, cr:'Context[Surface]'):
        """绘制一个更清晰的齿轮设置按钮"""
        self._edit_controls.draw_settings_button(self, cr)


    def get_edit_chrome_radius(self):
        return max(1, min(self.width, self.height) / 2 - 3)

    def get_delete_button_bounds(self) -> tuple[int, int, int, int]:
        """获取删除按钮的边界 (x, y, w, h) - 子类可以重写"""
        return self._edit_controls.default_delete_button_bounds(self.width, self.height, self.get_edit_chrome_radius())

    def get_settings_button_bounds(self) -> tuple[int, int, int, int]:
        """获取设置按钮的边界 (x, y, w, h) - 子类可以重写"""
        return self._edit_controls.default_settings_button_bounds(self.width, self.height, self.get_edit_chrome_radius())

    def on_widget_clicked(self, x, y):
        """widget被点击时的回调 - 子类可以重写"""

    def on_widget_double_clicked(self, x, y):
        """Bind the overlay editor's full hit region, including multi-region controls."""
        behavior = self.get_widget_behavior(EditableWidgetBehavior)
        if behavior:
            for region in self.get_editable_regions():
                if is_point_in_rect(x, y, *region["bounds"]):
                    behavior.capture_region(region)
                    return

    def on_widget_right_clicked(self, x, y):
        """widget被右键点击时的回调 - 子类可以重写"""
        return False

    def on_key_triggered(
        self,
        key_combination: KeyCombination|None = None,
        event: "InputEvent | None" = None,
    ) -> bool:
        """按键触发时调用的方法（按键按下）

        Args:
            key_combination: 触发的按键组合
        """
        raise NotImplementedError("子类必须实现on_key_triggered方法")

    def on_key_released(
        self,
        key_combination: KeyCombination|None = None,
        event: "InputEvent | None" = None,
    ) -> bool:
        """按键弹起时调用的方法（按键弹起）

        Args:
            key_combination: 弹起的按键组合
        """
        raise NotImplementedError("子类必须实现on_key_released方法")

    # 为了向后兼容，保留原有的方法
    # def get_config(self) -> dict[str, Any]:
    #     """获取widget的配置信息 - 已弃用，请使用get_config_manager()"""
    #     logger.warning(f"get_config() is deprecated, use get_config_manager() instead")
    #     return {}

    # def set_config(self, config: dict[str, Any]) -> None:
    #     """设置widget的配置信息 - 已弃用，请使用set_config_value()"""
    #     logger.warning(f"set_config() is deprecated, use set_config_value() instead")
    #     for key, value in config.items():
    #         self.set_config_value(key, value)

    # def add_config_handler(self, key: str, handler: Callable[[Any], None]) -> None:
    #     """添加配置处理函数 - 已弃用，请使用add_config_change_callback()"""
    #     logger.warning(f"add_config_handler() is deprecated, use add_config_change_callback() instead")
    #     def wrapper(config_key: str, value: Any) -> None:
    #         handler(value)
    #     self.add_config_change_callback(key, wrapper)

    def get_editable_regions(self) -> list[EditableRegion]:
        """Expose the whole widget for editing unless a control has custom hit regions."""
        return [EditableRegion(
            id="default",
            name=self.EDIT_REGION_NAME or self.WIDGET_NAME,
            bounds=(0, 0, self.width, self.height),
            get_keys=self.get_layout_key_mappings,
            set_keys=self.set_default_keys,
        )]

    def get_region_at_position(self, x:int|float, y:int|float) -> EditableRegion|None:
        """获取指定位置的区域ID - 支持多区域编辑的widget应重写此方法"""
        from waydroid_helper.controller.widgets.base import binding_art
        if self.supports_editing_interaction():
            for region in self.get_editable_regions():
                if binding_art.keycap(self, region).contains(x, y):
                    return region
        return None

    def is_point_in_delete_button(self, x:int|float, y:int|float) -> bool:
        """检查点是否在删除按钮区域内"""
        if not self._edit_controls.is_active(self):
            return False

        return self._edit_controls.hit_test_delete(self, x, y)

    def is_point_in_settings_button(self, x: int | float, y: int | float) -> bool:
        """检查点是否在设置按钮区域内"""
        if not self._edit_controls.is_active(self):
            return False

        return self._edit_controls.hit_test_settings(self, x, y)

    def on_delete(self):
        """Widget被删除时的清理方法"""
        self.set_selected(False)
        self.pointer_id_manager.release(self)

        # 清理事件总线订阅
        self.event_bus.unsubscribe_by_subscriber(self)
