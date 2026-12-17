"""Record and replay the Android input delivered by this mapping workspace."""

import asyncio
import json
import math
import time
from dataclasses import asdict, replace
from gettext import gettext as _
from itertools import groupby

from gi.repository import Gio

from waydroid_helper.controller.core.control_msg import (
    PointerId,
    InjectKeycodeMsg,
    InjectScrollEventMsg,
    InjectTextMsg,
    InjectTouchEventMsg,
    TouchDownGroup,
    TouchMoveFrame,
)
from waydroid_helper.controller.core.pinch import PINCH_LOOKUP_TIMEOUT, PinchContacts, RecordedPinch
from waydroid_helper.util.log import logger
from waydroid_helper.controller.core.event_bus import Event, EventType


class InputRecording:
    TYPES = {
        "key": InjectKeycodeMsg,
        "touch": InjectTouchEventMsg,
        "scroll": InjectScrollEventMsg,
        "pinch": RecordedPinch,
        "text": InjectTextMsg,
    }

    def __init__(self, window, *, read_input_windows, on_recording_changed=None):
        self._read_input_windows = read_input_windows
        self.window = window
        self.on_recording_changed = on_recording_changed
        self.events = []
        self.started = None
        self.player = None
        window.event_bus.subscribe(
            EventType.COPY_RECORDING, self._copy, subscriber=self
        )
        window.event_bus.subscribe(
            EventType.PLAY_RECORDING, self._play_binding, subscriber=self
        )

    def snapshot(self):
        names = {cls: name for name, cls in self.TYPES.items()}
        return {
            "version": 1,
            "events": [(t, names[type(msg)], asdict(msg)) for t, msg in self.events],
        }

    def _copy(self, event):
        if self.events:
            event.data(self.snapshot())
        else:
            self.window.show_notification(_("Record or import input first"))

    def _play_binding(self, event):
        self.window.run_device_action(
            lambda: self.play(self.decode_document(event.data))
        )

    def toggle(self):
        if self.started is not None:
            self.stop()
            self.window.show_notification(_("Input recording stopped"))
        elif self.player is None and self.window.server.input_available():
            self.events = []
            self.started = time.monotonic()
            if self.on_recording_changed:
                self.on_recording_changed()
            self.window.event_bus.subscribe(
                EventType.CONTROL_MSG, self._capture, subscriber=self
            )
            self.window.show_notification(_("Recording Android input"))

    def _capture(self, event):
        timestamp = time.monotonic() - self.started
        message = event.data
        if isinstance(message, (TouchDownGroup, TouchMoveFrame)):
            self.events.extend((timestamp, touch) for touch in message.touches)
        elif type(message) in self.TYPES.values():
            self.events.append((timestamp, message))

    def stop(self):
        self.window.event_bus.unsubscribe(EventType.CONTROL_MSG, self._capture)
        if self.started is not None:
            self.started = None
            if self.on_recording_changed:
                self.on_recording_changed()
        if self.player:
            self.player.cancel()

    def export(self):
        self.stop()
        if not self.events:
            self.window.show_notification(_("No recorded input"))
            return
        # Capture the selected recording before the asynchronous file chooser
        # opens. Starting another recording cannot change what gets exported.
        snapshot = self.snapshot()

        async def save(path):
            data = json.dumps(snapshot, ensure_ascii=False).encode()
            await asyncio.to_thread(
                Gio.File.new_for_path(str(path)).replace_contents,
                data,
                None,
                False,
                Gio.FileCreateFlags.NONE,
                None,
            )

        self.window.tools.pick_file(
            _("Export recording"), "*.json", save, "recording.json"
        )

    @classmethod
    def decode(cls, content):
        return cls.decode_document(json.loads(content))

    @classmethod
    def decode_document(cls, document):
        if document["version"] != 1 or not isinstance(document["events"], list):
            raise ValueError(_("Unknown recording format"))
        events = []
        for timestamp, name, fields in document["events"]:
            if not math.isfinite(timestamp) or timestamp < (
                events[-1][0] if events else 0
            ):
                raise ValueError(_("Invalid recording timestamp"))
            message = cls.TYPES[name](**fields)
            if not isinstance(message, RecordedPinch):
                message.pack()
            events.append((timestamp, message))
        return events

    def load(self):
        async def read(path):
            events = await asyncio.to_thread(
                lambda: self.decode(path.read_text(encoding="utf-8"))
            )
            self.stop()
            self.events = events
            self.window.show_notification(_("Recording loaded"))

        self.window.tools.pick_file(_("Import recording"), "*.json", read)

    async def play(self, events=None):
        if self.player:
            self.player.cancel()
            return
        self.stop()
        events = self.events if events is None else events
        if not events:
            self.window.show_notification(_("No recorded input"))
            return
        self.player = asyncio.current_task()
        held = {}
        owners = set()
        last_mouse = None
        try:
            async for msg in self._playback_messages(events):
                message = self._prepare_action(msg, held, owners)
                if message is not None:
                    if (isinstance(message, InjectTouchEventMsg)
                            and message.pointer_id == PointerId.MOUSE):
                        last_mouse = message
                    self._send(message)
        finally:
            buttons = last_mouse.buttons if last_mouse else 0
            for (kind, code), release in reversed(held.items()):
                # Mouse MOVE has no action button. All buttons share its
                # last position, including when playback ends mid-drag.
                if kind == "mouse" and last_mouse is not None:
                    buttons &= ~code
                    release = replace(
                        last_mouse, action=1, action_button=code, pressure=0, buttons=buttons,
                    )
                self._send(release)
            for owner in owners:
                self.window.pointer_id_manager.release(owner)
            self.player = None

    def _prepare_action(self, message, held, owners):
        group = isinstance(message, (TouchDownGroup, TouchMoveFrame))
        actions = message.touches if group else (message,)
        prepared = []
        pool = self.window.pointer_id_manager
        if isinstance(message, TouchDownGroup) and any(
            pool.get_allocated_id((self, action.pointer_id)) is not None for action in actions
        ):
            return None
        for action in actions:
            if isinstance(action, InjectTouchEventMsg) and action.pointer_id != PointerId.MOUSE:
                if action.action == 3:
                    # ACTION_CANCEL ends the entire touchscreen stream.
                    for owner in owners:
                        pool.release(owner)
                    owners.clear()
                    for key in tuple(held):
                        if key[0] == "touch":
                            del held[key]
                    return action
                owner = (self, action.pointer_id)
                pointer = pool.allocate(owner) if action.action == 0 else pool.get_allocated_id(owner)
                if pointer is None:
                    if isinstance(message, TouchDownGroup):
                        for before, mapped in zip(actions, prepared):
                            previous_owner = (self, before.pointer_id)
                            pool.release(previous_owner)
                            owners.discard(previous_owner)
                            held.pop(("touch", mapped.pointer_id), None)
                    return None
                if action.action == 0:
                    owners.add(owner)
                elif action.action == 1:
                    pool.release(owner)
                    owners.discard(owner)
                action = replace(action, pointer_id=pointer)

            if isinstance(action, (InjectKeycodeMsg, InjectTouchEventMsg)):
                touch = isinstance(action, InjectTouchEventMsg)
                if touch and action.pointer_id == PointerId.MOUSE:
                    key = ("mouse", action.action_button)
                else:
                    key = ("touch", action.pointer_id) if touch else ("key", action.keycode)
                if action.action == 0 or (touch and action.action == 2 and key in held):
                    held[key] = (
                        replace(action, action=1, pressure=0, buttons=0)
                        if touch else replace(action, action=1)
                    )
                elif action.action in (1, 3):
                    held.pop(key, None)
            prepared.append(action)
        return replace(message, touches=tuple(prepared)) if group else prepared[0]

    @staticmethod
    def _recorded_actions(events):
        # Paired samples use ordinary v1 actions sharing a time.
        # Preserve the timing of older recordings with separate timestamps.
        for timestamp, group in groupby(events, key=lambda item: item[0]):
            actions = tuple(message for _, message in group)
            if len(actions) == 2 and all(isinstance(msg, InjectTouchEventMsg) for msg in actions):
                first, second = actions
                if (
                    first.pointer_id != second.pointer_id
                    and PointerId.MOUSE not in (first.pointer_id, second.pointer_id)
                    and first.action == second.action
                ):
                    if first.action == 0:
                        yield timestamp, TouchDownGroup((first, second))
                        continue
                    if first.action == 2:
                        yield timestamp, TouchMoveFrame(actions)
                        continue
            for message in actions:
                yield timestamp, message

    async def _playback_messages(self, events):
        # Older recording files stored the cursor and relative scale together.
        # Expand that format at playback so it uses the current window bounds
        # and the same stock touch messages as a live gesture.
        contacts = None
        started = time.monotonic()
        previous_time = 0.0
        for timestamp, msg in self._recorded_actions(events):
            deadline = started + timestamp
            await asyncio.sleep(max(0, deadline - time.monotonic()))
            late = time.monotonic() - deadline
            if timestamp > previous_time and late > 0.05:
                started += late
            previous_time = timestamp
            if not self.window.server.input_available():
                break
            if isinstance(msg, RecordedPinch):
                if msg.action == 0:
                    if contacts is not None:
                        for release in contacts.up():
                            yield release
                    lookup_started = time.monotonic()
                    try:
                        async with asyncio.timeout(PINCH_LOOKUP_TIMEOUT):
                            contacts = await PinchContacts.at(
                                msg.position, self.window.screen_geometry.get_resolution(),
                                self._read_input_windows,
                            )
                    except (OSError, RuntimeError, TimeoutError) as error:
                        logger.warning("Cannot locate recorded pinch target: %s", error)
                        contacts = None
                    started += time.monotonic() - lookup_started
                    if not self.window.server.input_available():
                        break
                    if contacts is not None:
                        first, second = contacts.down()
                        yield TouchDownGroup((first, second))
                elif contacts is not None:
                    if msg.action == 2:
                        moves = contacts.move(msg.scale)
                        if moves:
                            yield TouchMoveFrame(tuple(moves))
                    else:
                        for touch in contacts.up():
                            yield touch
                        contacts = None
            elif isinstance(msg, (TouchDownGroup, TouchMoveFrame)):
                resolution = self.window.screen_geometry.get_resolution()
                yield replace(msg, touches=tuple(
                    replace(touch, device_resolution=resolution) for touch in msg.touches
                ))
            elif isinstance(msg, (InjectScrollEventMsg, InjectTouchEventMsg)):
                yield replace(msg, device_resolution=self.window.screen_geometry.get_resolution())
            else:
                yield msg

    def _send(self, msg):
        self.window.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg))
