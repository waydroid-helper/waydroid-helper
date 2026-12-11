#!/usr/bin/env python3
"""
控制消息模块
"""
import struct
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import IntEnum
from typing import ClassVar

from waydroid_helper.controller.android import (AKeyCode, AKeyEventAction,
                                                AMetaState, AMotionEventAction,
                                                AMotionEventButtons)


def scale_coordinates(
    client_x: int,
    client_y: int,
    client_w: int,
    client_h: int,
    device_resolution: tuple[int, int],
) -> tuple[int, int, int, int]:
    """Scale client-space coordinates using the message's explicit resolution."""
    device_w, device_h = device_resolution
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

def to_fixed_point_u16(f_val: float) -> int:
    """优化版本：将浮点数转换为 Q16 格式的定点数，移除分支预测"""
    # 使用 max/min 进行 clamp，比 if 语句更高效
    clamped = max(0.0, min(1.0, f_val))
    return int(clamped * 0xFFFF)

def to_fixed_point_i16(f: float) -> int:
    """优化版本：移除断言以提高性能，假设输入已经验证"""
    # 直接计算，假设输入在有效范围内
    i = int(f * 0x8000)  # 32768 = 2^15
    # 处理边界情况，避免溢出
    return min(0x7FFF, max(-0x8000, i))

@dataclass
class ControlMsg(ABC):
    wire_size: ClassVar[int | None] = None

    @property
    @abstractmethod
    def msg_type(self) -> int:
        raise NotImplementedError

    @abstractmethod
    def pack(self) -> bytes:
        raise NotImplementedError


@dataclass
class InjectKeycodeMsg(ControlMsg):
    wire_size = struct.calcsize(">BBIII")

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
    wire_size = struct.calcsize(">BBQiiHHHII")

    action: AMotionEventAction
    pointer_id: int
    position: tuple[int, int, int, int] # x, y, screen_width, screen_height
    device_resolution: tuple[int, int]
    pressure: float
    action_button: AMotionEventButtons | int
    buttons: AMotionEventButtons | int

    def sample_key(self) -> tuple | None:
        if self.action not in (
            AMotionEventAction.MOVE, AMotionEventAction.HOVER_MOVE
        ):
            return None
        return (
            self.pointer_id, self.action, self.buttons, self.action_button,
            self.position[2:], self.device_resolution,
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

        return struct.pack(
            ">BBQiiHHHII",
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
    wire_size = struct.calcsize(">BIIHHhhI")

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
    wire_size = 2 * InjectTouchEventMsg.wire_size

    @property
    def msg_type(self) -> ControlMsgType:
        return ControlMsgType.INJECT_TOUCH_EVENT

    def pack(self, epoch: bytes = b"") -> bytes:
        return b"".join(touch.pack() + epoch for touch in self.touches)
