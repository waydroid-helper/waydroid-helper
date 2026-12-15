"""Release-scoped enum settings backed by privileged Waydroid properties."""

from __future__ import annotations

import re
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any

from waydroid_helper.util.version import app_version, version_meets


def minimum_version(data: dict[str, Any]) -> str:
    # Only an absent declaration is exempt. An empty or malformed one must fail closed.
    if "min_helper" not in data:
        return ""
    minimum = data["min_helper"]
    return minimum if isinstance(minimum, str) and minimum else "?"


def helper_requirement(minimum: str) -> str:
    if not minimum:
        return ""
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", minimum):
        return _("This release declares an invalid minimum Helper version.")
    current = app_version()
    if not current:
        return _("Requires Waydroid Helper {0} or later. The current version is unknown.").format(minimum)
    if not version_meets(current, minimum):
        return _("Requires Waydroid Helper {0} or later. You have {1}. Update Helper to continue.").format(
            minimum, current
        )
    return ""


@dataclass(frozen=True)
class EnumSetting:
    id: str
    property: str
    choices: tuple[str, ...]
    subtitle: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "type": "enum", "property": self.property,
            "choices": list(self.choices),
            **({"subtitle": self.subtitle} if self.subtitle else {}),
        }


def parse_settings(
    data: dict[str, Any], minimum: str, props: dict[str, str],
) -> tuple[EnumSetting, ...]:
    """Ignore unsupported optional UI metadata without losing the release or its uninstall hooks."""
    if not minimum or helper_requirement(minimum):
        return ()
    raw = data.get("settings")
    if not isinstance(raw, list):
        return ()

    def text(value: Any) -> bool:
        return isinstance(value, str) and bool(value.strip()) and value.isprintable()

    result = []
    ids, keys = set(), set()
    for field in raw:
        if not isinstance(field, dict) or field.get("type") != "enum":
            return ()
        name, key = field.get("id"), field.get("property")
        if not text(name) or not re.fullmatch(r"[A-Za-z0-9_-]+", name) or name in ids:
            return ()
        if not text(key) or not re.fullmatch(r"[A-Za-z0-9_.-]+", key) or key not in props or key.lower() in keys:
            return ()
        if not isinstance(field.get("choices"), list):
            return ()
        choices = []
        for choice in field["choices"]:
            # Existing preview receipts may have stored a title alongside the value.
            value = choice.get("value") if isinstance(choice, dict) else choice
            if not text(value) or value.strip() != value or "%" in value or value in choices:
                return ()
            choices.append(value)
        if props[key] not in choices:
            return ()
        ids.add(name)
        keys.add(key.lower())
        subtitle = field.get("subtitle")
        result.append(EnumSetting(name, key, tuple(choices), subtitle if text(subtitle) else ""))
    return tuple(result)
