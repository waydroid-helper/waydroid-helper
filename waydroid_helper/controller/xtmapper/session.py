"""An editor session owns selection, one pending interaction and undo history."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace

from waydroid_helper.controller.widgets.base.edit_controls import EditControlAction

from .controls import Control, Macro, Paired, Point, Size
from .gestures import Drag, Drawing, Hit, Placement
from .profile import Options, Profile, Shortcut


@dataclass(frozen=True, slots=True)
class KeySlot:
    index: int
    slot: int


class EditSession:
    def __init__(self, profile: Profile):
        self.original = self._current = profile
        self._undo: deque[Profile] = deque(maxlen=32)
        self._redo: list[Profile] = []
        self.selected: int | None = None
        self._interaction: KeySlot | Shortcut | Placement | Drag | Drawing | None = None

    @property
    def profile(self) -> Profile:
        if isinstance(self._interaction, (Drag, Drawing)):
            return self._interaction.preview
        return self._current

    @property
    def changed(self) -> bool:
        return self._current != self.original

    @property
    def dragging(self) -> bool:
        return isinstance(self._interaction, (Drag, Drawing))

    @property
    def placing(self) -> bool:
        return isinstance(self._interaction, (Placement, Drawing))

    @property
    def binding(self) -> KeySlot | Shortcut | None:
        if isinstance(self._interaction, (KeySlot, Shortcut)):
            return self._interaction
        return None

    def _commit(self, profile: Profile):
        if self._current != profile:
            self._undo.append(self._current)
            self._redo.clear()
            self._current = profile

    def history(self, *, redo: bool = False):
        if self.dragging:
            return
        self.reset()
        source, target = (self._redo, self._undo) if redo else (self._undo, self._redo)
        if source:
            target.append(self._current)
            self._current = source.pop()

    def reset(self):
        self._interaction = None
        self.selected = None

    def clear(self):
        if not self.dragging:
            self.reset()
            self._commit(self._current.cleared())

    def delete(self):
        if self.selected is not None and not self.dragging:
            self._commit(self._current.remove(self.selected))
            self.reset()

    def update(self, control: Control):
        if self.selected is not None and not self.dragging:
            self._commit(self._current.update(self.selected, control))

    def configure(self, options: Options):
        self._commit(replace(self._current, options=options))

    def place(self, kind: type[Control], position: Point):
        self.reset()
        if issubclass(kind, (Paired, Macro)):
            self._interaction = Placement(kind)
        else:
            self._commit(self._current.place(kind, position))
            self.selected = len(self._current.controls) - 1

    def place_fire(self, position: Point):
        self.reset()
        index = self._current.aim_index
        if index is not None:
            self.selected = index
            aim = self._current.controls[index]
            self.update(replace(aim, points=(aim.points[0], position)))

    def capture(self, target: KeySlot | Shortcut | None):
        if not self.dragging:
            self._interaction = target
            if isinstance(target, KeySlot):
                self.selected = target.index

    def assign(self, label: str):
        # Consuming the capture even when the label is unchanged prevents the
        # next shortcut or auto-repeat from replacing the previous assignment.
        target = self.binding
        if target is None:
            return
        self._interaction = None
        if isinstance(target, Shortcut):
            self._commit(self._current.with_shortcut(target, label))
        else:
            self._commit(self._current.bind(target.index, target.slot, label))

    def check_bindings(self) -> str | None:
        for index, control in enumerate(self._current.controls):
            if error := control.binding_error():
                slot, message = error
                self.capture(KeySlot(index, slot))
                return message
        return None

    def press(self, position: Point, size: Size, hit: Hit | None, now: float):
        if isinstance(self._interaction, Placement):
            self._interaction = Drawing(self._current, position, size, self._interaction, now)
            self.selected = self._interaction.index
        else:
            self.selected = hit.index if hit else None
            self._interaction = Drag(self._current, position, size, hit)

    def motion(self, dx: float, dy: float, now: float):
        if isinstance(self._interaction, (Drag, Drawing)):
            self._interaction.update(dx, dy, now)

    def release(self, dx: float, dy: float, now: float) -> EditControlAction:
        gesture = self._interaction
        if not isinstance(gesture, (Drag, Drawing)):
            return EditControlAction.NONE
        gesture.update(dx, dy, now, final=True)
        self._interaction = None
        if gesture.moved:
            self._commit(gesture.preview)
            if isinstance(gesture, Drawing):
                self.capture(KeySlot(gesture.index, 0))
        elif isinstance(gesture, Drawing):
            # Ignore stray clicks and leave the placement tool armed.
            self._interaction = gesture.tool
            self.selected = None
        elif hit := gesture.hit:
            if hit.action == EditControlAction.DELETE:
                self.delete()
            elif hit.action == EditControlAction.SETTINGS:
                return hit.action
            elif hit.key is not None:
                self.capture(KeySlot(hit.index, hit.key))
        return EditControlAction.NONE
