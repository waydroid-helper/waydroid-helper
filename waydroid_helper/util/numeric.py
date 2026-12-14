"""Numeric bounds shared by input processing and progress reporting."""

from typing import TypeVar

Number = TypeVar("Number", int, float)


def clamp(value: Number, min_value: Number, max_value: Number) -> Number:
    """Prefer the lower bound when a widget is larger than its available space."""
    return max(min_value, min(max_value, value))
