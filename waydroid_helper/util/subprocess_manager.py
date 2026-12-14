# pyright: reportUnknownArgumentType=false, reportUnknownParameterType=false, reportMissingParameterType=false
import asyncio
import os
import shlex
import sys
from collections import deque
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TypedDict

from .host import APPIMAGE_DIR, FLATPAK, adb_environment, host_environment, system_command

Command = str | Sequence[str]


def _command_text(command: Command) -> str:
    """Keep job labels printable without round-tripping argv through the shell."""
    return command if isinstance(command, str) else shlex.join(command)


async def _stop_child(process: asyncio.subprocess.Process) -> None:
    """Reap a cancelled command without waiting for descendants to close its pipes."""
    if process.returncode is None:
        with suppress(ProcessLookupError):
            process.kill()

    # A grandchild can keep stdout or stderr open after the child exits. Discard
    # the unread output locally, including when a full StreamReader paused I/O.
    # asyncio.Process has no public API for closing the read ends of its pipes.
    transport = getattr(process, "_transport", None)
    if transport is not None:
        for fd in (1, 2):
            pipe = transport.get_pipe_transport(fd)
            if pipe is not None:
                pipe.close()
    with suppress(asyncio.TimeoutError):
        await asyncio.wait_for(process.wait(), timeout=1.0)


_APPIMAGE_PATH = os.environ.get("APPIMAGE") if APPIMAGE_DIR else None


async def launch_helper(*args: str) -> asyncio.subprocess.Process:
    if _APPIMAGE_PATH:
        launcher = [_APPIMAGE_PATH]
    elif APPIMAGE_DIR:
        launcher = [os.path.join(APPIMAGE_DIR, "AppRun")]
    elif getattr(sys, "frozen", False):
        launcher = [sys.executable]
    else:
        launcher = [sys.executable, os.path.abspath(sys.argv[0])]
    env = host_environment()
    env.pop("WAYDROID_HELPER_EMULATOR", None)
    return await asyncio.create_subprocess_exec(*launcher, *args, env=env)


class SubprocessResult(TypedDict):
    command: str
    key: str
    returncode: int
    stdout: str
    stderr: str
    process: asyncio.subprocess.Process | None


class SubprocessError(Exception):
    def __init__(self, returncode: int, stderr: str | bytes):
        self.returncode: int = returncode
        self.stderr: str = (
            stderr.decode(errors="replace")
            if isinstance(stderr, bytes)
            else stderr
        )
        super().__init__(
            f"Command failed with return code {returncode}: {self.stderr}"
        )


@dataclass
class SubprocessJob:
    command: str
    key: str
    process: asyncio.subprocess.Process | None = None
    _stdout_buf: deque[bytes] = field(default_factory=lambda: deque(maxlen=200))
    _stderr_buf: deque[bytes] = field(default_factory=lambda: deque(maxlen=200))
    _stdout_task: asyncio.Task[None] | None = None
    _stderr_task: asyncio.Task[None] | None = None
    _result_task: asyncio.Task[SubprocessResult] | None = None

    def __await__(self):
        return self.get().__await__()

    def start_capture(self) -> None:
        if self.process.stdout is not None and self._stdout_task is None:
            self._stdout_task = asyncio.create_task(
                self._drain_stream(self.process.stdout, self._stdout_buf)
            )
        if self.process.stderr is not None and self._stderr_task is None:
            self._stderr_task = asyncio.create_task(
                self._drain_stream(self.process.stderr, self._stderr_buf)
            )

    async def _drain_stream(
        self,
        stream: asyncio.StreamReader,
        buf: deque[bytes],
    ) -> None:
        try:
            while True:
                chunk = await stream.readline()
                if not chunk:
                    break
                buf.append(chunk)
        except Exception:
            # 捕获输出不应影响主流程（例如进程提前退出/pipe 关闭）
            return

    def stdout_text(self) -> str:
        return b"".join(self._stdout_buf).decode(errors="replace")

    def stderr_text(self) -> str:
        return b"".join(self._stderr_buf).decode(errors="replace")

    async def _join_capture_tasks(self) -> None:
        for t in (self._stdout_task, self._stderr_task):
            if t is not None:
                try:
                    await t
                except Exception:
                    pass

    async def _wait_for_result(self) -> SubprocessResult:
        if self.process is None:
            raise RuntimeError("Process has not been started")

        await self.process.wait()
        await self._join_capture_tasks()

        return {
            "command": self.command,
            "key": self.key,
            "returncode": self.process.returncode if self.process.returncode is not None else 1,
            "stdout": self.stdout_text(),
            "stderr": self.stderr_text(),
            "process": None,
        }

    def _ensure_result_task(self) -> asyncio.Task[SubprocessResult]:
        if self._result_task is None:
            self._result_task = asyncio.create_task(self._wait_for_result())
        return self._result_task

    async def get(
        self,
        timeout: float | None = None,
        check: bool = False,
    ) -> SubprocessResult:
        task = self._ensure_result_task()
        if timeout is None:
            result = await task
        else:
            result = await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        if check and result["returncode"] != 0:
            raise SubprocessError(result["returncode"], result["stderr"])
        return result

    async def wait(
        self,
        timeout: float | None = None,
        check: bool = False,
    ) -> SubprocessResult:
        return await self.get(timeout=timeout, check=check)

    async def verify_started(self, timeout: float) -> None:
        try:
            await self.get(timeout=timeout, check=True)
        except asyncio.TimeoutError:
            return

    def done(self) -> bool:
        return self._result_task is not None and self._result_task.done()

    def cancel(self) -> bool:
        cancelled = False
        if self._result_task is not None:
            cancelled = self._result_task.cancel()
        if self.process is not None and self.process.returncode is None:
            self.process.kill()
            cancelled = True
        return cancelled

    def task(self) -> asyncio.Task[SubprocessResult]:
        return self._ensure_result_task()


class SubprocessManager:
    _instance = None # pyright: ignore[reportUnannotatedClassAttribute]
    _semaphore: asyncio.Semaphore

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super(SubprocessManager, cls).__new__(cls, *args, **kwargs)
            cls._semaphore = asyncio.Semaphore(10)
        return cls._instance

    def is_running_in_flatpak(self) -> bool:
        return FLATPAK

    async def _spawn_process_unlocked(
        self,
        command: Command,
        flag: bool = False,
        env: dict[str, str] | None = None,
        shell: bool = False,
        *,
        stdin: int | None = None,
        stderr: int = asyncio.subprocess.PIPE,
        system_path: bool = True,
    ) -> asyncio.subprocess.Process:
        # Only a string explicitly marked as shell input may contain shell syntax.
        # Preserve argv boundaries for script bodies, empty properties and paths
        # chosen through file portals. Never split an already tokenized command.
        if shell:
            if not isinstance(command, str):
                raise TypeError("shell=True requires a command string")
            return await asyncio.create_subprocess_shell(
                command, stdin=stdin, stdout=asyncio.subprocess.PIPE, stderr=stderr,
                env=host_environment(env, system_path=system_path),
                start_new_session=flag,
            )
        argv = shlex.split(command) if isinstance(command, str) else list(command)
        if not argv:
            raise ValueError("Command cannot be empty")
        env_vars = (
            adb_environment(env) if argv[0] == "adb"
            else host_environment(env, system_path=system_path)
        )
        return await asyncio.create_subprocess_exec(
            *system_command(argv, env=env),
            stdin=stdin, stdout=asyncio.subprocess.PIPE, stderr=stderr,
            env=env_vars, start_new_session=flag,
        )

    async def spawn(
        self,
        command: Command,
        *,
        flag: bool = False,
        env: dict[str, str] | None = None,
        shell: bool = False,
        stdin: int | None = None,
        stderr: int = asyncio.subprocess.PIPE,
        system_path: bool = True,
    ) -> asyncio.subprocess.Process:
        """Open a stream owned by the caller, who must drain and reap the child.

        Limit concurrent launches only. A long-lived ADB pipe or an extension
        transaction can need another command to finish before it can exit.
        Holding a slot for the whole protocol could deadlock nested commands.
        """
        async with self._semaphore:
            return await self._spawn_process_unlocked(
                command, flag, env, shell, stdin=stdin, stderr=stderr, system_path=system_path,
            )

    async def start(
        self,
        command: Command,
        flag: bool = False,
        key: str | None = None,
        env: dict[str, str] | None = None,
        shell: bool = False,
    ) -> SubprocessJob:
        label = _command_text(command)
        process = await self.spawn(command, flag=flag, env=env, shell=shell)
        job = SubprocessJob(command=label, key=key or label, process=process)
        job.start_capture()
        return job

    async def run_bytes(
        self,
        command: Command,
        *,
        flag: bool = False,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        shell: bool = False,
        system_path: bool = True,
    ) -> tuple[int, bytes, bytes]:
        """Collect a finite command without decoding binary output or interpreting status."""
        async with self._semaphore:
            process = await self._spawn_process_unlocked(
                command, flag, env, shell, system_path=system_path,
            )
            try:
                stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                await _stop_child(process)
                raise
            assert process.returncode is not None
            return process.returncode, stdout, stderr

    def submit(
        self,
        command: Command,
        flag: bool = False,
        key: str | None = None,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        shell: bool = False,
    ) -> SubprocessJob:
        # Snapshot mutable argument lists before handing execution to the loop.
        if not isinstance(command, str):
            command = tuple(command)
        label = _command_text(command)

        async def collect() -> SubprocessResult:
            code, stdout, stderr = await self.run_bytes(
                command, flag=flag, env=env, timeout=timeout, shell=shell,
            )
            if code:
                raise SubprocessError(code, stderr)
            return {
                "command": label,
                "key": key or label,
                "returncode": code,
                "stdout": stdout.decode(errors="replace"),
                "stderr": stderr.decode(errors="replace"),
                "process": None,
            }

        return SubprocessJob(
            command=label,
            key=key or label,
            _result_task=asyncio.create_task(collect()),
        )
