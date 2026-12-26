"""Translate keyboard input to Android keycodes or text."""

from enum import Enum

from waydroid_helper.controller.android import AKeyCode, AKeyEventAction, AMetaState
from waydroid_helper.controller.core.control_msg import InjectKeycodeMsg, InjectTextMsg
from waydroid_helper.controller.core.event_bus import Event, EventType, EventBus


class KeyInjectMode(Enum):
    # 特殊按键, 空格, 字母作为 key event;数字和标点作为 text
    MIXED = 0
    # 特殊按键作为 key event;  空格, 字母, 数字和标点作为 text
    TEXT = 1
    # 所有的都作为 key event
    RAW = 2

    @classmethod
    def from_config_value(cls, value: str) -> "KeyInjectMode":
        for mode in cls:
            if mode.config_value == value:
                return mode
        return cls.MIXED

    @property
    def config_value(self) -> str:
        return self.name.lower()


class KeyboardInjector:
    # 所有模式都用
    special_keys: dict[str, AKeyCode] = {
        "Return": AKeyCode.AKEYCODE_ENTER,
        "KP_Enter": AKeyCode.AKEYCODE_NUMPAD_ENTER,
        "Escape": AKeyCode.AKEYCODE_ESCAPE,
        "BackSpace": AKeyCode.AKEYCODE_DEL,
        "Delete": AKeyCode.AKEYCODE_FORWARD_DEL,
        "Tab": AKeyCode.AKEYCODE_TAB,
        "ISO_Left_Tab": AKeyCode.AKEYCODE_TAB,
        "Page_Up": AKeyCode.AKEYCODE_PAGE_UP,
        "Home": AKeyCode.AKEYCODE_MOVE_HOME,
        "End": AKeyCode.AKEYCODE_MOVE_END,
        "Page_Down": AKeyCode.AKEYCODE_PAGE_DOWN,
        "Up": AKeyCode.AKEYCODE_DPAD_UP,
        "Down": AKeyCode.AKEYCODE_DPAD_DOWN,
        "Left": AKeyCode.AKEYCODE_DPAD_LEFT,
        "Right": AKeyCode.AKEYCODE_DPAD_RIGHT,
        "Control_L": AKeyCode.AKEYCODE_CTRL_LEFT,
        "Control_R": AKeyCode.AKEYCODE_CTRL_RIGHT,
        "Shift_L": AKeyCode.AKEYCODE_SHIFT_LEFT,
        "Shift_R": AKeyCode.AKEYCODE_SHIFT_RIGHT,
    }
    # 非 text 模式用
    alphaspace_keys: dict[str, AKeyCode] = {
        "A": AKeyCode.AKEYCODE_A,
        "B": AKeyCode.AKEYCODE_B,
        "C": AKeyCode.AKEYCODE_C,
        "D": AKeyCode.AKEYCODE_D,
        "E": AKeyCode.AKEYCODE_E,
        "F": AKeyCode.AKEYCODE_F,
        "G": AKeyCode.AKEYCODE_G,
        "H": AKeyCode.AKEYCODE_H,
        "I": AKeyCode.AKEYCODE_I,
        "J": AKeyCode.AKEYCODE_J,
        "K": AKeyCode.AKEYCODE_K,
        "L": AKeyCode.AKEYCODE_L,
        "M": AKeyCode.AKEYCODE_M,
        "N": AKeyCode.AKEYCODE_N,
        "O": AKeyCode.AKEYCODE_O,
        "P": AKeyCode.AKEYCODE_P,
        "Q": AKeyCode.AKEYCODE_Q,
        "R": AKeyCode.AKEYCODE_R,
        "S": AKeyCode.AKEYCODE_S,
        "T": AKeyCode.AKEYCODE_T,
        "U": AKeyCode.AKEYCODE_U,
        "V": AKeyCode.AKEYCODE_V,
        "W": AKeyCode.AKEYCODE_W,
        "X": AKeyCode.AKEYCODE_X,
        "Y": AKeyCode.AKEYCODE_Y,
        "Z": AKeyCode.AKEYCODE_Z,
        "space": AKeyCode.AKEYCODE_SPACE,
    }
    # raw 模式用
    numbers_punct_keys: dict[str, AKeyCode] = {
        "numbersign": AKeyCode.AKEYCODE_POUND,
        "percent": AKeyCode.AKEYCODE_PERIOD,
        "apostrophe": AKeyCode.AKEYCODE_APOSTROPHE,
        "asterisk": AKeyCode.AKEYCODE_STAR,
        "plus": AKeyCode.AKEYCODE_PLUS,
        "comma": AKeyCode.AKEYCODE_COMMA,
        "minus": AKeyCode.AKEYCODE_MINUS,
        "period": AKeyCode.AKEYCODE_PERIOD,
        "slash": AKeyCode.AKEYCODE_SLASH,
        "0": AKeyCode.AKEYCODE_0,
        "1": AKeyCode.AKEYCODE_1,
        "2": AKeyCode.AKEYCODE_2,
        "3": AKeyCode.AKEYCODE_3,
        "4": AKeyCode.AKEYCODE_4,
        "5": AKeyCode.AKEYCODE_5,
        "6": AKeyCode.AKEYCODE_6,
        "7": AKeyCode.AKEYCODE_7,
        "8": AKeyCode.AKEYCODE_8,
        "9": AKeyCode.AKEYCODE_9,
        "semicolon": AKeyCode.AKEYCODE_SEMICOLON,
        "equal": AKeyCode.AKEYCODE_EQUALS,
        "at": AKeyCode.AKEYCODE_AT,
        "bracketleft": AKeyCode.AKEYCODE_LEFT_BRACKET,
        "backslash": AKeyCode.AKEYCODE_BACKSLASH,
        "bracketright": AKeyCode.AKEYCODE_RIGHT_BRACKET,
        "grave": AKeyCode.AKEYCODE_GRAVE,
        "KP_0": AKeyCode.AKEYCODE_NUMPAD_0,
        "KP_1": AKeyCode.AKEYCODE_NUMPAD_1,
        "KP_2": AKeyCode.AKEYCODE_NUMPAD_2,
        "KP_3": AKeyCode.AKEYCODE_NUMPAD_3,
        "KP_4": AKeyCode.AKEYCODE_NUMPAD_4,
        "KP_5": AKeyCode.AKEYCODE_NUMPAD_5,
        "KP_6": AKeyCode.AKEYCODE_NUMPAD_6,
        "KP_7": AKeyCode.AKEYCODE_NUMPAD_7,
        "KP_8": AKeyCode.AKEYCODE_NUMPAD_8,
        "KP_9": AKeyCode.AKEYCODE_NUMPAD_9,
        "KP_Divide": AKeyCode.AKEYCODE_NUMPAD_DIVIDE,
        "KP_Multiply": AKeyCode.AKEYCODE_NUMPAD_MULTIPLY,
        "KP_Subtract": AKeyCode.AKEYCODE_NUMPAD_SUBTRACT,
        "KP_Decimal": AKeyCode.AKEYCODE_NUMPAD_DOT,
        "KP_Equal": AKeyCode.AKEYCODE_NUMPAD_EQUALS,
        "KP_Left": AKeyCode.AKEYCODE_NUMPAD_LEFT_PAREN,
        "KP_Right": AKeyCode.AKEYCODE_NUMPAD_RIGHT_PAREN,
    }

    def __init__(
        self,
        event_bus: EventBus,
        inject_mode: KeyInjectMode = KeyInjectMode.MIXED,
    ) -> None:
        self.event_bus = event_bus
        self._pressed: dict[object, tuple[AKeyCode | str, int]] = {}
        self.inject_mode = inject_mode

    def reset(self) -> None:
        self._pressed.clear()

    def _keycode(self, symbol: str | None, physical: str | None, meta: int) -> AKeyCode | None:
        if not symbol:
            return None
        if symbol in self.special_keys:
            return self.special_keys[symbol]
        if self.inject_mode == KeyInjectMode.TEXT and not meta & AMetaState.CTRL_ON:
            return None
        if meta & (AMetaState.ALT_ON | AMetaState.META_ON):
            return None
        name = symbol.upper() if len(symbol) == 1 else symbol
        if name in self.alphaspace_keys:
            return self.alphaspace_keys[name]
        if self.inject_mode == KeyInjectMode.RAW:
            return self.numbers_punct_keys.get(symbol) or self.numbers_punct_keys.get(physical or "")
        return None

    def press(
        self, source: object, symbol: str | None, physical: str | None, text: str | None, meta: int
    ) -> None:
        key: AKeyCode | str | None = self._keycode(symbol, physical, meta)
        if key is None:
            if not text or self.inject_mode == KeyInjectMode.RAW:
                return
            if self.inject_mode == KeyInjectMode.MIXED and (text.isalpha() or text == " "):
                return
            key = text
        self._down(source, key, 0, meta)

    def tap(self, key: AKeyCode) -> None:
        for action in (AKeyEventAction.DOWN, AKeyEventAction.UP):
            msg = InjectKeycodeMsg(action, key, 0, 0)
            self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg))

    def repeat(self, source: object, meta: int) -> None:
        if pressed := self._pressed.get(source):
            key, repeat = pressed
            self._down(source, key, repeat + 1, meta)

    def _down(self, source: object, key: AKeyCode | str, repeat: int, meta: int) -> None:
        self._pressed[source] = key, repeat
        msg: InjectTextMsg | InjectKeycodeMsg
        if isinstance(key, str):
            msg = InjectTextMsg(key)
        else:
            msg = InjectKeycodeMsg(AKeyEventAction.DOWN, key, repeat, meta)
        self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg))

    def release(self, source: object, meta: int) -> None:
        pressed = self._pressed.pop(source, None)
        if pressed and not isinstance(pressed[0], str):
            msg = InjectKeycodeMsg(AKeyEventAction.UP, pressed[0], 0, meta)
            self.event_bus.emit(Event(EventType.CONTROL_MSG, self, msg))
