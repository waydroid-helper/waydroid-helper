"""Extensions shipped with waydroid-helper itself.

The main extension catalog lives in a separate repository.  The Teto builds
are bundled here because each one is pinned to a specific Android system
image: shipping the manifests next to the application keeps the archives,
their checksums, the package scripts and the properties in sync.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

PROJECT_NAME = os.environ.get("PROJECT_NAME", "waydroid-helper")
CATALOG_NAME = "extensions.json"


def extensions_dir() -> Path:
    """Locate the installed ``data/extensions`` directory."""
    candidates: list[Path] = []
    pkgdatadir = os.environ.get("PKGDATADIR")
    if pkgdatadir:
        candidates.append(Path(pkgdatadir) / "data" / "extensions")
    candidates.extend(
        [
            Path(__file__).resolve().parent.parent / "data" / "extensions",
            Path("/usr/share") / PROJECT_NAME / "data" / "extensions",
        ]
    )
    for candidate in candidates:
        if (candidate / CATALOG_NAME).is_file():
            return candidate
    return candidates[0]


def load_catalog() -> list[dict[str, Any]]:
    """Read the bundled catalog fragment."""
    path = extensions_dir() / CATALOG_NAME
    with path.open(encoding="utf-8") as f:
        catalog = json.load(f)
    return catalog if isinstance(catalog, list) else []


def merge_catalog(
    catalog: list[dict[str, Any]] | None,
    bundled: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Add bundled groups/variants/packages to the remote catalog.

    Existing entries are left untouched.  When the remote catalog already has
    the ARM translation group (it does), Teto is added as another row next to
    libndk and libhoudini rather than as a second group.
    """
    result = copy.deepcopy(catalog or [])
    for bundled_group in bundled if bundled is not None else load_catalog():
        group = next(
            (item for item in result if item.get("path") == bundled_group.get("path")),
            None,
        )
        if group is None:
            result.append(copy.deepcopy(bundled_group))
            continue

        group["list"] = list(group.get("list", []))
        for bundled_item in bundled_group.get("list", []):
            # Each entry below a group is one expander row (e.g. houdini,
            # ndk_translation, teto).  Keep the remote rows intact and add a
            # bundled row when it is not there yet.
            already_present = any(
                item.get("path") == bundled_item.get("path")
                for item in group["list"]
            )
            if not already_present:
                group["list"].append(copy.deepcopy(bundled_item))

    return result


def local_file(package: dict[str, Any], filename: str) -> Path | None:
    """Return the on-disk path of a bundled package file, if it has one."""
    local_path = package.get("local_path")
    if not local_path:
        return None
    candidate = extensions_dir() / local_path / filename
    return candidate if candidate.is_file() else None
