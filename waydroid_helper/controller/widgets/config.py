#!/usr/bin/env python3
"""
Widget Configuration System
统一的配置系统，提供配置项定义、UI生成、验证和序列化功能
"""

from abc import ABC, abstractmethod
from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import Any, Callable

import gi

from waydroid_helper.controller.core.event_bus import Event, EventType, EventBus, MaskPoint

gi.require_version("Gtk", "4.0")
from gi.repository import GObject, Gtk

from waydroid_helper.util.log import logger


@dataclass
class ConfigBinding:
    """A settings row owns its controls, signal sources and subscriptions.

    A change signal can live on a child, a text buffer or several controls.
    Block the actual sources during model writes, including compound writes,
    so observers never see an intermediate value or a second change event.
    """

    root: Gtk.Widget
    read: Callable[[], Any]
    write: Callable[[Any], None]
    signals: tuple[tuple[GObject.Object, int], ...]
    cleanup: Callable[[], None] | None = None

    def update(self, value: Any) -> None:
        with ExitStack() as stack:
            for source, handler in self.signals:
                stack.enter_context(source.handler_block(handler))
            self.write(value)

    def close(self) -> None:
        for source, handler in self.signals:
            source.disconnect(handler)
        if self.cleanup:
            self.cleanup()


@dataclass
class ConfigItem(ABC):
    """配置项基类"""
    key: str
    label: str
    description: str = ""
    value: Any = None
    visible: bool = True
    # Sensitivity disables a config row without removing it from the layout.
    # This is useful for dependent options that should keep popover geometry stable.
    sensitive: bool = True
    
    def create_binding(self, on_change_callback: Callable[[str, Any], None]) -> ConfigBinding | None:
        """Data edited on the canvas has no settings row."""
        return None

    @abstractmethod
    def validate(self, value: Any) -> bool:
        """验证值是否合法"""

    def bind_event_bus(self, event_bus: EventBus) -> None:
        """Bind shared services needed by advanced config widgets."""
    
    def serialize(self) -> dict[str, Any]:
        """序列化配置项"""
        return {
            "key": self.key,
            "label": self.label,
            "description": self.description,
            "value": self.value,
            "type": self.__class__.__name__,
            "visible": self.visible,
            "sensitive": self.sensitive,
        }
    

@dataclass
class SliderConfig(ConfigItem):
    """滑动条配置项"""
    min_value: float = 0.0
    max_value: float = 100.0
    step: float = 1.0
    show_value: bool = True
    
    def create_binding(self, on_change_callback: Callable[[str, Any], None]) -> ConfigBinding:
        """创建滑动条UI控件"""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        
        # 标签
        label = Gtk.Label(label=self.label, xalign=0)
        label.set_tooltip_text(self.description)
        box.append(label)
        
        # 滑动条
        adjustment = Gtk.Adjustment(
            value=self.value if self.value is not None else self.min_value,
            lower=self.min_value,
            upper=self.max_value,
            step_increment=self.step,
        )
        scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=adjustment)
        scale.set_draw_value(self.show_value)
        scale.set_value_pos(Gtk.PositionType.RIGHT)
        scale.set_digits(0 if self.step >= 1 else 1)
        scale.set_hexpand(True)
        
        box.append(scale)
        handler = scale.connect("value-changed", lambda *_: on_change_callback(self.key, scale.get_value()))
        return ConfigBinding(
            box, scale.get_value, lambda value: scale.set_value(float(value)), ((scale, handler),)
        )

    def validate(self, value: Any) -> bool:
        """验证值是否在有效范围内"""
        try:
            val = float(value)
            return self.min_value <= val <= self.max_value
        except (ValueError, TypeError):
            return False
    
    def serialize(self) -> dict[str, Any]:
        """序列化滑动条配置"""
        data = super().serialize()
        data.update({
            "min_value": self.min_value,
            "max_value": self.max_value,
            "step": self.step,
            "show_value": self.show_value,
        })
        return data


@dataclass
class DropdownConfig(ConfigItem):
    """下拉选择配置项"""
    options: list[str] = field(default_factory=list)
    option_labels: dict[str, str]|None = None

    def create_binding(self, on_change_callback: Callable[[str, Any], None]) -> ConfigBinding:
        """创建下拉选择UI控件"""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        
        # 标签
        label = Gtk.Label(label=self.label, xalign=0)
        label.set_tooltip_text(self.description)
        box.append(label)
        
        # 下拉框
        dropdown = Gtk.DropDown()
        
        # 创建选项列表
        string_list = Gtk.StringList()
        for option in self.options:
            display_label = (self.option_labels or {}).get(option, option)
            string_list.append(display_label)
        
        dropdown.set_model(string_list)
        
        # 设置当前选择
        if self.value in self.options:
            dropdown.set_selected(self.options.index(self.value))
        
        dropdown.set_hexpand(True)
        box.append(dropdown)

        def read():
            index = dropdown.get_selected()
            return self.options[index] if index < len(self.options) else self.value

        handler = dropdown.connect("notify::selected", lambda *_: on_change_callback(self.key, read()))
        return ConfigBinding(
            box, read, lambda value: dropdown.set_selected(self.options.index(value)), ((dropdown, handler),)
        )

    def validate(self, value: Any) -> bool:
        """验证值是否在选项列表中"""
        return value in self.options
    
    def serialize(self) -> dict[str, Any]:
        """序列化下拉选择配置"""
        data = super().serialize()
        data.update({
            "options": self.options,
            "option_labels": self.option_labels,
        })
        return data


@dataclass
class TextConfig(ConfigItem):
    """文本输入配置项"""
    placeholder: str = ""
    max_length: int = 0
    
    def create_binding(self, on_change_callback: Callable[[str, Any], None]) -> ConfigBinding:
        """创建文本输入UI控件"""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        
        # 标签
        label = Gtk.Label(label=self.label, xalign=0)
        label.set_tooltip_text(self.description)
        box.append(label)
        
        # 文本输入框
        entry = Gtk.Entry()
        entry.set_placeholder_text(self.placeholder)
        if self.max_length > 0:
            entry.set_max_length(self.max_length)
        if self.value:
            entry.set_text(str(self.value))
        
        entry.set_hexpand(True)
        box.append(entry)
        handler = entry.connect("changed", lambda *_: on_change_callback(self.key, entry.get_text()))
        return ConfigBinding(
            box, entry.get_text, lambda value: entry.set_text(str(value) if value is not None else ""), ((entry, handler),)
        )

    def validate(self, value: Any) -> bool:
        """验证文本长度"""
        try:
            text = str(value)
            return len(text) <= self.max_length if self.max_length > 0 else True
        except Exception:
            logger.exception("Failed to validate text config %s", self.key)
            return False
    
    def serialize(self) -> dict[str, Any]:
        """序列化文本配置"""
        data = super().serialize()
        data.update({
            "placeholder": self.placeholder,
            "max_length": self.max_length,
        })
        return data


@dataclass
class SwitchConfig(ConfigItem):
    """开关配置项"""
    default_value: bool = False
    
    def create_binding(self, on_change_callback: Callable[[str, Any], None]) -> ConfigBinding:
        """创建开关UI控件"""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        
        # 标签
        label = Gtk.Label(label=self.label, xalign=0)
        label.set_tooltip_text(self.description)
        box.append(label)
        
        # 开关
        switch = Gtk.Switch()
        switch.set_active(self.value if self.value is not None else self.default_value)
        switch.set_halign(Gtk.Align.END)
        
        box.append(switch)
        handler = switch.connect("notify::active", lambda *_: on_change_callback(self.key, switch.get_active()))
        return ConfigBinding(
            box, switch.get_active, switch.set_active, ((switch, handler),)
        )

    def validate(self, value: Any) -> bool:
        """验证是否为布尔值"""
        return isinstance(value, bool)
    
    def serialize(self) -> dict[str, Any]:
        """序列化开关配置"""
        data = super().serialize()
        data.update({
            "default_value": self.default_value,
        })
        return data


@dataclass
class TextAreaConfig(ConfigItem):
    """多行文本输入配置项"""
    max_length: int = 0
    event_bus: EventBus | None = None

    def bind_event_bus(self, event_bus: EventBus) -> None:
        if self.event_bus is None:
            self.event_bus = event_bus
    
    def insert_point(self, widget: Gtk.TextView, event: Event[MaskPoint]):
        widget.get_buffer().insert_at_cursor(f" {event.data.x},{event.data.y}")

    def create_binding(self, on_change_callback: Callable[[str, Any], None]) -> ConfigBinding:
        """创建多行文本输入UI控件"""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        
        # 标签
        label = Gtk.Label(label=self.label, xalign=0)
        label.set_tooltip_text(self.description)
        box.append(label)
        
        # 创建文本视图
        text_view = Gtk.TextView()
        text_view.set_accepts_tab(True)  # 允许输入 tab
        
        # 设置初始文本
        buffer = text_view.get_buffer()
        if self.value:
            buffer.set_text(str(self.value))
        
        # 创建滚动窗口
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(150)  # 设置最小高度
        scrolled.set_vexpand(True)  # 允许垂直扩展
        scrolled.set_child(text_view)
        
        # 添加到容器
        box.append(scrolled)

        if self.event_bus is not None:
            self.event_bus.subscribe(
                event_type=EventType.MASK_CLICKED,
                handler=lambda event: self.insert_point(text_view, event),
                subscriber=box,
            )

        def read():
            return buffer.get_text(*buffer.get_bounds(), True)

        handler = buffer.connect("changed", lambda *_: on_change_callback(self.key, read()))
        return ConfigBinding(
            box, read, lambda value: buffer.set_text(str(value) if value is not None else ""),
            ((buffer, handler),),
            cleanup=lambda: self.event_bus.unsubscribe_by_subscriber(box) if self.event_bus else None
        )

    def validate(self, value: Any) -> bool:
        """验证文本长度"""
        try:
            text = str(value)
            return len(text) <= self.max_length if self.max_length > 0 else True
        except Exception:
            logger.exception("Failed to validate textarea config %s", self.key)
            return False
    
    def serialize(self) -> dict[str, Any]:
        """序列化文本配置"""
        data = super().serialize()
        data.update({
            "max_length": self.max_length,
        })
        return data


class ConfigWidgetRegistry:
    """Own UI widget references and their event-bus cleanup lifecycle."""

    def __init__(self):
        self.bindings: dict[str, ConfigBinding] = {}

    def bind(self, key: str, binding: ConfigBinding) -> None:
        self.bindings[key] = binding

    def get(self, key: str) -> ConfigBinding | None:
        return self.bindings.get(key)

    def clear(self) -> None:
        for binding in self.bindings.values():
            binding.close()
        self.bindings.clear()


class ConfigPanelBuilder:
    """Build config panels without making ConfigManager own GTK layout code."""

    def __init__(
        self,
        configs: dict[str, ConfigItem],
        widget_registry: ConfigWidgetRegistry,
        on_value_changed: Callable[[str, Any], None],
    ):
        self._configs = configs
        self._widget_registry = widget_registry
        self._on_value_changed = on_value_changed

    def create_panel(self, parent: Gtk.Widget | None = None) -> Gtk.Widget:
        if not self._configs:
            return Gtk.Label(label="No configuration available")

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=15)
        main_box.set_margin_top(10)
        main_box.set_margin_bottom(10)
        main_box.set_margin_start(10)
        main_box.set_margin_end(10)

        self._widget_registry.clear()
        for key, config in self._configs.items():
            binding = config.create_binding(self._on_value_changed)
            if binding is None:
                continue
            self._widget_registry.bind(key, binding)
            binding.root.set_visible(config.visible)
            binding.root.set_sensitive(config.sensitive)
            main_box.append(binding.root)

        return main_box


class ConfigManager(GObject.Object):
    """配置管理器，使用GObject信号机制"""
    
    __gsignals__ = {
        'config-changed': (GObject.SignalFlags.RUN_FIRST, None, (str, object)),
        'config-validated': (GObject.SignalFlags.RUN_FIRST, None, (str, bool)),
        'confirmed': (GObject.SignalFlags.RUN_FIRST, None, ()),
    }
    
    def __init__(self, event_bus: EventBus):
        super().__init__()
        self.configs: dict[str, ConfigItem] = {}
        self._widget_registry = ConfigWidgetRegistry()
        self._panel_builder = ConfigPanelBuilder(
            self.configs,
            self._widget_registry,
            self._on_ui_value_changed,
        )
        self.restoring = False
        self.event_bus = event_bus
    
    def add_config(self, config: ConfigItem) -> None:
        """添加配置项"""
        config.bind_event_bus(self.event_bus)
        self.configs[config.key] = config
    
    def get_config(self, key: str) -> ConfigItem|None:
        """获取配置项"""
        return self.configs.get(key)
    
    def set_value(self, key: str, value: Any, update_ui: bool = True) -> bool:
        """设置配置值"""
        if key not in self.configs:
            return False
        
        config = self.configs[key]
        if not config.validate(value):
            self.emit('config-validated', key, False)
            return False
        
        config.value = value
        
        binding = self._widget_registry.get(key)
        if update_ui and binding is not None:
            binding.update(value)

        # 发送配置变更信号
        self.emit('config-changed', key, value)
        self.emit('config-validated', key, True)
        
        return True
    
    def get_value(self, key: str) -> Any:
        """获取配置值"""
        if key in self.configs:
            return self.configs[key].value
        return None
    
    def add_change_callback(self, key: str, callback: Callable[[str, Any, bool], None]) -> None:
        """添加配置变更回调（向后兼容方法）"""
        # 连接到config-changed信号
        def signal_handler(config_manager, changed_key, value ):
            if changed_key == key:
                callback(changed_key, value, self.restoring)
        
        self.connect("config-changed", signal_handler)
    
    def _on_ui_value_changed(self, key: str, value: Any) -> None:
        """UI控件值变更回调"""
        self.set_value(key, value, update_ui=False)
    
    def create_ui_panel(self, parent: Gtk.Widget|None = None) -> Gtk.Widget:
        """创建配置面板UI"""
        return self._panel_builder.create_panel(parent)

    def create_ui(self, parent: Gtk.Widget | None = None) -> Gtk.Widget:
        """Backward-compatible alias for widgets that override config UI."""
        return self.create_ui_panel(parent)
    
    def collect_values_from_ui(self) -> dict[str, Any]:
        """从UI收集所有配置值"""
        return {key: binding.read() for key, binding in self._widget_registry.bindings.items()}

    def serialize(self) -> dict[str, Any]:
        """序列化所有配置"""
        return {
            key: config.serialize() for key, config in self.configs.items()
        }
    
    def deserialize(self, data: dict[str, Any]) -> None:
        """反序列化配置"""
        self.restoring = True
        try:
            for key, config_data in data.items():
                if key in self.configs:
                    value = config_data.get("value")
                    if value is not None:
                        self.set_value(key, value)
                    self.set_visible(key, config_data.get("visible", True))
                    self.set_sensitive(
                        key,
                        config_data.get("sensitive", self.configs[key].sensitive),
                    )
            self.emit("confirmed")
        finally:
            self.restoring = False
    
    def clear_ui_references(self) -> None:
        """清空UI控件引用，防止内存泄漏"""
        self._widget_registry.clear()

    def clear(self) -> None:
        """清空所有配置"""
        self._widget_registry.clear()
        self.configs.clear()
    
    def set_visible(self, key: str, visible: bool) -> None:
        """设置配置项的可见性"""
        if key in self.configs:
            self.configs[key].visible = visible
            if binding := self._widget_registry.get(key):
                binding.root.set_visible(visible)

    def set_sensitive(self, key: str, sensitive: bool) -> None:
        """设置配置项是否可交互"""
        if key in self.configs:
            self.configs[key].sensitive = sensitive
            if binding := self._widget_registry.get(key):
                binding.root.set_sensitive(sensitive)


# 配置项工厂函数，方便创建常用配置项
def create_slider_config(key: str, label: str, value: float = 0.0, 
                        min_value: float = 0.0, max_value: float = 100.0, 
                        step: float = 1.0, description: str = "",
                        visible: bool = True,
                        sensitive: bool = True) -> SliderConfig:
    """创建滑动条配置项"""
    return SliderConfig(
        key=key, label=label, value=value, description=description,
        min_value=min_value, max_value=max_value, step=step, visible=visible,
        sensitive=sensitive
    )


def create_dropdown_config(key: str, label: str, options: list[str], 
                          value: str|None = None, option_labels: dict[str, str]|None = None,
                          description: str = "", visible: bool = True,
                          sensitive: bool = True) -> DropdownConfig:
    """创建下拉选择配置项"""
    return DropdownConfig(
        key=key, label=label, value=value or (options[0] if options else ""),
        description=description, options=options, option_labels=option_labels,
        visible=visible, sensitive=sensitive
    )


def create_text_config(key: str, label: str, value: str = "", 
                      placeholder: str = "", max_length: int = 0,
                      description: str = "", visible: bool = True,
                      sensitive: bool = True) -> TextConfig:
    """创建文本输入配置项"""
    return TextConfig(
        key=key, label=label, value=value, description=description,
        placeholder=placeholder, max_length=max_length, visible=visible,
        sensitive=sensitive
    )


def create_switch_config(key: str, label: str, value: bool = False,
                        description: str = "", visible: bool = True,
                        sensitive: bool = True) -> SwitchConfig:
    """创建开关配置项"""
    return SwitchConfig(
        key=key, label=label, value=value, description=description, visible=visible,
        sensitive=sensitive
    )


def create_textarea_config(
    key: str,
    label: str,
    value: str = "",
    description: str = "",
    max_length: int = 0,
    visible: bool = True,
    sensitive: bool = True,
    event_bus: EventBus | None = None,
) -> TextAreaConfig:
    """创建多行文本输入配置项"""
    return TextAreaConfig(
        key=key,
        label=label,
        value=value,
        description=description,
        max_length=max_length,
        event_bus=event_bus,
        visible=visible,
        sensitive=sensitive,
    )
