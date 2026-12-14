"""Resolve the version of the running application or standalone host service."""

import os
import re


def app_version() -> str:
    env_version = os.environ.get("WAYDROID_HELPER_VERSION", "").strip()
    if env_version and not env_version.startswith("@"):
        return env_version
    try:
        from waydroid_helper.build_features import VERSION

        version = str(VERSION).strip()
        if version and not version.startswith("@"):
            return version
    except ImportError:
        pass
    return ""


def _version_key(version: str) -> tuple[tuple[int, ...], int, str] | None:
    text = version.strip()
    if not text or text.startswith("@"):
        return None
    match = re.match(r"^(\d+(?:\.\d+)*)(?:[-+.]?(.*))?$", text)
    if not match:
        return None
    nums = [int(part) for part in match.group(1).split(".")]
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()
    suffix = (match.group(2) or "").strip()
    return tuple(nums), 1 if not suffix else 0, suffix


def version_meets(found: str, required: str) -> bool:
    found_key = _version_key(found)
    if found_key is None:
        return False
    required_key = _version_key(required)
    if required_key is None:
        return True
    return found_key >= required_key
