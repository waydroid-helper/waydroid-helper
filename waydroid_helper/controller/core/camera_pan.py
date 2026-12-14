#!/usr/bin/env python3
"""Geometry and contact state machine for touch-based camera panning.

Shared by mouse Aim and gamepad RightStick look mode so both conserve
displacement across boundary resets, deduplicate at Android device-pixel
granularity, and separate host input ownership from Android touch contact
lifetimes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Callable
from waydroid_helper.util.numeric import clamp


DEFAULT_BATCH_INTERVAL_S = 0.008  # 8 ms (~125 Hz)
MAX_BACKLOG_SPAN_FACTOR = 1.5
EPSILON = 1e-6


class CameraPanState(Enum):
    """Lifecycle states for a touch-based camera panning session."""

    OFF = "off"
    ARMED = "armed"
    CONTACT = "contact"
    RESET_WAIT = "reset_wait"
    SUSPENDED = "suspended"


@dataclass(frozen=True, slots=True)
class PanBounds:
    """Valid Android device-pixel travel box and start anchor."""

    min_x: float
    min_y: float
    max_x: float
    max_y: float
    anchor_x: float
    anchor_y: float
    device_width: int
    device_height: int
    scale_x: float
    scale_y: float

    @property
    def span_x(self) -> float:
        return max(0.0, self.max_x - self.min_x)

    @property
    def span_y(self) -> float:
        return max(0.0, self.max_y - self.min_y)

    @classmethod
    def from_host_rect(
        cls,
        rect_x: float,
        rect_y: float,
        rect_w: float,
        rect_h: float,
        anchor_ratio_x: float,
        anchor_ratio_y: float,
        host_size: tuple[int, int],
        device_size: tuple[int, int],
    ) -> "PanBounds | None":
        """Map a host-space widget rect and anchor ratio into valid device pixels."""
        host_w, host_h = host_size
        if host_w <= 0 or host_h <= 0 or rect_w <= 0 or rect_h <= 0:
            return None

        dev_w, dev_h = device_size
        if dev_w <= 0 or dev_h <= 0:
            dev_w, dev_h = host_w, host_h

        # Intersect the user-drawn box with the host mapping surface so contacts
        # never start or travel outside the actual Android content area.
        left = max(0.0, float(rect_x))
        top = max(0.0, float(rect_y))
        right = min(float(host_w), float(rect_x + rect_w))
        bottom = min(float(host_h), float(rect_y + rect_h))
        if right <= left or bottom <= top:
            return None

        scale_x = dev_w / host_w
        scale_y = dev_h / host_h

        max_dev_x = float(dev_w - 1)
        max_dev_y = float(dev_h - 1)

        min_x = clamp(left * scale_x, 0.0, max_dev_x)
        min_y = clamp(top * scale_y, 0.0, max_dev_y)
        # Valid integer device pixel coordinates are [0, dev_w - 1] and [0, dev_h - 1].
        max_x = clamp(right * scale_x, 0.0, max_dev_x)
        max_y = clamp(bottom * scale_y, 0.0, max_dev_y)
        if max_x < min_x or max_y < min_y:
            return None

        ratio_x = clamp(float(anchor_ratio_x), 0.0, 1.0)
        ratio_y = clamp(float(anchor_ratio_y), 0.0, 1.0)
        raw_anchor_x = (rect_x + rect_w * ratio_x) * scale_x
        raw_anchor_y = (rect_y + rect_h * ratio_y) * scale_y
        anchor_x = clamp(raw_anchor_x, min_x, max_x)
        anchor_y = clamp(raw_anchor_y, min_y, max_y)

        return cls(
            min_x=min_x,
            min_y=min_y,
            max_x=max_x,
            max_y=max_y,
            anchor_x=anchor_x,
            anchor_y=anchor_y,
            device_width=dev_w,
            device_height=dev_h,
            scale_x=scale_x,
            scale_y=scale_y,
        )

    def scale_delta(self, host_dx: float, host_dy: float) -> tuple[float, float]:
        return host_dx * self.scale_x, host_dy * self.scale_y

    def quantize(self, x: float, y: float) -> tuple[int, int]:
        px = clamp(round(x), 0, self.device_width - 1)
        py = clamp(round(y), 0, self.device_height - 1)
        return px, py


@dataclass(frozen=True, slots=True)
class ClippedMove:
    """Result of advancing a contact inside PanBounds."""

    x: float
    y: float
    rem_x: float
    rem_y: float
    crossed: bool


def clip_segment_to_bounds(
    x: float,
    y: float,
    dx: float,
    dy: float,
    bounds: PanBounds,
) -> ClippedMove:
    """Advance (x, y) along (dx, dy) until first boundary intersection.

    Guarantees exact conservation: (hit_x - x) + rem_x == dx and
    (hit_y - y) + rem_y == dy. If the destination lies inside bounds (including
    moving back inward or sliding along an edge), ``crossed`` is False.
    """
    end_x = x + dx
    end_y = y + dy

    if (
        bounds.min_x <= end_x <= bounds.max_x
        and bounds.min_y <= end_y <= bounds.max_y
    ):
        return ClippedMove(end_x, end_y, 0.0, 0.0, False)

    t = 1.0
    if dx > 0.0 and end_x > bounds.max_x:
        t = min(t, max(0.0, (bounds.max_x - x) / dx))
    elif dx < 0.0 and end_x < bounds.min_x:
        t = min(t, max(0.0, (bounds.min_x - x) / dx))

    if dy > 0.0 and end_y > bounds.max_y:
        t = min(t, max(0.0, (bounds.max_y - y) / dy))
    elif dy < 0.0 and end_y < bounds.min_y:
        t = min(t, max(0.0, (bounds.min_y - y) / dy))

    t = clamp(t, 0.0, 1.0)
    hit_x = clamp(x + dx * t, bounds.min_x, bounds.max_x)
    hit_y = clamp(y + dy * t, bounds.min_y, bounds.max_y)
    rem_x = dx - (hit_x - x)
    rem_y = dy - (hit_y - y)

    # Guard against tiny floating-point dust right on the boundary.
    if abs(rem_x) <= EPSILON:
        rem_x = 0.0
    if abs(rem_y) <= EPSILON:
        rem_y = 0.0

    crossed = rem_x != 0.0 or rem_y != 0.0
    return ClippedMove(hit_x, hit_y, rem_x, rem_y, crossed)


@dataclass(frozen=True, slots=True)
class FlushResult:
    """Scheduling guidance returned by ``CameraPanSession.flush()``."""

    needs_followup: bool = False
    followup_delay_s: float | None = None


class CameraPanSession:
    """Pure state machine coordinating virtual camera touch contacts.

    The host adapter supplies callbacks:
      - ``emit_down(px, py, dev_w, dev_h) -> bool``
      - ``emit_move(px, py, dev_w, dev_h) -> bool``
      - ``emit_up(px, py, dev_w, dev_h) -> None``
      - ``release_local_pointer() -> None`` (optional; releases local pointer slot
        without sending an Android UP when the control socket is already gone)
      - ``on_reset_up_sent(generation) -> bool`` (optional; registers a transport
        flush hook that later calls ``notify_up_flushed(generation, now)``).

    All timestamps are monotonic seconds supplied by the caller so the state
    machine is deterministic and easy to unit test.
    """

    def __init__(
        self,
        *,
        emit_down: Callable[[int, int, int, int], bool],
        emit_move: Callable[[int, int, int, int], bool],
        emit_up: Callable[[int, int, int, int], None],
        release_local_pointer: Callable[[], None] | None = None,
        on_reset_up_sent: Callable[[int], bool] | None = None,
        batch_interval_s: float = DEFAULT_BATCH_INTERVAL_S,
        reset_delay_ms: float = 0.0,
        recenter: bool = True,
    ) -> None:
        self._emit_down = emit_down
        self._emit_move = emit_move
        self._emit_up = emit_up
        self._release_local_pointer = release_local_pointer
        self._on_reset_up_sent = on_reset_up_sent
        self.batch_interval_s = max(0.001, float(batch_interval_s))
        self.reset_delay_ms = max(0.0, float(reset_delay_ms))
        self.recenter = bool(recenter)

        self._state: CameraPanState = CameraPanState.OFF
        self._bounds: PanBounds | None = None
        self._current_pos: tuple[float, float] | None = None
        self._last_sent_px: tuple[int, int] | None = None
        self._pending_dx: float = 0.0
        self._pending_dy: float = 0.0

        self._reset_generation: int = 0
        self._reset_up_flushed: bool = False
        self._reset_ready_at: float | None = None
        self._move_ready_at: float | None = None

    @property
    def state(self) -> CameraPanState:
        return self._state

    @property
    def has_contact(self) -> bool:
        return self._state == CameraPanState.CONTACT

    @property
    def current_pos(self) -> tuple[float, float] | None:
        return self._current_pos

    @property
    def last_sent_px(self) -> tuple[int, int] | None:
        return self._last_sent_px

    @property
    def pending_delta(self) -> tuple[float, float]:
        return self._pending_dx, self._pending_dy

    def set_reset_delay_ms(self, delay_ms: float) -> None:
        self.reset_delay_ms = max(0.0, float(delay_ms))

    def set_recenter(self, enabled: bool) -> None:
        self.recenter = bool(enabled)

    def arm(self) -> None:
        """Enter ARMED state ready to accept relative camera deltas."""
        self._invalidate_reset_wait()
        self._clear_pending()
        self._current_pos = None
        self._last_sent_px = None
        self._state = CameraPanState.ARMED

    def suspend(self) -> None:
        """Temporarily lift any active contact and hand pointer ownership away."""
        if self._state == CameraPanState.OFF:
            return
        self._invalidate_reset_wait()
        self._clear_pending()
        self._release_contact(send_up=True)
        self._state = CameraPanState.SUSPENDED

    def resume(self) -> None:
        """Return from SUSPENDED to ARMED without touching down prematurely."""
        if self._state != CameraPanState.SUSPENDED:
            return
        self._invalidate_reset_wait()
        self._clear_pending()
        self._current_pos = None
        self._last_sent_px = None
        self._state = CameraPanState.ARMED

    def stop(self, *, send_up: bool = True) -> None:
        """End the panning session cleanly and clear all transient state."""
        self._invalidate_reset_wait()
        self._clear_pending()
        self._release_contact(send_up=send_up)
        self._bounds = None
        self._state = CameraPanState.OFF

    def release_if_idle(self) -> bool:
        """Lift an active contact back to ARMED when no motion is pending."""
        if self._state != CameraPanState.CONTACT or self._has_pending_motion():
            return False
        self._invalidate_reset_wait()
        self._release_contact(send_up=True)
        self._state = CameraPanState.ARMED
        return True

    def on_disconnect(self) -> None:
        """Drop guest contact state without emitting UP over a dead socket."""
        if self._state == CameraPanState.OFF:
            return
        self._invalidate_reset_wait()
        self._clear_pending()
        self._release_contact(send_up=False)
        if self._state in (CameraPanState.CONTACT, CameraPanState.RESET_WAIT):
            self._state = CameraPanState.ARMED

    def on_geometry_changed(self) -> None:
        """Finish any contact tied to stale display dimensions and re-arm."""
        if self._state in (CameraPanState.OFF, CameraPanState.SUSPENDED):
            self._bounds = None
            return
        self._invalidate_reset_wait()
        self._clear_pending()
        self._release_contact(send_up=True)
        self._bounds = None
        self._state = CameraPanState.ARMED

    def add_delta(self, dev_dx: float, dev_dy: float, bounds: PanBounds | None) -> bool:
        """Accumulate a device-pixel delta. Returns True if active and accepted."""
        if self._state not in (
            CameraPanState.ARMED,
            CameraPanState.CONTACT,
            CameraPanState.RESET_WAIT,
        ):
            return False
        if bounds is None:
            return False
        if not (math.isfinite(dev_dx) and math.isfinite(dev_dy)):
            return False

        self._bounds = bounds
        self._pending_dx += dev_dx
        self._pending_dy += dev_dy
        self._cap_pending_backlog(bounds)
        return True

    def notify_up_flushed(self, generation: int, now: float) -> float | None:
        """Called once the transport writer has flushed the reset UP packet.

        Returns the remaining delay in seconds until the session should be
        flushed again, or ``None`` if this notification is stale.
        """
        if (
            self._state != CameraPanState.RESET_WAIT
            or generation != self._reset_generation
            or self._reset_up_flushed
        ):
            return None

        self._reset_up_flushed = True
        delay_s = self.reset_delay_ms / 1000.0
        self._reset_ready_at = now + delay_s
        return delay_s

    def flush(self, now: float, bounds: PanBounds | None = None) -> FlushResult:
        """Advance contact state and emit touch events for accumulated motion."""
        if bounds is not None:
            self._bounds = bounds

        if self._state in (CameraPanState.OFF, CameraPanState.SUSPENDED):
            return FlushResult()

        active_bounds = self._bounds
        if active_bounds is None:
            return FlushResult()

        if self._state == CameraPanState.RESET_WAIT:
            return self._flush_reset_wait(now, active_bounds)

        if not self._has_pending_motion():
            return FlushResult()

        if self._state == CameraPanState.ARMED:
            if not self._press_down_at_anchor(active_bounds):
                return FlushResult()
            # Initial start from ARMED applies motion right away for zero
            # startup latency.
            return self._advance_contact(now, active_bounds, allow_immediate_recenter=True)

        if self._state == CameraPanState.CONTACT:
            return self._advance_contact(now, active_bounds, allow_immediate_recenter=True)

        return FlushResult()

    def _flush_reset_wait(self, now: float, bounds: PanBounds) -> FlushResult:
        if not self._reset_up_flushed or self._reset_ready_at is None:
            # Waiting for the writer flush callback to anchor the delay clock.
            return FlushResult()

        remaining = self._reset_ready_at - now
        if remaining > EPSILON:
            return FlushResult(needs_followup=True, followup_delay_s=remaining)

        self._invalidate_reset_wait()

        # If the user stopped moving or reversed back to zero net motion during
        # the wait, stay ARMED instead of putting down an unnecessary finger.
        if not self._has_pending_motion():
            self._state = CameraPanState.ARMED
            return FlushResult()

        if not self._press_down_at_anchor(bounds):
            self._state = CameraPanState.ARMED
            return FlushResult()

        # When a reset delay was requested (e.g. Unity games that drop or
        # zero-delta a MOVE arriving on the same frame as DOWN), hold the first
        # MOVE until batch_interval_s has elapsed even if an external periodic
        # tick calls flush() earlier.
        if self.reset_delay_ms > 0.0:
            self._move_ready_at = now + self.batch_interval_s
            return FlushResult(
                needs_followup=True,
                followup_delay_s=self.batch_interval_s,
            )

        return self._advance_contact(now, bounds, allow_immediate_recenter=False)

    def _advance_contact(
        self,
        now: float,
        bounds: PanBounds,
        *,
        allow_immediate_recenter: bool,
    ) -> FlushResult:
        assert self._current_pos is not None

        if self._move_ready_at is not None:
            wait_s = self._move_ready_at - now
            if wait_s > EPSILON:
                return FlushResult(needs_followup=True, followup_delay_s=wait_s)
            self._move_ready_at = None

        dx = self._pending_dx
        dy = self._pending_dy
        self._pending_dx = 0.0
        self._pending_dy = 0.0

        cur_x, cur_y = self._current_pos
        if not self.recenter:
            # Without edge recentering, clamp each axis independently so pushing
            # diagonally against one wall still lets the free axis pan.
            clamped_x = clamp(cur_x + dx, bounds.min_x, bounds.max_x)
            clamped_y = clamp(cur_y + dy, bounds.min_y, bounds.max_y)
            self._current_pos = (clamped_x, clamped_y)
            self._emit_move_if_changed(clamped_x, clamped_y, bounds)
            return FlushResult()

        clipped = clip_segment_to_bounds(cur_x, cur_y, dx, dy, bounds)

        # Always move to the clipped position (either destination or exact edge).
        self._current_pos = (clipped.x, clipped.y)
        self._emit_move_if_changed(clipped.x, clipped.y, bounds)

        if not clipped.crossed:
            return FlushResult()

        rem_x, rem_y = self._strip_zero_runway_remainder(
            clipped.rem_x, clipped.rem_y, bounds
        )
        if abs(rem_x) <= EPSILON and abs(rem_y) <= EPSILON:
            # Anchor itself sits on the same blocking wall, so resetting would
            # make zero forward progress. Keep the current contact at the edge.
            return FlushResult()

        # Keep exact remainder for the next contact.
        self._pending_dx = rem_x
        self._pending_dy = rem_y
        self._cap_pending_backlog(bounds)

        if self.reset_delay_ms <= 0.0:
            # Zero-delay mode: finish this contact and immediately start a fresh
            # one at the anchor, capped to one reset per flush so huge synthetic
            # flicks cannot spin in an unbounded synchronous loop.
            self._release_contact(send_up=True)
            if not allow_immediate_recenter:
                self._state = CameraPanState.ARMED
                return FlushResult(
                    needs_followup=self._has_pending_motion(),
                    followup_delay_s=self.batch_interval_s,
                )
            if not self._press_down_at_anchor(bounds):
                self._state = CameraPanState.ARMED
                return FlushResult()
            if self._has_pending_motion():
                return self._advance_contact(
                    now, bounds, allow_immediate_recenter=False
                )
            return FlushResult()

        # Non-zero delay mode: emit UP at the exact last-sent boundary pixel,
        # enter RESET_WAIT, and anchor the delay to when the writer flushes UP.
        self._release_contact(send_up=True)
        self._state = CameraPanState.RESET_WAIT
        self._reset_generation += 1
        generation = self._reset_generation
        self._reset_up_flushed = False
        self._reset_ready_at = None

        if self._on_reset_up_sent is not None and self._on_reset_up_sent(generation):
            return FlushResult()

        # No transport flush hook (or disconnected / unit test): anchor now.
        delay_s = self.notify_up_flushed(generation, now)
        return FlushResult(needs_followup=True, followup_delay_s=delay_s)

    def _press_down_at_anchor(self, bounds: PanBounds) -> bool:
        px, py = bounds.quantize(bounds.anchor_x, bounds.anchor_y)
        if not self._emit_down(px, py, bounds.device_width, bounds.device_height):
            self._current_pos = None
            self._last_sent_px = None
            return False

        self._current_pos = (bounds.anchor_x, bounds.anchor_y)
        self._last_sent_px = (px, py)
        self._state = CameraPanState.CONTACT
        return True

    def _emit_move_if_changed(self, x: float, y: float, bounds: PanBounds) -> bool:
        px, py = bounds.quantize(x, y)
        if self._last_sent_px == (px, py):
            return False
        if self._emit_move(px, py, bounds.device_width, bounds.device_height):
            self._last_sent_px = (px, py)
            return True
        return False

    def _release_contact(self, *, send_up: bool) -> None:
        if self._state == CameraPanState.CONTACT and self._last_sent_px is not None:
            if send_up and self._bounds is not None:
                px, py = self._last_sent_px
                self._emit_up(
                    px, py, self._bounds.device_width, self._bounds.device_height
                )
            elif self._release_local_pointer is not None:
                self._release_local_pointer()
        self._current_pos = None
        self._last_sent_px = None

    def _invalidate_reset_wait(self) -> None:
        self._reset_generation += 1
        self._reset_up_flushed = False
        self._reset_ready_at = None
        self._move_ready_at = None

    def _clear_pending(self) -> None:
        self._pending_dx = 0.0
        self._pending_dy = 0.0

    def _has_pending_motion(self) -> bool:
        return abs(self._pending_dx) > EPSILON or abs(self._pending_dy) > EPSILON

    @staticmethod
    def _strip_zero_runway_remainder(
        rem_x: float, rem_y: float, bounds: PanBounds
    ) -> tuple[float, float]:
        if rem_x > 0.0 and bounds.max_x - bounds.anchor_x <= EPSILON:
            rem_x = 0.0
        elif rem_x < 0.0 and bounds.anchor_x - bounds.min_x <= EPSILON:
            rem_x = 0.0
        if rem_y > 0.0 and bounds.max_y - bounds.anchor_y <= EPSILON:
            rem_y = 0.0
        elif rem_y < 0.0 and bounds.anchor_y - bounds.min_y <= EPSILON:
            rem_y = 0.0
        return rem_x, rem_y

    def _cap_pending_backlog(self, bounds: PanBounds) -> None:
        """Bound queued displacement so extreme flicks or stalls never replay endlessly."""
        max_dx = max(16.0, bounds.span_x * MAX_BACKLOG_SPAN_FACTOR)
        max_dy = max(16.0, bounds.span_y * MAX_BACKLOG_SPAN_FACTOR)
        if self._pending_dx > max_dx:
            self._pending_dx = max_dx
        elif self._pending_dx < -max_dx:
            self._pending_dx = -max_dx
        if self._pending_dy > max_dy:
            self._pending_dy = max_dy
        elif self._pending_dy < -max_dy:
            self._pending_dy = -max_dy
