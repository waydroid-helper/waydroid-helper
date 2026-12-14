"""Keep fire-and-forget operations alive until their event loop finishes them."""

import asyncio
from collections.abc import Coroutine
from typing import Any, ClassVar, TypeVar

T = TypeVar("T")


class Task:
    # asyncio keeps only weak references to tasks. Share ownership across UI
    # callbacks without making a page hold a task manager or reach through its
    # controller. Tasks with explicit cancellation/join owners stay with them.
    background_tasks: ClassVar[set[asyncio.Task[Any]]] = set()

    @classmethod
    def create_task(cls, coro: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        task = asyncio.create_task(coro)
        cls.background_tasks.add(task)
        task.add_done_callback(cls._finished)
        return task

    @classmethod
    def _finished(cls, task: asyncio.Task[Any]) -> None:
        cls.background_tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            from .log import logger

            logger.error("Background task %s failed: %s", task.get_name(), error, exc_info=error)
