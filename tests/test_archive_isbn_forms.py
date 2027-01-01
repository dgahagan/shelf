"""An archive record and a book stored under another form of its ISBN.

The preview and the import have to give one answer (G85), and no record may
cost the library a live book.
"""

import pytest

from app.services import archive_match
from app.services.item_write import trash_item
from tests.conftest import _insert_item
from tests.test_trash_importers import _archive, _plan_apply, _rec

I13, I10 = "9780306406157", "0306406152"
OLD_FORMS = [I10, "0-306-40615-2", "978 0 306 40615 7"]
TRASHED = "2026-01-02 03:04:05"

MODES = pytest.mark.parametrize("mode", ["skip", "update"])
FORMS = pytest.mark.parametrize("stored", OLD_FORMS)

#: The verdict counts of the preview -> the report's name for each.
COUNTS = {"create": "imported", "update": "updated", "skip": "skipped", "restore": "restored"}


def _import(db, tmp_path, records, mode, **kwargs):
    """The verdicts, and the report. Both must count the same."""
    db.commit()
    plan, report = _plan_apply(db, _archive(tmp_path, {"items": records}), mode, **kwargs)
    verdicts = [record["verdict"] for record in plan["items"]]
    assert {v: verdicts.count(v) for v in COUNTS} == {v: report[name] for v, name in COUNTS.items()}
    assert report["errors"] == [] and report["drifted"] == 0
    return verdicts, report


def _books(db):
    """`(title, isbn, live)` of each item, oldest first."""
    return [tuple(row) for row in db.execute(
        "SELECT title, isbn, deleted_at IS NULL FROM items ORDER BY id")]


@FORMS
@MODES
def test_a_live_book_is_matched(mode, stored, db, tmp_path):
    _insert_item(db, title="Mine", authors="M. E.", isbn=stored)

    verdicts, _ = _import(db, tmp_path, [_rec(isbn=I13, publisher="Plenum")], mode)

    assert verdicts == [mode]
    title, publisher = ("Restorable", "Plenum") if mode == "update" else ("Mine", None)
    assert _books(db) == [(title, stored, 1)]
    assert db.execute("SELECT publisher FROM items").fetchone()[0] == publisher


@FORMS
@MODES
def test_the_live_book_answers_before_one_in_trash(mode, stored, db, tmp_path):
    """In update mode the live book keeps its form of the ISBN: it is no new
    identifier, so the item in Trash that holds the ISBN-13 cannot refuse it."""
    _insert_item(db, title="Mine", isbn=stored)
    trash_item(db, _insert_item(db, title="Gone", isbn=I13))

    verdicts, _ = _import(db, tmp_path, [_rec(isbn=I13)], mode)

    assert verdicts == [mode]
    assert _books(db) == [
        ("Restorable" if mode == "update" else "Mine", stored, 1), ("Gone", I13, 0)]


@MODES
def test_the_isbn_13_row_answers_first(mode, db, tmp_path):
    _insert_item(db, title="Old form", isbn=I10)
    _insert_item(db, title="Thirteen", isbn=I13)

    _import(db, tmp_path, [_rec(isbn=I10)], mode)

    assert _books(db) == [
        ("Old form", I10, 1), ("Restorable" if mode == "update" else "Thirteen", I13, 1)]


@MODES
def test_other_books_are_left_alone(mode, db, tmp_path):
    _insert_item(db, title="Ebook", isbn=I10, media_type="ebook")
    _insert_item(db, title="Next", isbn="978-0-306-40616-4")

    verdicts, _ = _import(db, tmp_path, [_rec(isbn=I13)], mode)

    assert verdicts == ["create"]
    assert [title for title, _, _ in _books(db)] == ["Ebook", "Next", "Restorable"]


def test_a_book_added_since_the_import_began_is_not_matched(db):
    from app.services import archive_pairs, import_pairs

    before = _insert_item(db, isbn="9780441013593")
    _insert_item(db, isbn=I10)
    paired = archive_pairs.Paired(import_pairs.read_library(db, before))
    assert archive_match._dedupe_lookup(
        db, isbn_val=I13, upc=None, media="book", max_id=before, paired=paired) == (None, None)


@MODES
def test_white_space_round_the_isbn_13_is_still_cleaned(mode, db, tmp_path):
    _insert_item(db, title="Mine", isbn=f" {I13} ")

    verdicts, _ = _import(db, tmp_path, [_rec(isbn=I13)], mode)

    assert verdicts == [mode]
    assert [row[1] for row in _books(db)] == [I13 if mode == "update" else f" {I13} "]


def _rows(db):
    return [tuple(row) for row in db.execute(
        "SELECT title, publisher, isbn, isbn10, deleted_at IS NULL FROM items ORDER BY id")]


SPACED = pytest.mark.parametrize("stored", [f" {I13} ", f"{I13}\t", f"\u00a0{I13}"])


@SPACED
@MODES
def test_white_space_stays_when_trash_holds_the_clean_isbn(mode, stored, db, tmp_path):
    """Two items cannot hold the clean one, and the preview promised the update."""
    _insert_item(db, title="Mine", isbn=stored, isbn10="as it was")
    trash_item(db, _insert_item(db, title="Gone", isbn=I13))
    title, publisher = ("Restorable", "Plenum") if mode == "update" else ("Mine", None)

    for _ in range(2):  # and importing it again changes nothing more
        verdicts, _ = _import(db, tmp_path, [_rec(isbn=I13, publisher="Plenum")], mode)
        assert verdicts == [mode]
        assert _rows(db) == [
            (title, publisher, stored, "as it was", 1), ("Gone", None, I13, None, 0)]


@MODES
def test_an_ebook_in_trash_does_not_keep_the_white_space(mode, db, tmp_path):
    _insert_item(db, title="Mine", isbn=f" {I13} ")
    trash_item(db, _insert_item(db, title="Gone", isbn=I13, media_type="ebook"))

    _import(db, tmp_path, [_rec(isbn=I13)], mode)

    assert _books(db)[0][1] == (I13 if mode == "update" else f" {I13} ")


def test_a_barcode_in_trash_still_refuses_an_isbn_with_white_space(db, tmp_path):
    _insert_item(db, title="Mine", isbn=f" {I13} ")
    trash_item(db, _insert_item(db, title="Gone", isbn=I13))
    trash_item(db, _insert_item(db, title="Barcode", isbn=None, upc="0012345678905"))
    db.commit()
    before = _rows(db)

    plan, report = _plan_apply(
        db, _archive(tmp_path, {"items": [_rec(isbn=I13, upc="0012345678905")]}), "update")

    assert [r["verdict"] for r in plan["items"]] == ["update"]
    assert (report["updated"], report["drifted"]) == (0, 0)
    [error] = report["errors"]
    assert "“Barcode”" in error and "already uses this UPC" in error
    assert _rows(db) == before


@MODES
def test_a_book_in_trash_under_the_isbn_10_is_still_restored(mode, db, tmp_path):
    trash_item(db, _insert_item(db, title="Mine", isbn=I10))

    verdicts, _ = _import(db, tmp_path, [_rec(isbn=I13)], mode)

    assert verdicts == ["restore"]
    assert _books(db) == [("Mine", I10, 1)]


# ── Two records of one ISBN ─────────────────────────────────────────────────


def _pair(first, second, **deleted):
    """Two records with the two ISBN texts; `first=True` puts that one in Trash."""
    return [_rec(id=n, title=title, isbn=isbn, deleted_at=TRASHED if deleted.get(title) else None)
            for n, (title, isbn) in enumerate([("one", first), ("two", second)], 1)]


BOTH_FORMS = pytest.mark.parametrize("texts", [(I10, I13), (I13, I10), (I13, I13)])


@BOTH_FORMS
@MODES
def test_two_live_records_add_one_book(mode, texts, db, tmp_path):
    verdicts, report = _import(db, tmp_path, _pair(*texts), mode)

    assert verdicts == ["create", "skip"]
    assert [aside["title"] for aside in report["set_aside"]] == ["two"]
    assert _books(db) == [("one", I13, 1)]


@BOTH_FORMS
@MODES
def test_two_live_records_and_a_held_book(mode, texts, db, tmp_path):
    _insert_item(db, title="Mine", isbn=I10)

    verdicts, report = _import(db, tmp_path, _pair(*texts), mode)

    assert verdicts == [mode, "skip"]
    assert [aside["title"] for aside in report["set_aside"]] == ["two"]
    assert _books(db) == [("one" if mode == "update" else "Mine", I10, 1)]


@BOTH_FORMS
@MODES
def test_a_live_record_and_then_a_trashed_one_leave_the_book_live(mode, texts, db, tmp_path):
    verdicts, _ = _import(db, tmp_path, _pair(*texts, two=True), mode)

    assert verdicts == ["create", "skip"]
    assert _books(db) == [("one", I13, 1)]


@BOTH_FORMS
@MODES
def test_a_trashed_record_and_then_a_live_one_leave_the_book_live(mode, texts, db, tmp_path):
    """The live record brings the book back. Set aside as a repeat, it would
    leave the library with the book in Trash only."""
    verdicts, _ = _import(db, tmp_path, _pair(*texts, one=True), mode)

    assert verdicts == ["skip", "create"]
    assert _books(db) == [("two", I13, 1)]


def _obsolete_and_current(texts, trashed):
    records = _pair(*texts, **{trashed: True})
    for record in records:
        obsolete = record["title"] == trashed
        record["publisher"] = "Discarded" if obsolete else "Keep"
        record["title"] = "Obsolete" if obsolete else "Current"
    return records


@pytest.mark.parametrize("held, bad_copies", [
    (None, False), *((held, bad) for held in (I13, *OLD_FORMS) for bad in (False, True))])
@pytest.mark.parametrize("trashed", ["one", "two"])
@BOTH_FORMS
@MODES
def test_the_live_record_gives_the_details(
        mode, texts, bad_copies, trashed, held, db, tmp_path):
    """The deleted record is out of date, wherever it stands in the file. An
    update writes no copies, so bad ones do not make the live record give way."""
    if held:
        _insert_item(db, title="Mine", isbn=held)
    records = _obsolete_and_current(texts, trashed)
    if bad_copies:
        next(r for r in records if r["title"] == "Current")["copies"] = "bad"

    _, report = _import(db, tmp_path, records, mode)

    assert [aside["title"] for aside in report["set_aside"]] == ["Obsolete"]
    [row] = db.execute("SELECT title, publisher, isbn, deleted_at FROM items").fetchall()
    assert tuple(row) == (("Mine", None, held, None) if held and mode == "skip"
                          else ("Current", "Keep", held or I13, None))


@pytest.mark.parametrize("deleted", [{}, {"one": True}, {"two": True}], ids=["live", "one", "two"])
@pytest.mark.parametrize("bad", [0, 1])
@BOTH_FORMS
@MODES
def test_a_record_that_cannot_be_added_does_not_cost_the_other(
        mode, texts, bad, deleted, db, tmp_path):
    records = _pair(*texts, **deleted)
    records[bad]["copies"] = "bad"
    good = records[1 - bad]
    db.commit()

    plan, report = _plan_apply(db, _archive(tmp_path, {"items": records}), mode)

    assert _books(db) == [(good["title"], I13, int(good["deleted_at"] is None))]
    assert plan["items"][1 - bad]["verdict"] == "create"
    assert (report["imported"] + report["trashed"], report["drifted"]) == (1, 0)
    # The bad one is reported, or is the repeat of a book that is here.
    assert len(report["errors"]) + len(report["set_aside"]) == 1
    if bad == 0 and not deleted:
        assert "its field “copies” has a value that Shelf cannot read" in report["errors"][0]


@MODES
def test_only_records_that_share_an_isbn_are_checked_beforehand(mode, db, tmp_path, monkeypatch):
    from app.services import archive_plan

    asked = []
    real = archive_plan._record_preflight

    def spy(db, verdict, item, *args, **kwargs):
        asked.append(item["title"])
        return real(db, verdict, item, *args, **kwargs)

    monkeypatch.setattr(archive_plan, "_record_preflight", spy)
    # Another valid ISBN, so no question about its old title comes on top.
    _insert_item(db, title="Mine", isbn="9791090636071", upc=UPC)
    _import(db, tmp_path, [_rec(id=1, title="Alone", isbn="9780441013593",
                                upc=UPC if mode == "update" else None),
                           *({**r, "id": r["id"] + 1} for r in _pair(I10, I13))], mode)
    # Once in the preview and once in the import, as before each write.
    assert asked.count("Alone") == 2 < asked.count("one")


@pytest.mark.parametrize("held", [I13, I10])
@pytest.mark.parametrize("trashed", ["one", "two"])
@BOTH_FORMS
@MODES
def test_a_book_in_trash_comes_back_whichever_record_is_live(
        mode, texts, trashed, held, db, tmp_path):
    trash_item(db, _insert_item(db, title="Mine", isbn=held))

    verdicts, _ = _import(db, tmp_path, _pair(*texts, **{trashed: True}), mode)

    assert sorted(verdicts) == ["restore", "skip"]
    assert _books(db) == [("Mine", held, 1)]


@MODES
def test_records_of_two_types_are_two_items(mode, db, tmp_path):
    records = _pair(I10, I13)
    records[1]["media_type"] = "ebook"

    verdicts, _ = _import(db, tmp_path, records, mode)

    assert verdicts == ["create", "create"]


UPC = "0012345678905"


def _barcode_pair(*texts, **deleted):
    """Two records of one ISBN. The barcode of the first is on an item here."""
    records = _pair(*texts, **deleted)
    records[0]["upc"] = UPC
    return records


def test_a_skipped_barcode_match_leaves_the_isbn_free(db, tmp_path):
    """Nothing is written to the matched item, so the second record is the only
    one that brings the book."""
    _insert_item(db, title="Mine", isbn=None, upc=UPC)

    verdicts, _ = _import(db, tmp_path, _barcode_pair(I13, I10), "skip")

    assert verdicts == ["skip", "create"]
    assert _books(db) == [("Mine", None, 1), ("two", I13, 1)]


@pytest.mark.parametrize("held", [None, "9791090636071"])
@BOTH_FORMS
def test_an_updated_barcode_match_takes_the_isbn(texts, held, db, tmp_path):
    """The update writes the ISBN, so the second record is the same book. The
    preview has to say so, or the import takes its own write for a change."""
    _insert_item(db, title="Mine", isbn=held, upc=UPC)
    db.commit()

    for _ in range(2):  # and importing it again changes nothing
        plan, report = _plan_apply(
            db, _archive(tmp_path, {"items": _barcode_pair(*texts)}), "update")
        assert [r["verdict"] for r in plan["items"]] == ["update", "skip"]
        for said in (plan["summary"], report):
            assert said["set_aside"] == [{"title": "two", "reason": "repeat"}]
        assert (report["updated"], report["drifted"], report["errors"]) == (1, 0, [])
        assert _books(db) == [("one", I13, 1)]


@pytest.mark.parametrize("why", ["rating", "trash", "platform"])
def test_a_refused_barcode_match_leaves_the_isbn_free(why, db, tmp_path):
    media = "video_game" if why == "platform" else "book"
    _insert_item(db, title="Mine", isbn=None, upc=UPC, media_type=media)
    records = _barcode_pair(I13, I13)
    for record in records:
        record["media_type"] = media
    if why == "rating":
        records[0]["rating"] = 99
    elif why == "platform":
        records[0]["platform"] = "not-registered-here"
    else:
        trash_item(db, _insert_item(db, title="Gone", isbn=I13))
    db.commit()

    plan, report = _plan_apply(db, _archive(tmp_path, {"items": records}), "update")

    assert plan["items"][-1]["verdict"] == ("restore" if why == "trash" else "create")
    assert (report["updated"], report["drifted"], len(report["errors"])) == (0, 0, 1)
    assert _books(db) == [("Mine", None, 1), ("Gone" if why == "trash" else "two", I13, 1)]


@pytest.mark.parametrize("trashed", ["one", "two"])
@BOTH_FORMS
def test_a_live_barcode_match_and_a_deleted_record(texts, trashed, db, tmp_path):
    """The live record writes the book, wherever it stands. An update writes no
    copies, so bad ones do not make it give way to the deleted one."""
    _insert_item(db, title="Mine", isbn=None, upc=UPC)
    records = _obsolete_and_current(texts, trashed)
    next(r for r in records if r["title"] == "Current").update(upc=UPC, copies="bad")

    _, report = _import(db, tmp_path, records, "update")

    assert [aside["title"] for aside in report["set_aside"]] == ["Obsolete"]
    [row] = db.execute("SELECT title, publisher, isbn, deleted_at FROM items").fetchall()
    assert tuple(row) == ("Current", "Keep", I13, None)


@pytest.mark.parametrize("live", [0, 1])
def test_a_deleted_barcode_match_gives_way_to_the_live_record(live, db, tmp_path):
    _insert_item(db, title="Mine", isbn=None, upc=UPC)
    records = _barcode_pair(I13, I13, one=True)
    if live == 0:
        records.reverse()

    _, report = _import(db, tmp_path, records, "update")

    assert [aside["title"] for aside in report["set_aside"]] == ["one"]
    assert _books(db) == [("Mine", None, 1), ("two", I13, 1)]


@MODES
def test_the_isbn_before_the_barcode_is_as_it_was(mode, db, tmp_path):
    _insert_item(db, title="Mine", isbn=None, upc=UPC)

    verdicts, report = _import(db, tmp_path, _barcode_pair(I13, I13)[::-1], mode)

    assert verdicts == ["create", "skip"]
    assert [aside["title"] for aside in report["set_aside"]] == ["one"]
    assert _books(db) == [("Mine", None, 1), ("two", I13, 1)]
