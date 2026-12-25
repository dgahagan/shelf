"""One "today": the day by the server's clock, not UTC's.

Each case runs 12 hours behind UTC and 14 ahead of it. At any hour one of the
two is on another day than UTC, so no result depends on when the test runs.
"""

from datetime import date, timedelta

import pytest

from app.database import get_db
from app.routers import pages
from app.routers.checkouts import count_overdue, get_open_loans, get_overdue_loans
from app.services import charts, item_copies, local_day, wrapups
from tests.conftest import _insert_borrower, _insert_item

BEHIND, AHEAD = "Etc/GMT+12", "Pacific/Kiritimati"


@pytest.fixture(params=[BEHIND, AHEAD], ids=["behind", "ahead"])
def zone(request, set_zone):
    set_zone(request.param)
    return request.param


def test_sql_and_python_agree_on_today(zone):
    with get_db() as db:
        assert db.execute(f"SELECT {local_day.TODAY}").fetchone()[0] == date.today().isoformat()


# --- overdue -----------------------------------------------------------------

@pytest.fixture
def loans(zone, admin_client, admin_user):
    """Loans due yesterday, today and tomorrow, to the signed-in user."""
    ids = {}
    with get_db() as db:
        who = _insert_borrower(db, "Kim", user_id=admin_user["id"])
        for n, name in enumerate(("Yesterday", "Today", "Tomorrow")):
            item = _insert_item(db, title=f"Due {name}", isbn=f"978000000210{n}")
            due = (date.today() + timedelta(days=n - 1)).isoformat()
            db.execute("INSERT INTO checkouts (item_id, borrower_id, checked_out, due_date) "
                       "VALUES (?, ?, datetime('now', '-5 days'), ?)", (item, who, due))
            ids[f"Due {name}"] = item
    return ids


def test_a_loan_is_overdue_from_the_day_after_its_due_date(loans, admin_client):
    with get_db() as db:
        assert [r["title"] for r in get_overdue_loans(db)] == ["Due Yesterday"]
        assert count_overdue(db) == 1
        assert {r["title"]: r["overdue"] for r in get_open_loans(db)} == {
            "Due Yesterday": True, "Due Today": False, "Due Tomorrow": False}


def test_the_api_agrees(loans, admin_client):
    r = admin_client.get("/api/v1/loans")
    assert r.status_code == 200
    assert {x["item_title"]: x["overdue"] for x in r.json()["loans"]} == {
        "Due Yesterday": True, "Due Today": False, "Due Tomorrow": False}


def test_browse_borrowing_and_the_item_page_agree(loans, admin_client):
    for title, item in loans.items():
        late = title == "Due Yesterday"
        card = admin_client.get("/api/search", params={"q": title}).text
        assert title in card
        assert (">Overdue<" in card, ">Loaned<" in card) == (late, not late)
        page = admin_client.get(f"/item/{item}").text
        assert ('Due: <span class="text-shelf-error">' in page) is late
        assert 'Due: <span class="' in page
    assert admin_client.get("/borrowing").text.count('data-testid="borrowing-overdue"') == 1


# --- the month an item was added ---------------------------------------------

#: The last hour of December 2025 and the first of January 2026 by each zone's
#: clock, as the UTC moments Shelf stores.
MOMENTS = {BEHIND: ("2026-01-01 11:30:00", "2026-01-01 12:30:00"),
           AHEAD: ("2025-12-31 09:30:00", "2025-12-31 10:30:00")}


@pytest.fixture
def new_year(zone, monkeypatch):
    monkeypatch.setattr(pages, "_today", lambda: date(2026, 1, 20))
    last, first = MOMENTS[zone]
    with get_db() as db:
        _insert_item(db, title="Last Hour", isbn=None, created_at=last)
        _insert_item(db, title="First Hour", isbn=None, created_at=first)


def _titles(period):
    with get_db() as db:
        s = wrapups.summarize(db, wrapups.parse_period(period, date(2026, 1, 20)))
    return s.added_total, [t["title"] for t in s.tiles]


def test_an_item_counts_in_the_local_month_it_was_added(new_year):
    assert _titles("2025-12") == (1, ["Last Hour"])
    assert _titles("2026-01") == (1, ["First Hour"])
    assert _titles("2025") == (1, ["Last Hour"])
    assert _titles("2026") == (1, ["First Hour"])


def test_the_picker_offers_the_same_months(new_year):
    with get_db() as db:
        assert wrapups.filled_periods(db) == {"2025", "2025-12", "2026", "2026-01"}


def test_the_wrap_up_opens_on_the_local_month(zone):
    """December's last hour alone: UTC would open one of the two on January."""
    with get_db() as db:
        _insert_item(db, title="Last Hour", isbn=None, created_at=MOMENTS[zone][0])
        assert wrapups.latest_period(db, date(2026, 1, 20)).key == "2025-12"


def test_the_growth_chart_agrees(new_year, admin_client, monkeypatch):
    seen = []
    real = charts.area_chart

    def area_chart(points, *args, **kwargs):
        seen.append(points)
        return real(points, *args, **kwargs)

    monkeypatch.setattr(charts, "area_chart", area_chart)
    assert admin_client.get("/stats").status_code == 200
    assert [("2025-12", 1), ("2026-01", 2)] in seen


@pytest.mark.parametrize("stamp", [
    "2026-09-01", "c. 1999", "2026-13-05 10:00:00", "2026-09-01T00:30:00", "2026-09-01 00:30",
    "", None])
def test_a_stamp_that_is_not_a_full_moment_stays_as_it_is(zone, stamp):
    with get_db() as db:
        got = db.execute(f"SELECT {local_day.local_stamp('s')} FROM (SELECT ? AS s)",
                         (stamp,)).fetchone()[0]
    assert got == stamp


def test_an_imported_date_counts_in_its_own_month(zone):
    with get_db() as db:
        _insert_item(db, title="Date Only", isbn=None, created_at="2025-09-01")
        _insert_item(db, title="Odd", isbn=None, created_at="2025-00-15 00:00:00")
        _insert_item(db, title="Text", isbn=None, created_at="long ago")
        assert wrapups.filled_periods(db) == {"2025", "2025-09"}
    assert _titles("2025-09") == (1, ["Date Only"])
    assert _titles("2025")[0] == 2


# --- a missing copy ----------------------------------------------------------

def test_a_copy_marked_missing_carries_the_local_day(zone):
    with get_db() as db:
        item = _insert_item(db)
        db.execute("DELETE FROM item_copies WHERE item_id = ?", (item,))
        copy = item_copies.insert_copy(db, {"item_id": item, "copy_number": 1, "is_primary": 1})
        assert item_copies.mark_missing(db, copy) is True
        assert db.execute("SELECT missing_since FROM item_copies WHERE id = ?",
                          (copy,)).fetchone()[0] == date.today().isoformat()
