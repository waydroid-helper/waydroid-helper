import asyncio
import struct
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from waydroid_helper.controller.android.input import AMotionEventAction as Motion, AMotionEventButtons
from waydroid_helper.controller.core.control_msg import (
    MOUSE_CONTACT_BUTTONS, ControlMsg, InjectScrollEventMsg, InjectTouchEventMsg, PointerId,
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
    # Only replaceable moves are encoded lazily. Every other packet already
    # has its final bytes, including any display epoch or multi-touch header.
    value: bytes | InjectTouchEventMsg
    size: int
    queued_at: float
    epoch: bytes = b""

    def pack(self) -> bytes:
        if isinstance(self.value, bytes):
            return self.value
        return self.value.pack() + self.epoch

    def replace_sample(self, sample: InjectTouchEventMsg) -> bool:
        # Retain the first timestamp for queue age measurements. All samples
        # have the same wire size and a display change clears the whole queue.
        if isinstance(self.value, bytes) or not self.value.same_stream(sample):
            return False
        self.value = sample
        return True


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
        self._connected = False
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
        self.confirm_touch_end = False
        self._pending_touch_ends = 0
        self._sequence = 0
        self._replies: dict[int, tuple[int, asyncio.Task[None], Callable[[bool], None]]] = {}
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
        return self._connected and self._mapping_available

    @property
    def has_touches(self) -> bool:
        return bool(self._touch_ids or self._pending_touch_ends)

    def is_only_touch(self, pointer_id: int) -> bool:
        return len(self._touch_ids) == 1 and pointer_id in self._touch_ids

    def activate(self):
        self._connected = True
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
            self._connected = False
            self._mapping_available = False
            self._touch_ids.clear()
            self._cancel_barriers()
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
            batch: list[bytes] = []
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
        self._connected = False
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
            if timer is not asyncio.current_task():
                timer.cancel()
            try:
                callback(ok)
            except Exception:
                logger.exception("Control reply callback failed")

    async def _expire_reply(self, sequence: int):
        # Resume alongside the stream reader after a slow GTK frame. A direct
        # timer callback can fire before the reader processes a buffered reply.
        await asyncio.sleep(REPLY_TIMEOUT)
        self._complete_reply(sequence, False)

    def _request(self, kind: int, callback: Callable[[bool], None]) -> bool:
        loop = asyncio.get_running_loop()
        self._sequence += 1
        sequence = self._sequence
        payload = struct.pack(">BQ", kind, sequence)
        if not self._enqueue(PendingControl(payload, len(payload), loop.time())):
            return False
        timer = loop.create_task(self._expire_reply(sequence))
        self._replies[sequence] = (kind, timer, callback)
        return True

    def _cancel_barriers(self):
        self._pending_touch_ends = 0
        for sequence, (kind, timer, _) in tuple(self._replies.items()):
            if kind == BARRIER:
                timer.cancel()
                del self._replies[sequence]

    def reset_input(self):
        self._clear_queue()
        self._touch_ids.clear()
        self._cancel_barriers()
        if not self._connected:
            return
        result = asyncio.get_running_loop().create_future()
        self._last_reset = result

        def completed(ok: bool):
            result.set_result(ok)
            if self._last_reset is not result or not self._connected:
                return
            if not ok:
                self._abort("Android input reset failed")
            elif self.confirm_touch_end and not self.has_touches:
                self.event_bus.emit(Event(EventType.CONTROL_TOUCH_IDLE, self, None))

        if not self._request(RESET_INPUT, completed):
            completed(False)

    async def wait_reset(self):
        if self._last_reset is not None:
            await asyncio.shield(self._last_reset)

    def _abort(self, reason: str):
        self.disconnect_reason = reason
        self._connected = False
        self._clear_queue()
        if self.writer is not None:
            self.writer.transport.abort()

    def _compact(self):
        compacted: deque[PendingControl] = deque()
        for item in self.queue:
            if (
                isinstance(item.value, InjectTouchEventMsg)
                and compacted
                and compacted[-1].replace_sample(item.value)
            ):
                # Both samples were charged on enqueue. Drop one full packet
                # from the byte count even though their sizes are identical.
                self.queued_bytes -= item.size
                self.merged += 1
            else:
                compacted.append(item)
        self.queue = compacted

    def _enqueue_sample(self, msg: InjectTouchEventMsg, now: float):
        # Compare stream identity only when the queue is under pressure.
        # Reuse the tail slot so superseded moves never need to be encoded.
        if self.queue:
            overloaded = (
                len(self.queue) >= SOFT_QUEUE_ITEMS
                or now - self.queue[0].queued_at >= SAMPLE_AGE_LIMIT
            )
            if overloaded and self.queue[-1].replace_sample(msg):
                self.merged += 1
                return
        epoch = self._display_epoch
        self._enqueue(PendingControl(msg, msg.WIRE.size + len(epoch), now, epoch))

    def _enqueue(self, item: PendingControl) -> bool:
        if len(self.queue) >= MAX_QUEUE_ITEMS or self.queued_bytes + item.size > MAX_QUEUE_BYTES:
            self._compact()
            if len(self.queue) >= MAX_QUEUE_ITEMS or self.queued_bytes + item.size > MAX_QUEUE_BYTES:
                self._abort("control queue overflow")
                return False

        self.queue.append(item)
        self.queued_bytes += item.size
        if len(self.queue) > self.peak_items:
            self.peak_items = len(self.queue)
        if len(self.queue) == 1:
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

    def _touch_end_confirmed(self):
        self._pending_touch_ends -= 1
        if not self.has_touches:
            self.event_bus.emit(Event(EventType.CONTROL_TOUCH_IDLE, self, None))

    def send_msg(self, event: Event[ControlMsg]):
        if not self.input_available():
            return
        msg = event.data
        epoch = self._display_epoch
        now = asyncio.get_running_loop().time()
        last_up = False
        if isinstance(msg, InjectTouchEventMsg):
            touching = bool(self._touch_ids)
            if not self._admit_touch(msg):
                return
            if event.replaceable and msg.action in (Motion.MOVE, Motion.HOVER_MOVE):
                self._enqueue_sample(msg, now)
                return
            last_up = touching and not self._touch_ids
            data = msg.pack() + epoch
        elif isinstance(msg, TouchDownGroup):
            ids = {touch.pointer_id for touch in msg.touches}
            if ids & self._touch_ids or len(self._touch_ids) + len(ids) > MAX_CONTACTS:
                return
            self._touch_ids.update(ids)
            data = msg.pack(epoch)
        elif isinstance(msg, TouchMoveFrame):
            if any(touch.pointer_id not in self._touch_ids for touch in msg.touches):
                return
            data = msg.pack(epoch)
        elif isinstance(msg, InjectScrollEventMsg):
            data = msg.pack() + epoch
        else:
            data = msg.pack()
        if self._enqueue(PendingControl(data, len(data), now)) and last_up and self.confirm_touch_end:
            # Wayland can deliver hover before the queued UP reaches Android.
            # Only the return to native input waits for this acknowledgement.
            if self.schedule_after_barrier(self._touch_end_confirmed):
                self._pending_touch_ends += 1

    def _admit_touch(self, msg: InjectTouchEventMsg) -> bool:
        id = msg.pointer_id
        if id == PointerId.MOUSE:
            contacts = msg.buttons & MOUSE_CONTACT_BUTTONS
            if id not in self._touch_ids and (
                msg.action != Motion.DOWN or contacts != AMotionEventButtons.PRIMARY
            ):
                return True
            if msg.action == Motion.UP and contacts:
                return True
        if msg.action == Motion.CANCEL:
            self._touch_ids.clear()
        elif msg.action == Motion.DOWN and id not in self._touch_ids:
            if len(self._touch_ids) >= MAX_CONTACTS:
                return False
            self._touch_ids.add(id)
        elif id not in self._touch_ids:
            return False
        elif msg.action == Motion.UP:
            self._touch_ids.discard(id)
        return True
