"""Paused and did-not-finish (reading life, part 2; T4).

Pins what the two states do on the item page and where they must not show:
neither moves a summary date or records a finished read, the Pause / Did not finish
row appears only while a book is in progress, every stored status has a
marker on the card and the row, and neither counts as finished or as in
progress. Each exclusion pin seeds a control row that must appear, so it
cannot pass on an empty read (G48).
"""

import json
import re
from datetime import date

import pytest

from app import household
from app.config import READING_STATUSES
from app.database import get_db
from app.services import reading
from app.services import home_dashboard
from app.services.wrapups import Period, latest_period, summarize
from tests.conftest import (
    _create_user, _insert_item, _write_state, personal_state, signed_in,
)


def _post(client, item_id, status):
    resp = client.post(f"/api/items/{item_id}/reading-status", data={"status": status})
    assert resp.status_code == 200, resp.text
    return resp


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]["message"]


def _reads(db, item_id):
    """The item's reads, oldest first, as (outcome, started_at, ended_at)."""
    return [tuple(r) for r in db.execute(
        "SELECT outcome, started_at, ended_at FROM user_reads WHERE item_id = ? ORDER BY id",
        (item_id,))]


def _tag(html, testid):
    """The opening tag of the element carrying `data-testid=testid`, or None."""
    m = re.search(r'<button\b[^>]*data-testid="%s"[^>]*>' % testid, html, re.S)
    return m.group(0) if m else None


# --- dates and log -------------------------------------------------------------

class TestDatesAndLog:

    def test_pause_and_stop_keep_the_start_date_and_reading_again_starts_a_new_read(
            self, admin_client, db):
        """Paused and DNF move no summary date; DNF stamps today on the read's
        `ended_at` only. Reading after a DNF has no open read to resume, so
        it is a new read with today's start (R5)."""
        today = date.today().isoformat()
        item_id = _insert_item(db, title="Paused Book", isbn=None,
                               reading_status="reading", date_started="2026-01-02")
        db.commit()

        for status, toast, reads in (
                ("paused", "Status: Paused", [(None, "2026-01-02", None)]),
                ("dnf", "Status: Did not finish", [("dnf", "2026-01-02", today)])):
            resp = _post(admin_client, item_id, status)
            row = personal_state(db, item_id)
            assert row["reading_status"] == status
            assert row["date_started"] == "2026-01-02"
            assert row["date_finished"] is None
            assert _reads(db, item_id) == reads
            assert _toast(resp) == toast

        _post(admin_client, item_id, "reading")
        row = personal_state(db, item_id)
        assert row["reading_status"] == "reading"
        assert row["date_started"] == today
        assert row["date_finished"] is None
        assert _reads(db, item_id) == [("dnf", "2026-01-02", today), (None, today, None)]

    def test_read_to_dnf_keeps_the_finish_date(self, admin_client, db):
        item_id = _insert_item(db, title="Finished Then Not", isbn=None, reading_status="read",
                               date_started="2025-04-01", date_finished="2025-05-05",
                               with_read=False)
        db.commit()

        _post(admin_client, item_id, "dnf")

        row = personal_state(db, item_id)
        assert row["reading_status"] == "dnf"
        assert row["date_started"] == "2025-04-01"
        assert row["date_finished"] == "2025-05-05"
        assert _reads(db, item_id) == [("dnf", "2025-04-01", date.today().isoformat())]


# --- the item-page control -------------------------------------------------------

class TestSecondaryRow:

    @pytest.fixture
    def item_id(self, admin_client, db):
        item_id = _insert_item(db, title="Control Book", isbn=None)
        db.commit()
        return item_id

    @pytest.mark.parametrize("status", ["reading", "paused", "dnf"])
    def test_shown_while_in_progress_with_the_active_one_pressed(self, admin_client, item_id, status):
        html = _post(admin_client, item_id, status).text
        paused, dnf = _tag(html, "status-paused"), _tag(html, "status-dnf")
        assert paused is not None and dnf is not None
        assert f'id="status-paused-{item_id}"' in paused
        assert f'id="status-dnf-{item_id}"' in dnf
        # Each settles its own swap destination (G54).
        for tag in (paused, dnf):
            assert 'hx-target="#reading-status-section"' in tag
            assert 'hx-swap="outerHTML"' in tag
            assert "bg-shelf-success" not in tag  # G126
        assert ('aria-pressed="true"' in paused) == (status == "paused")
        assert ('aria-pressed="true"' in dnf) == (status == "dnf")
        assert 'aria-pressed="false"' in (dnf if status == "paused" else paused)
        assert re.search(r'data-testid="status-paused"[^>]*>\s*Paused\s*</button>', html, re.S)
        assert re.search(r'data-testid="status-dnf"[^>]*>\s*Did not finish\s*</button>', html, re.S)

    @pytest.mark.parametrize("status", ["want_to_read", "read", ""])
    def test_absent_for_every_other_state(self, admin_client, item_id, status):
        html = _post(admin_client, item_id, status).text
        assert 'id="reading-status-section"' in html  # the control row: the fragment rendered
        assert 'data-testid="status-paused"' not in html
        assert 'data-testid="status-dnf"' not in html

    def test_one_button_per_reading_status(self, admin_client, item_id):
        """R3: the primary row is hand-written, so a sixth status must red this
        rather than silently miss a button."""
        html = _post(admin_client, item_id, "reading").text
        values = re.findall(r"""<button\b[^>]*hx-vals='\{"status":"([^"]*)"\}'""", html, re.S)
        assert sorted(v for v in values if v) == sorted(READING_STATUSES)

    def test_a_disc_gets_its_own_words(self, admin_client, db):
        item_id = _insert_item(db, title="Disc", isbn=None, media_type="dvd")
        db.commit()
        html = _post(admin_client, item_id, "paused").text
        assert "Stopped watching" in html
        assert "Did not finish" not in html


# --- markers -----------------------------------------------------------------------

_CARD_DOT = re.compile(r'<div class="absolute top-2 right-2 z-10 w-3 h-3 rounded-full shadow([^"]*)"')
_ROW_DOT = re.compile(r'<span class="w-2\.5 h-2\.5 rounded-full ([^"]*) inline-block"')


def _colour_classes(classes):
    return {c for c in classes.split() if c.startswith(("bg-shelf-", "ring-shelf-"))}


class TestMarkers:

    def _markers(self, client, db, status):
        _insert_item(db, title=f"Marker {status}", isbn=None, reading_status=status)
        db.commit()
        html = client.get("/api/search?view=list&page=1").text
        grid, _, rows = html.partition("viewMode === 'list'")
        assert f"Marker {status}" in grid and f"Marker {status}" in rows
        card, row = _CARD_DOT.findall(grid), _ROW_DOT.findall(rows)
        assert len(card) == 1 and len(row) == 1, (card, row)
        return _colour_classes(card[0]), _colour_classes(row[0])

    @pytest.mark.parametrize("status", READING_STATUSES)
    def test_every_status_has_a_coloured_dot(self, admin_client, db, status):
        card, row = self._markers(admin_client, db, status)
        assert card, f"{status}: card dot has no colour"
        assert row, f"{status}: row dot has no colour"
        assert card == row

    def test_paused_and_dnf_differ_by_shape(self, admin_client, db):
        paused = self._markers(admin_client, db, "paused")[0]
        db.execute("DELETE FROM user_item_state")
        db.execute("DELETE FROM items")
        db.commit()
        dnf = self._markers(admin_client, db, "dnf")[0]
        assert paused == {"bg-shelf-muted"}
        assert dnf == {"bg-shelf-card", "ring-shelf-muted"}


# --- exclusions ----------------------------------------------------------------------

def _stopped(db, title, status, date_finished, **kw):
    return _insert_item(db, title=title, isbn=None, reading_status=status,
                        date_started="2026-01-01", date_finished=date_finished, **kw)


class TestNotFinished:

    def test_stats_finished_figures(self, admin_client, db, monkeypatch):
        from app.routers import pages
        monkeypatch.setattr(pages, "_today", lambda: date(2026, 6, 15))
        _stopped(db, "Control Read", "read", "2026-06-10")
        _stopped(db, "Paused Mid", "paused", "2026-06-05")
        _stopped(db, "Stopped Mid", "dnf", "2026-06-07")
        db.commit()

        html = admin_client.get("/stats").text

        assert "<title>2026: 1</title>" in html  # books read per year (pages.py read_by_year)
        month = html.split('data-testid="chart-read-month"')[1].split('data-testid="chart-rating"')[0]
        assert "<title>Jun: 1</title>" in month  # books read per month (read_by_month)
        kpi = re.sub(r"<[^>]+>", "", html.split('data-testid="stats-finished-year"')[1].split("</div>")[0])
        assert re.search(r"\b1 read\b", kpi), kpi

    def test_wrapup_summary(self, reader, db):
        _stopped(db, "Control One", "read", "2026-03-10", authors="Control Author")
        _stopped(db, "Control Two", "read", "2026-03-11", authors="Control Author")
        for i, status in enumerate(("paused", "dnf", "dnf")):
            _stopped(db, f"Stopped {i}", status, f"2026-03-0{i + 1}", authors="Stopped Author")
        db.commit()

        summary = summarize(db, Period(kind="month", key="2026-03", label="March 2026"))

        assert summary.finished_total == 2
        assert summary.showing == "finished"
        assert {t["title"] for t in summary.tiles} == {"Control One", "Control Two"}
        assert summary.top_author == ("Control Author", 2)

    def test_wrapup_latest_period(self, reader, db):
        _stopped(db, "Control", "read", "2026-03-10", created_at="2020-01-01 00:00:00")
        _stopped(db, "Paused Later", "paused", "2026-04-01", created_at="2020-01-01 00:00:00")
        _stopped(db, "Stopped Later", "dnf", "2026-05-01", created_at="2020-01-01 00:00:00")
        db.commit()

        assert latest_period(db, date(2026, 6, 15)).key == "2026-03"

    def test_wrapup_picker_ignores_stopped_finish_dates(self, reader, db):
        from app.services.wrapups import filled_periods

        _stopped(db, "Old Stopped", "dnf", "2019-05-01", created_at="2025-01-01 00:00:00")
        _stopped(db, "Old Paused", "paused", "2018-05-01", created_at="2025-01-01 00:00:00")
        _stopped(db, "Control Read", "read", "2024-03-10", created_at="2025-01-01 00:00:00")
        db.commit()

        assert filled_periods(db) == {"2025", "2025-01", "2024", "2024-03"}

    def test_home_strips(self):
        alice = _create_user("alice", "password123", "Alice", "editor")
        with get_db() as conn:
            ids = {s: _insert_item(conn, title=f"Home {s}", isbn=None)
                   for s in ("reading", "want_to_read", "paused", "dnf")}
            for status, item_id in ids.items():
                _write_state(conn, alice["id"], item_id, {"reading_status": status})

        with household.user_scope(alice["id"]), get_db() as conn:
            summary = home_dashboard.dashboard_summary(conn)

        assert [r["id"] for r in summary["in_progress_items"]] == [ids["reading"]]
        assert [r["id"] for r in summary["want_to_items"]] == [ids["want_to_read"]]

    def test_reading_history(self, admin_client, admin_user, db):
        control = _insert_item(db, title="Control", isbn=None, reading_status="reading")
        stopped = _insert_item(db, title="Stopped", isbn=None, reading_status="reading")
        db.commit()

        _post(admin_client, control, "read")
        _post(admin_client, stopped, "paused")
        _post(admin_client, stopped, "dnf")

        with household.household_scope(1), household.user_scope(admin_user["id"]), get_db() as conn:
            done = reading.history(conn, control)
            gave_up = reading.history(conn, stopped)
        # A DNF is listed in the history and never counted as finished.
        assert [r["outcome"] for r in done["reads"]] == ["finished"]
        assert done["finished"] == 1
        assert [r["outcome"] for r in gave_up["reads"]] == ["dnf"]
        assert gave_up["finished"] == 0


# --- viewer and visibility -----------------------------------------------------------

def test_a_viewer_stops_a_book_on_their_own_row(client):
    a = _create_user("alice", "password123", "Alice", "editor")
    b = _create_user("bob", "password123", "Bob", "viewer")
    with get_db() as db:
        item_id = _insert_item(db, title="Shared Book", isbn="9780441013593")

    _post(signed_in(client, a), item_id, "reading")
    resp = _post(signed_in(client, b), item_id, "dnf")

    assert _toast(resp) == "Status: Did not finish"
    with get_db() as db:
        assert personal_state(db, item_id, b["id"])["reading_status"] == "dnf"
        assert personal_state(db, item_id, a["id"])["reading_status"] == "reading"
