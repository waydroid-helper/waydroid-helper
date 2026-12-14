"""Stream extension worker output and acknowledge interactive transaction phases."""

import asyncio
from collections.abc import Awaitable, Callable

from waydroid_helper.util.host import FLATPAK
from waydroid_helper.util.subprocess_manager import SubprocessManager

LineHandler = Callable[[str], Awaitable[bool] | None]
CommandRunner = Callable[
    [list[str], dict[str, str] | None, LineHandler | None],
    Awaitable[int],
]


async def default_command_runner(
    argv: list[str],
    env: dict[str, str] | None = None,
    on_line: LineHandler | None = None,
) -> int:
    # The extension worker owns a line-based acknowledgement protocol. Keep
    # control of both pipes so cancellation can send EOF and wait for rollback.
    proc = await SubprocessManager().spawn(
        argv, env=env, system_path=not FLATPAK,
        stdin=asyncio.subprocess.PIPE if "run_tx" in argv else asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.STDOUT,
    )
    assert proc.stdout is not None
    try:
        async for raw_line in proc.stdout:
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            answer = on_line(line) if on_line else None
            if answer is not None:
                accepted = await answer
                assert proc.stdin is not None
                proc.stdin.write(b"ok\n" if accepted else b"abort\n")
                await proc.stdin.drain()
        return await proc.wait()
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
        if proc.returncode is None:
            # EOF tells the worker to roll back, including when this task is cancelled.
            await proc.communicate()
