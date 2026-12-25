"""Work a request starts and does not wait for.

A bare `asyncio.create_task(...)` has two faults. The loop keeps only a weak
reference, so the task can be collected before it ends, and an exception in it
is reported to `asyncio`'s own logger, which Settings → Logs never shows.
"""

import asyncio
import logging
from collections.abc import Coroutine

logger = logging.getLogger(__name__)

_running: set[asyncio.Task] = set()


def spawn(coro: Coroutine) -> asyncio.Task:
    """Run `coro` as a task and log it if it fails.

    Call it from a running event loop. The task copies the caller's context,
    so it keeps the request's household and user scope.
    """
    task = asyncio.create_task(coro)
    _running.add(task)
    task.add_done_callback(_ended)
    return task


def _ended(task: asyncio.Task) -> None:
    _running.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        name = getattr(task.get_coro(), "__qualname__", task.get_name())
        logger.error("Background task %s failed", name, exc_info=error)
