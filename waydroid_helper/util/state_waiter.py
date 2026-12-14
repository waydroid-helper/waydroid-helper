"""Wait for a GObject property without polling or missing a state transition."""

import asyncio
from typing import Any

from gi.repository import GObject


class StateWaiter:
    def __init__(self, gobject_instance: GObject.Object, target_state: Any, state_property: str = "state"):
        self.gobject_instance = gobject_instance
        self.target_state = target_state
        self.state_property = state_property
        self._event = asyncio.Event()
        self._signal_id: int | None = None

    async def __aenter__(self):
        if self._signal_id is not None:
            raise RuntimeError("StateWaiter is already listening")
        self._event = asyncio.Event()
        self._signal_id = self.gobject_instance.connect(
            f"notify::{self.state_property}", self._on_state_changed
        )
        # Subscribe before checking the current value. A property which already
        # matches may never emit another notification. An invalid property can
        # raise here, before the context manager would call __aexit__.
        try:
            self._on_state_changed(self.gobject_instance, None)
        except BaseException:
            self._disconnect()
            raise
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        self._disconnect()

    def _disconnect(self) -> None:
        if self._signal_id is not None:
            self.gobject_instance.disconnect(self._signal_id)
            self._signal_id = None

    def _on_state_changed(self, instance: GObject.Object, _param: Any) -> None:
        if instance.get_property(self.state_property) == self.target_state:
            self._event.set()

    async def wait(self, timeout: float | None = 30.0) -> bool:
        if self._event.is_set():
            return True
        try:
            await asyncio.wait_for(self._event.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False


async def wait_for_state(
    gobject_instance: GObject.Object, target_state: Any,
    timeout: float | None = 30.0, state_property: str = "state",
) -> bool:
    async with StateWaiter(gobject_instance, target_state, state_property) as waiter:
        return await waiter.wait(timeout)
