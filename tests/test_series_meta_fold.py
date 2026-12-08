"""#280(a): a padded series_meta row folds into the clean row on write.

A legacy row named `' Dune Saga '` is the same series as `'Dune Saga'`
(TRIM plus NOCASE), but the table's key does not trim, so the upserts used
to write a second, clean row beside it. Each upsert now folds the padded
rows into the clean one first, in the same transaction: the clean row's
set values win, the padded row fills a group the clean row lacks (R6's
three column groups), and the padded row is deleted.
"""
from unittest.mock import AsyncMock, patch

import pytest

from app import household
from app.database import get_db
from tests.conftest import _insert_item

NAME = "Dune Saga"
PADDED = " Dune Saga "
TEXT = "A desert planet saga."
BOOKS = [
    {"hardcover_book_id": 101, "title": "Dune", "authors": "Frank Herbert",
     "cover_url": None, "year": 1965, "series_position": 1},
    {"hardcover_book_id": 102, "title": "Dune Messiah", "authors": "Frank Herbert",
     "cover_url": None, "year": 1969, "series_position": 2},
]

# One value per column, so a group taken from the wrong row shows up.
PADDED_DESC = {"description": "Padded synopsis.", "source": "hardcover",
               "updated_at": "2020-01-01 00:00:00"}
PADDED_CHECK = {"hc_total": 6, "hc_missing": 4, "hc_checked_at": "2020-02-02 00:00:00",
                "hc_books": "[]"}
PADDED_COMPLETE = {"complete": 1}

COLS = ("name", "description", "source", "updated_at", "complete",
        "hc_total", "hc_missing", "hc_checked_at", "hc_books")


def _meta(db, name, household_id=1, **cols):
    """Seed a series_meta row through the physical table (no fold runs)."""
    cols = {"name": name, "household_id": household_id, **cols}
    db.execute(
        f"INSERT INTO series_meta ({', '.join(cols)}) "
        f"VALUES ({', '.join('?' * len(cols))})",
        tuple(cols.values()),
    )


def _seed_series(db):
    _insert_item(db, title="Dune", isbn="9789000009015", series_name=NAME,
                 series_position=1, hardcover_book_id=101)
    db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")


def _rows(household_id=1):
    """Every series_meta row of the household that is this series, as dicts."""
    with household.household_scope(None), get_db() as conn:
        return [dict(zip(COLS, r)) for r in conn.execute(
            f"SELECT {', '.join(COLS)} FROM series_meta "
            "WHERE TRIM(name) = ? COLLATE NOCASE AND household_id = ? "
            "ORDER BY name COLLATE BINARY",
            (NAME, household_id),
        ).fetchall()]


def _only_row(household_id=1):
    rows = _rows(household_id)
    assert [r["name"] for r in rows] == [NAME], rows
    return rows[0]


def _toggle(client, value="1"):
    resp = client.post(f"/api/series/{NAME}/complete", data={"complete": value})
    assert resp.json()["ok"] is True, resp.text
    return resp


# --- each write folds --------------------------------------------------------

def test_a_check_folds_the_padded_row_into_the_clean_one(admin_client, db):
    _seed_series(db)
    _meta(db, NAME)
    _meta(db, PADDED, **PADDED_DESC, **PADDED_COMPLETE)
    db.commit()

    with patch("app.services.hardcover.get_series_books",
               new=AsyncMock(return_value=[dict(b) for b in BOOKS])):
        result = admin_client.get("/api/series/check", params={"name": NAME}).json()
    assert result["total"] == 2

    row = _only_row()
    # The padded row's groups the check does not write.
    assert {k: row[k] for k in PADDED_DESC} == PADDED_DESC
    assert row["complete"] == 1
    # The check's own.
    assert (row["hc_total"], row["hc_missing"]) == (2, 1)
    assert row["hc_checked_at"] is not None


def test_a_synopsis_fetch_folds_the_padded_row_into_the_clean_one(admin_client, db):
    _seed_series(db)
    _meta(db, NAME)
    _meta(db, PADDED, **PADDED_CHECK, **PADDED_COMPLETE)
    db.commit()

    with patch("app.services.hardcover.get_series_description",
               new=AsyncMock(return_value=TEXT)):
        resp = admin_client.post(f"/api/series/{NAME}/fetch-description")
    assert resp.json()["ok"] is True, resp.text

    row = _only_row()
    assert {k: row[k] for k in PADDED_CHECK} == PADDED_CHECK
    assert row["complete"] == 1
    assert (row["description"], row["source"]) == (TEXT, "hardcover")


def test_a_manual_synopsis_folds_the_padded_row_into_the_clean_one(editor_client, db):
    _seed_series(db)
    _meta(db, NAME)
    _meta(db, PADDED, **PADDED_CHECK, **PADDED_COMPLETE)
    db.commit()

    resp = editor_client.post(f"/api/series/{NAME}/description",
                              data={"description": "Mine."})
    assert resp.json()["ok"] is True, resp.text

    row = _only_row()
    assert {k: row[k] for k in PADDED_CHECK} == PADDED_CHECK
    assert row["complete"] == 1
    assert (row["description"], row["source"]) == ("Mine.", "manual")


def test_a_completeness_toggle_folds_the_padded_row_into_the_clean_one(editor_client, db):
    _seed_series(db)
    _meta(db, NAME)
    _meta(db, PADDED, **PADDED_DESC, **PADDED_CHECK)
    db.commit()

    _toggle(editor_client, "1")

    row = _only_row()
    assert {k: row[k] for k in PADDED_DESC} == PADDED_DESC
    assert {k: row[k] for k in PADDED_CHECK} == PADDED_CHECK
    assert row["complete"] == 1


def test_a_blank_clean_description_takes_the_padded_rows_synopsis(editor_client, db):
    """An archive import stores a `''` description verbatim. Blank is unset, as
    the manual form and rename read it, so the fold keeps the padded row's
    synopsis rather than deleting it with the row (diff review D1)."""
    _seed_series(db)
    _meta(db, NAME, description="", source="")
    _meta(db, PADDED, **PADDED_DESC)
    db.commit()

    _toggle(editor_client, "1")

    row = _only_row()
    assert {k: row[k] for k in PADDED_DESC} == PADDED_DESC
    assert row["complete"] == 1


def test_the_action_wins_its_own_column_over_the_padded_row(editor_client, db):
    """Clearing the override clears it, even though the padded row set it."""
    _seed_series(db)
    _meta(db, NAME)
    _meta(db, PADDED, **PADDED_COMPLETE)
    db.commit()

    _toggle(editor_client, "0")

    assert _only_row()["complete"] is None


# --- shapes of the padded set ------------------------------------------------

def test_with_no_clean_row_the_padded_row_is_renamed_not_duplicated(editor_client, db):
    _seed_series(db)
    _meta(db, PADDED, **PADDED_DESC, **PADDED_CHECK)
    db.commit()

    _toggle(editor_client, "1")

    row = _only_row()
    assert {k: row[k] for k in PADDED_DESC} == PADDED_DESC
    assert {k: row[k] for k in PADDED_CHECK} == PADDED_CHECK
    assert row["complete"] == 1


def test_the_clean_rows_set_values_win_group_by_group(editor_client, db):
    """Control: a group the clean row holds is never taken from the padded row,
    not even one column of it (R6: a clean description never pairs with a
    padded source)."""
    clean_desc = {"description": "Clean synopsis.", "source": "manual",
                  "updated_at": "2024-03-03 00:00:00"}
    clean_check = {"hc_total": 2, "hc_missing": 0, "hc_checked_at": "2024-04-04 00:00:00",
                   "hc_books": None}
    _seed_series(db)
    _meta(db, NAME, **clean_desc, **clean_check)
    _meta(db, PADDED, **PADDED_DESC, **PADDED_CHECK, **PADDED_COMPLETE)
    db.commit()

    _toggle(editor_client, "1")

    row = _only_row()
    assert {k: row[k] for k in clean_desc} == clean_desc
    assert {k: row[k] for k in clean_check} == clean_check
    assert row["complete"] == 1


def test_two_padded_rows_fold_into_one(editor_client, db):
    _seed_series(db)
    # ' Dune Saga' sorts first by BINARY (space < 'D'), so it is the one
    # renamed; the second fills the group the first lacks and is deleted.
    _meta(db, " Dune Saga", **PADDED_DESC)
    _meta(db, "Dune Saga ", description="Loses: the first row has one.",
          **PADDED_CHECK)
    db.commit()

    _toggle(editor_client, "1")

    row = _only_row()
    assert {k: row[k] for k in PADDED_DESC} == PADDED_DESC
    assert {k: row[k] for k in PADDED_CHECK} == PADDED_CHECK
    assert row["complete"] == 1


@pytest.mark.parametrize("with_clean", [True, False], ids=["delete", "rename"])
def test_another_households_padded_row_is_untouched(editor_client, db, with_clean):
    """`with_clean` drives the fold's DELETE (a clean row exists) or its
    rename UPDATE (none does); each carries the household predicate."""
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _seed_series(db)
    if with_clean:
        _meta(db, NAME)
    _meta(db, PADDED, household_id=2, description="Theirs.", source="manual",
          updated_at="2021-01-01 00:00:00", complete=1)
    # Control: this household's own padded row of the same name does fold.
    _meta(db, PADDED, **PADDED_DESC)
    db.commit()
    with household.household_scope(None), get_db() as conn:
        before = [tuple(r) for r in conn.execute(
            "SELECT * FROM series_meta WHERE household_id = 2 ORDER BY name").fetchall()]
    assert before

    _toggle(editor_client, "1")

    with household.household_scope(None), get_db() as conn:
        after = [tuple(r) for r in conn.execute(
            "SELECT * FROM series_meta WHERE household_id = 2 ORDER BY name").fetchall()]
    assert after == before
    row = _only_row(1)
    assert {k: row[k] for k in PADDED_DESC} == PADDED_DESC


# --- rename (codex-R3) -------------------------------------------------------

def test_a_rename_onto_a_padded_destination_keeps_the_destinations_value(editor_client, db):
    """The destination's synopsis sits on its padded row, beside an empty clean
    row. Rename reads the destination before it writes, so the fold must run
    before that read, or the source's synopsis overwrites the destination's."""
    _insert_item(db, title="Dune", isbn="9789000009015", series_name=NAME)
    _insert_item(db, title="Old One", isbn="9789000009022", series_name="Old Saga")
    _meta(db, "Old Saga", description="Source synopsis.", source="manual")
    # Clean row first, so a TRIM read without ORDER BY meets it first.
    _meta(db, NAME)
    _meta(db, PADDED, **PADDED_DESC)
    db.commit()

    resp = editor_client.post("/api/series/Old Saga/rename", data={"new_name": NAME})
    assert resp.json()["ok"] is True, resp.text

    row = _only_row()
    assert {k: row[k] for k in PADDED_DESC} == PADDED_DESC


@pytest.mark.parametrize("fn", ["_upsert_series_check_row", "_upsert_series_description",
                                "_upsert_series_complete"])
def test_each_upsert_folds_when_called_directly(db, fn):
    """The fold lives in the upsert, not the route: every caller gets it."""
    from app.routers import series as series_router

    _meta(db, PADDED, **PADDED_DESC, **PADDED_CHECK, **PADDED_COMPLETE)
    db.commit()
    args = {"_upsert_series_check_row": (NAME, 6, 4, "2020-02-02 00:00:00", "[]"),
            "_upsert_series_description": (NAME, PADDED_DESC["description"], "hardcover"),
            "_upsert_series_complete": (NAME, 1)}[fn]
    with household.household_scope(1), get_db() as conn:
        getattr(series_router, fn)(conn, *args)

    assert _only_row()["complete"] == 1
