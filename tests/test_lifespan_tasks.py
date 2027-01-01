"""The app's lifespan owns its background tasks: each one is cancelled and
finished before shutdown returns, and one that died is logged by name.

The periodic loops are patched on `app.main`, which looks them up at call
time. `cover_queue` is imported inside `lifespan`, so its `start` is patched on
the module that defines it. `app.main` is never imported at module level.
"""

import asyncio
import logging
import traceback
from contextlib import asynccontextmanager

import pytest

from app.services import cover_queue

PERIODIC = {
    "_periodic_abs_sync": "abs_sync",
    "_periodic_hardcover_sync": "hardcover_sync",
    "_periodic_kavita_sync": "kavita_sync",
    "_periodic_loan_reminders": "loan_reminders",
    "_periodic_price_alerts": "price_alerts",
    "_periodic_release_radar": "release_radar",
    "_periodic_update_check": "update_check",
}


async def _forever():
    await asyncio.Event().wait()


@pytest.fixture
def main(monkeypatch):
    """`app.main` with every loop only waiting, and the cover worker off."""
    from app import main

    monkeypatch.setenv("SHELF_DISABLE_COVER_ENRICH", "1")
    for attr in PERIODIC:
        monkeypatch.setattr(main, attr, _forever)
    return main


@asynccontextmanager
async def _no_leaks():
    """Yields a function naming every task started since entry, finished or
    not. Whatever a red run left running is cancelled on the way out."""
    before = asyncio.all_tasks()
    seen: set[asyncio.Task] = set()

    def started() -> set[asyncio.Task]:
        seen.update(asyncio.all_tasks() - before)
        return seen

    try:
        yield started
    finally:
        left = asyncio.all_tasks() - before
        for task in left:
            task.cancel()
        await asyncio.gather(*left, return_exceptions=True)


def _names(tasks) -> list[str]:
    return sorted(task.get_name() for task in tasks)


def _errors(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "app.main" and r.levelno >= logging.ERROR]


async def test_every_task_is_done_after_a_normal_exit(main):
    async with _no_leaks() as started:
        async with main.lifespan(main.app):
            await asyncio.sleep(0)
            tasks = started()
            assert _names(tasks) == sorted(PERIODIC.values())
            assert not any(t.done() for t in tasks)
        assert all(t.done() for t in tasks)


async def test_every_task_is_done_after_the_body_raises(main):
    boom = RuntimeError("body")
    async with _no_leaks() as started:
        with pytest.raises(RuntimeError) as caught:
            async with main.lifespan(main.app):
                await asyncio.sleep(0)
                tasks = started()
                raise boom
        assert caught.value is boom
        assert _names(tasks) == sorted(PERIODIC.values())
        assert all(t.done() for t in tasks)


async def test_a_tasks_async_cleanup_finishes_before_shutdown_returns(main, monkeypatch):
    cleaned = []

    async def slow_to_stop():
        try:
            await _forever()
        finally:
            await asyncio.sleep(0)
            cleaned.append(True)

    monkeypatch.setattr(main, "_periodic_abs_sync", slow_to_stop)
    async with _no_leaks():
        async with main.lifespan(main.app):
            await asyncio.sleep(0)
            assert cleaned == []
        assert cleaned == [True]


async def test_a_task_that_died_is_logged_with_its_name_and_traceback(main, monkeypatch, caplog):
    boom = RuntimeError("died early")

    async def dies():
        raise boom

    monkeypatch.setattr(main, "_periodic_loan_reminders", dies)
    async with _no_leaks():
        async with main.lifespan(main.app):
            await asyncio.sleep(0)
    errors = _errors(caplog)
    assert len(errors) == 1  # the five cancelled beside it are not failures
    assert "loan_reminders" in errors[0].getMessage()
    assert errors[0].exc_info[1] is boom
    assert "in dies" in "".join(traceback.format_exception(*errors[0].exc_info))


async def test_a_cancelled_task_is_not_logged(main, caplog):
    async with _no_leaks() as started:
        async with main.lifespan(main.app):
            await asyncio.sleep(0)
            tasks = started()
        assert len(tasks) == len(PERIODIC) and all(t.cancelled() for t in tasks)
    assert _errors(caplog) == []


async def test_a_task_that_returned_early_is_not_logged(main, monkeypatch, caplog):
    """As `_periodic_release_radar` does when its switch is off."""
    returned = []

    async def returns():
        returned.append(True)

    monkeypatch.setattr(main, "_periodic_release_radar", returns)
    async with _no_leaks():
        async with main.lifespan(main.app):
            await asyncio.sleep(0)
            assert returned == [True]
    assert _errors(caplog) == []


async def test_shutdown_with_the_cover_worker_off(main):
    async with _no_leaks() as started:
        async with main.lifespan(main.app):
            await asyncio.sleep(0)
            tasks = started()
        assert cover_queue._worker_task is None
        assert _names(tasks) == sorted(PERIODIC.values())
        assert all(t.done() for t in tasks)


async def test_shutdown_finishes_the_real_cover_worker(main, monkeypatch):
    """The real `start()` over an empty database queues nothing, so the worker
    only waits on its queue and calls nobody."""
    monkeypatch.delenv("SHELF_DISABLE_COVER_ENRICH")
    async with _no_leaks():
        async with main.lifespan(main.app):
            await asyncio.sleep(0)
            worker = cover_queue._worker_task
            assert worker.get_name() == "cover_queue"
            assert not worker.done()
            assert cover_queue.stats()["queued"] == 0
        assert worker.done()


async def test_a_failing_cover_queue_start_still_finishes_the_others(main, monkeypatch):
    """The tasks are cancelled before their first step here, so they are read
    off the loop: a loop that recorded itself would record nothing."""
    boom = RuntimeError("no database")
    async with _no_leaks() as started:
        captured = []

        def start():
            captured.extend(started())
            raise boom

        monkeypatch.setattr(cover_queue, "start", start)
        with pytest.raises(RuntimeError) as caught:
            async with main.lifespan(main.app):
                pytest.fail("startup went on past the failure")
        assert caught.value is boom
        assert _names(captured) == sorted(PERIODIC.values())
        assert all(t.done() for t in captured)
