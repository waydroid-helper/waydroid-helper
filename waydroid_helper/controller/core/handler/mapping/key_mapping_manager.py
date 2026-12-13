#!/usr/bin/env python3
"""
按键映射管理器
负责管理和处理所有的按键映射订阅和触发
"""
from dataclasses import dataclass, replace
from typing import Any, Callable, Protocol, runtime_checkable

from waydroid_helper.controller.core.event_bus import (Event, EventType,
                                                       EventBus)
from waydroid_helper.controller.core.handler.event_handlers import (
    InputEvent,
    InputEventSource,
    InputEventType,
)
from waydroid_helper.controller.core.key_system import Key, KeyCombination
from waydroid_helper.util.log import logger


@runtime_checkable
class KeyMappingTarget(Protocol):
    """Object that can receive key mapping callbacks."""

    def on_key_triggered(
        self,
        key_combination: KeyCombination | None = None,
        event: InputEvent | None = None,
    ) -> bool:
        ...

    def on_key_released(
        self,
        key_combination: KeyCombination | None = None,
        event: InputEvent | None = None,
    ) -> bool:
        ...


@dataclass(slots=True)
class KeySubscription:
    """按键订阅信息"""

    target: KeyMappingTarget
    condition: Callable[[], bool] | None = None
    required_states: list[str] | None = None
    reentrant: bool | None = None


class KeyMappingManager:
    """按键映射管理器 - 单例"""

    def __init__(self, event_bus: EventBus):
        self._key_subscriptions: dict[KeyCombination, list[KeySubscription]] = {}
        self._chords_by_key: dict[Key, tuple[KeyCombination, ...]] = {}
        self._pressed_keys: set[Key] = set()
        self._triggered_mappings: set[KeyCombination] = set()

        # 为了检查依赖状态，需要一个对widget状态的引用，暂时留空
        self._widget_states: dict[int, dict[str, Any]] = {}
        self.event_bus = event_bus

        self.event_bus.subscribe(
            EventType.MACRO_KEY_PRESSED, self._on_macro_key_pressed
        )
        self.event_bus.subscribe(
            EventType.MACRO_KEY_RELEASED, self._on_macro_key_released
        )

    def _on_macro_key_pressed(self, event: Event[Key]):
        self.handle_key_press(
            InputEvent(
                event_type=InputEventType.KEY_PRESS,
                key=event.data,
                source=InputEventSource.MACRO,
            )
        )

    def _on_macro_key_released(self, event: Event[Key]):
        self.handle_key_release(
            InputEvent(
                event_type=InputEventType.KEY_RELEASE,
                key=event.data,
                source=InputEventSource.MACRO,
            )
        )

    def subscribe(
        self,
        target: KeyMappingTarget,
        key_combination: KeyCombination,
        condition: Callable[[], bool] | None = None,
        required_states: list[str] | None = None,
        reentrant: bool | None = None,
    ) -> bool:
        """订阅按键事件"""
        if not key_combination or getattr(target, "REQUIRES_ANALOG_TRIGGER", False) is True:
            # Analog-only controls use the same editable keycaps and saved bindings
            # as buttons, but never participate in digital chord arbitration.
            return False

        trigger_callback = getattr(target, "on_key_triggered", None)
        release_callback = getattr(target, "on_key_released", None)
        if not callable(trigger_callback) or not callable(release_callback):
            logger.warning(
                f"Skip key mapping subscription for {type(target).__name__}: "
                "target does not implement key mapping callbacks"
            )
            return False

        subscription = KeySubscription(
            target=target,
            condition=condition,
            required_states=required_states,
            reentrant=reentrant,
        )

        if key_combination not in self._key_subscriptions:
            self._key_subscriptions[key_combination] = []
            # Bindings change in the editor. Keep dispatch ordered and safe
            # to iterate even if a callback changes the subscriptions.
            for key in key_combination.get_frozen_keys():
                chords = self._chords_by_key.get(key, ())
                self._chords_by_key[key] = tuple(
                    sorted((*chords, key_combination), key=len, reverse=True)
                )
        self._key_subscriptions[key_combination].append(subscription)

        return True

    def unsubscribe(self, widget: KeyMappingTarget) -> bool:
        """取消widget的所有按键订阅"""
        for combo in self.get_subscriptions(widget):
            self.unsubscribe_key(widget, combo)
        return True

    def unsubscribe_key(
        self, widget: KeyMappingTarget, key_combination: KeyCombination
    ) -> bool:
        """取消widget的特定按键订阅"""
        subscriptions = self._key_subscriptions.get(key_combination)
        if subscriptions is None:
            return True
        remaining = [sub for sub in subscriptions if sub.target is not widget]
        if remaining:
            self._key_subscriptions[key_combination] = remaining
            return True
        del self._key_subscriptions[key_combination]
        self._triggered_mappings.discard(key_combination)
        for key in key_combination.get_frozen_keys():
            chords = tuple(c for c in self._chords_by_key[key] if c != key_combination)
            if chords:
                self._chords_by_key[key] = chords
            else:
                del self._chords_by_key[key]
        return True

    def get_subscriptions(self, widget: KeyMappingTarget) -> list[KeyCombination]:
        """获取widget的所有按键订阅"""
        result: list[KeyCombination] = []

        for key_combination, subscriptions in self._key_subscriptions.items():
            if any(sub.target is widget for sub in subscriptions):
                result.append(key_combination)

        return result

    def get_target_reentrant(self, target: KeyMappingTarget) -> bool:
        """Read reentrant capability from either class or instance metadata."""
        return bool(
            getattr(target, "IS_REENTRANT", False)
            or getattr(target, "is_reentrant", False)
        )

    def _is_reentrant(self, sub: KeySubscription) -> bool:
        # The editor can change cast timing without rebinding the key.
        if sub.reentrant is not None:
            return sub.reentrant
        return self.get_target_reentrant(sub.target)

    def _check_subscription_conditions(self, subscription: KeySubscription) -> bool:
        """检查订阅的触发条件"""
        if subscription.condition and not subscription.condition():
            return False

        if subscription.required_states:
            widget_states = self._widget_states.get(id(subscription.target), {})
            for state_name in subscription.required_states:
                if not widget_states.get(state_name):
                    return False

        return True

    def handle_key_press(self, event: InputEvent) -> bool:
        """仅检查包含当前按键的组合，按组合长度从长到短触发。"""
        if event.key is None:
            return False
        self._pressed_keys.add(event.key)
        triggered_any = False
        for combo in self._chords_by_key.get(event.key, ()):
            if not combo.get_frozen_keys() <= self._pressed_keys:
                continue
            active = combo in self._triggered_mappings
            if not active:
                # Reserve the chord during callbacks so a nested key press
                # cannot start the same non-reentrant gesture a second time.
                self._triggered_mappings.add(combo)
            handled = False
            try:
                for sub in self._key_subscriptions.get(combo, ()):
                    if active and not self._is_reentrant(sub):
                        # Consume auto-repeat without starting a second gesture.
                        handled = True
                        continue
                    if self._check_subscription_conditions(sub) and sub.target.on_key_triggered(combo, event):
                        handled = True
            finally:
                if not active and not handled:
                    self._triggered_mappings.discard(combo)
            triggered_any |= handled
        return triggered_any

    def handle_key_release(self, event: InputEvent) -> bool:
        """处理按键释放事件，返回事件是否被消费"""
        if event.key is None or event.key not in self._pressed_keys:
            return False
        self._pressed_keys.remove(event.key)
        return self._check_mapping_release(event.key, event)

    def _check_mapping_release(
        self, released_key: Key, event: InputEvent | None = None
    ) -> bool:
        """处理映射释放，返回是否有映射被释放"""
        released_any = False
        for combo in self._chords_by_key.get(released_key, ()):
            if combo in self._triggered_mappings:
                self._triggered_mappings.remove(combo)
                for sub in self._key_subscriptions.get(combo, ()):
                    if sub.target.on_key_released(combo, event):
                        released_any = True
        return released_any

    def print_mappings(self):
        """Print current key mappings (for debugging)"""

        if not self._key_subscriptions:
            pass
        else:
            for key_combo, subscriptions in self._key_subscriptions.items():
                for sub in subscriptions:
                    conditions = []
                    if sub.condition:
                        conditions.append("custom condition")
                    if sub.required_states:
                        conditions.append(f"required states: {sub.required_states}")
                    if self._is_reentrant(sub):
                        conditions.append("reentrant")
                    conditions_str = f" ({', '.join(conditions)})" if conditions else ""
                    logger.debug(
                        f"Mapping: {key_combo} -> "
                        f"{type(sub.target).__name__}#{id(sub.target)}{conditions_str}"
                    )

    def pulse_key(self, event):
        """Dispatch one wheel notch without retriggering unrelated held keys."""
        if event.key is None:
            return False
        pressed = self._pressed_keys | {event.key}
        # A modifier plus a notch takes precedence over the bare wheel. Keep
        # both contacts of a zoom together in a single press/release pulse.
        press = replace(event, event_type=InputEventType.KEY_PRESS)
        release = replace(event, event_type=InputEventType.KEY_RELEASE)
        handled = False
        for combo in self._chords_by_key.get(event.key, ()):
            if not combo.get_frozen_keys() <= pressed:
                continue
            for sub in tuple(self._key_subscriptions.get(combo, ())):
                if self._check_subscription_conditions(sub) and sub.target.on_key_triggered(
                    combo, press
                ):
                    sub.target.on_key_released(combo, release)
                    handled = True
            if handled:
                break
        return handled

    def release_pressed(self):
        # A focus or task change may swallow the physical release. Release
        # each active mapping once, without triggering shorter combinations.
        for key in tuple(self._pressed_keys):
            self._check_mapping_release(key)
        self._pressed_keys.clear()

    def clear(self) -> None:
        """清空所有订阅和状态"""
        self._key_subscriptions.clear()
        self._chords_by_key.clear()
        self._pressed_keys.clear()
        self._triggered_mappings.clear()


# # 全局实例
# key_mapping_manager = KeyMappingManager()
