"""Background work runs once per household (Households 1a, T4; design §3).

Each pass checks its cadence once, then runs its body once per household
inside `household_scope(hid)`, and writes its stamp once. ABS is the one pass
that runs once, because `sync()` scopes each library itself. A stub on the
service records the scope its own connection saw. Symbols are patched on the
module that defines them (G37).
"""

from unittest.mock import AsyncMock, patch

import pytest

from app import household
from app.database import get_db
from app.services import cover_queue
from tests.conftest import _add_member, _create_user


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
async def test_abs_sync_runs_once_per_pass(two_households):
    from app.main import _abs_sync_pass

    _set("abs_sync_interval", "daily")
    _set("abs_url", "https://abs.example")
    _set("abs_token", "tok")
    seen = []
    with patch("app.services.audiobookshelf.sync", new=_recorder(seen, result={})):
        assert await _abs_sync_pass() is True
        assert len(seen) == 1  # one call, not one per household
        stamp = _stamp("abs_last_sync")
        assert stamp is not None
        assert await _abs_sync_pass() is False  # inside the interval: no call
    assert len(seen) == 1
    assert _stamp("abs_last_sync") == stamp


@pytest.mark.asyncio
async def test_abs_sync_pass_with_an_error_result_writes_no_stamp(two_households):
    from app.main import _abs_sync_pass

    _set("abs_sync_interval", "daily")
    _set("abs_url", "https://abs.example")
    _set("abs_token", "tok")
    calls = []

    async def down(*args, **kwargs):
        calls.append(1)
        return {"error": "Failed to connect: HTTP 500"}

    with patch("app.services.audiobookshelf.sync", new=down):
        assert await _abs_sync_pass() is False
        assert _stamp("abs_last_sync") is None
        assert await _abs_sync_pass() is False  # the next poll calls again
    assert len(calls) == 2


# The Hardcover pass is per user (Households 2b, D13): each user with an
# effective token, in each household they belong to, under both scopes.

def _scope_pair():
    with get_db() as conn:
        row = conn.execute("SELECT household_id, user_id FROM temp._scope").fetchone()
    return (row[0], row[1]) if row else (None, None)


def _hc_recorder(seen, fail_for=()):
    """Record (token, household, user) from the stub's own connection (G115:
    record, do not rely on a raise). Raise for the users in `fail_for`."""
    async def run(token, *args, **kwargs):
        hid, uid = _scope_pair()
        seen.append((token, hid, uid))
        if uid in fail_for:
            raise RuntimeError(f"boom for {uid}")
    return run


def _user_stamp(uid):
    with get_db() as db:
        row = db.execute(
            "SELECT value FROM user_settings WHERE user_id = ? AND key = 'hc_last_sync'", (uid,)
        ).fetchone()
    return row[0] if row else None


@pytest.fixture
def hc_readers(two_households):
    """A: the lowest-id server admin, in both libraries, no token of their own.
    B: a member of library 2 only, with their own token. C: a member of
    library 1 with no token."""
    from app.services import user_settings
    from tests.conftest import _add_member, _create_user

    a = _create_user("hc-a", "password123", "A", "admin")["id"]
    b = _create_user("hc-b", "password123", "B", "editor")["id"]
    c = _create_user("hc-c", "password123", "C", "editor")["id"]
    with get_db() as db:
        _add_member(db, a, household_id=2, role="member")
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (b,))
        user_settings.put(db, b, "hardcover_token", "tok-b")
    _set("hc_sync_interval", "daily")
    _set("hardcover_token", "tok-instance")
    return a, b, c


@pytest.mark.asyncio
async def test_hardcover_sync_runs_each_user_in_each_of_their_households(hc_readers):
    from app.main import _hardcover_sync_pass

    a, b, c = hc_readers
    seen = []
    with patch("app.services.hardcover.sync_reading_statuses", new=_hc_recorder(seen)):
        assert await _hardcover_sync_pass() is True
        assert seen == [("tok-instance", 1, a), ("tok-instance", 2, a), ("tok-b", 2, b)]
        assert _user_stamp(a) is not None and _user_stamp(b) is not None
        assert _user_stamp(c) is None  # no effective token: never visited
        assert await _hardcover_sync_pass() is False  # both inside the interval
    assert len(seen) == 3


@pytest.mark.asyncio
async def test_a_user_inside_the_interval_is_skipped_while_another_runs(hc_readers):
    from app.main import _hardcover_sync_pass

    a, b, _ = hc_readers
    seen = []
    with patch("app.services.hardcover.sync_reading_statuses", new=_hc_recorder(seen)):
        assert await _hardcover_sync_pass() is True
        _set_user_stamp(b, "0")  # B's last sync is long ago; A's is fresh
        seen.clear()
        assert await _hardcover_sync_pass() is True
    assert seen == [("tok-b", 2, b)]


def _set_user_stamp(uid, value):
    from app.services import user_settings
    with get_db() as db:
        user_settings.put(db, uid, "hc_last_sync", value)


@pytest.mark.asyncio
async def test_a_user_whose_every_household_failed_is_not_stamped(hc_readers):
    from app.main import _hardcover_sync_pass

    a, b, _ = hc_readers
    seen = []
    with patch("app.services.hardcover.sync_reading_statuses", new=_hc_recorder(seen, fail_for={b})):
        assert await _hardcover_sync_pass() is True  # A succeeded
        assert _user_stamp(a) is not None
        assert _user_stamp(b) is None
        seen.clear()
        assert await _hardcover_sync_pass() is False  # B retried on the next poll, fails again
    assert seen == [("tok-b", 2, b)]


@pytest.mark.asyncio
@pytest.mark.parametrize("moves_in,visited", [(2, [1, 2]), (1, [1])], ids=["last", "first"])
async def test_an_account_change_in_one_household_leaves_the_reader_due(
        two_households, monkeypatch, caplog, moves_in, visited):
    """The real sync, so the flag the pass reads is the one the service sends.
    A success in library 1 must not stamp the reader when library 2's fetch
    spans the change, and no later library may run on the old token."""
    from app.main import _hardcover_sync_pass
    from app.services import hardcover as hc
    from app.services import user_settings
    from tests.conftest import _add_member, _create_user

    uid = _create_user("hc-mover", "password123", "Mover", "admin")["id"]
    other = _create_user("hc-other", "password123", "Other", "editor")["id"]
    with get_db() as db:
        _add_member(db, uid, household_id=2, role="member")
        user_settings.put(db, uid, "hardcover_token", "tok-old")
        user_settings.put(db, other, "hardcover_token", "tok-other")
    _set("hc_sync_interval", "daily")
    accounts = {"tok-old": 1, "tok-new": 99, "tok-other": 5}
    seen = []

    async def account_of(token):
        return accounts[token]

    async def books(token, hc_id, status_ids=None, client=None):
        hid, reader = _scope_pair()
        seen.append((reader, hid, hc_id))
        if token == "tok-old" and hid == moves_in:
            with get_db() as db:
                user_settings.put(db, uid, "hardcover_token", "tok-new")
            await hc.bind_account("tok-new", uid)
        return []

    monkeypatch.setattr(hc, "get_user_id", account_of)
    monkeypatch.setattr(hc, "get_user_books", books)
    assert await _hardcover_sync_pass() is True  # the other reader is unaffected
    assert "Hardcover account changed during the sync" in caplog.text
    assert [s for s in seen if s[0] == uid] == [(uid, hid, 1) for hid in visited]
    assert _user_stamp(uid) is None
    assert _user_stamp(other) is not None
    with get_db() as db:
        assert user_settings.get(db, uid, "hardcover_account_id") == "99"

    seen.clear()
    assert await _hardcover_sync_pass() is True  # the very next poll
    assert seen == [(uid, 1, 99), (uid, 2, 99)]
    assert _user_stamp(uid) is not None


def _server_admin(username="srv-admin", also_in=()):
    """A server admin who owns library 1 and is a member of each of `also_in`
    (the server-wide URL reaches exactly those libraries' unrouted loans)."""
    uid = _create_user(username, "password123", "Server Admin", "admin")["id"]
    with get_db() as db:
        for hid in also_in:
            _add_member(db, uid, household_id=hid, role="member")
    return uid


@pytest.mark.asyncio
@pytest.mark.parametrize("admin_in_2, expected", [
    (False, {"Book 1"}),  # library 2 has no server admin: its loan is in no digest
    (True, {"Book 1", "Book 2"}),
])
async def test_loan_reminders_read_each_household_into_one_digest(two_households, admin_in_2, expected):
    from app.main import check_loan_reminders

    _server_admin(also_in=(2,) if admin_in_2 else ())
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
        assert {line.split(" — ")[0] for line in send.await_args.args[2].split("\n")} == expected
        # No early return on the server-wide stamp any more (T13): the pass
        # reads again, and the stamp only holds back the server-wide send.
        assert await check_loan_reminders() is False
    assert seen == [1, 2, 1, 2]
    send.assert_awaited_once()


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
async def test_price_alerts_one_household_raising_does_not_stop_the_next(two_households):
    """codex-R3: library 1's pass raises, library 2's still runs, the pass is
    stamped, and the summary is library 2's alone."""
    from app.main import check_price_alerts

    _set("isbndb_api_key", "test-key")
    seen = []
    one = {"looked_up": 3, "failed": 1, "failed_status": 503, "drops": 0, "sent": False}
    with patch("app.services.price_alerts.run_pass", new=_recorder(seen, one, fail_in=1)):
        assert await check_price_alerts() is True
    assert seen == [1, 2]
    assert _stamp("price_alert_last_run") is not None
    import json
    assert json.loads(_stamp("price_alert_last_summary")) == {
        "looked_up": 3, "failed": 1, "status": 503,
    }


# Households 3 (notify routing): each library's price-drop digest goes to its
# own owners and members, and to the server-wide URL only when a server admin
# belongs to that library. The stub records the targets per scope (G115).

SERVER_URL = "https://ntfy.example/server-wide"
MEMBER_URL = "https://ntfy.example/member-of-second"


def _target_recorder(seen):
    async def run(*args, targets, library=None, **kwargs):
        seen.append((_scope_now(), targets, library))
        return {"looked_up": 0, "failed": 0, "failed_status": None, "drops": 0, "sent": False}
    return run


@pytest.fixture
def routed(two_households):
    """A server admin who owns library 1 only, and a member of library 2 (a
    viewer of library 1) with a URL of their own."""
    from app.services import user_settings

    _set("isbndb_api_key", "test-key")
    _set("notify_url", SERVER_URL)
    admin = _create_user("admin", "password123", "Admin", "admin")["id"]
    member = _create_user("bob", "password123", "Bob", "viewer")["id"]
    with get_db() as db:
        _add_member(db, member, household_id=2, role="member")
        user_settings.put(db, member, "notify_url", MEMBER_URL)
        first = db.execute("SELECT name FROM households WHERE id = 1").fetchone()[0]
    return admin, member, first


@pytest.mark.asyncio
async def test_price_alerts_route_each_library_to_its_own_people(routed):
    from app.main import check_price_alerts

    _, _, first = routed
    seen = []
    with patch("app.services.price_alerts.run_pass", new=_target_recorder(seen)):
        assert await check_price_alerts() is True
    assert seen == [
        (1, [(SERVER_URL, "ntfy", "en")], first),
        (2, [(MEMBER_URL, "ntfy", "en")], "Second"),
    ]
    assert all(SERVER_URL not in [u for u, *_ in targets] for hid, targets, _ in seen if hid == 2)


@pytest.mark.asyncio
async def test_price_alerts_reach_the_server_wide_url_for_an_admin_member(routed):
    from app.main import check_price_alerts

    admin, _, _ = routed
    with get_db() as db:
        _add_member(db, admin, household_id=2, role="member")
    seen = []
    with patch("app.services.price_alerts.run_pass", new=_target_recorder(seen)):
        assert await check_price_alerts() is True
    assert [(hid, targets) for hid, targets, _ in seen] == [
        (1, [(SERVER_URL, "ntfy", "en")]),
        (2, [(MEMBER_URL, "ntfy", "en"), (SERVER_URL, "ntfy", "en")]),
    ]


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


_RADAR_ZERO = {"checked": 0, "not_found": 0, "failed": 0, "outcome": "complete",
               "new": 0, "reminded": 0, "sent": False}


def _radar_recorder(seen):
    async def run(*args, targets, library=None, **kwargs):
        seen.append((_scope_now(), targets, library))
        return dict(_RADAR_ZERO)
    return run


@pytest.mark.asyncio
async def test_release_radar_routes_each_library_to_its_own_people(routed):
    from app.main import check_release_radar

    _, _, first = routed
    _set("hardcover_token", "tok")
    seen = []
    with patch("app.services.release_radar.run_pass", new=_radar_recorder(seen)):
        assert await check_release_radar() is True
    assert seen == [
        (1, [(SERVER_URL, "ntfy", "en")], first),
        (2, [(MEMBER_URL, "ntfy", "en")], "Second"),
    ]


@pytest.mark.asyncio
async def test_release_radar_reaches_the_server_wide_url_for_an_admin_member(routed):
    from app.main import check_release_radar

    admin, _, _ = routed
    _set("hardcover_token", "tok")
    with get_db() as db:
        _add_member(db, admin, household_id=2, role="member")
    seen = []
    with patch("app.services.release_radar.run_pass", new=_radar_recorder(seen)):
        assert await check_release_radar() is True
    assert [(hid, targets) for hid, targets, _ in seen] == [
        (1, [(SERVER_URL, "ntfy", "en")]),
        (2, [(MEMBER_URL, "ntfy", "en"), (SERVER_URL, "ntfy", "en")]),
    ]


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

    async def resolve(item_id, client, hints=None, dropped=None, expected=None):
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


@pytest.mark.asyncio
async def test_an_all_failed_hardcover_pass_writes_no_stamp_and_retries(hc_readers):
    """The `_hardcover_sync_pass` row of the case above, keyed on each user's
    own stamp since Households 2b."""
    from app.main import _hardcover_sync_pass

    a, b, _ = hc_readers
    seen = []
    with patch("app.services.hardcover.sync_reading_statuses", new=_hc_recorder(seen, fail_for={a, b})):
        assert await _hardcover_sync_pass() is False
        assert _user_stamp(a) is None and _user_stamp(b) is None
        assert await _hardcover_sync_pass() is False
    assert len(seen) == 6


# ---------------------------------------------------------------------------
# Loan digests routed to the lender (Households 2b, D19)
# ---------------------------------------------------------------------------


def _loan(hid, title, lent_by):
    """An overdue loan of one item in library `hid`, lent by `lent_by`."""
    from tests.conftest import _insert_item

    with household.household_scope(hid), get_db() as db:
        item_id = _insert_item(db, title=title, isbn=f"97890{hid}{abs(hash(title)) % 10**7:07d}")
        db.execute("UPDATE items SET household_id = ? WHERE id = ?", (hid, item_id))
        borrower = db.execute(
            "INSERT INTO borrowers (name, household_id) VALUES (?, ?)", (f"B-{title}", hid)
        ).lastrowid
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out, lent_by) "
            "VALUES (?, ?, datetime('now', '-60 days'), ?)",
            (item_id, borrower, lent_by),
        )


@pytest.fixture
def lenders(two_households):
    """P: owner of library 1 and member of library 2, with a notify URL.
    Q: member of library 2 only, with a notify URL. Server-wide URL set, and
    a server admin (no URL of their own) who owns library 1 only, so the
    server-wide URL reaches library 1's unrouted loans and not library 2's."""
    from app.services import user_settings
    from tests.conftest import _add_member, _create_user

    _server_admin("lend-admin")
    p = _create_user("lend-p", "password123", "P", "editor")["id"]
    q = _create_user("lend-q", "password123", "Q", "editor")["id"]
    with get_db() as db:
        _add_member(db, p, household_id=2, role="member")
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (q,))
        user_settings.put(db, p, "notify_url", "https://p.example/t")
        user_settings.put(db, q, "notify_url", "https://q.example/t")
    _set("notify_url", "https://server.example/t")
    return p, q


def _sent_lines(send):
    """{url: set of loan titles} from the recorded sends (G115: a list, not a raise)."""
    out = {}
    for call in send.await_args_list:
        out.setdefault(call.args[0], set()).update(
            line.split(" — ")[0] for line in call.args[2].split("\n")
        )
    return out


def _lender_stamp(uid):
    with get_db() as db:
        row = db.execute(
            "SELECT value FROM user_settings WHERE user_id = ? AND key = 'loan_reminder_last_sent'",
            (uid,),
        ).fetchone()
    return row[0] if row else None


@pytest.mark.asyncio
async def test_each_lenders_digest_crosses_their_libraries_and_each_loan_goes_once(lenders):
    from app.main import check_loan_reminders

    p, q = lenders
    _loan(1, "P-one", p)
    _loan(2, "P-two", p)
    _loan(2, "Q-two", q)
    _loan(1, "Q-in-lib1", q)  # Q is not in library 1: goes server-wide
    _loan(1, "Nobody", None)
    send = AsyncMock(return_value=True)
    with patch("app.services.notify.send_notification", new=send):
        assert await check_loan_reminders() is True
    got = _sent_lines(send)
    assert got == {
        "https://p.example/t": {"P-one", "P-two"},
        "https://q.example/t": {"Q-two"},
        "https://server.example/t": {"Q-in-lib1", "Nobody"},
    }
    bodies = [c.args[2] for c in send.await_args_list]
    titles = [t for b in bodies for t in (line.split(" — ")[0] for line in b.split("\n"))]
    assert sorted(titles) == sorted(set(titles))  # exactly once: no overlap
    assert len(titles) == 5  # and the union is every loan
    assert _lender_stamp(p) and _lender_stamp(q) and _stamp("loan_reminder_last_sent")


def _unrouted_loans(lenders, admin_role_in_2=None):
    """From-R (library 1, lender with no URL), From-viewer-Q (library 2, lender
    a viewer there) and P-gone (library 2, lender no longer a member): none has
    a lender route. With `admin_role_in_2`, the fixture's server admin also
    holds that role in library 2."""
    p, q = lenders
    r = _create_user("lend-r", "password123", "R", "editor")["id"]  # no URL
    with get_db() as db:
        db.execute("UPDATE household_members SET role = 'viewer' WHERE user_id = ?", (q,))
        if admin_role_in_2:
            admin = db.execute("SELECT id FROM users WHERE username = 'lend-admin'").fetchone()[0]
            _add_member(db, admin, household_id=2, role=admin_role_in_2)
    _loan(1, "From-R", r)
    _loan(2, "From-viewer-Q", q)
    with get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ? AND household_id = 2", (p,))
    _loan(2, "P-gone", p)


@pytest.mark.asyncio
@pytest.mark.parametrize("admin_role_in_2", [None, "viewer"])
async def test_unrouted_loans_skip_the_server_wide_url_in_a_library_no_admin_owns_or_joins(
        lenders, admin_role_in_2):
    """A server admin who is only a viewer of library 2 does not open it to
    the server-wide URL: viewers do not see private items."""
    from app.main import check_loan_reminders

    _unrouted_loans(lenders, admin_role_in_2)
    send = AsyncMock(return_value=True)
    with patch("app.services.notify.send_notification", new=send):
        assert await check_loan_reminders() is True
    assert _sent_lines(send) == {"https://server.example/t": {"From-R"}}


@pytest.mark.asyncio
@pytest.mark.parametrize("admin_role_in_2", ["member", "owner"])
async def test_unrouted_loans_go_server_wide_in_a_library_an_admin_owns_or_joins(
        lenders, admin_role_in_2):
    from app.main import check_loan_reminders

    _unrouted_loans(lenders, admin_role_in_2)
    send = AsyncMock(return_value=True)
    with patch("app.services.notify.send_notification", new=send):
        assert await check_loan_reminders() is True
    assert _sent_lines(send) == {"https://server.example/t": {"From-R", "From-viewer-Q", "P-gone"}}


@pytest.mark.asyncio
@pytest.mark.parametrize("admin_in_2", [False, True])
async def test_a_routed_library_2_loan_goes_to_its_lender_whether_or_not_an_admin_is_there(
        lenders, admin_in_2):
    from app.main import check_loan_reminders

    p, q = lenders
    if admin_in_2:
        with get_db() as db:
            admin = db.execute("SELECT id FROM users WHERE username = 'lend-admin'").fetchone()[0]
            _add_member(db, admin, household_id=2, role="member")
    _loan(2, "Q-two", q)
    send = AsyncMock(return_value=True)
    with patch("app.services.notify.send_notification", new=send):
        assert await check_loan_reminders() is True
    assert _sent_lines(send) == {"https://q.example/t": {"Q-two"}}
    assert _lender_stamp(q) is not None and _stamp("loan_reminder_last_sent") is None


@pytest.mark.asyncio
async def test_no_server_wide_url_still_sends_to_lenders_and_drops_the_rest(lenders):
    from app.main import check_loan_reminders

    p, q = lenders
    with get_db() as db:
        db.execute("DELETE FROM settings WHERE key = 'notify_url'")
    _loan(1, "P-one", p)
    _loan(1, "Unrouted", None)
    send = AsyncMock(return_value=True)
    with patch("app.services.notify.send_notification", new=send):
        assert await check_loan_reminders() is True
    assert _sent_lines(send) == {"https://p.example/t": {"P-one"}}
    assert _stamp("loan_reminder_last_sent") is None


@pytest.mark.asyncio
async def test_a_lender_inside_their_day_gets_nothing_and_does_not_fall_through(lenders):
    import time

    from app.main import check_loan_reminders
    from app.services import user_settings

    p, q = lenders
    with get_db() as db:
        user_settings.put(db, p, "loan_reminder_last_sent", str(time.time()))
    _loan(1, "P-one", p)
    _loan(2, "Q-two", q)
    send = AsyncMock(return_value=True)
    with patch("app.services.notify.send_notification", new=send):
        assert await check_loan_reminders() is True
    assert _sent_lines(send) == {"https://q.example/t": {"Q-two"}}  # P's loan is nowhere


@pytest.mark.asyncio
async def test_a_failed_lender_send_stamps_nothing_and_does_not_stop_the_others(lenders):
    from app.main import check_loan_reminders

    p, q = lenders
    _loan(1, "P-one", p)
    _loan(2, "Q-two", q)
    _loan(1, "Nobody", None)

    async def send(url, title, body, fmt):
        calls.append(url)
        return url != "https://p.example/t"

    calls = []
    with patch("app.services.notify.send_notification", new=send):
        assert await check_loan_reminders() is True
    assert calls == ["https://p.example/t", "https://q.example/t", "https://server.example/t"]
    assert _lender_stamp(p) is None
    assert _lender_stamp(q) is not None


@pytest.mark.asyncio
async def test_a_fresh_server_wide_stamp_does_not_silence_a_lender(lenders):
    import time

    from app.main import check_loan_reminders

    p, q = lenders
    _set("loan_reminder_last_sent", str(time.time()))
    _loan(1, "P-one", p)
    _loan(1, "Nobody", None)
    send = AsyncMock(return_value=True)
    with patch("app.services.notify.send_notification", new=send):
        assert await check_loan_reminders() is True
    assert _sent_lines(send) == {"https://p.example/t": {"P-one"}}  # server-wide held back



@pytest.mark.asyncio
async def test_an_unparseable_stored_lender_url_does_not_stop_the_others(lenders):
    """A URL saved before validation was tightened (diff review B1): the real
    sender answers False for it, and the lenders after it and the server-wide
    digest still go out."""
    from app.main import check_loan_reminders
    from app.services import notify, user_settings

    p, q = lenders
    with get_db() as db:
        user_settings.put(db, p, "notify_url", "http://ntfy.local:abc/topic")
    _loan(1, "P-one", p)
    _loan(2, "Q-two", q)
    _loan(1, "Nobody", None)
    assert await notify.send_notification("http://ntfy.local:abc/topic", "t", "m") is False

    posted = []

    async def send(self, request, *args, **kwargs):
        import httpx
        posted.append(str(request.url))
        return httpx.Response(200, request=request)

    # The real client builds the request (where InvalidURL is raised); only
    # the transport is stubbed.
    with patch("httpx.AsyncClient.send", new=send):
        assert await check_loan_reminders() is True
    assert posted == ["https://q.example/t", "https://server.example/t"]
    assert _lender_stamp(p) is None and _lender_stamp(q) is not None


@pytest.mark.asyncio
async def test_a_raising_lender_send_does_not_stop_the_others(lenders):
    """Anything a lender's send or stamp raises (a lender deleted mid-send
    fails the stamp's foreign key) is that lender's alone (diff review B1)."""
    from app.main import check_loan_reminders

    p, q = lenders
    _loan(1, "P-one", p)
    _loan(2, "Q-two", q)
    _loan(1, "Nobody", None)
    calls = []

    async def send(url, title, body, fmt):
        calls.append(url)
        if url == "https://p.example/t":
            raise RuntimeError("boom")
        return True

    with patch("app.services.notify.send_notification", new=send):
        assert await check_loan_reminders() is True
    assert calls == ["https://p.example/t", "https://q.example/t", "https://server.example/t"]
    assert _lender_stamp(p) is None and _lender_stamp(q) is not None


@pytest.mark.asyncio
async def test_a_raising_lender_send_logs_the_type_and_never_the_text(lenders, caplog):
    """G76: an exception's text can carry the URL and its credentials."""
    from app.main import check_loan_reminders

    p, _q = lenders
    _loan(1, "P-one", p)
    secret = "https://u:pw@ntfy.example/owner-secret?auth=tok"

    async def send(url, title, body, fmt):
        raise RuntimeError(f"boom {secret}")

    with patch("app.services.notify.send_notification", new=send):
        with caplog.at_level("DEBUG"):
            await check_loan_reminders()
    text = "\n".join(
        r.getMessage() + (str(r.exc_info[1]) if r.exc_info else "") for r in caplog.records
    )
    assert "RuntimeError" in text
    for leak in ("u:pw", "owner-secret", "auth=tok", "boom"):
        assert leak not in text


@pytest.mark.asyncio
async def test_a_failed_me_lookup_writes_no_stamp_and_retries(hc_readers):
    """Diff review (codex B2): the real service answers a failed `me` lookup
    with an error dict. That must not take the success stamp."""
    from app.main import _hardcover_sync_pass
    from app.services import hardcover as hc_svc

    a, b, _ = hc_readers
    lookup = AsyncMock(return_value=None)
    with patch.object(hc_svc, "get_user_id", new=lookup):
        assert await _hardcover_sync_pass() is False
        assert _user_stamp(a) is None and _user_stamp(b) is None
        calls = lookup.await_count
        assert await _hardcover_sync_pass() is False
    assert lookup.await_count > calls  # retried on the next poll
