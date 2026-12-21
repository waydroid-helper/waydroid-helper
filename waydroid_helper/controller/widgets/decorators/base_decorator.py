#!/usr/bin/env python3
"""
组件装饰器基类
提供装饰器模式的基础接口
"""

from functools import partial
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


def widget_decorator(decorator_class: type[WidgetDecorator]):
    """Declare a behavior on a widget class without wrapping its constructor."""

    def configure(widget_class=None, **options):
        def decorate(cls):
            cls.declare_behavior(partial(decorator_class, **options))
            return cls

        return decorate if widget_class is None else decorate(widget_class)

    return configure
