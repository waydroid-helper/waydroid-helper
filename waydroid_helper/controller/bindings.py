"""Translate layout fields to the same binding rows used by the editor."""

from __future__ import annotations

import math
from collections.abc import Iterable
from gettext import gettext as _
from typing import TYPE_CHECKING

from waydroid_helper.controller.core.key_system import KeyCombination, KeyRegistry
from waydroid_helper.controller.widgets.spec import Bindings, SPECS, WidgetSpec

if TYPE_CHECKING:
    from waydroid_helper.controller.shortcuts import WindowShortcuts

BindingRows = dict[str, set[KeyCombination]]
Slot = tuple[int, str]


def default_rows(spec: WidgetSpec, registry: KeyRegistry) -> BindingRows:
    rows: BindingRows = {name: set() for name in spec.rows}
    for row, name in zip(spec.rows, spec.defaults):
        rows[row].add(KeyCombination.from_names([name], registry))
    return rows


def encode_combo(combo: KeyCombination):
    if combo.legacy:
        return [key.name for key in combo]
    return {"trigger": combo.trigger.name, "held": [combo.held.name] if combo.held else []}


def encode_rows(spec: WidgetSpec, rows: BindingRows) -> dict:
    if spec.bindings == Bindings.DIRECTIONS:
        return {
            "direction_keys": {
                name: encode_combo(next(iter(keys))) if keys else [] for name, keys in rows.items()
            }
        }
    if spec.bindings in (Bindings.FIXED, Bindings.NONE):
        return {}
    encoded = {name: [encode_combo(c) for c in sorted(keys, key=str)] for name, keys in rows.items()}
    if spec.bindings == Bindings.ROWS:
        return {"binding_rows": encoded}
    return {"default_keys": encoded["default"]} if encoded["default"] else {}


def _decode_combo(value, spec: WidgetSpec, registry: KeyRegistry) -> KeyCombination:
    # Version 1.3 sorted the names, so only a fresh capture can assign a
    # trigger. Gamepad chords retain their existing array representation too.
    legacy = isinstance(value, list)
    if legacy:
        names = value
    elif isinstance(value, dict):
        held = value.get("held", [])
        if not isinstance(held, list) or len(held) > 1:
            raise ValueError(_("Invalid mapping layout"))
        names = [*held, value.get("trigger")]
    else:
        raise ValueError(_("Invalid mapping layout"))
    if not names or not all(isinstance(name, str) and name for name in names):
        raise ValueError(_("Invalid mapping layout"))
    combo = KeyCombination([registry.deserialize_key(name) for name in names], legacy=legacy)
    if len(set(combo)) != len(combo):
        raise ValueError(_("Invalid mapping layout"))
    if not legacy and not spec.accepts_binding(
        combo.trigger.name, combo.held.name if combo.held else None
    ):
        raise ValueError(_("This control does not support that binding"))
    return combo


def decode_rows(item: dict, registry: KeyRegistry) -> BindingRows:
    """Check structure before touching the canvas, including both paired rows."""
    spec = SPECS.get(item["type"])
    if spec is None:
        raise ValueError(_("Unknown control in layout"))
    default = item.get("default_keys", [])
    directions = item.get("direction_keys", {})
    paired = item.get("binding_rows", {})
    if (
        not isinstance(default, list)
        or not isinstance(directions, dict)
        or not isinstance(paired, dict)
        or any(not isinstance(v, list) for v in paired.values())
        or (directions and spec.bindings != Bindings.DIRECTIONS)
        or (paired and spec.bindings != Bindings.ROWS)
        or (directions.keys() | paired.keys()) - set(spec.rows)
    ):
        raise ValueError(_("Invalid mapping layout"))

    def decode(values):
        return {_decode_combo(value, spec, registry) for value in values}

    defaults = decode(default)
    if spec.bindings == Bindings.DIRECTIONS and directions:
        return {
            name: decode([directions[name]]) if directions.get(name, []) != [] else set()
            for name in spec.rows
        }
    if spec.bindings == Bindings.ROWS:
        if "binding_rows" in item:
            return {name: decode(paired.get(name, [])) for name in spec.rows}
        if "default_keys" in item:
            # Older scroll and pinch controls used one flat list.
            rows: BindingRows = {name: set() for name in spec.rows}
            for combo in defaults:
                reverse = any(k.name in ("Wheel_Down", "Wheel_Left", "Down") for k in combo)
                rows["reverse" if reverse else "forward"].add(combo)
            return rows
    if spec.bindings == Bindings.KEYS and "default_keys" in item:
        return {"default": defaults}
    if spec.id == "fire" and item.get("config", {}).get("mouse_button", {}).get("value") == "right":
        return {"default": {KeyCombination.from_names(["Mouse_Right"], registry)}}
    return default_rows(spec, registry)


def layout_bindings(data: dict) -> list[BindingRows]:
    if not isinstance(data, dict) or not isinstance(data.get("widgets"), list):
        raise ValueError(_("Invalid mapping layout"))
    resolution = data.get("screen_resolution") or {}
    if not isinstance(resolution, dict) or any(
        type(size) not in (float, int) or not math.isfinite(size) or size <= 0
        for size in resolution.values()
    ):
        raise ValueError(_("Invalid mapping layout"))
    if not isinstance(data.get("profile", {}), dict):
        raise ValueError(_("Invalid mapping layout"))
    registry = KeyRegistry()
    bindings = []
    for item in data["widgets"]:
        if not isinstance(item, dict) or not isinstance(item.get("type"), str):
            raise ValueError(_("Invalid mapping layout"))
        for field in ("x", "y", "width", "height"):
            value = item.get(field, 100)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(_("Invalid mapping layout"))
            if field in ("width", "height") and value <= 0:
                raise ValueError(_("Invalid mapping layout"))
        if not isinstance(item.get("config", {}), dict) or not all(
            isinstance(cfg, dict) for cfg in item.get("config", {}).values()
        ):
            raise ValueError(_("Invalid mapping layout"))
        bindings.append(decode_rows(item, registry))
    return bindings


def binding_conflicts(
    controls: Iterable[BindingRows], shortcuts: WindowShortcuts | None = None
) -> dict[Slot, str]:
    """Diagnose complete rows, including both sides of an unfinished swap."""
    issues: dict[Slot, str] = {}
    seen: dict[tuple[str, ...], list[tuple[Slot, KeyCombination]]] = {}
    singles: dict[str, list[Slot]] = {}
    prefixes: dict[str, list[Slot]] = {}
    for index, rows in enumerate(controls):
        for row, combos in rows.items():
            slot = index, row
            for combo in combos:
                names = tuple(key.logical.name for key in combo)
                if shortcuts and (reason := shortcuts.conflict(names, unordered=combo.unordered)):
                    issues[slot] = reason

                # A pre-1.4 array can complete in either order. Preserve
                # intentional multi-touch across old controls, while still
                # flagging unreachable directions within the same control.
                orders = (names, names[::-1]) if combo.unordered else (names,)
                for order in orders:
                    for other, previous in seen.get(order, ()):
                        if other == slot:
                            continue
                        if (
                            combo.legacy
                            and previous.legacy
                            and (other[0] != index or set(combo) != set(previous))
                        ):
                            continue
                        message = _("%s is bound more than once") % combo.display_text
                        issues[slot] = issues[other] = message
                    seen.setdefault(order, []).append((slot, combo))
                if combo.held:
                    prefixes.setdefault(names[0], []).append(slot)
                elif len(combo) == 1:
                    singles.setdefault(names[0], []).append(slot)
    for name in prefixes.keys() & singles.keys():
        message = _("%s cannot be both a standalone key and a prefix") % name
        for slot in prefixes[name] + singles[name]:
            issues[slot] = message
    return issues
