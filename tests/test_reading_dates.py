"""The two "I did this now" paths stamp read dates in one place (reading life,
part 3a; T5).

`reading.stamped_dates` is R5's table, used by the status toggle and by
Quick Rate; `reading.stamp_end` stamps a DNF read's `ended_at`. The route
pins are design § 3's three fixes: Read on a `read` item is a no-op, a Quick
Rate rescan keeps the finish date, and starting a re-read replaces the stale
start. Items seeded with a reading state get their reads from
`reading.fit_to_summary`.
"""

import re
from datetime import date

import pytest

from app import household
from app.database import get_db
from app.services import reading
from app.services.wrapups import Period, summarize
from tests.conftest import _insert_item, personal_state

TODAY = "2026-12-08"


def _post(client, item_id, status):
    resp = client.post(f"/api/items/{item_id}/reading-status", data={"status": status})
    assert resp.status_code == 200, resp.text
    return resp


def _reads(db, item_id):
    """Every column of the item's reads, oldest first."""
    return [tuple(r) for r in db.execute(
        "SELECT id, user_id, started_at, ended_at, outcome, created_at FROM user_reads "
        "WHERE item_id = ? ORDER BY id", (item_id,))]


def _seed(db, user_id, title, **state):
    """An item with `state` as its summary and the reads that summary projects."""
    item_id = _insert_item(db, title=title, isbn=None, **state)
    reading.fit_to_summary(db, user_id, item_id)
    db.commit()
    return item_id


# --- R5's table ------------------------------------------------------------------

@pytest.mark.parametrize("old, open_read, new, started, expected", [
    # The same status again moves no date.
    ("read", False, "read", "2025-01-01", {}),
    ("reading", True, "reading", "2025-01-01", {}),
    ("dnf", False, "dnf", None, {}),
    (None, False, "", None, {}),
    # reading: a resume keeps the read; with none it is a new read.
    ("paused", True, "reading", "2025-01-01", {}),
    ("read", False, "reading", "2025-01-01", {"date_started": TODAY, "date_finished": None}),
    ("dnf", False, "reading", "2025-01-01", {"date_started": TODAY, "date_finished": None}),
    (None, False, "reading", None, {"date_started": TODAY, "date_finished": None}),
    # paused stamps no date (slice 2).
    ("reading", True, "paused", "2025-01-01", {}),
    ("want_to_read", False, "paused", None, {}),
    # read closes an open read today; without one it is a one-day read.
    ("reading", True, "read", "2025-01-01", {"date_finished": TODAY}),
    ("reading", True, "read", None, {"date_started": TODAY, "date_finished": TODAY}),
    ("want_to_read", False, "read", "2025-01-01",
     {"date_started": TODAY, "date_finished": TODAY}),
    (None, False, "read", None, {"date_started": TODAY, "date_finished": TODAY}),
    # dnf stamps no summary date (G211); stamp_end stamps the read.
    ("reading", True, "dnf", "2025-01-01", {}),
    ("read", False, "dnf", "2025-01-01", {}),
    # clear.
    ("reading", True, "", "2025-01-01", {"date_started": None, "date_finished": None}),
    ("read", False, "", "2025-01-01", {"date_started": None, "date_finished": None}),
    # want_to_read.
    ("reading", True, "want_to_read", "2025-01-01", {}),
    ("read", False, "want_to_read", "2025-01-01", {}),
])
def test_stamped_dates(old, open_read, new, started, expected):
    assert reading.stamped_dates(old, open_read, new, TODAY, started=started) == expected


# --- the toggle ---------------------------------------------------------------------

class TestToggle:

    def test_read_on_a_read_item_changes_nothing(self, admin_client, admin_user, db):
        item_id = _seed(db, admin_user["id"], "Read Twice", reading_status="read",
                        date_started="2025-01-01", date_finished="2025-02-01")
        before = _reads(db, item_id)
        assert [r[2:5] for r in before] == [("2025-01-01", "2025-02-01", "finished")]
        # codex-M3: the same status again is a no-op, timestamps included.
        stamp = "2021-01-01 00:00:00"
        db.execute("UPDATE items SET updated_at = ? WHERE id = ?", (stamp, item_id))
        db.execute("UPDATE user_item_state SET updated_at = ? WHERE item_id = ?", (stamp, item_id))
        db.commit()

        _post(admin_client, item_id, "read")

        row = personal_state(db, item_id)
        assert (row["date_started"], row["date_finished"]) == ("2025-01-01", "2025-02-01")
        assert _reads(db, item_id) == before
        assert db.execute("SELECT updated_at FROM items WHERE id = ?",
                          (item_id,)).fetchone()[0] == stamp
        assert db.execute("SELECT updated_at FROM user_item_state WHERE item_id = ?",
                          (item_id,)).fetchone()[0] == stamp

    def test_read_again_replaces_the_start_and_keeps_the_first_read(
            self, admin_client, admin_user, db):
        today = date.today().isoformat()
        item_id = _seed(db, admin_user["id"], "Read Again", reading_status="read",
                        date_started="2025-01-01", date_finished="2025-02-01")

        _post(admin_client, item_id, "reading")

        row = personal_state(db, item_id)
        assert (row["reading_status"], row["date_started"], row["date_finished"]) == \
            ("reading", today, None)
        assert [r[2:5] for r in _reads(db, item_id)] == [
            ("2025-01-01", "2025-02-01", "finished"), (today, None, None)]

    def test_dnf_from_an_open_read_stamps_the_read_only(self, admin_client, admin_user, db):
        today = date.today().isoformat()
        item_id = _seed(db, admin_user["id"], "Stopped", reading_status="reading",
                        date_started="2026-01-02")

        _post(admin_client, item_id, "dnf")

        row = personal_state(db, item_id)
        assert (row["reading_status"], row["date_started"], row["date_finished"]) == \
            ("dnf", "2026-01-02", None)
        assert [r[2:5] for r in _reads(db, item_id)] == [("2026-01-02", today, "dnf")]

    def test_dnf_again_after_want_to_read_is_a_second_dnf_read(
            self, admin_client, admin_user, db):
        """codex-B2: the old DNF projects the new `dnf` summary, but the
        status changed, so this is a second attempt. The old stop date stays."""
        today = date.today().isoformat()
        item_id = _seed(db, admin_user["id"], "Stopped Twice", reading_status="dnf",
                        date_started="2024-01-01")
        with get_db() as conn:
            conn.execute("UPDATE user_reads SET ended_at = '2024-02-01' WHERE item_id = ?",
                         (item_id,))

        _post(admin_client, item_id, "want_to_read")
        _post(admin_client, item_id, "dnf")

        assert [r[2:5] for r in _reads(db, item_id)] == [
            ("2024-01-01", "2024-02-01", "dnf"), ("2024-01-01", today, "dnf")]

    def test_dnf_stamps_the_read_it_closed_not_the_latest_closed_read(
            self, admin_client, admin_user, db):
        """codex-B2: `stamp_end` stamps the read the write closed. A finished
        read dated in the future sorts above it; stamping "the latest closed
        read" would find that one and stamp nothing."""
        today = date.today().isoformat()
        item_id = _seed(db, admin_user["id"], "Misdated", reading_status="read",
                        date_started="2030-01-01", date_finished="2030-02-01")

        _post(admin_client, item_id, "reading")
        _post(admin_client, item_id, "dnf")

        assert [r[2:5] for r in _reads(db, item_id)] == [
            ("2030-01-01", "2030-02-01", "finished"), (today, today, "dnf")]

    def test_read_want_to_read_read_on_one_day_is_two_reads(
            self, admin_client, admin_user, db):
        """codex-B2: the second Read stamps the same dates as the first, so
        the first read projects it; it is still a second read."""
        today = date.today().isoformat()
        item_id = _seed(db, admin_user["id"], "Read Twice Today")

        for status in ("read", "want_to_read", "read"):
            _post(admin_client, item_id, status)

        assert [r[2:5] for r in _reads(db, item_id)] == [
            (today, today, "finished"), (today, today, "finished")]

    @pytest.mark.parametrize("state", [
        {"reading_status": "reading", "date_started": "2026-01-02"},
        {"reading_status": "want_to_read"},
    ], ids=["from-an-open-read", "from-want-to-read"])
    def test_paused_stamps_no_date(self, admin_client, admin_user, db, state):
        item_id = _seed(db, admin_user["id"], "Paused", **state)

        _post(admin_client, item_id, "paused")

        row = personal_state(db, item_id)
        assert row["reading_status"] == "paused"
        assert (row["date_started"], row["date_finished"]) == (state.get("date_started"), None)


# --- Quick Rate ---------------------------------------------------------------------

class TestQuickRate:

    def _scan(self, client):
        resp = client.post("/api/scan", data={"isbn": "9780000000705", "mode": "quick_rate"})
        assert resp.status_code == 200 and "Marked as read" in resp.text, resp.text

    def test_a_rescan_of_a_read_item_keeps_its_finish_date(self, admin_client, admin_user, db):
        """The barcode match reads physical `items`, whose `reading_status`
        is frozen NULL; the dates must rest on the reader's own summary,
        which says `read` (codex-R1)."""
        item_id = _insert_item(db, title="Rate Me", isbn="9780000000705", reading_status="read",
                               date_started="2025-01-01", date_finished="2025-02-01")
        reading.fit_to_summary(db, admin_user["id"], item_id)
        db.commit()
        assert db.execute("SELECT reading_status FROM items WHERE id = ?",
                          (item_id,)).fetchone()[0] is None
        before = _reads(db, item_id)

        self._scan(admin_client)

        row = personal_state(db, item_id)
        assert (row["date_started"], row["date_finished"]) == ("2025-01-01", "2025-02-01")
        assert _reads(db, item_id) == before

    def test_closes_an_open_read_today_and_keeps_its_start(self, admin_client, admin_user, db):
        today = date.today().isoformat()
        item_id = _insert_item(db, title="Rate Me", isbn="9780000000705",
                               reading_status="reading", date_started="2026-01-02")
        reading.fit_to_summary(db, admin_user["id"], item_id)
        db.commit()

        self._scan(admin_client)

        row = personal_state(db, item_id)
        assert (row["reading_status"], row["date_started"], row["date_finished"]) == \
            ("read", "2026-01-02", today)
        assert [r[2:5] for r in _reads(db, item_id)] == [("2026-01-02", today, "finished")]


# --- stamp_end ------------------------------------------------------------------------

class TestStampEnd:

    def test_stamps_only_the_named_dnf_read(self, reader, db):
        stopped = _seed(db, reader["id"], "Stopped", reading_status="dnf",
                        date_started="2026-01-02")
        finished = _seed(db, reader["id"], "Finished", reading_status="read",
                         date_started="2026-01-02", date_finished="2026-02-02")

        for item_id in (stopped, finished):
            [(read_id, *_)] = _reads(db, item_id)
            reading.stamp_end(db, reader["id"], read_id, TODAY)
        reading.stamp_end(db, reader["id"], None, TODAY)

        assert [r[2:5] for r in _reads(db, stopped)] == [("2026-01-02", TODAY, "dnf")]
        assert [r[2:5] for r in _reads(db, finished)] == [("2026-01-02", "2026-02-02", "finished")]


# --- stats and wrap-ups count each finish ----------------------------------------------

def test_a_reread_counts_each_finish_and_shows_the_item_once(admin_client, admin_user, db):
    """Stats and wrap-ups count finished reads (app/services/finishes.py): a
    book read twice this year is two finishes and one cover, beside a control."""
    year = date.today().year
    first = f"{year}-01-01"
    item_id = _seed(db, admin_user["id"], "Read Twice", reading_status="read",
                    date_started=first, date_finished=first)
    _seed(db, admin_user["id"], "Control", reading_status="read",
          date_started=first, date_finished=first)

    _post(admin_client, item_id, "reading")
    _post(admin_client, item_id, "read")

    with household.household_scope(1), household.user_scope(admin_user["id"]), \
            get_db() as conn:
        assert reading.history(conn, item_id)["finished"] == 2
        summary = summarize(conn, Period(kind="year", key=str(year), label=str(year)))
    assert summary.finished_total == 3
    assert summary.finished_items == 2
    assert sorted(t["title"] for t in summary.tiles) == ["Control", "Read Twice"]

    html = admin_client.get("/stats").text
    assert f"<title>{year}: 3</title>" in html  # pages.py read_by_year
    kpi = re.sub(r"<[^>]+>", "", html.split('data-testid="stats-finished-year"')[1]
                 .split("</div>")[0])
    assert re.search(r"\b3 read\b", kpi), kpi
