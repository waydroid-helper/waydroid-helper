#!/usr/bin/env python3
"""State machine for editable widget key capture sessions."""

from __future__ import annotations

from typing import TYPE_CHECKING

from waydroid_helper.controller.core.key_system import Key, KeyCombination
from waydroid_helper.util.log import logger

if TYPE_CHECKING:
    from waydroid_helper.controller.widgets.base.base_widget import (
        BaseWidget,
        EditableRegion,
    )


class EditableCaptureSession:
    """Owns key-capture state independent from GTK event wiring."""

    def __init__(self, max_keys: int) -> None:
        self.max_keys = max_keys
        self.current_edit_region: EditableRegion | None = None
        self.held_keys: dict[Key, None] = {}

    @property
    def is_editing(self) -> bool:
        return self.current_edit_region is not None

    def begin_region_editing(
        self,
        widget: "BaseWidget",
        region: "EditableRegion",
    ) -> bool:
        if self.is_editing:
            return False

        logger.debug(
            "Start region key capture: %s (%s)",
            region["name"],
            region["id"],
        )

        self.current_edit_region = region
        widget.capture_preview = None
        self.held_keys.clear()
        return True

    def capture_key(self, widget: "BaseWidget", key: Key) -> None:
        if not widget.editing_context.accepts(key.name):
            return
        if widget.SPEC.analog_trigger and key.name not in ("Pad_LT", "Pad_RT"):
            return
        if key in self.held_keys:
            return  # Auto-repeat does not start a new chord.

        # Track all physical presses until their releases. For a bounded
        # chord, keep the first held prefix and the newest input. A one-key
        # direction cell therefore takes just the newest key, while Ctrl,
        # Shift, M in a two-key cell displays Ctrl+M.
        prefix = list(self.held_keys)[: self.max_keys - 1]
        self.held_keys[key] = None
        widget.capture_preview = KeyCombination([*prefix, key])

    def release_key(self, widget: "BaseWidget", key: Key) -> None:
        if key not in self.held_keys:
            return
        del self.held_keys[key]
        if not self.held_keys:
            self._commit_region_chord(widget)

    def _commit_region_chord(self, widget: "BaseWidget") -> None:
        """Accept one gesture without taking focus away from its keycap.

        A paired control may move a binding from its opposite row. Only
        publish the complete chord, never an intermediate modifier. A later
        press in this same field starts a replacement for that binding.
        """
        region = self.current_edit_region
        combo = widget.capture_preview
        widget.capture_preview = None
        if region is None or combo is None or region["get_keys"]() == {combo}:
            return
        region["set_keys"]({combo})
        widget.text = next(iter(widget.final_keys)).display_text if widget.final_keys else ""
        widget.sync_key_mappings()

    def finish(self, widget: "BaseWidget", apply_changes: bool = True) -> None:
        if apply_changes:
            self._commit_region_chord(widget)
        widget.capture_preview = None
        self.current_edit_region = None
        self.held_keys.clear()
