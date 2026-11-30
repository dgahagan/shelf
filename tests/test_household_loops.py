"""Background work runs once per household (Households 1a, T4; design §3).

Each pass checks its cadence once, then runs its body once per household
inside `household_scope(hid)`, and writes its stamp once. A stub on the
service records the scope its own connection saw. Symbols are patched on the
module that defines them (G37).
"""

from unittest.mock import AsyncMock, patch

import pytest

from app import household
from app.database import get_db
from app.services import cover_queue


def _scope_now():
    with get_db() as conn:
        row = conn.execute("SELECT household_id FROM temp._scope").fetchone()
    return row[0] if row else None


def _set(key, value):
    with get_db() as db:
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def _stamp(key):
    with get_db() as db:
        row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


@pytest.fixture
def two_households():
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")


def _recorder(seen, result=None, fail_in=None):
    async def run(*args, **kwargs):
        hid = _scope_now()
        seen.append(hid)
        if hid == fail_in:
            raise RuntimeError(f"boom in {hid}")
        return result
    return run


# --- the five passes ---------------------------------------------------------

@pytest.mark.asyncio
async def test_abs_sync_runs_each_household_once(two_households):
    from app.main import _abs_sync_pass

    _set("abs_sync_interval", "daily")
    _set("abs_url", "https://abs.example")
    _set("abs_token", "tok")
    seen = []
    with patch("app.services.audiobookshelf.sync", new=_recorder(seen, fail_in=1)):
        assert await _abs_sync_pass() is True
        assert seen == [1, 2]  # a raise in household 1 still runs household 2
        stamp = _stamp("abs_last_sync")
        assert stamp is not None
        assert await _abs_sync_pass() is False  # inside the interval: neither runs
    assert seen == [1, 2]
    assert _stamp("abs_last_sync") == stamp


@pytest.mark.asyncio
async def test_hardcover_sync_runs_each_household_once(two_households):
    from app.main import _hardcover_sync_pass

    _set("hc_sync_interval", "daily")
    _set("hardcover_token", "tok")
    seen = []
    with patch("app.services.hardcover.sync_reading_statuses", new=_recorder(seen, fail_in=1)):
        assert await _hardcover_sync_pass() is True
        assert seen == [1, 2]
        assert await _hardcover_sync_pass() is False
    assert seen == [1, 2]


@pytest.mark.asyncio
async def test_loan_reminders_read_each_household_into_one_digest(two_households):
    from app.main import check_loan_reminders

    _set("notify_url", "https://ntfy.example/shelf")
    seen = []

    def overdue(db):
        hid = db.execute("SELECT household_id FROM temp._scope").fetchone()[0]
        seen.append(hid)
        return [{"title": f"Book {hid}", "borrower_name": "B", "days_out": 40}]

    send = AsyncMock(return_value=True)
    with patch("app.routers.checkouts.get_overdue_loans", new=overdue), \
         patch("app.services.notify.send_notification", new=send):
        assert await check_loan_reminders() is True
        assert seen == [1, 2]
        send.assert_awaited_once()
        assert "Book 1" in send.await_args.args[2] and "Book 2" in send.await_args.args[2]
        assert await check_loan_reminders() is False  # throttled once, for both
    assert seen == [1, 2]


@pytest.mark.asyncio
async def test_price_alerts_run_each_household_and_stamp_once(two_households):
    from app.main import check_price_alerts

    _set("isbndb_api_key", "test-key")
    seen = []
    one = {"looked_up": 2, "failed": 1, "failed_status": 429, "drops": 1, "sent": False}
    with patch("app.services.price_alerts.run_pass", new=_recorder(seen, one)):
        assert await check_price_alerts() is True
        assert seen == [1, 2]
        assert await check_price_alerts() is False
    assert seen == [1, 2]
    import json
    assert json.loads(_stamp("price_alert_last_summary")) == {
        "looked_up": 4, "failed": 2, "status": 429,
    }


@pytest.mark.asyncio
async def test_release_radar_runs_each_household_and_stamps_once(two_households):
    from app.main import check_release_radar

    _set("hardcover_token", "tok")
    seen = []
    one = {"checked": 1, "not_found": 0, "failed": 0, "outcome": "complete",
           "new": 1, "reminded": 0, "sent": True}
    with patch("app.services.release_radar.run_pass", new=_recorder(seen, one, fail_in=1)):
        assert await check_release_radar() is True
        assert seen == [1, 2]
        assert await check_release_radar() is False
    assert seen == [1, 2]
    import json
    summary = json.loads(_stamp("release_radar_last_summary"))
    assert summary["checked"] == 1 and summary["new"] == 1  # household 1 raised


# --- the cover queue ---------------------------------------------------------

def test_a_job_carries_the_household_it_was_queued_under():
    with household.household_scope(2):
        cover_queue.enqueue(41)
    job = cover_queue._get_queue().get_nowait()
    assert (job.item_id, job.household_id) == (41, 2)


def test_enqueue_with_no_scope_raises():
    with household.household_scope(None):
        with pytest.raises(household.HouseholdScopeMissing):
            cover_queue.enqueue(41)
    assert cover_queue.stats()["queued"] == 0


@pytest.mark.asyncio
async def test_a_job_is_processed_under_its_household():
    seen = []

    async def resolve(item_id, client, hints=None):
        seen.append(_scope_now())
        return "covers/1.jpg"

    with household.household_scope(2):
        cover_queue.enqueue(7)
    with household.household_scope(None), \
         patch("app.routers.items_common.resolve_missing_cover", new=resolve):
        assert await cover_queue.process_one(client=None) is True
    assert seen == [2]


def test_requeue_recent_missing_queues_each_household_under_its_own_id(two_households):
    with get_db() as db:
        for hid, title in ((1, "One"), (2, "Two")):
            db.execute(
                "INSERT INTO items (title, media_type, household_id) VALUES (?, 'book', ?)",
                (title, hid),
            )
        ids = {r["title"]: r["id"] for r in db.execute("SELECT id, title FROM items")}
    with household.household_scope(None):
        assert cover_queue.requeue_recent_missing() >= 1
    jobs = []
    q = cover_queue._get_queue()
    while not q.empty():
        jobs.append(q.get_nowait())
    got = {(j.item_id, j.household_id) for j in jobs}
    # Before T5 flips items_live, each household's pass sees every item; after
    # it, each sees its own. Either way every job's household is the scope it
    # was queued under, and household 2's item is queued under 2.
    assert (ids["Two"], 2) in got
    assert all(j.household_id in (1, 2) for j in jobs)


def test_a_stream_route_and_its_task_see_the_request_scope(admin_client, db):
    """The bulk-retry stream's generator, and the task it starts, run under
    the request's scope, not an ambient one."""
    db.execute("INSERT INTO items (title, media_type) VALUES ('Coverless', 'book')")
    db.commit()
    seen = []

    async def resolve(item_id, client, hints=None):
        seen.append(_scope_now())
        return None

    with household.household_scope(None), \
         patch("app.routers.items_common.resolve_missing_cover", new=resolve):
        resp = admin_client.get("/api/covers/bulk-retry/stream")
    assert resp.status_code == 200
    assert '"type": "done"' in resp.text
    assert seen == [1]


# --- diff review B1 / DR1: a pass where every household failed retries ------

@pytest.mark.asyncio
@pytest.mark.parametrize("fn, target, settings, stamp", [
    ("_abs_sync_pass", "app.services.audiobookshelf.sync",
     {"abs_sync_interval": "daily", "abs_url": "https://abs.example", "abs_token": "t"}, "abs_last_sync"),
    ("_hardcover_sync_pass", "app.services.hardcover.sync_reading_statuses",
     {"hc_sync_interval": "daily", "hardcover_token": "t"}, "hc_last_sync"),
    ("check_price_alerts", "app.services.price_alerts.run_pass",
     {"isbndb_api_key": "k"}, "price_alert_last_run"),
    ("check_release_radar", "app.services.release_radar.run_pass",
     {"hardcover_token": "t"}, "release_radar_last_run"),
])
async def test_an_all_failed_pass_writes_no_stamp_and_retries(fn, target, settings, stamp):
    import app.main as main_mod

    for key, value in settings.items():
        _set(key, value)
    calls = []

    async def boom(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("transient")

    with patch(target, new=boom):
        assert await getattr(main_mod, fn)() is False
        assert _stamp(stamp) is None
        assert await getattr(main_mod, fn)() is False  # the next poll tries again
    assert len(calls) == 2
