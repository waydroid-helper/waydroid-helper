#!/usr/bin/env python3
"""
控制消息模块
"""
import struct
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import IntEnum

from waydroid_helper.controller.android import (AKeyCode, AKeyEventAction,
                                                AMetaState, AMotionEventAction,
                                                AMotionEventButtons)

# Android reports back/forward in the button state without starting a drag.
MOUSE_CONTACT_BUTTONS = (
    AMotionEventButtons.PRIMARY | AMotionEventButtons.SECONDARY | AMotionEventButtons.TERTIARY
)


def scale_coordinates(
    client_x: int,
    client_y: int,
    client_w: int,
    client_h: int,
    device_resolution: tuple[int, int],
) -> tuple[int, int, int, int]:
    """Scale client-space coordinates using the message's explicit resolution."""
    device_w, device_h = device_resolution
    # Aim, camera pan and pinch already supply device-space coordinates.
    if device_w == client_w and device_h == client_h and client_w > 0 and client_h > 0:
        return client_x, client_y, device_w, device_h
    if device_w <= 0 or device_h <= 0:
        device_w, device_h = client_w, client_h

    # 使用整数除法优化
    scaled_x = (client_x * device_w) // client_w if client_w != 0 else 0
    scaled_y = (client_y * device_h) // client_h if client_h != 0 else 0

    return scaled_x, scaled_y, device_w, device_h


class PointerId(IntEnum):
    """Reserved pointer identifiers from the upstream scrcpy control protocol."""

    MOUSE = 2**64 - 1
    GENERIC_FINGER = 2**64 - 2
    VIRTUAL_FINGER = 2**64 - 3


class ControlMsgType(IntEnum):
    INJECT_KEYCODE = 0
    INJECT_TEXT = 1
    INJECT_TOUCH_EVENT = 2
    INJECT_SCROLL_EVENT = 3
    BACK_OR_SCREEN_ON = 4
    EXPAND_NOTIFICATION_PANEL = 5
    EXPAND_SETTINGS_PANEL = 6
    COLLAPSE_PANELS = 7
    GET_CLIPBOARD = 8
    SET_CLIPBOARD = 9
    SET_DISPLAY_POWER = 10
    SET_SCREEN_POWER_MODE = SET_DISPLAY_POWER
    ROTATE_DEVICE = 11
    UHID_CREATE = 12
    UHID_INPUT = 13
    UHID_DESTROY = 14
    OPEN_HARD_KEYBOARD_SETTINGS = 15
    START_APP = 16
    RESET_VIDEO = 17


def to_fixed_point_u16(pressure: float) -> int:
    """Most mapped contacts use full pressure until the final release."""
    if pressure >= 1.0:
        return 0xFFFF
    if pressure <= 0.0:
        return 0
    return int(pressure * 0xFFFF)


def to_fixed_point_i16(f: float) -> int:
    """Saturate scroll axes at the signed 16-bit limits."""
    if f >= 1.0:
        return 0x7FFF
    if f <= -1.0:
        return -0x8000
    return int(f * 0x8000)


@dataclass
class ControlMsg(ABC):
    @property
    @abstractmethod
    def msg_type(self) -> int:
        raise NotImplementedError

    @abstractmethod
    def pack(self) -> bytes:
        raise NotImplementedError


@dataclass
class InjectKeycodeMsg(ControlMsg):
    action: AKeyEventAction
    keycode: AKeyCode
    repeat: int
    metastate: AMetaState|int

    @property
    def msg_type(self) -> ControlMsgType:
        return ControlMsgType.INJECT_KEYCODE

    def pack(self) -> bytes:
        """优化版本：移除异常处理以提高性能"""
        return struct.pack(
            ">BBIII",
            self.msg_type,
            self.action,
            self.keycode,
            self.repeat,
            self.metastate,
        )


@dataclass
class InjectTextMsg(ControlMsg):
    text: str

    @property
    def msg_type(self) -> ControlMsgType:
        return ControlMsgType.INJECT_TEXT

    def pack(self) -> bytes:
        """优化版本：移除异常处理，使用更高效的字节拼接"""
        text_bytes = self.text.encode('utf-8')
        return struct.pack(">BI", self.msg_type, len(text_bytes)) + text_bytes


@dataclass
class InjectTouchEventMsg(ControlMsg):
    WIRE = struct.Struct(">BBQiiHHHII")

    action: AMotionEventAction
    pointer_id: int
    position: tuple[int, int, int, int] # x, y, screen_width, screen_height
    device_resolution: tuple[int, int]
    pressure: float
    action_button: AMotionEventButtons | int
    buttons: AMotionEventButtons | int

    def same_stream(self, other: "InjectTouchEventMsg") -> bool:
        """Only adjacent samples in the same coordinate space may coalesce."""
        return (
            self.pointer_id == other.pointer_id
            and self.action == other.action
            and self.buttons == other.buttons
            and self.action_button == other.action_button
            and self.position[2] == other.position[2]
            and self.position[3] == other.position[3]
            and self.device_resolution == other.device_resolution
        )

    @property
    def msg_type(self) -> ControlMsgType:
        return ControlMsgType.INJECT_TOUCH_EVENT
        
    def pack(self) -> bytes:
        """优化版本：使用共享的坐标缩放函数和预计算的压力值"""
        client_x, client_y, client_w, client_h = self.position
        scaled_x, scaled_y, device_w, device_h = scale_coordinates(
            client_x,
            client_y,
            client_w,
            client_h,
            self.device_resolution,
        )

        # 预计算压力值以避免重复调用
        pressure_fixed = to_fixed_point_u16(self.pressure)

        return self.WIRE.pack(
            self.msg_type,
            self.action,
            self.pointer_id,
            scaled_x,
            scaled_y,
            device_w,
            device_h,
            pressure_fixed,
            self.action_button,
            self.buttons,
        )


@dataclass
class InjectScrollEventMsg(ControlMsg):
    position: tuple[int, int, int, int] # x, y, screen_width, screen_height
    device_resolution: tuple[int, int]
    hscroll: float
    vscroll: float
    buttons: AMotionEventButtons | int

    @property
    def msg_type(self) -> ControlMsgType:
        return ControlMsgType.INJECT_SCROLL_EVENT

    def pack(self) -> bytes:
        """优化版本：使用共享的坐标缩放函数和预计算的滚动值"""
        client_x, client_y, client_w, client_h = self.position
        scaled_x, scaled_y, device_w, device_h = scale_coordinates(
            client_x,
            client_y,
            client_w,
            client_h,
            self.device_resolution,
        )

        hscroll_fixed = to_fixed_point_i16(self.hscroll)
        vscroll_fixed = to_fixed_point_i16(self.vscroll)

        return struct.pack(
            ">BIIHHhhI",
            self.msg_type,
            scaled_x,
            scaled_y,
            device_w,
            device_h,
            hscroll_fixed,
            vscroll_fixed,
            self.buttons,
        )


@dataclass
class TouchMoveFrame(ControlMsg):
    touches: tuple[InjectTouchEventMsg, ...]

    @property
    def msg_type(self) -> int:
        return 0x82

    def pack(self, epoch: bytes = b"") -> bytes:
        payload = bytearray((self.msg_type,))
        payload.extend(epoch)
        payload.append(len(self.touches))
        for touch in self.touches:
            x, y, _, _ = scale_coordinates(*touch.position, touch.device_resolution)
            payload.extend(struct.pack(
                ">QiiH", touch.pointer_id, x, y, to_fixed_point_u16(touch.pressure)
            ))
        return bytes(payload)


@dataclass
class TouchDownGroup(ControlMsg):
    """Reserve and send the two downs of a single pinch together."""

    touches: tuple[InjectTouchEventMsg, InjectTouchEventMsg]

    @property
    def msg_type(self) -> ControlMsgType:
        return ControlMsgType.INJECT_TOUCH_EVENT

    def pack(self, epoch: bytes = b"") -> bytes:
        return b"".join(touch.pack() + epoch for touch in self.touches)
