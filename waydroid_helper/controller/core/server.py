import asyncio
import struct
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from waydroid_helper.controller.android.input import AMotionEventAction as Motion, AMotionEventButtons
from waydroid_helper.controller.core.control_msg import (
    ControlMsg, InjectScrollEventMsg, InjectTouchEventMsg, PointerId,
    TouchDownGroup, TouchMoveFrame,
)
from waydroid_helper.controller.core.event_bus import Event, EventBus, EventType
from waydroid_helper.controller.core.runtime import ScreenGeometry
from waydroid_helper.util.log import logger


SOFT_QUEUE_ITEMS = 64
MAX_QUEUE_ITEMS = 256
MAX_QUEUE_BYTES = 128 * 1024
SAMPLE_AGE_LIMIT = 0.008
BATCH_ITEMS = 32
BATCH_BYTES = 4096
PROTOCOL_VERSION = 1
READY = 0x80
DISPLAY_STATE = 0x81
CONTROL_RESULT = 0x82
RESET_INPUT = 0x80
BARRIER = 0x81
REPLY_TIMEOUT = 0.25
MAX_CONTACTS = 10
DISPLAY_FIELDS = struct.Struct(">IiIIB")


@dataclass(slots=True)
class PendingControl:
    value: ControlMsg | bytes
    size: int
    queued_at: float
    sample_key: tuple | None = None
    epoch: bytes = b""

    def pack(self) -> bytes:
        value = self.value
        if isinstance(value, (TouchDownGroup, TouchMoveFrame)):
            return value.pack(self.epoch)
        data = value if isinstance(value, bytes) else value.pack()
        return data + self.epoch


class Server:
    """One accepted control stream and its pending writes."""

    def __init__(self, host: str, event_bus: EventBus, geometry: ScreenGeometry):
        self.host = host
        self.event_bus = event_bus
        self.geometry = geometry
        event_bus.subscribe(EventType.CONTROL_MSG, self.send_msg, subscriber=self)
        self.listener: asyncio.Server | None = None
        self.writer: asyncio.StreamWriter | None = None
        self.connection: asyncio.Task[None] | None = None
        self.handshake_event = asyncio.Event()
        self.connected_event = asyncio.Event()
        self.disconnected_event = asyncio.Event()
        self.queue: deque[PendingControl] = deque()
        self.queued_bytes = 0
        self.pending = asyncio.Event()
        self.disconnect_reason = ""
        self.peak_items = self.merged = 0
        self.peak_age = 0.0
        self.report_at = 0.0
        self.scid = 0
        self._display_epoch = b""
        self._mapping_available = False
        self._touch_ids: set[int] = set()
        self._sequence = 0
        self._replies: dict[int, tuple[int, asyncio.TimerHandle, Callable[[bool], None]]] = {}
        self._last_reset: asyncio.Future[bool] | None = None

    async def listen(self, scid: str) -> int:
        self.scid = int(scid, 16)
        self.disconnected_event.clear()
        self.handshake_event.clear()
        self.disconnect_reason = ""
        self.peak_items = self.merged = 0
        self.peak_age = 0.0
        self.report_at = asyncio.get_running_loop().time() + 30
        self.listener = await asyncio.start_server(self._accept, self.host, 0)
        return self.listener.sockets[0].getsockname()[1]

    def input_available(self) -> bool:
        return self.connected_event.is_set() and self._mapping_available

    def activate(self):
        self.connected_event.set()
        self.event_bus.emit(Event(EventType.CONTROL_CONNECTED, self, None))

    def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        if self.writer is not None or self.listener is None:
            writer.close()
            return
        self.writer = writer
        self.listener.close()
        writer.transport.set_write_buffer_limits(high=BATCH_BYTES)
        self.connection = asyncio.create_task(self._handle_connection(reader, writer))

    async def _handle_connection(self, reader, writer):
        tasks = []
        ready = False
        try:
            await asyncio.wait_for(self._read_ready(reader), 10)
            self.handshake_event.set()
            ready = True
            tasks = [
                asyncio.create_task(self._write_messages(writer)),
                asyncio.create_task(self._read_device_messages(reader)),
            ]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            self.disconnect_reason = self.disconnect_reason or "control socket EOF"
        except (ConnectionError, asyncio.IncompleteReadError, TimeoutError) as error:
            phase = "control stream" if ready else "device handshake"
            self.disconnect_reason = self.disconnect_reason or f"{phase}: {error or type(error).__name__}"
        except Exception:
            self.disconnect_reason = self.disconnect_reason or "control stream failure"
            logger.exception("Control stream failed")
        finally:
            self.handshake_event.clear()
            self.connected_event.clear()
            self._mapping_available = False
            self._touch_ids.clear()
            for sequence in tuple(self._replies):
                self._complete_reply(sequence, False)
            self._clear_queue()
            writer.close()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                await asyncio.wait_for(writer.wait_closed(), 0.25)
            except TimeoutError:
                writer.transport.abort()
            except OSError:
                pass
            self.writer = None
            self.disconnected_event.set()
            if ready:
                self._report()
                self.event_bus.emit(Event(
                    EventType.CONTROL_DISCONNECTED, self, self.disconnect_reason
                ))

    def _report(self):
        logger.info(
            "Control queue peak=%d age=%.1f ms merged=%d%s",
            self.peak_items, self.peak_age * 1000, self.merged,
            f" disconnect={self.disconnect_reason}" if self.disconnect_reason else "",
        )

    async def _write_messages(self, writer: asyncio.StreamWriter):
        loop = asyncio.get_running_loop()
        while True:
            await self.pending.wait()
            if not self.queue:
                self.pending.clear()
                continue

            now = loop.time()
            self.peak_age = max(self.peak_age, now - self.queue[0].queued_at)
            batch = []
            size = 0
            while self.queue and len(batch) < BATCH_ITEMS:
                item = self.queue[0]
                if batch and size + item.size > BATCH_BYTES:
                    break
                self.queue.popleft()
                self.queued_bytes -= item.size
                size += item.size
                batch.append(item.pack())
            writer.write(b"".join(batch))
            await writer.drain()
            if now >= self.report_at:
                self._report()
                self.report_at = now + 30
            if self.queue:
                await asyncio.sleep(0)
            else:
                self.pending.clear()

    async def _read_ready(self, reader: asyncio.StreamReader):
        kind, version, scid = struct.unpack(">BHI", await reader.readexactly(7))
        if kind != READY or version != PROTOCOL_VERSION or scid != self.scid:
            raise ConnectionError(
                f"unexpected scrcpy READY (type={kind:#x}, protocol={version}, scid={scid:08x})"
            )
        await self._read_display(reader)
        if not self._mapping_available:
            raise ConnectionError("scrcpy READY has no active display")

    async def _read_display(self, reader: asyncio.StreamReader):
        payload = await reader.readexactly(DISPLAY_FIELDS.size)
        epoch, display, width, height, rotation = DISPLAY_FIELDS.unpack(payload)
        self._display_epoch = payload[:4]
        # Use a host generation which increases across reconnects even if the
        # server restarted with the same dimensions and wire epoch.
        self.geometry.epoch += 1
        self.geometry.set_resolution(width, height)
        self._mapping_available = width > 0 and height > 0
        logger.info("Android display %d epoch=%d %dx%d rotation=%d", display, epoch, width, height, rotation)

    async def _read_device_messages(self, reader: asyncio.StreamReader):
        while kind := await reader.read(1):
            if kind[0] == DISPLAY_STATE:
                await self._read_display(reader)
                self._clear_queue()
                self._touch_ids.clear()
                self._cancel_barriers()
                self.event_bus.emit(Event(EventType.CONTROL_DISPLAY_CHANGED, self, None))
            elif kind[0] == CONTROL_RESULT:
                sequence, status = struct.unpack(">QB", await reader.readexactly(9))
                self._complete_reply(sequence, status == 0)
            else:
                raise ConnectionError(f"unknown scrcpy device message {kind[0]:#x}")

    def _clear_queue(self):
        self.queue.clear()
        self.queued_bytes = 0
        self.pending.clear()

    async def close(self):
        self.disconnect_reason = self.disconnect_reason or "control session closed"
        self.connected_event.clear()
        if self.listener is not None:
            self.listener.close()
        if self.writer is not None:
            self.writer.close()
        if self.connection is not None:
            await self.connection
            self.connection = None
        if self.listener is not None:
            await self.listener.wait_closed()
            self.listener = None

    def _complete_reply(self, sequence: int, ok: bool):
        entry = self._replies.pop(sequence, None)
        if entry is not None:
            _, timer, callback = entry
            timer.cancel()
            try:
                callback(ok)
            except Exception:
                logger.exception("Control reply callback failed")

    def _request(self, kind: int, callback: Callable[[bool], None]) -> bool:
        if not self.connected_event.is_set():
            return False
        loop = asyncio.get_running_loop()
        self._sequence += 1
        sequence = self._sequence
        payload = struct.pack(">BQ", kind, sequence)
        if not self._enqueue(PendingControl(payload, len(payload), loop.time())):
            return False
        timer = loop.call_later(REPLY_TIMEOUT, self._complete_reply, sequence, False)
        self._replies[sequence] = (kind, timer, callback)
        return True

    def _cancel_barriers(self):
        for sequence, (kind, timer, _) in tuple(self._replies.items()):
            if kind == BARRIER:
                timer.cancel()
                del self._replies[sequence]

    def reset_input(self):
        self._clear_queue()
        self._touch_ids.clear()
        self._cancel_barriers()
        if not self.connected_event.is_set():
            return
        result = asyncio.get_running_loop().create_future()
        self._last_reset = result

        def completed(ok: bool):
            result.set_result(ok)
            if not ok and self._last_reset is result and self.connected_event.is_set():
                self._abort("Android input reset failed")

        if not self._request(RESET_INPUT, completed):
            completed(False)

    async def wait_reset(self):
        if self._last_reset is not None:
            await asyncio.shield(self._last_reset)

    def _abort(self, reason: str):
        self.disconnect_reason = reason
        self.connected_event.clear()
        self._clear_queue()
        if self.writer is not None:
            self.writer.transport.abort()

    def _replace_sample(self, previous: PendingControl, item: PendingControl):
        self.merged += 1
        self.queued_bytes += item.size - previous.size
        item.queued_at = previous.queued_at

    def _compact(self):
        compacted: deque[PendingControl] = deque()
        for item in self.queue:
            if item.sample_key is not None and compacted and compacted[-1].sample_key == item.sample_key:
                self._replace_sample(compacted[-1], item)
                compacted[-1] = item
            else:
                compacted.append(item)
        self.queue = compacted

    def _enqueue(self, item: PendingControl) -> bool:
        if (
            item.sample_key is not None
            and self.queue and self.queue[-1].sample_key == item.sample_key
            and (
                len(self.queue) >= SOFT_QUEUE_ITEMS
                or item.queued_at - self.queue[0].queued_at >= SAMPLE_AGE_LIMIT
            )
        ):
            self._replace_sample(self.queue[-1], item)
            self.queue[-1] = item
            return True

        if len(self.queue) >= MAX_QUEUE_ITEMS or self.queued_bytes + item.size > MAX_QUEUE_BYTES:
            self._compact()
            if len(self.queue) >= MAX_QUEUE_ITEMS or self.queued_bytes + item.size > MAX_QUEUE_BYTES:
                self._abort("control queue overflow")
                return False

        self.queue.append(item)
        self.queued_bytes += item.size
        self.peak_items = max(self.peak_items, len(self.queue))
        self.pending.set()
        return True

    def schedule_after_barrier(self, callback: Callable[[], None]) -> bool:
        """Run callback after the Android controller processes earlier actions."""
        if not self.input_available():
            return False

        def completed(ok: bool):
            if ok:
                callback()
            elif self.input_available():
                self._abort("Android control barrier failed")

        return self._request(BARRIER, completed)

    def send_msg(self, event: Event[ControlMsg]):
        if not self.input_available():
            return
        msg = event.data
        epoch = self._display_epoch if isinstance(
            msg, (InjectTouchEventMsg, InjectScrollEventMsg, TouchDownGroup, TouchMoveFrame)
        ) else b""
        if isinstance(msg, InjectTouchEventMsg) and not self._admit_touch(msg):
            return
        if isinstance(msg, TouchDownGroup):
            ids = {touch.pointer_id for touch in msg.touches}
            if ids & self._touch_ids or len(self._touch_ids) + len(ids) > MAX_CONTACTS:
                return
            self._touch_ids.update(ids)
            value = msg
            size = msg.wire_size + 2 * len(epoch)
        elif isinstance(msg, TouchMoveFrame):
            if any(touch.pointer_id not in self._touch_ids for touch in msg.touches):
                return
            value = msg
            size = 2 + 18 * len(msg.touches) + len(epoch)
        else:
            value = msg.pack() if msg.wire_size is None else msg
            size = (len(value) if isinstance(value, bytes) else msg.wire_size) + len(epoch)
        sample_key = (
            msg.sample_key()
            if event.replaceable and isinstance(msg, InjectTouchEventMsg)
            else None
        )
        self._enqueue(PendingControl(value, size, asyncio.get_running_loop().time(), sample_key, epoch))

    def _admit_touch(self, msg: InjectTouchEventMsg) -> bool:
        id = msg.pointer_id
        if id == PointerId.MOUSE and id not in self._touch_ids and (
            msg.action != Motion.DOWN or msg.buttons != AMotionEventButtons.PRIMARY
        ):
            return True
        if msg.action == Motion.CANCEL:
            self._touch_ids.clear()
        elif msg.action == Motion.DOWN and id not in self._touch_ids:
            if len(self._touch_ids) >= MAX_CONTACTS:
                return False
            self._touch_ids.add(id)
        elif id not in self._touch_ids:
            return False
        elif msg.action == Motion.UP and (id != PointerId.MOUSE or msg.buttons == 0):
            self._touch_ids.discard(id)
        return True
