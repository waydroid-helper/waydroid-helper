#!/usr/bin/env python3
"""
动态组件工厂
自动扫描components目录，发现和注册widget类
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .spec import EditingContext, WidgetSpec

from waydroid_helper.util.log import logger

if TYPE_CHECKING:
    from waydroid_helper.controller.widgets.base import BaseWidget
    from waydroid_helper.controller.core.runtime import ControllerRuntimeContext


@dataclass(frozen=True)
class MenuEntry:
    spec: WidgetSpec
    name: str
    enabled: bool


class WidgetFactory:
    """动态组件工厂类"""
    
    def __init__(self, runtime_context: "ControllerRuntimeContext"):
        self.runtime_context = runtime_context
        self._classes: dict[str, type["BaseWidget"]] = {}
        self._discover_widgets()
    
    def _discover_widgets(self):
        """动态发现组件目录中的所有widget类"""
        try:
            # 导入 components 包
            import waydroid_helper.controller.widgets.components as components_package

            # 使用 pkgutil 遍历包中的所有模块
            for _, module_name, ispkg in pkgutil.iter_modules(components_package.__path__):
                if not ispkg:  # 只处理模块，不处理子包
                    self._load_widget_from_module(module_name)

        except ImportError as e:
            logger.error(f"Failed to import components package: {e}")
        except Exception as e:
            logger.error(f"Error during widget discovery: {e}")
    
    def _load_widget_from_module(self, module_name: str):
        """从模块中加载widget类"""
        from waydroid_helper.controller.widgets.base import BaseWidget

        try:
            # 动态导入模块
            module_path = f"waydroid_helper.controller.widgets.components.{module_name}"
            module = importlib.import_module(module_path)
            
            # 查找模块中的widget类
            for _, obj in inspect.getmembers(module, inspect.isclass):
                if obj.__module__ == module.__name__ and issubclass(obj, BaseWidget):
                    self._classes[obj.SPEC.id] = obj

        except Exception as e:
            logger.error(f"Failed to load module {module_name}: {e}")
    
    def spec(self, widget_type: str) -> WidgetSpec:
        return self._classes[widget_type].SPEC

    def menu_entries(self, context: EditingContext) -> list[MenuEntry]:
        entries = []
        for _, cls in sorted(self._classes.items()):
            spec = cls.SPEC
            if spec.visible_in(context):
                enabled = not spec.analog_trigger or bool(context.available_triggers())
                entries.append(MenuEntry(spec, cls.WIDGET_NAME, enabled))
        return entries

    def create_widget(self, widget_type: str, **kwargs) -> BaseWidget | None:
        """创建指定类型的组件"""
        if widget_type not in self._classes:
            available = list(self._classes.keys())
            raise ValueError(f"Unsupported widget type: {widget_type}. Available types: {available}")
        
        widget_class = self._classes[widget_type]
        # Widget creation has one production path: the factory always supplies
        # the complete context assembled for its controller window. Callers may
        # configure widget data, but they cannot replace shared runtime state.
        kwargs["runtime_context"] = self.runtime_context
        
        try:
            return widget_class(**kwargs)
        except Exception:
            logger.exception("Failed to create widget %s", widget_type)
            return None

    def get_available_types(self) -> list[str]:
        """获取所有可用的组件类型"""
        return list(self._classes.keys())

    def reload_widgets(self) -> None:
        self._classes.clear()
        self._discover_widgets()
