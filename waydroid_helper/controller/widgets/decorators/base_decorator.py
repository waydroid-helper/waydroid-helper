#!/usr/bin/env python3
"""
组件装饰器基类
提供装饰器模式的基础接口
"""

from functools import wraps
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from waydroid_helper.controller.widgets.base.base_widget import BaseWidget
    from waydroid_helper.controller.widgets.base.decorator_contracts import (
        WidgetDecoratorBehavior,
    )


class WidgetDecorator: 
    """组件装饰器基类"""

    BEHAVIOR_CONTRACTS: tuple[type["WidgetDecoratorBehavior"], ...] = ()

    def __init__(self, widget: "BaseWidget", **kwargs):
        """初始化装饰器，包装原始组件"""
        self._wrapped_widget: "BaseWidget" = widget
        self._decorator_kwargs = kwargs
        self._setup_decorator()

    def _setup_decorator(self):
        """设置装饰器的具体功能 - 子类重写"""

    def get_wrapped_widget(self):
        """获取被包装的组件"""
        return self._wrapped_widget

    def iter_behavior_contracts(self):
        return self.BEHAVIOR_CONTRACTS


def widget_decorator(decorator_class):
    """Install the behavior after the component has built its own state."""

    def configure(widget_class=None, **options):
        def decorate(cls):
            original_init = cls.__init__

            @wraps(original_init)
            def initialize(self, *args, **kwargs):
                original_init(self, *args, **kwargs)
                behavior = decorator_class(self, **options)
                for contract in behavior.iter_behavior_contracts():
                    self.register_widget_behavior(contract, behavior)

            cls.__init__ = initialize
            return cls

        # Both @Editable and @Editable(max_keys=1) use the same installer.
        return decorate if widget_class is None else decorate(widget_class)

    return configure
