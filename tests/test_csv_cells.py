"""A CSV cell is never a formula: the export escapes, Shelf's own import undoes it."""

import csv
import io

import pytest

from app.services import csv_cells
from tests.conftest import _insert_item, _insert_location

TRIGGERS = ["=A", "+x", "-x", "@x", "\tx", "\rx"]


@pytest.mark.parametrize("value, escaped", [
    ("=cmd|' /C calc'!A0", "'=cmd|' /C calc'!A0"),
    ("+1+cmd", "'+1+cmd"),
    ("-1+cmd", "'-1+cmd"),
    ("@SUM(A1)", "'@SUM(A1)"),
    ("\t=A", "'\t=A"),
    ("\r=A", "'\r=A"),
    ("'=A", "''=A"),
    ("''=A", "'''=A"),
    ("-1", "-1"),
    ("-1.5", "-1.5"),
    ("-1\n", "'-1\n"),
    ("Plain title", "Plain title"),
    ("It's", "It's"),
    ("", ""),
    (None, None),
    (7, 7),
    (2.5, 2.5),
])
def test_escape(value, escaped):
    assert csv_cells.escape(value) == escaped


@pytest.mark.parametrize("value", [
    "=A", "'=A", "''=A", "+x", "-x", "@x", "\tx", "\rx", "-1+cmd", "-1", "-1\n", "x", "",
])
def test_unescape_inverts_escape(value):
    assert csv_cells.unescape(csv_cells.escape(value)) == value


def test_unescape_leaves_other_values_alone():
    assert csv_cells.unescape("'tis") == "'tis"
    assert csv_cells.unescape("=A") == "=A"
    assert csv_cells.unescape(None) is None
    assert csv_cells.unescape(3) == 3


def test_unescape_row_leaves_overflow_list_alone():
    row = {"title": "'=A", "isbn": None, None: ["'=x"]}
    out = csv_cells.unescape_row(row)
    assert out == {"title": "=A", "isbn": None, None: ["'=x"]}
    assert row["title"] == "'=A"


def _export(client):
    resp = client.get("/api/export/csv")
    assert resp.status_code == 200
    return resp.text


def _import(client, content, mode="skip"):
    resp = client.post(
        "/api/import/csv",
        files={"file": ("export.csv", io.BytesIO(content.encode()), "text/csv")},
        data={"mode": mode},
    )
    assert resp.status_code == 200
    return resp.json()


def _seed(db):
    from app.services import tags as tags_svc

    loc = _insert_location(db, "=Shelf")
    titles = ["=A", "'=A", "''=A", "-1", "+x", "@x"]
    ids = []
    for n, title in enumerate(titles):
        ids.append(_insert_item(
            db, title=title, isbn=None, media_type="book",
            authors="=Author" if title == "=A" else "Au",
            publisher="+Pub" if title == "=A" else None,
            location_id=loc if title == "=A" else None,
            series_name="S" if title == "+x" else None,
            series_position=-1 if title == "+x" else None,
            series_label="-1+cmd" if title == "+x" else None,
        ))
    tags_svc.attach_tags(db, ids[0], ["=tag", "other"])
    db.commit()
    return titles


def _snapshot(db):
    rows = db.execute(
        "SELECT i.title, i.authors, i.publisher, i.series_label, l.name AS loc "
        "FROM items i LEFT JOIN locations l ON l.id = i.location_id ORDER BY i.title"
    ).fetchall()
    tags = db.execute(
        "SELECT i.title, t.name FROM item_tags it JOIN items i ON i.id = it.item_id "
        "JOIN tags t ON t.id = it.tag_id ORDER BY i.title, t.name"
    ).fetchall()
    return [tuple(r) for r in rows], [tuple(r) for r in tags]


def test_raw_export_has_no_formula_cell(admin_client, db):
    _seed(db)
    rows = list(csv.reader(io.StringIO(_export(admin_client))))[1:]
    assert rows
    for row in rows:
        for cell in row:
            if cell[:1] in ("=", "+", "-", "@", "\t", "\r"):
                assert cell.lstrip("-").replace(".", "", 1).isdigit(), cell


def test_round_trip_restores_every_value(admin_client, db):
    _seed(db)
    before = _snapshot(db)
    exported = _export(admin_client)
    db.execute("DELETE FROM item_tags")
    db.execute("DELETE FROM items")
    db.execute("DELETE FROM locations")
    db.execute("COMMIT")

    result = _import(admin_client, exported)
    assert (result["imported"], result["errors"]) == (6, [])
    assert _snapshot(db) == before
    assert "=A" in {r[0] for r in before[0]}


def test_update_mode_reimport_changes_nothing(admin_client, db):
    _seed(db)
    before = _snapshot(db)
    result = _import(admin_client, _export(admin_client), mode="update")
    assert result["errors"] == []
    assert _snapshot(db) == before


def test_old_export_without_quotes_still_imports(admin_client, db):
    content = (
        "title,authors,isbn,media_type\n"
        "Old Title,Old Author,,book\n"
        "It's Fine,Au,,book\n"
    )
    result = _import(admin_client, content)
    assert (result["imported"], result["errors"]) == (2, [])
    titles = {r["title"] for r in db.execute("SELECT title FROM items")}
    assert titles == {"Old Title", "It's Fine"}


def test_goodreads_title_keeps_its_quote(admin_client, db):
    content = (
        "Book Id,Title,Author,ISBN,ISBN13,My Rating,Exclusive Shelf\n"
        "1,'=A,Some Author,\"\",\"\",0,read\n"
    )
    result = _import(admin_client, content)
    assert (result["imported"], result["errors"]) == (1, [])
    assert db.execute("SELECT title FROM items").fetchone()["title"] == "'=A"
