#!/usr/bin/env python3
# pyright: reportAny=false
"""
默认事件处理器
处理未被其他处理器处理的事件，提供兜底的默认行为
"""

from waydroid_helper.util.log import logger
from typing import Callable

from waydroid_helper.controller.core.handler.default.default_key_handler import (
    KeyboardDefault,
    KeyInjectMode,
)
from waydroid_helper.controller.core.handler.default.default_mouse_handler import \
    MouseDefault
from waydroid_helper.controller.core.handler.default.default_touch_handler import TouchDefault
from waydroid_helper.controller.core.handler.event_handlers import (
    EventHandlerPriority, InputEvent, InputEventHandler, InputEventSource, InputEventType,
    InputModifierState,
)
from waydroid_helper.controller.core.runtime import ControllerRuntimeContext, DefaultHandlerRuntimeConfig


class DefaultEventHandler(InputEventHandler):
    """默认事件处理器 - 处理未被widget处理的事件"""

    _MOUSE_EVENT_TYPES = {
        InputEventType.MOUSE_PRESS,
        InputEventType.MOUSE_RELEASE,
        InputEventType.MOUSE_MOTION,
        InputEventType.MOUSE_SCROLL,
        InputEventType.MOUSE_ZOOM,
    }

    def __init__(
        self,
        runtime_context: ControllerRuntimeContext,
        *,
        read_input_windows=None,
        is_only_touch: Callable[[int], bool] | None = None,
    ):
        super().__init__(EventHandlerPriority.LOWEST)
        self.name = "DefaultEventHandler"
        self.pointer_input_ownership = runtime_context.pointer_input_ownership
        self.native_passthrough = False

        # 可配置的默认行为
        self.key_mappings: dict[str, Callable[[InputEvent], None]] = {}
        self.mouse_mappings: dict[int, Callable[[InputEvent], None]] = {}
        self.keyboard_handler = KeyboardDefault(runtime_context.event_bus)
        self.mouse_handler: MouseDefault = MouseDefault(
            runtime_context.event_bus,
            runtime_context.screen_geometry,
            read_input_windows=read_input_windows,
        )
        self.apply_config(runtime_context.default_handler_config)
        self.touch_handler = TouchDefault(runtime_context, is_only_touch)
        self.handler_map: dict[InputEventType | str, Callable[[InputEvent], bool]] = {
            InputEventType.KEY_PRESS: self._handle_default_key_press,
            InputEventType.KEY_RELEASE: self._handle_default_key_release,
            InputEventType.MOUSE_PRESS: self._handle_default_mouse_press,
            InputEventType.MOUSE_RELEASE: self._handle_default_mouse_release,
            InputEventType.MOUSE_MOTION: self._handle_default_mouse_motion,
            InputEventType.MOUSE_SCROLL: self._handle_default_mouse_scroll,
            InputEventType.MOUSE_ZOOM: self._handle_default_mouse_zoom,
        }

    def apply_config(self, config: DefaultHandlerRuntimeConfig) -> None:
        # Update in place so held keys still release with their original
        # keycodes and active mouse gestures keep their pointer state.
        self.keyboard_handler.inject_mode = self._resolve_keyboard_inject_mode(
            config.keyboard_inject_mode
        )
        self.mouse_handler.natural_scroll = config.mouse_natural_scroll
        self.mouse_handler.mouse_hover = config.mouse_hover

    def _resolve_keyboard_inject_mode(self, config_value: str) -> KeyInjectMode:
        inject_mode = KeyInjectMode.from_config_value(config_value)
        if inject_mode.config_value != config_value:
            logger.error(
                "Unknown default keyboard inject mode %r; falling back to %s",
                config_value,
                inject_mode.config_value,
            )
        return inject_mode

    def can_handle(self, event: InputEvent) -> bool:
        # The mapping handler has already had first refusal. Leave ordinary
        # GTK events unconsumed for the embedded compositor, but retain the
        # scrcpy paths for virtual gestures and non-desktop input devices.
        if not self.native_passthrough or event.source != InputEventSource.GTK:
            return True
        if event.event_type in self._MOUSE_EVENT_TYPES:
            if self.pointer_input_ownership.blocks_default_mouse_input():
                return True
            if event.event_type == InputEventType.MOUSE_ZOOM:
                return True
            if event.event_type == InputEventType.MOUSE_SCROLL:
                return bool(event.modifier_state & InputModifierState.CTRL)
        return False

    def handle_event(self, event: InputEvent) -> bool:
        """处理默认事件"""
        try:
            # Aim and Fire consume relative pointer motion and emit Android
            # finger events themselves. Treat their ownership as an exclusive
            # route so the default handler cannot emit a second Android mouse
            # stream from the same physical input.
            if (
                event.event_type in self._MOUSE_EVENT_TYPES
                and self.pointer_input_ownership.blocks_default_mouse_input()
            ):
                if event.event_type == InputEventType.MOUSE_RELEASE:
                    self.mouse_handler.click_processor(event)
                logger.debug(
                    "Default mouse input %s suppressed while pointer is owned by %s",
                    event.event_type,
                    self.pointer_input_ownership.owner_name(),
                )
                return True

            handler = self.handler_map.get(event.event_type, lambda x: False)
            return handler(event)

        except Exception as e:
            logger.error(f"Default event handler failed to process event: {e}")

        return False

    def _handle_default_mouse_motion(self, event: InputEvent) -> bool:
        """处理默认鼠标移动"""
        if not event.position:
            return False

        self.mouse_handler.motion_processor(event)
        return True

    def _handle_default_key_press(self, event: InputEvent) -> bool:
        """处理默认按键按下"""
        if not event.key:
            return False

        key_name = event.key.name
        # 检查是否有自定义映射
        if key_name in self.key_mappings:
            try:
                self.key_mappings[key_name](event)
                return True
            except Exception as e:
                logger.error(f"Failed to execute custom key mapping: {e}")

        if event.keyval is None:
            return False

        self.keyboard_handler.key_processor(event)
        return True

    def _handle_default_key_release(self, event: InputEvent) -> bool:
        """处理默认按键释放"""
        if not event.key:
            return False

        if event.keyval is None:
            return False

        self.keyboard_handler.key_processor(event)
        return True

    def _handle_default_mouse_press(self, event: InputEvent) -> bool:
        """处理默认鼠标按下"""
        if not event.button:
            return False

        # 检查是否有自定义映射
        if event.button in self.mouse_mappings:
            try:
                self.mouse_mappings[event.button](event)
                return True
            except Exception as e:
                logger.error(f"Failed to execute custom mouse mapping: {e}")

        if not event.position:
            return False

        self.mouse_handler.click_processor(event)
        return True

    def _handle_default_mouse_release(self, event: InputEvent) -> bool:
        """处理默认鼠标释放"""
        if not event.button:
            return False

        if not event.position:
            return False

        self.mouse_handler.click_processor(event)
        return True

    def add_key_mapping(self, key_name: str, callback: Callable[[InputEvent], None]):
        """添加自定义按键映射"""
        self.key_mappings[key_name] = callback

    def add_mouse_mapping(self, button: int, callback: Callable[[InputEvent], None]):
        """添加自定义鼠标映射"""
        self.mouse_mappings[button] = callback

    def _handle_default_mouse_scroll(self, event: InputEvent) -> bool:
        """处理默认鼠标滚动"""
        if event.scroll_delta is None:
            return False
        self.mouse_handler.scroll_processor(event)
        return True

    def _handle_default_mouse_zoom(self, event: InputEvent) -> bool:
        """处理默认鼠标缩放"""
        if event.zoom is None:
            return False
        self.mouse_handler.zoom_processor(event)
        return True
