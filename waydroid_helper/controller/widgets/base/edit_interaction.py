"""Pointer conventions shared by both editors, in local canvas units."""

_RESIZE_CURSORS = {
    "n": "ns-resize",
    "s": "ns-resize",
    "w": "ew-resize",
    "e": "ew-resize",
    "nw": "nwse-resize",
    "se": "nwse-resize",
    "ne": "nesw-resize",
    "sw": "nesw-resize",
}


def resize_cursor(direction: str | None) -> str | None:
    return _RESIZE_CURSORS.get(direction) if direction else None


def is_drag(dx: float, dy: float) -> bool:
    """Leave enough room for a click on a keycap without moving it."""
    return max(abs(dx), abs(dy)) > 5
