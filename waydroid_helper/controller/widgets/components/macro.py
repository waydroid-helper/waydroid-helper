#!/usr/bin/env python3
"""
宏组件
一个圆形的半透明灰色按钮，支持单击操作，可以配置宏命令
"""

import asyncio
import re
from abc import ABC, abstractmethod
from gettext import pgettext
from typing import NamedTuple


from waydroid_helper.controller.widgets.spec import SPECS
from waydroid_helper.util.task import Task
from waydroid_helper.controller.android import AMotionEventAction
from waydroid_helper.controller.widgets.base.touch_control import emit_primary_touch
from waydroid_helper.util.log import logger

from waydroid_helper.controller.core.handler.event_handlers import InputEvent

from waydroid_helper.controller.core import (
    ControllerRuntimeContext,
    Event,
    EventType,
    KeyCombination,
)
from waydroid_helper.controller.widgets.base.base_widget import BaseWidget
from waydroid_helper.controller.widgets.config import create_textarea_config
from waydroid_helper.controller.widgets.decorators import Editable


class MacroCommand(NamedTuple):
    """宏命令数据结构"""

    command_type: str  # "key_press", "key_release", "sleep", "release_all"
    args: list[str]  # 命令参数


# ==================== 命令模式实现 ====================


class Command(ABC):
    """抽象命令接口"""

    @abstractmethod
    async def execute(self, context: "Macro") -> None:
        """执行命令"""

    async def cancel(self, context: "Macro") -> None:
        """取消/释放命令的状态，默认实现为空操作"""


class _KeyCommand(Command):
    event_type: EventType

    def __init__(self, key_names: list[str]):
        self.key_names = key_names

    def _emit(self, context: "Macro", event_type: EventType) -> None:
        for key_name in self.key_names:
            try:
                key = context.key_registry.deserialize_key(key_name)
            except ValueError:
                continue
            context.event_bus.emit(Event(type=event_type, source=context, data=key))

    async def execute(self, context: "Macro") -> None:
        self._emit(context, self.event_type)


class KeyPressCommand(_KeyCommand):
    event_type = EventType.MACRO_KEY_PRESSED

    async def cancel(self, context: "Macro") -> None:
        self._emit(context, EventType.MACRO_KEY_RELEASED)


class KeyReleaseCommand(_KeyCommand):
    event_type = EventType.MACRO_KEY_RELEASED


class _TouchCommand(Command):
    """Share pointer identity and touch event construction across macro commands."""

    def __init__(self, points: list[str]):
        self.points = points
        self._point_identifiers = [self._identifier(point) for point in points]

    @staticmethod
    def _identifier(point: str) -> tuple[int, int]:
        # A release may run in a different command after the cursor has moved.
        # Keep the same pool key while sampling the live position on each run.
        if point == "mouse":
            return (-1, -1)
        x, y = point.split(",")
        return int(x), int(y)

    def _send(self, context: "Macro", action: AMotionEventAction) -> None:
        down = action == AMotionEventAction.DOWN
        pool = context.pointer_id_manager
        w, h = context.screen_geometry.get_host_resolution()
        positions = [
            context.get_cursor_position() if point == "mouse" else key
            for point, key in zip(self.points, self._point_identifiers)
        ]
        for key, (x, y) in zip(self._point_identifiers, positions):
            pointer = pool.allocate(key) if down else pool.get_allocated_id(key)
            if pointer is None:
                if down:
                    break
                continue
            emit_primary_touch(context, action, pointer, (x, y), size=(w, h))
            if not down:
                pool.release(key)


class PressCommand(_TouchCommand):
    async def execute(self, context: "Macro") -> None:
        self._send(context, AMotionEventAction.DOWN)

    async def cancel(self, context: "Macro") -> None:
        self._send(context, AMotionEventAction.UP)


class ReleaseCommand(_TouchCommand):
    async def execute(self, context: "Macro") -> None:
        self._send(context, AMotionEventAction.UP)


class _ToggleCommand(Command):
    def __init__(self, press: Command, release: Command):
        self.press_command = press
        self.release_command = release
        self.is_pressed = False

    async def execute(self, context: "Macro") -> None:
        command = self.release_command if self.is_pressed else self.press_command
        await command.execute(context)
        self.is_pressed = not self.is_pressed

    async def cancel(self, context: "Macro") -> None:
        if self.is_pressed:
            await self.release_command.execute(context)
            self.is_pressed = False


class KeySwitchCommand(_ToggleCommand):
    def __init__(self, key_names: list[str]):
        super().__init__(KeyPressCommand(key_names), KeyReleaseCommand(key_names))


class SwitchCommand(_ToggleCommand):
    def __init__(self, points: list[str]):
        super().__init__(PressCommand(points), ReleaseCommand(points))


class ClickCommand(Command):
    """点击命令 - 组合按下和释放命令"""

    def __init__(self, points: list[str]):
        # ["x,y", "x1,y1"...]
        self.points = points
        # Create press and release commands
        self.press_command = PressCommand(points)
        self.release_command = ReleaseCommand(points)

    async def execute(self, context: "Macro") -> None:
        # Execute press command (DOWN events)
        await self.press_command.execute(context)

        # An interrupted macro still owes Android the UP for this click.
        try:
            await context.runtime_context.wait_for_control()
            await asyncio.sleep(0.05)
        finally:
            await self.release_command.execute(context)


class SleepCommand(Command):
    """延迟命令"""

    def __init__(self, sleep_time: float):
        self.sleep_time = sleep_time

    async def execute(self, context: "Macro") -> None:
        if self.sleep_time > 0:
            await context.runtime_context.wait_for_control()
            await asyncio.sleep(self.sleep_time)

class ReleaseAllCommand(Command):
    """释放所有按键命令"""

    async def execute(self, context: "Macro") -> None:
        context.event_bus.emit(
            Event(type=EventType.MACRO_RELEASE_ALL, source=context, data=None)
        )


class ExitStaringCommand(Command):
    async def execute(self, context: "Macro") -> None:
        context.event_bus.emit(Event(EventType.EXIT_STARING, context, None))


class EnterStaringCommand(Command):
    async def execute(self, context: "Macro") -> None:
        context.event_bus.emit(Event(EventType.ENTER_STARING, context, None))

    async def cancel(self, context: "Macro") -> None:
        await ExitStaringCommand().execute(context)


class SwipeholdRadiusCommand(Command):
    """滑动半径设置命令"""

    # 参数是倍数(float), 如 0.5
    def __init__(self, factor: float):
        self.factor = factor

    async def execute(self, context: "Macro") -> None:
        context.event_bus.emit(
            Event(
                type=EventType.SWIPEHOLD_RADIUS,
                source=context,
                data=self.factor,
            )
        )

    async def cancel(self, context: "Macro") -> None:
        """取消滑动半径设置 - 重置为默认半径"""
        # 重置为默认半径 (1.0)
        context.event_bus.emit(
            Event(
                type=EventType.SWIPEHOLD_RADIUS,
                source=context,
                data=1.0,
            )
        )


class SwipeholdRadiusSwitchCommand(Command):
    """滑动半径增加切换命令"""

    # 参数是倍数(float), 如 0.5
    def __init__(self, factor: float):
        self.factor = factor
        self.is_enabled = False

    async def execute(self, context: "Macro") -> None:
        if self.is_enabled:
            context.event_bus.emit(
                Event(
                    type=EventType.SWIPEHOLD_RADIUS,
                    source=context,
                    data=1,
                )
            )
        else:
            context.event_bus.emit(
                Event(
                    type=EventType.SWIPEHOLD_RADIUS,
                    source=context,
                    data=self.factor,
                )
            )
        self.is_enabled = not self.is_enabled

    async def cancel(self, context: "Macro") -> None:
        """取消滑动半径切换 - 重置为默认半径并重置状态"""
        if self.is_enabled:
            # 重置为默认半径 (1.0)
            context.event_bus.emit(
                Event(
                    type=EventType.SWIPEHOLD_RADIUS,
                    source=context,
                    data=1.0,
                )
            )
            self.is_enabled = False


class ToggleGroupCommand(Command):
    """切换命令组 - 在两组命令之间切换执行"""

    def __init__(self, command_groups: list[str]):
        if len(command_groups) != 2:
            return
        self.current_group = 0  # 跟踪当前应该执行的命令组 (0 或 1)
        
        # 解析两组命令，重用 CommandParser 的逻辑
        self.command_group_a = CommandParser.parse_command_lines(command_groups[0].strip().split(';'))
        self.command_group_b = CommandParser.parse_command_lines(command_groups[1].strip().split(';'))
        self.command_groups = [self.command_group_a, self.command_group_b]

    async def execute(self, context: "Macro") -> None:
        # 执行当前命令组中的所有命令
        for command in self.command_groups[self.current_group]:
            await command.execute(context)
        
        # 切换到另一个命令组
        self.current_group = 1 - self.current_group

    async def cancel(self, context: "Macro") -> None:
        """取消切换执行 - 重置状态到第一个命令组，并取消所有命令状态"""
        self.current_group = 0
        # 取消所有命令组中的命令状态
        for command_group in self.command_groups:
            for command in command_group:
                await command.cancel(context)


class OtherCommand(Command):
    """其他命令占位符"""

    def __init__(self, args: list[str]):
        self.args = args

    async def execute(self, context: "Macro") -> None:
        pass  # 可以在这里扩展其他命令


# ==================== 命令解析器 ====================


class CommandParser:
    """命令解析器 - 负责解析命令字符串为命令对象"""

    POINT_COMMANDS = {"click", "press", "release", "switch"}

    @staticmethod
    def split_actions(text: str) -> tuple[str, str, str]:
        """Return the press block, original separator and release block.

        The first release_actions marker can share a line with a command.
        Split before processing lines during both import and execution so
        a release still identifies its press by the same scaled coordinates.
        """
        return text.partition("release_actions")

    @classmethod
    def scale_coordinates(cls, text: str, sx: float, sy: float) -> str:
        """Scale only point arguments, keeping the original source editable.

        Key lists and touch coordinates both use commas. Retain whitespace,
        case, comments and group delimiters instead of serializing commands
        back from their execution objects. A toggle group contains two lists
        of commands, separated by a pipe, with semicolons inside each list.
        """
        if sx == sy == 1:
            return text

        def point(match: re.Match) -> str:
            x, y = match.groups()
            return f"{int(int(x) * sx)},{int(int(y) * sy)}"

        def scale_line(line: str) -> str:
            command, sep, args = line.partition("#")[0].lstrip().partition(" ")
            if not sep:
                return line
            start = len(line) - len(line.lstrip()) + len(command) + 1
            if command.lower() == "toggle_group":
                scaled = "".join(scale_line(part) for part in re.split(r"([;|])", args))
            elif command.lower() in cls.POINT_COMMANDS:
                scaled = re.sub(r"(?<!\S)(-?\d+),(-?\d+)(?!\S)", point, args)
            else:
                return line
            return line[:start] + scaled + line[start + len(args):]

        def scale_block(block: str) -> str:
            return "".join(scale_line(line) for line in block.splitlines(keepends=True))

        press, separator, release = cls.split_actions(text)
        return scale_block(press) + separator + scale_block(release)

    @staticmethod
    def parse_command_lines(lines: list[str]) -> list[Command]:
        """解析命令行列表为Command对象列表"""
        commands = []

        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue

            parts = line.split(" ", 1)
            command_type = parts[0].lower()
            args_str = parts[1] if len(parts) > 1 else ""

            # 处理参数
            if command_type in ["key_press", "key_release", "key_switch"] and args_str:
                args = [k.strip() for k in args_str.split(",")]
            elif command_type in CommandParser.POINT_COMMANDS and args_str:
                args = args_str.split()
            elif command_type == "toggle_group" and args_str:
                args = [args_str]  # toggle_group 需要保持完整字符串，在工厂中再分割
            elif command_type == "sleep" and args_str:
                args = [args_str]
            else:
                args = [args_str] if args_str else []

            # 使用工厂创建命令
            command = CommandFactory.create_command(command_type, args)
            if command:
                commands.append(command)

        return commands


# ==================== 命令工厂 ====================


class CommandFactory:
    """命令工厂 - 负责创建具体的命令对象"""

    @staticmethod
    def create_command(command_type: str, args: list[str]) -> Command | None:
        """根据命令类型和参数创建命令对象"""

        if command_type == "key_press":
            if args:
                return KeyPressCommand(args)
            else:
                return None

        elif command_type == "key_release":
            if args:
                return KeyReleaseCommand(args)
            else:
                return None

        elif command_type == "sleep":
            if args:
                try:
                    sleep_time = int(args[0]) / 1000
                    return SleepCommand(sleep_time)
                except ValueError:
                    return None
            else:
                return None

        elif command_type == "release_all":
            return ReleaseAllCommand()
        elif command_type == "key_switch":
            if args:
                return KeySwitchCommand(args)
            else:
                return None
        elif command_type == "click":
            if args:
                return ClickCommand(args)
            else:
                return None
        elif command_type == "press":
            if args:
                return PressCommand(args)
            else:
                return None
        elif command_type == "release":
            if args:
                return ReleaseCommand(args)
            else:
                return None
        elif command_type == "switch":
            if args:
                return SwitchCommand(args)
            else:
                return None
        elif command_type == "enter_staring":
            return EnterStaringCommand()
        elif command_type == "exit_staring":
            return ExitStaringCommand()
        elif command_type == "swipehold_radius":
            if args:
                return SwipeholdRadiusCommand(float(args[0]))
            else:
                return None
        elif command_type == "swipehold_radius_switch":
            if args:
                return SwipeholdRadiusSwitchCommand(float(args[0]))
            else:
                return None
        elif command_type == "toggle_group":
            if len(args) == 1:
                # args[0] 包含完整的命令字符串，用 | 分割
                command_groups = [group.strip() for group in args[0].split("|")]
                if len(command_groups) == 2:
                    return ToggleGroupCommand(command_groups)
            return None

        elif command_type == "other_command":
            return OtherCommand(args)

        else:
            return None


@Editable
class Macro(BaseWidget):
    """宏按钮组件 - 圆形半透明按钮"""

    # 组件元数据
    SPEC = SPECS["macro"]
    SETTINGS_SYMBOL = "pencil"
    EDIT_REGION_NAME = "按键映射"
    WIDGET_NAME = pgettext("Controller Widgets", "Macro")
    PLACED_HINT = pgettext(
        "Controller Widgets",
        "Open the control settings to enter macro commands, then bind a key or button to run them",
    )
    WIDGET_DESCRIPTION = pgettext(
        "Controller Widgets",
        "Execute macro commands when triggered.",
    )

    # 映射模式固定尺寸
    MAPPING_MODE_HEIGHT = 30
    MAPPING_MODE_WIDTH = 30
    SETTINGS_PANEL_AUTO_HIDE = False

    def __init__(
        self,
        x: int = 0,
        y: int = 0,
        width: int = 50,
        height: int = 50,
        text: str = "",
        default_keys: set[KeyCombination] | None = None,
        *,
        runtime_context: ControllerRuntimeContext,
    ):
        # 初始化基类，传入默认按键
        super().__init__(
            x,
            y,
            50,
            50,
            pgettext("Controller Widgets", "Macro"),
            text,
            default_keys,
            min_width=50,  # 固定大小
            min_height=50,  # 固定大小
            runtime_context=runtime_context,
        )
        # 存储预解析的宏命令对象
        self.press_commands: list[Command] = []
        self.release_commands: list[Command] = []

        # 设置宏命令配置
        self.setup_config()
        self.triggered: bool = False

        # 任务管理
        self.current_press_task: asyncio.Task[None] | None = None
        self.current_release_task: asyncio.Task[None] | None = None

        # 按键状态跟踪 - 记录已按下但未释放的按键
        # self.pressed_keys: set[str] = set()
        self._cursor_position: tuple[int, int] = (0, 0)

        self.event_bus.subscribe(EventType.MACRO_RELEASE_ALL, self.trigger_release_all, subscriber=self)

    def get_cursor_position(self) -> tuple[int, int]:
        return self._cursor_position

    def setup_config(self) -> None:
        """设置配置项"""
        # 添加宏命令配置
        macro_config = create_textarea_config(
            key="macro_command",
            label=pgettext("Controller Widgets", "Macro Command"),
            value="",  # 初始为空，后续通过配置加载
            description=pgettext(
                "Controller Widgets",
                "The macro commands to execute when triggered. Supported commands:\n"
                "- key_press <key1,key2,...>: Press keys\n"
                "- key_release <key1,key2,...>: Release keys\n"
                "- key_switch <key1,key2,...>: Switch keys (toggle between press/release)\n"
                "- click <x,y> [x1,y1] ...: Click at coordinates (combines press and release)\n"
                "- press <x,y> [x1,y1] ...: Press at coordinates (DOWN events only)\n"
                "- release <x,y> [x1,y1] ...: Release at coordinates (UP events only)\n"
                "- switch <x,y> [x1,y1] ...: Switch at coordinates (toggle between press/release)\n"
                "- toggle_group <command_group_1> | <command_group_2>: Toggle between two command groups (use ';' to separate commands within a group)\n"
                "- sleep <milliseconds>: Delay execution\n"
                "- release_all: Release all currently pressed keys\n"
                "- enter_staring: Enter staring/aiming mode\n"
                "- exit_staring: Exit staring/aiming mode\n"
                "- swipehold_radius <factor>: Set swipehold radius\n"
                "- swipehold_radius_switch <factor>: Set swipehold radius and switch\n"
                "- Use 'release_actions' to separate press and release commands\n"
                "- Lines starting with # are comments\n"
                "- Use 'mouse' as coordinate to use current cursor position",
            ),
            event_bus=self.event_bus
        )
        self.add_config_item(macro_config)
        # self.add_config_change_callback("macro_command", self.on_macro_command_changed)
        self.config_manager.connect("confirmed", self.on_macro_command_changed)
        self.event_bus.subscribe(EventType.MOUSE_MOTION, self.on_mouse_motion, subscriber=self)

    def on_mouse_motion(self, event: Event[InputEvent]):
        if event.data.position is None:
            return
        self._cursor_position = event.data.position

    def on_macro_command_changed(self, config_manager):
        """当宏命令文本框内容改变时，解析并存储预解析的命令对象"""
        text = self.config_manager.get_value("macro_command")
        press, _, release = CommandParser.split_actions(text)
        self.press_commands = CommandParser.parse_command_lines(press.splitlines())
        self.release_commands = CommandParser.parse_command_lines(release.splitlines())

    def restore_config(self, config, scale_x: float, scale_y: float) -> None:
        # A profile may be restored repeatedly at different canvas sizes.
        # Copy only the changed leaf and its parent to keep source coordinates.
        item = config.get("macro_command", {})
        if isinstance(item.get("value"), str):
            value = CommandParser.scale_coordinates(item["value"], scale_x, scale_y)
            config = {**config, "macro_command": {**item, "value": value}}
        super().restore_config(config, scale_x, scale_y)

    def draw_widget_content(self, cr, width, height):
        from waydroid_helper.controller.widgets.base import control_art as art

        super().draw_widget_content(cr, width, height)
        x, y = width * .64, height * .82
        art.rounded(cr, x - 8, y - 4, 16, 8, 3)
        cr.set_source_rgb(.04, .57, .88)
        cr.fill()
        art.caption(cr, x, y, "‹/›", 8)

    def on_key_triggered(
        self,
        key_combination: KeyCombination | None = None,
        event: "InputEvent|None" = None,
    ) -> bool:
        """当映射的按键被触发时的行为 - 执行预先解析好的按下宏命令"""
        if self.current_release_task and not self.current_release_task.done():
            return True

        if self.current_press_task and not self.current_press_task.done():
            return True

        if self.press_commands:
            self.current_press_task = asyncio.create_task(
                self._execute_commands_async(self.press_commands, "press")
            )
        return True

    def on_key_released(
        self,
        key_combination: KeyCombination | None = None,
        event: "InputEvent|None" = None,
    ) -> bool:
        """当映射的按键被弹起时的行为 - 执行预先解析好的弹起宏命令"""
        # 如果当前有 release task 在执行，直接返回 True
        # if self.current_release_task and not self.current_release_task.done():
        #     logger.debug("宏按键有 release task 在执行，跳过新的 release 触发")
        #     return True

        # 如果没有 release_command 配置，直接返回 True
        if not self.release_commands:
            return True

        # 如果有 release_command 配置，终止当前的 press task（如果有）
        if self.current_press_task and not self.current_press_task.done():
            self.current_press_task.cancel()

        if self.current_release_task and not self.current_release_task.done():
            self.current_release_task.cancel()

        # 创建新的 release task
        self.current_release_task = asyncio.create_task(
            self._execute_commands_async(self.release_commands, "release")
        )
        return True

    async def _execute_commands_async(
        self, commands: list[Command], task_type: str = "unknown"
    ):
        """异步执行预解析的宏命令列表"""
        try:
            for command in commands:
                await command.execute(self)
        except asyncio.CancelledError:
            logger.debug(f"Macro command task cancelled: {task_type}")
            raise
        except Exception:
            logger.exception("Macro command execution failed")
        finally:
            logger.debug(f"Macro command task completed: {task_type}")

    def stop_gesture(self):
        # A finished macro can still own touches or toggled keys. Cancel its
        # commands once even when neither execution task is currently running.
        if self.current_press_task is not None or self.current_release_task is not None:
            self.trigger_release_all()
            self.current_press_task = self.current_release_task = None

    def trigger_release_all(self, event: Event[None] | None = None):
        """触发释放所有命令状态 - 终止当前任务并执行所有命令的取消操作"""
        # 1. 终止当前执行的任务
        if self.current_press_task and not self.current_press_task.done():
            self.current_press_task.cancel()

        if self.current_release_task and not self.current_release_task.done():
            self.current_release_task.cancel()

        # 2. 启动新的异步任务执行取消操作
        Task.create_task(self._execute_release_all_async())

    async def _execute_release_all_async(self):
        """异步执行释放所有命令状态的操作"""
        try:
            # 遍历所有命令并执行取消操作
            all_commands = self.press_commands + self.release_commands

            for command in all_commands:
                try:
                    await command.cancel(self)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Failed to cancel macro command")


        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Failed to release all macro commands")
