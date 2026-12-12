"""Regression tests for input dispatch and the mapping control stream."""

import asyncio
import struct
import unittest
from unittest.mock import Mock, patch

from waydroid_helper.controller.android.input import AMotionEventAction as Motion
from waydroid_helper.controller.core import (
    Event, EventBus, EventType, KeyCombination, KeyRegistry, ScreenGeometry, Server,
)
from waydroid_helper.controller.core import server as protocol
from waydroid_helper.controller.core.control_msg import (
    InjectScrollEventMsg, InjectTextMsg, InjectTouchEventMsg, TouchDownGroup, TouchMoveFrame,
    to_fixed_point_u16,
)
from waydroid_helper.controller.core.handler.default.default_mouse_handler import MouseDefault
from waydroid_helper.controller.core.handler.event_handlers import InputEvent, InputEventType
from waydroid_helper.controller.core.handler.mapping.key_mapping_manager import KeyMappingManager


class DispatchTests(unittest.TestCase):
    def test_pressure_and_scroll_saturate_on_the_wire(self):
        self.assertEqual([to_fixed_point_u16(p) for p in (-1, 0, 0.5, 1, 2)],
                         [0, 0, 32767, 65535, 65535])
        bus = EventBus()
        messages = []
        bus.subscribe(EventType.CONTROL_MSG, messages.append)
        mouse = MouseDefault(bus, ScreenGeometry(400, 300, 400, 300))
        mouse.scroll_processor(InputEvent(
            InputEventType.MOUSE_SCROLL, position=(55, 60), scroll_delta=(40, -40),
        ))
        self.assertEqual(messages[0].data.pack(),
                         struct.pack(">BIIHHhhI", 3, 55, 60, 400, 300, -32768, 32767, 0))

    def test_subscriptions_change_on_next_dispatch(self):
        bus = EventBus()
        calls = []
        owner = object()

        def first(event):
            calls.append("first")
            bus.unsubscribe(event.type, first)
            bus.unsubscribe_by_subscriber(owner)
            bus.subscribe(event.type, lambda _: calls.append("new"))

        event = Event(EventType.CUSTOM, self, None)
        bus.subscribe(event.type, lambda _: calls.append("old"), subscriber=owner)
        bus.subscribe(event.type, first, priority=1)
        bus.subscribe(event.type, lambda _: calls.append("last"))
        bus.emit(event)
        bus.emit(event)
        self.assertEqual(calls, ["first", "old", "last", "last", "new"])

    def test_chords_first_then_repeat_and_release_once(self):
        manager = KeyMappingManager(EventBus())
        keys = KeyRegistry()
        a = keys.get_by_name("A")
        ctrl = keys.get_by_name("Ctrl_L")
        single, chord = KeyCombination([a]), KeyCombination([ctrl, a])
        calls = []
        target = Mock()
        target.on_key_triggered.side_effect = lambda combo, _: calls.append(combo) or True
        target.on_key_released.return_value = True
        manager.subscribe(target, single, reentrant=False)
        manager.subscribe(target, chord, reentrant=True)
        manager.handle_key_press(InputEvent(InputEventType.KEY_PRESS, ctrl))
        for _ in range(2):
            self.assertTrue(manager.handle_key_press(InputEvent(InputEventType.KEY_PRESS, a)))
        self.assertEqual(calls, [chord, single, chord])
        manager.handle_key_release(InputEvent(InputEventType.KEY_RELEASE, ctrl))
        manager.release_pressed()
        self.assertEqual([c.args[0] for c in target.on_key_released.call_args_list], [chord, single])

    def test_nested_dispatch_reserves_only_handled_chords(self):
        manager = KeyMappingManager(EventBus())
        key = KeyRegistry().get_by_name("A")
        event = InputEvent(InputEventType.KEY_PRESS, key)
        target = Mock()
        manager.subscribe(target, KeyCombination([key]), reentrant=False)

        def nested(*_):
            manager.handle_key_press(event)
            return False

        target.on_key_triggered.side_effect = nested
        manager.handle_key_press(event)
        self.assertEqual(target.on_key_triggered.call_count, 1)
        manager.release_pressed()
        target.on_key_released.assert_not_called()


def touch(action, pointer=1, x=10):
    return InjectTouchEventMsg(action, pointer, (x, 20, 100, 100), (200, 200), 1, 0, 0)


class ControlStreamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bus = EventBus()
        self.server = Server("127.0.0.1", self.bus, ScreenGeometry())
        self.epoch = struct.pack(">I", 7)
        self.ready = struct.pack(">BHIIiIIB", protocol.READY, 1, 0, 7, 0, 200, 200, 0)
        reader = asyncio.StreamReader()
        reader.feed_data(self.ready)
        await self.server._read_ready(reader)
        self.server.activate()

    def send(self, msg, replaceable=False):
        self.bus.emit(Event(EventType.CONTROL_MSG, self, msg, replaceable=replaceable))

    async def test_compaction_restores_byte_budget_and_keeps_latest_sample(self):
        # Force compaction by bytes before the normal motion age threshold.
        first, last = touch(Motion.MOVE), touch(Motion.MOVE, x=11)
        down, up = touch(Motion.DOWN), touch(Motion.UP)
        size = len(down.pack()) + len(self.epoch)
        with patch.object(protocol, "MAX_QUEUE_BYTES", 3 * size), patch.object(
            protocol, "SAMPLE_AGE_LIMIT", float("inf")
        ):
            self.send(down)
            self.send(first, True)
            self.send(last, True)
            self.send(up)
        self.assertTrue(self.server.input_available())
        self.assertEqual(self.server.merged, 1)
        self.assertEqual(self.server.queued_bytes, 3 * size)
        self.assertEqual([item.pack() for item in self.server.queue],
                         [msg.pack() + self.epoch for msg in (down, last, up)])

    async def test_overflow_never_discards_ordered_input_silently(self):
        with patch.object(protocol, "MAX_QUEUE_ITEMS", 2):
            self.send(touch(Motion.DOWN))
            self.send(touch(Motion.MOVE))
            self.send(touch(Motion.UP))
        self.assertFalse(self.server.input_available())
        self.assertEqual(self.server.disconnect_reason, "control queue overflow")
        self.assertEqual(self.server.queued_bytes, 0)

    async def test_moves_do_not_cross_streams_or_ordered_packets(self):
        group = TouchDownGroup((touch(Motion.DOWN), touch(Motion.DOWN, 2)))
        one, two = touch(Motion.MOVE), touch(Motion.MOVE, 2)
        last = touch(Motion.MOVE, 2, 90)
        frame = TouchMoveFrame((one, two))
        scroll = InjectScrollEventMsg(one.position, one.device_resolution, 0, -1, 0)
        with patch.object(protocol, "SOFT_QUEUE_ITEMS", 1):
            self.send(group)
            self.send(one, True)
            self.send(two, True)
            self.send(last, True)
            self.send(two)
            self.send(last, True)
            self.send(frame)
            self.send(scroll)
        expected = [
            group.pack(self.epoch), one.pack() + self.epoch, last.pack() + self.epoch,
            two.pack() + self.epoch, last.pack() + self.epoch, frame.pack(self.epoch),
            scroll.pack() + self.epoch,
        ]
        self.assertEqual([item.pack() for item in self.server.queue], expected)
        self.assertEqual(self.server.queued_bytes, sum(map(len, expected)))

    async def test_display_change_drops_old_packets_and_contacts(self):
        self.send(touch(Motion.DOWN))
        reader = asyncio.StreamReader()
        reader.feed_data(struct.pack(">BIiIIB", protocol.DISPLAY_STATE, 8, 0, 200, 200, 1))
        reader.feed_eof()
        await self.server._read_device_messages(reader)
        self.send(touch(Motion.MOVE), True)
        self.assertEqual(self.server.queued_bytes, 0)
        self.send(touch(Motion.DOWN))
        self.assertEqual(self.server.queue[0].pack(), touch(Motion.DOWN).pack() + struct.pack(">I", 8))

    async def test_loopback_batches_and_acknowledgements(self):
        server = Server("127.0.0.1", EventBus(), ScreenGeometry())
        port = await server.listen("00000000")
        self.addAsyncCleanup(server.close)
        reader, writer = await asyncio.open_connection(server.host, port)
        self.addCleanup(writer.close)
        async with asyncio.timeout(2):
            writer.write(self.ready)
            await server.handshake_event.wait()
            server.activate()
            text = InjectTextMsg("hello")
            for _ in range(protocol.BATCH_ITEMS + 1):
                server.event_bus.emit(Event(EventType.CONTROL_MSG, self, text))
            reached = asyncio.Event()
            self.assertTrue(server.schedule_after_barrier(reached.set))
            expected = text.pack() * (protocol.BATCH_ITEMS + 1)
            self.assertEqual(await reader.readexactly(len(expected)), expected)
            for kind in (protocol.BARRIER, protocol.RESET_INPUT):
                if kind == protocol.RESET_INPUT:
                    server.reset_input()
                actual, sequence = struct.unpack(">BQ", await reader.readexactly(9))
                self.assertEqual(actual, kind)
                writer.write(struct.pack(">BQB", protocol.CONTROL_RESULT, sequence, 0))
                if kind == protocol.BARRIER:
                    await reached.wait()
                else:
                    await server.wait_reset()
            self.assertTrue(server.input_available())
            self.assertEqual(server.queued_bytes, 0)
