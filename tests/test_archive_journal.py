"""Journal entries ride the portable archive with their reads (reading
journal, plan R7, T5).

Each archive `reads` row carries `entries`, oldest first. Export reads them
for the exporting user's reads alone; import attaches them only to reads of
an item the import created (G27), each entry in a savepoint nested in its
read's, so a bad entry is one error and its read and siblings keep (G85).
The import checks the stored fields only: every unit is accepted and no
date is "future" (codex-R10). Rows are read on the physical tables, on a
connection of their own, after the writer's block has committed (G48).
"""

import json
import shutil
import zipfile
from datetime import date

import pytest

from app import household
from app.database import get_db
from app.services import archive_export, journal, reading
from app.services.archive_apply import apply_plan, merge_archive
from app.services.archive_plan import plan_archive
from app.services.archive_reader import read_archive
from tests.conftest import _create_user, _insert_item
from tests.test_archive import _zip_for
from tests.test_journal_reads_rules import _as, _item, _physical, _write

TODAY = date.today()

# The three entries the round trip seeds, oldest first: the order the export
# writes and the import inserts. Spelled here, not read back from the code
# (G31).
SEEDED = [
    {"entered_on": "2026-11-05", "progress": None, "progress_unit": None,
     "kind": "note", "body": "A backdated thought", "quote_ref": None},
    {"entered_on": "2026-11-10", "progress": 120, "progress_unit": "page",
     "kind": "note", "body": None, "quote_ref": None},
    {"entered_on": "2026-11-10", "progress": None, "progress_unit": None,
     "kind": "quote", "body": "It was a bright cold day", "quote_ref": "p. 1"},
]


@pytest.fixture
def me():
    return _create_user("me", "password123", "Me", "editor")["id"]


def _entry(uid, item_id, entered_on, progress=None, unit=None, kind="note",
           body=None, quote_ref=None):
    fields, error = journal.validate(journal.UNITS, entered_on, progress, unit, kind,
                                     body, quote_ref, today=TODAY)
    assert error is None, error
    with _as(uid) as db:
        entry_id = journal.create(db, uid, reading.entry_read(db, uid, item_id), fields)
    assert isinstance(entry_id, int)


def _seed_entries(uid, item_id, seeded):
    # Inserted newest-dated first, so only the export's ORDER BY puts them in
    # date order, not the ids.
    for e in sorted(seeded, key=lambda e: e["entered_on"], reverse=True):
        _entry(uid, item_id, e["entered_on"], e["progress"], e["progress_unit"],
               e["kind"], e["body"], e["quote_ref"])


def _export(uid, dest):
    with _as(uid) as db:
        path = archive_export.build_archive(db)
    shutil.copy(path, dest)
    with zipfile.ZipFile(dest) as zf:
        return json.loads(zf.read("library.json"))


def _wipe():
    """A fresh library: every item goes, and its reads and entries cascade
    (`get_db` turns foreign keys on, G149)."""
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM items")


def _import(uid, path, mode="skip"):
    with _as(uid) as db, read_archive(path) as reader:
        report = merge_archive(db, reader, mode=mode)
        if db.in_transaction:
            db.commit()
    return report


def _reads_by_title(library):
    """{title: [(outcome, entries without created_at), ...]} for comparing
    two exports whose archive item ids differ."""
    titles = {i["id"]: i["title"] for i in library["items"]}
    out = {}
    for r in library["reads"]:
        out.setdefault(titles[r["item_id"]], []).append((r["outcome"], r["entries"]))
    return out


def _stored(title):
    """The physical entries on reads of the item titled `title`, oldest first,
    with each read's outcome."""
    return _physical(
        "SELECT r.outcome, e.entered_on, e.progress, e.progress_unit, e.kind, e.body, "
        "e.quote_ref FROM reading_entries e JOIN user_reads r ON r.id = e.read_id "
        "JOIN items i ON i.id = r.item_id WHERE i.title = ? ORDER BY e.id", (title,))


def _fields(entry):
    return {k: entry[k] for k in journal.FIELDS}


# --- the round trip ----------------------------------------------------------------

def test_an_open_and_a_closed_read_round_trip_their_entries_exactly(me, tmp_path):
    current = _item("Current", page_count=340)
    _write(me, current, reading_status="reading", date_started="2026-11-01")
    _seed_entries(me, current, SEEDED)
    done = _item("Done")
    _write(me, done, reading_status="reading", date_started="2026-10-01")
    _entry(me, done, "2026-10-02", 40, "percent")
    _write(me, done, reading_status="read", date_finished="2026-10-20")

    first = _export(me, tmp_path / "one.zip")
    reads = _reads_by_title(first)
    assert [o for o, _ in reads["Current"]] == [None]
    assert [_fields(e) for e in reads["Current"][0][1]] == SEEDED
    assert reads["Done"] == [("finished", [dict(
        entered_on="2026-10-02", progress=40, progress_unit="percent", kind="note",
        body=None, quote_ref=None,
        created_at=reads["Done"][0][1][0]["created_at"])])]

    _wipe()
    assert _physical("SELECT COUNT(*) FROM reading_entries") == [(0,)]
    report = _import(me, tmp_path / "one.zip")
    assert report["errors"] == [] and report["imported"] == 2, report

    assert _stored("Current") == [(None, *e.values()) for e in SEEDED]
    second = _export(me, tmp_path / "two.zip")
    # Exactly: every field, created_at included, in the same order.
    assert _reads_by_title(second) == reads


def test_a_page_entry_imports_after_its_item_lost_its_page_count(me, tmp_path):
    """codex-R10: the archive restores the stored fields, so a unit the item no
    longer offers is not a refusal on import."""
    item = _item("Measured", page_count=200)
    _write(me, item, reading_status="reading", date_started="2026-11-01")
    _entry(me, item, "2026-11-02", 50, "page")
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE items SET page_count = NULL WHERE id = ?", (item,))
    _export(me, tmp_path / "a.zip")
    _wipe()

    report = _import(me, tmp_path / "a.zip")
    assert report["errors"] == [], report
    assert _stored("Measured") == [(None, "2026-11-02", 50, "page", "note", None, None)]


def test_another_members_entries_are_never_exported(me, tmp_path):
    other = _create_user("other", "password123", "Other", "editor")["id"]
    item = _item("Shared")
    for uid, body in ((me, "mine"), (other, "theirs")):
        _write(uid, item, reading_status="reading", date_started="2026-11-01")
        _entry(uid, item, "2026-11-02", body=body)

    library = _export(me, tmp_path / "a.zip")
    bodies = [e["body"] for r in library["reads"] for e in r["entries"]]
    assert bodies == ["mine"]
    assert "theirs" not in json.dumps(library)


# --- refusals: one error each, nothing else lost ---------------------------------------

def _book(id_=1, title="Archived", **extra):
    return {"id": id_, "title": title, "media_type": "book", **extra}


def _note(body="kept", entered_on="2026-11-02", **extra):
    return {"entered_on": entered_on, "kind": "note", "body": body, **extra}


def test_one_bad_entry_is_one_error_and_its_read_and_siblings_import(me, tmp_path):
    library = {"items": [_book()], "reads": [{
        "item_id": 1, "outcome": "finished", "started_at": "2026-10-01",
        "ended_at": "2026-10-09",
        "entries": [_note("first"), _note("odd", kind="poem"), _note("third")]}]}
    report = _import(me, _zip_for(tmp_path, library))

    assert len(report["errors"]) == 1, report
    assert "journal entry 2" in report["errors"][0]
    assert _physical("SELECT outcome, started_at, ended_at FROM user_reads") == [
        ("finished", "2026-10-01", "2026-10-09")]
    assert [row[5] for row in _stored("Archived")] == ["first", "third"]


def test_an_over_long_body_is_refused_not_cut(me, tmp_path):
    library = {"items": [_book()], "reads": [{
        "item_id": 1, "outcome": "finished",
        "entries": [_note("x" * (journal.MAX_BODY + 1)),
                    _note("y" * journal.MAX_BODY)]}]}
    report = _import(me, _zip_for(tmp_path, library))

    assert len(report["errors"]) == 1 and "journal entry 1" in report["errors"][0], report
    lengths = _physical("SELECT length(body) FROM reading_entries")
    assert lengths == [(journal.MAX_BODY,)]  # the exact-limit sibling, and no cut copy


@pytest.mark.parametrize("entries", ["not a list", {"body": "x"}, 7])
def test_non_list_entries_are_that_read_rows_error(me, tmp_path, entries):
    library = {"items": [_book()], "reads": [
        {"item_id": 1, "outcome": "finished", "ended_at": "2025-01-01", "entries": entries},
        {"item_id": 1, "outcome": "finished", "ended_at": "2026-01-01",
         "entries": [_note("sibling read")]},
    ]}
    report = _import(me, _zip_for(tmp_path, library))

    assert len(report["errors"]) == 1 and "a read has a value in the field “entries”" in report["errors"][0], report
    assert _physical("SELECT ended_at FROM user_reads") == [("2026-01-01",)]
    assert [row[5] for row in _stored("Archived")] == ["sibling read"]


# --- which reads get entries -----------------------------------------------------------

def test_a_matched_item_gets_no_entries_and_a_created_one_does(me, tmp_path):
    """G27: entries attach as reads do, to created items only."""
    with household.household_scope(1), household.user_scope(me), get_db() as db:
        _insert_item(db, title="Already Here", isbn="9780000000125")
        db.commit()
    library = {
        "items": [_book(1, "Already Here", isbn="9780000000125"), _book(2, "Brand New")],
        "reads": [{"item_id": 1, "outcome": "finished", "entries": [_note("matched")]},
                  {"item_id": 2, "outcome": "finished", "entries": [_note("created")]}],
    }
    report = _import(me, _zip_for(tmp_path, library))

    assert report["imported"] == 1 and report["errors"] == [], report
    assert [row[5] for row in _stored("Brand New")] == ["created"]
    assert _stored("Already Here") == []


def test_deselected_reads_carry_no_entries(me, tmp_path):
    library = {"items": [_book()], "reads": [
        {"item_id": 1, "outcome": "finished", "entries": [_note()]}]}
    path = _zip_for(tmp_path, library)
    with _as(me) as db:
        with read_archive(path) as r:
            plan = plan_archive(db, r, mode="skip")
        with read_archive(path) as r:
            report = apply_plan(db, r, plan, {"reading_log": False})
        if db.in_transaction:
            db.commit()

    assert report["imported"] == 1 and report["deselected"]["reading_log"] == 1, report
    assert _physical("SELECT COUNT(*) FROM items WHERE title = 'Archived'") == [(1,)]
    assert _physical("SELECT COUNT(*) FROM reading_entries") == [(0,)]


def test_a_3a_era_archive_with_no_entries_key_imports_as_before(me, tmp_path):
    library = {"items": [_book()], "reads": [
        {"item_id": 1, "outcome": "finished", "started_at": "2025-01-01",
         "ended_at": "2025-02-01"}]}
    report = _import(me, _zip_for(tmp_path, library))

    assert report["errors"] == [] and report["imported"] == 1, report
    assert _physical("SELECT outcome, started_at, ended_at FROM user_reads") == [
        ("finished", "2025-01-01", "2025-02-01")]
    assert _physical("SELECT COUNT(*) FROM reading_entries") == [(0,)]


# --- codex-R6: the import's fold keeps a journalled open read -------------------------

@pytest.mark.parametrize("entries", [[_note("kept through the fold")], []],
                         ids=["with-entries", "control-without"])
def test_an_import_that_folds_an_open_read_keeps_it_as_dnf_only_with_entries(
        me, tmp_path, entries):
    """The archive's summary is `read`, but it carries an open read: the fold
    (`fit_to_summary`) closes the open read as dnf and keeps it when it has
    entries, and deletes it when it has none."""
    library = {
        "items": [_book(reading_status="read", date_started="2026-09-01",
                        date_finished="2026-09-20")],
        "reads": [{"item_id": 1, "outcome": None, "started_at": "2026-11-01",
                   "entries": entries}],
    }
    report = _import(me, _zip_for(tmp_path, library))
    assert report["errors"] == [], report

    reads = sorted(_physical("SELECT started_at, ended_at, outcome FROM user_reads"),
                   key=lambda r: r[0])
    finished = ("2026-09-01", "2026-09-20", "finished")
    if entries:
        assert reads == [finished, ("2026-11-01", None, "dnf")]
        assert _stored("Archived") == [
            ("dnf", "2026-11-02", None, None, "note", "kept through the fold", None)]
    else:
        assert reads == [finished]
        assert _physical("SELECT COUNT(*) FROM reading_entries") == [(0,)]


def test_an_import_adds_a_read_only_for_a_status_that_had_none(me, tmp_path):
    """Two dateless `read` items: Shelf marked the first, so it has its read and comes back
    with that one. The second has a status and no read, which only a hand-edited database
    holds (migration 119 and the write funnel give every one its read); it gets one, once."""
    marked, raw = _item("Marked"), _item("Raw")
    _write(me, marked, reading_status="read")
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO user_item_state (user_id, item_id, reading_status) VALUES (?, ?, 'read')",
                   (me, raw))
    counts = []
    for n in range(3):
        archive = tmp_path / f"{n}.zip"
        counts.append(len(_export(me, archive)["reads"]))
        _wipe()
        assert _import(me, archive)["errors"] == []
    assert counts == [1, 2, 2]
