"""Create registered controls with the shared workspace context."""

from dataclasses import dataclass

from waydroid_helper.controller.core.runtime import ControllerRuntimeContext
from waydroid_helper.util.log import logger

from .base.base_widget import BaseWidget
from .components import CONTROLS
from .spec import EditingContext, WidgetSpec


@dataclass(frozen=True)
class MenuEntry:
    spec: WidgetSpec
    name: str
    enabled: bool


class WidgetFactory:
    def __init__(self, runtime_context: ControllerRuntimeContext):
        self.runtime_context = runtime_context

    def menu_entries(self, context: EditingContext) -> list[MenuEntry]:
        entries = []
        for cls in CONTROLS.values():
            spec = cls.SPEC
            if spec.visible_in(context):
                enabled = not spec.analog_trigger or bool(context.available_triggers)
                entries.append(MenuEntry(spec, cls.WIDGET_NAME, enabled))
        return entries

    def create_widget(self, widget_type: str, **kwargs) -> BaseWidget | None:
        cls = CONTROLS.get(widget_type)
        if cls is None:
            raise ValueError(f"Unsupported widget type: {widget_type}")
        try:
            return cls(runtime_context=self.runtime_context, **kwargs)
        except Exception:
            logger.exception("Failed to create widget %s", widget_type)
            return None
