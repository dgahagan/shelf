"""Work a request starts and does not wait for: a failure reaches the log."""

import ast
import asyncio
import logging
import pathlib
import time

import httpx
import pytest
import respx

from app import background, household
from app.database import get_db
from app.routers import items_common

OL_SEARCH_URL = "https://openlibrary.org/search.json"


@pytest.fixture
def failing_hand_off(admin_client, monkeypatch):
    """The cover hand-off raises. The worker is off: the app started without it."""
    async def fail(item_ids):
        raise RuntimeError("the hand-off broke")

    monkeypatch.delenv("SHELF_DISABLE_COVER_ENRICH", raising=False)
    monkeypatch.setattr(items_common, "_enrich_import_covers", fail)
    return admin_client


def _errors():
    """The ERROR rows naming the failure, once the task has had time to end."""
    for _ in range(100):
        with get_db() as db:
            rows = db.execute("SELECT module, message FROM log_entries WHERE level = 'ERROR' "
                              "AND message LIKE '%the hand-off broke%'").fetchall()
        if rows:
            break
        time.sleep(0.02)
    return [tuple(r) for r in rows]


def _is_one_traceback(rows):
    assert len(rows) == 1
    assert "Background task" in rows[0][1]
    assert "Traceback" in rows[0][1]
    return True


def test_a_failed_hand_off_after_a_csv_import_is_in_the_log(failing_hand_off):
    r = failing_hand_off.post(
        "/api/import/csv", data={"mode": "skip", "enrich_covers": "1"},
        files={"file": ("b.csv", b"title,isbn,media_type\nDune,9780441172719,book\n", "text/csv")})
    assert r.status_code == 200
    assert r.json()["imported"] == 1
    assert _is_one_traceback(_errors())


@respx.mock
def test_a_failed_hand_off_after_a_photo_confirm_is_in_the_log(failing_hand_off):
    respx.get(OL_SEARCH_URL).mock(return_value=httpx.Response(200, json={"docs": []}))
    r = failing_hand_off.post("/api/intake/confirm", json={
        "books": [{"title": "Dune", "authors": "Frank Herbert"}]})
    assert r.status_code == 200
    assert len(r.json()["added"]) == 1
    assert _is_one_traceback(_errors())


# --- spawn itself ------------------------------------------------------------

def test_the_task_keeps_the_callers_household_and_user():
    seen = []

    async def look():
        await asyncio.sleep(0)
        with get_db() as db:
            seen.append((household.scope_id(db), household.scope_user(db)))

    async def main():
        with household.household_scope(7), household.user_scope(9):
            task = background.spawn(look())
        assert task in background._running
        await task
        await asyncio.sleep(0)

    asyncio.run(main())
    assert seen == [(7, 9)]
    assert not background._running


@pytest.mark.parametrize("ending,logged", [("ok", 0), ("cancelled", 0), ("failed", 1)])
def test_only_a_failure_is_logged_and_the_set_is_left_empty(ending, logged, caplog):
    async def work():
        if ending == "failed":
            raise ValueError("broken")
        if ending == "cancelled":
            await asyncio.sleep(60)

    async def main():
        task = background.spawn(work())
        await asyncio.sleep(0)
        if ending == "cancelled":
            task.cancel()
        await asyncio.wait([task])
        await asyncio.sleep(0)

    with caplog.at_level(logging.DEBUG, logger="app"):
        asyncio.run(main())
    ours = [r for r in caplog.records if r.name == "app.background"]
    assert [(r.levelname, str(r.exc_info[1])) for r in ours] == [("ERROR", "broken")] * logged
    assert not background._running


# --- the lint ----------------------------------------------------------------

def _dropped_tasks(source):
    """Lines that start a task and keep nothing that could see it fail."""
    names = ("create_task", "ensure_future")
    return [node.lineno for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
            and (getattr(node.value.func, "attr", None) in names
                 or getattr(node.value.func, "id", None) in names)]


def test_no_task_is_started_and_dropped():
    found = [f"{path}:{line}" for path in sorted(pathlib.Path("app").rglob("*.py"))
             for line in _dropped_tasks(path.read_text())]
    assert found == [], "use background.spawn(...)"


def test_the_lint_sees_each_spelling():
    planted = ("asyncio.create_task(f())\ncreate_task(f())\nasyncio.ensure_future(f())\n"
               "loop.create_task(f())\nkept = asyncio.create_task(f())\n"
               "tasks.append(asyncio.create_task(f()))\nbackground.spawn(f())\n")
    assert _dropped_tasks(planted) == [1, 2, 3, 4]
