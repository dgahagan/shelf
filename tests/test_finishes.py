"""One definition of "finished" (app/services/finishes.py): a finished read
with an end date, counted per read.

The status changes go through the toggle route, so each test sees the reads
the app itself writes. The stats page and the wrap-up are pinned in
tests/test_stats_dashboard.py, tests/test_wrapups.py and
tests/test_wrapup_route.py.
"""
import re
from datetime import date

import pytest

from app import household
from app.database import get_db
from app.services import finishes
from tests.conftest import _add_member, _insert_item
from tests.test_item_write import APP_DIR, REPO_ROOT, _normalised_source

YEAR = date.today().year
THIS_YEAR = f"{YEAR}-01-01"
LAST_YEAR = f"{YEAR - 1}-06-15"


def _toggle(client, item_id, status):
    resp = client.post(f"/api/items/{item_id}/reading-status", data={"status": status})
    assert resp.status_code == 200, resp.text


def _finished(db, ended, title="Finished", **kw):
    """A committed item whose one read finished on `ended`."""
    item_id = _insert_item(db, title=title, isbn=None, reading_status="read",
                           date_finished=ended, **kw)
    db.commit()
    return item_id


def _count(user_id, year=YEAR, household_id=1):
    """`books_in_year` as this reader sees it, on a connection of its own."""
    with household.household_scope(household_id), household.user_scope(user_id), get_db() as db:
        return finishes.books_in_year(db, year)


def _everything(user_id, household_id=1):
    """Every function's answer for `YEAR` and all time."""
    key = str(YEAR)
    with household.household_scope(household_id), household.user_scope(user_id), get_db() as db:
        return {
            "by_year": [tuple(r) for r in finishes.by_year(db)],
            "books_by_month": finishes.books_by_month(db, f"{key}-01", f"{key}-12"),
            "books_in_year": finishes.books_in_year(db, YEAR),
            "by_type": finishes.by_type(db, key),
            "item_count": finishes.item_count(db, key),
            "authors": [tuple(r) for r in finishes.authors(db, key)],
            "items": [r["title"] for r in finishes.items(db, key, 24)],
            "latest_month": finishes.latest_month(db, f"{key}-12"),
            "first_year": finishes.first_year(db),
        }


NOTHING = {
    "by_year": [], "books_by_month": {}, "books_in_year": 0, "by_type": {},
    "item_count": 0, "authors": [], "items": [], "latest_month": None, "first_year": None,
}

# What `_everything` answers for one book by Ann Leckie finished on THIS_YEAR.
ONE_BOOK = {
    "by_year": [(str(YEAR), "book", 1)], "books_by_month": {f"{YEAR}-01": 1},
    "books_in_year": 1, "by_type": {"book": 1}, "item_count": 1,
    "authors": [("Ann Leckie", 1)], "items": ["Control"],
    "latest_month": f"{YEAR}-01", "first_year": str(YEAR),
}


# --- a count never goes down because the reader picked a book up again -------------------

def test_read_again_keeps_this_years_count(admin_client, admin_user, db):
    item_id = _finished(db, THIS_YEAR)
    _toggle(admin_client, item_id, "reading")
    assert _count(admin_user["id"]) == 1


def test_a_reread_finished_this_year_keeps_last_years_count(admin_client, admin_user, db):
    item_id = _finished(db, LAST_YEAR)
    _toggle(admin_client, item_id, "reading")
    _toggle(admin_client, item_id, "read")
    assert _count(admin_user["id"], YEAR - 1) == 1
    assert _count(admin_user["id"]) == 1


def test_two_finishes_in_one_year_count_twice(admin_client, admin_user, db):
    item_id = _finished(db, THIS_YEAR, authors="Ann Leckie")
    _toggle(admin_client, item_id, "reading")
    _toggle(admin_client, item_id, "read")
    seen = _everything(admin_user["id"])
    assert seen["books_in_year"] == 2
    assert seen["by_type"] == {"book": 2}
    assert seen["by_year"] == [(str(YEAR), "book", 2)]
    assert sum(seen["books_by_month"].values()) == 2
    # The item-level answers still hold it once.
    assert seen["item_count"] == 1
    assert seen["items"] == ["Finished"]
    assert seen["authors"] == [("Ann Leckie", 1)]


@pytest.mark.parametrize("status", ["want_to_read", "dnf", ""])
def test_moving_off_read_keeps_the_finished_read(admin_client, admin_user, db, status):
    """Closed reads are kept, so the count keeps them too. Deleting the read
    on the item page is how a reader corrects one."""
    item_id = _finished(db, THIS_YEAR)
    [finished_read] = [r[0] for r in db.execute(
        "SELECT id FROM user_reads WHERE item_id = ?", (item_id,))]

    _toggle(admin_client, item_id, status)
    assert _count(admin_user["id"]) == 1

    resp = admin_client.post(f"/api/items/{item_id}/reads/{finished_read}/delete")
    assert resp.status_code == 200
    assert _count(admin_user["id"]) == 0


# --- what never counts ------------------------------------------------------------------

def _dnf(client, db, admin, other):
    item_id = _insert_item(db, title="Stopped", isbn=None, authors="Ann Leckie")
    db.commit()
    _toggle(client, item_id, "reading")
    _toggle(client, item_id, "dnf")
    # It has an end date, so only the outcome keeps it out.
    assert tuple(db.execute("SELECT outcome, ended_at IS NOT NULL FROM user_reads "
                            "WHERE item_id = ?", (item_id,)).fetchone()) == ("dnf", 1)


def _open(client, db, admin, other):
    item_id = _insert_item(db, title="Open", isbn=None, authors="Ann Leckie")
    db.commit()
    _toggle(client, item_id, "reading")


def _undated(client, db, admin, other):
    _finished(db, None, title="Undated", authors="Ann Leckie")


def _trashed(client, db, admin, other):
    item_id = _finished(db, THIS_YEAR, title="Trashed", authors="Ann Leckie")
    assert _count(admin) == 2
    assert client.delete(f"/api/items/{item_id}").status_code == 200


def _another_members(client, db, admin, other):
    _finished(db, THIS_YEAR, title="Theirs", authors="Ann Leckie", state_user=other)
    assert _count(other) == 1


def _another_librarys(client, db, admin, other):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _add_member(db, admin, household_id=2)
    _finished(db, THIS_YEAR, title="Elsewhere", authors="Ann Leckie",
              household_id=2, state_user=admin)
    assert _count(admin, household_id=2) == 1


@pytest.mark.parametrize("seed", [_dnf, _open, _undated, _trashed, _another_members,
                                  _another_librarys])
def test_never_counts(admin_client, admin_user, editor_user, db, seed):
    """Each function answers for the one control book and nothing else."""
    _finished(db, THIS_YEAR, title="Control", authors="Ann Leckie", state_user=admin_user["id"])
    seed(admin_client, db, admin_user["id"], editor_user["id"])
    assert _everything(admin_user["id"]) == ONE_BOOK


def test_no_reader_in_scope_counts_nothing(admin_user, db):
    _finished(db, THIS_YEAR, title="Control", authors="Ann Leckie")
    assert _everything(admin_user["id"]) == ONE_BOOK
    assert _everything(None) == NOTHING


# --- books, periods, dates ----------------------------------------------------------------

def test_a_film_is_in_by_year_and_not_in_the_books(admin_user, db):
    _finished(db, THIS_YEAR, media_type="dvd")
    seen = _everything(admin_user["id"])
    assert seen["by_year"] == [(str(YEAR), "dvd", 1)]
    assert seen["by_type"] == {"dvd": 1}
    assert seen["books_in_year"] == 0
    assert seen["books_by_month"] == {}


def test_a_period_key_matches_on_its_own_length(reader, db):
    for ended in ("2025-03-01", "2025-03-31", "2025-04-01", "2024-03-05", "2025"):
        _finished(db, ended)
    assert finishes.by_type(db, "2025-03") == {"book": 2}
    assert finishes.by_type(db, "2025") == {"book": 4}
    assert finishes.item_count(db, "2025-03") == 2
    assert finishes.item_count(db, "2025") == 4


def test_latest_month_skips_the_future_and_dates_with_no_real_month(reader, db):
    for ended in ("2025-03-01", "2026", "2026-00-15", "2026-11-01"):
        _finished(db, ended)
    assert finishes.latest_month(db, "2026-03") == "2025-03"
    assert finishes.first_year(db) == "2025"


# --- the predicate is spelled once ------------------------------------------------------------

# A quote may carry a backslash: in a single-quoted Python string it is escaped.
_PREDICATE = re.compile(
    r"\breading_status\s*=\s*\\?'read\\?'|\boutcome\s*=\s*\\?'finished\\?'", re.I)

# Compared by path, never by file name (G88). database.py holds migration 119,
# which copies summaries into reads once and calls no service.
_MAY_SPELL_IT = {"app/services/finishes.py", "app/database.py"}


def _spellings(app_dir, root):
    return sorted(
        str(path.relative_to(root)) for path in app_dir.rglob("*.py")
        if str(path.relative_to(root)) not in _MAY_SPELL_IT
        and _PREDICATE.search(_normalised_source(path)[0])
    )


def test_only_finishes_spells_the_predicate():
    assert _PREDICATE.search(_normalised_source(APP_DIR / "services" / "finishes.py")[0])
    assert _spellings(APP_DIR, REPO_ROOT) == []


@pytest.mark.parametrize("name, source", [
    ("app/routers/finishes.py", "SQL = \"WHERE outcome = 'finished'\"\n"),
    ("app/routers/stats.py", "SQL = (\n    \"WHERE i.reading_status \"\n    \"= 'read'\"\n)\n"),
    ("app/routers/stats.py", "SQL = 'WHERE outcome = \\'finished\\''\n"),
])
def test_the_pin_sees_a_namesake_a_split_and_an_escaped_literal(tmp_path, name, source):
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    path.write_text(source)
    assert _spellings(tmp_path / "app", tmp_path) == [name]
