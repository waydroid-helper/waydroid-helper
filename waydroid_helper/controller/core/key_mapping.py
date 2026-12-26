"""Match a new press once, then keep its action until the trigger goes up."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from waydroid_helper.controller.core.key_system import Key, KeyCombination
from waydroid_helper.util.log import logger

if TYPE_CHECKING:
    from waydroid_helper.controller.core.gamepad_right_stick import GamepadRightStick
    from waydroid_helper.controller.widgets.base.base_widget import BaseWidget


@dataclass(frozen=True, slots=True)
class Activation:
    """The selected row and the input that started its gesture."""

    row: str
    combo: KeyCombination
    key: Key
    position: tuple[int, int]
    right_stick: GamepadRightStick | None


@dataclass(frozen=True, slots=True)
class _Binding:
    target: BaseWidget
    row: str
    combo: KeyCombination


@dataclass(slots=True)
class _Press:
    sources: int = 1
    consumed: bool = False
    bindings: list[_Binding] = field(default_factory=list)


@dataclass(slots=True)
class _Action:
    activation: Activation
    holds: int = 1


class KeyMappingManager:
    def __init__(self) -> None:
        self.cursor_position = (0, 0)
        self.has_bindings = False
        self._motion: list[Callable[[tuple[int, int]], None]] = []
        self._by_trigger: dict[Key, dict[Key | None, _Binding]] = {}
        self._prefixes: set[Key] = set()
        self._legacy: dict[Key, list[_Binding]] = {}
        self._sources: dict[object, Key] = {}
        self._held: dict[Key, _Press] = {}
        self._active: dict[tuple[BaseWidget, str], _Action] = {}

    def compile(self, controls: Iterable[BaseWidget]) -> None:
        """Build once when a layout becomes active, never during a key swap."""
        self.cancel()
        self._motion.clear()
        self._by_trigger.clear()
        self._prefixes.clear()
        self._legacy.clear()
        self.has_bindings = False
        for target in controls:
            if not target.SPEC.digital or any(target.binding_rows.values()):
                self.has_bindings = True
            if target.SPEC.follows_pointer:
                self._motion.append(target.on_pointer_motion)
            if not target.SPEC.digital:
                continue
            for row, combos in target.binding_rows.items():
                for combo in combos:
                    binding = _Binding(target, row, combo)
                    if combo.legacy:
                        for key in combo:
                            self._legacy.setdefault(key, []).append(binding)
                    else:
                        self._by_trigger.setdefault(combo.trigger, {})[combo.held] = binding
                        if combo.held:
                            self._prefixes.add(combo.held)
        for bindings in self._legacy.values():
            bindings.sort(key=lambda b: len(b.combo), reverse=True)

    def motion(self, position: tuple[int, int]) -> None:
        self.cursor_position = position
        for move in self._motion:
            move(position)

    def _candidates(self, key: Key) -> Iterator[_Binding]:
        ordered = self._by_trigger.get(key.logical)
        if ordered:
            # Only a key that hasn't started an action can act as a prefix.
            # Dict insertion order gives the most recent eligible one.
            for held, press in reversed(self._held.items()):
                if not press.bindings and held.logical in ordered:
                    yield ordered[held.logical]
        for binding in self._legacy.get(key, ()):
            if all(member in self._held for member in binding.combo):
                yield binding
        if ordered and None in ordered:
            yield ordered[None]

    def press(
        self,
        key: Key,
        source: object,
        *,
        position: tuple[int, int] | None = None,
        right_stick: GamepadRightStick | None = None,
    ) -> bool:
        if source in self._sources:
            return self._held[self._sources[source]].consumed
        if position is not None:
            self.cursor_position = position
        # An old layout can explicitly name a side. Otherwise both Ctrl keys
        # (and a macro holding Ctrl) are sources of one logical press.
        if key not in self._legacy:
            key = key.logical
        if key not in self._by_trigger and key not in self._prefixes and key not in self._legacy:
            return False
        self._sources[source] = key
        if key in self._held:
            press = self._held[key]
            press.sources += 1
            return press.consumed

        press = self._held[key] = _Press(consumed=key.logical in self._prefixes)
        for binding in self._candidates(key):
            if press.bindings and not binding.combo.legacy:
                break
            started = self._start(binding, key, right_stick)
            if started is None:
                # An action that failed mid-gesture must not also send the
                # original key or mouse button to Android.
                press.consumed = True
                break
            if not started:
                continue
            press.consumed = True
            if binding.combo.unordered:
                # Legacy chords complete in either order and end on any UP.
                for member in binding.combo:
                    self._held[member].bindings.append(binding)
            else:
                press.bindings.append(binding)
            if not binding.combo.legacy or key.is_wheel:
                break
            # Old layouts can intentionally send a key to several targets.
        return press.consumed

    def _start(self, binding: _Binding, key: Key, right_stick: GamepadRightStick | None) -> bool | None:
        slot = (binding.target, binding.row)
        if action := self._active.get(slot):
            # Multiple alternative keys can hold a single touch together.
            action.holds += 1
            return True
        activation = Activation(binding.row, binding.combo, key, self.cursor_position, right_stick)
        self._active[slot] = _Action(activation)
        try:
            if binding.target.on_key_triggered(activation):
                return True
        except Exception:
            logger.exception("Failed to start mapping %s", binding.combo)
            self._active.pop(slot, None)
            binding.target.stop_gesture()
            return None
        self._active.pop(slot, None)
        return False

    def release(self, source: object) -> None:
        key = self._sources.pop(source, None)
        if key is None:
            return
        press = self._held[key]
        press.sources -= 1
        if press.sources:
            return
        del self._held[key]
        for binding in press.bindings:
            if binding.combo.unordered:
                for member in binding.combo:
                    if member in self._held:
                        self._held[member].bindings.remove(binding)
            slot = (binding.target, binding.row)
            action = self._active[slot]
            action.holds -= 1
            if not action.holds:
                del self._active[slot]
                binding.target.on_key_released(action.activation)

    def pulse(self, key: Key, *, position: tuple[int, int] | None = None) -> bool:
        try:
            return self.press(key, key, position=position)
        finally:
            self.release(key)

    def cancel(self) -> None:
        # The window stops all gestures, including toggles and timed gestures
        # that outlive their keys. Cancellation must not run release macros.
        self._sources.clear()
        self._held.clear()
        self._active.clear()
