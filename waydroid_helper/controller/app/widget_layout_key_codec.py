#!/usr/bin/env python3
"""Encode and decode widget key mappings in layout files."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from waydroid_helper.controller.core.key_system import Key, KeyCombination, KeyRegistry
from waydroid_helper.controller.widgets.spec import Bindings

if TYPE_CHECKING:
    from waydroid_helper.controller.widgets.base import BaseWidget


class WidgetLayoutKeyCodec:
    """Keeps layout key mapping shape out of UI menu code."""

    DIRECTION_KEYS_FIELD = "direction_keys"
    DEFAULT_KEYS_FIELD = "default_keys"
    DIRECTIONS = ("up", "down", "left", "right")

    def __init__(self, key_registry: KeyRegistry):
        self._key_registry = key_registry

    def serialize_key_combination(
        self, key_combination: KeyCombination | None
    ) -> list[str]:
        if not key_combination:
            return []
        return [str(key) for key in key_combination.keys]

    def deserialize_key_combination(
        self, key_names: list[str]
    ) -> KeyCombination | None:
        keys: list[Key] = []
        for key_name in key_names:
            key = self._key_registry.deserialize_key(key_name)
            if key:
                keys.append(key)
        return KeyCombination(keys) if keys else None

    def serialize_widget_keys(self, widget: BaseWidget) -> dict[str, Any]:
        # The legacy D-pad format stores one chord per direction. Paired
        # controls retain all chords assigned to either row in older layouts.
        rows = widget.get_layout_binding_rows()
        if widget.SPEC.bindings == Bindings.DIRECTIONS:
            return {self.DIRECTION_KEYS_FIELD: {
                name: self.serialize_key_combination(next(iter(rows[name]), None))
                for name in self.DIRECTIONS
            }}

        if widget.SPEC.bindings == Bindings.ROWS:
            return {"binding_rows": {
                direction: [self.serialize_key_combination(c) for c in sorted(keys, key=str)]
                for direction, keys in rows.items()
            }}

        default_keys = rows["default"]
        if not default_keys:
            return {}

        return {
            self.DEFAULT_KEYS_FIELD: [
                self.serialize_key_combination(key_combination)
                for key_combination in default_keys
            ]
        }

    def apply_widget_keys_to_create_kwargs(
        self,
        bindings: Bindings,
        widget_data: dict[str, Any],
        create_kwargs: dict[str, Any],
    ) -> None:
        if bindings == Bindings.DIRECTIONS:
            self._apply_directional_pad_keys(widget_data, create_kwargs)
            return

        if bindings == Bindings.ROWS and "binding_rows" in widget_data:
            rows = widget_data["binding_rows"]
            create_kwargs["binding_rows"] = {
                d: {combo for names in rows.get(d, [])
                    if (combo := self.deserialize_key_combination(names))}
                for d in ("forward", "reverse")
            }
            return

        default_keys = []
        for key_names in widget_data.get(self.DEFAULT_KEYS_FIELD, []):
            key_combination = self.deserialize_key_combination(key_names)
            if key_combination:
                default_keys.append(key_combination)
        create_kwargs[self.DEFAULT_KEYS_FIELD] = default_keys

    def _apply_directional_pad_keys(
        self,
        widget_data: dict[str, Any],
        create_kwargs: dict[str, Any],
    ) -> None:
        direction_data = widget_data.get(self.DIRECTION_KEYS_FIELD)
        if not direction_data:
            return

        create_kwargs[self.DIRECTION_KEYS_FIELD] = {
            direction: self.deserialize_key_combination(
                direction_data.get(direction, [])
            )
            for direction in self.DIRECTIONS
        }
