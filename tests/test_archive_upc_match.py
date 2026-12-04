"""C11 — a live UPC match is a match (plan archive-record-savepoint, T4).

Before this, an archive record whose UPC a live row held (no ISBN) planned as
`create` and failed at apply on the (household, upc, media_type) UNIQUE key.
Now `_dedupe_lookup` has a UPC arm, after the ISBN arm and before the
title/author heuristic, mirroring `_trashed_twin_lookup`."""

from app.services import upc as upc_svc
from tests.conftest import _insert_item
from tests.test_archive import _plan_and_apply, _zip_for

_UPC = upc_svc.normalize_upc("012345678905")  # the EAN-13 form an export carries


def _record(**extra):
    rec = {"id": 1, "title": "B", "media_type": "dvd", "upc": _UPC}
    rec.update(extra)
    return rec


def _titles(db):
    return [r[0] for r in db.execute("SELECT title FROM items ORDER BY id")]


def _seed(db, **kw):
    _insert_item(db, title="A", isbn=None, upc=_UPC, media_type="dvd", **kw)
    db.execute("COMMIT")


def test_upc_match_skips(db, tmp_path):
    _seed(db)
    plan, report = _plan_and_apply(db, _zip_for(tmp_path, {"items": [_record()]}))
    rec = plan["items"][0]
    assert (rec["verdict"], rec["basis"]) == ("skip", "upc")
    assert plan["summary"]["by_basis"]["upc"] == 1
    assert plan["summary"]["errors"] == []
    assert (report["skipped"], report["imported"], report["drifted"]) == (1, 0, 0)
    assert report["errors"] == []
    assert _titles(db) == ["A"]


def test_upc_match_updates_in_update_mode(db, tmp_path):
    _seed(db)
    plan, report = _plan_and_apply(
        db, _zip_for(tmp_path, {"items": [_record()]}), mode="update")
    rec = plan["items"][0]
    assert (rec["verdict"], rec["basis"]) == ("update", "upc")
    assert plan["summary"]["by_basis"]["upc"] == 1
    assert (report["updated"], report["imported"], report["drifted"]) == (1, 0, 0)
    assert report["errors"] == []
    assert _titles(db) == ["B"]


def test_upc_on_a_different_media_type_creates(db, tmp_path):
    _seed(db)
    plan, report = _plan_and_apply(
        db, _zip_for(tmp_path, {"items": [_record(media_type="book")]}))
    assert plan["items"][0]["verdict"] == "create"
    assert plan["summary"]["by_basis"]["upc"] == 0
    assert report["imported"] == 1 and report["errors"] == []
    assert sorted(_titles(db)) == ["A", "B"]


def test_trashed_only_upc_twin_still_restores(db, tmp_path):
    _insert_item(db, title="A", isbn=None, upc=_UPC, media_type="dvd")
    db.execute("UPDATE items SET deleted_at = datetime('now')")
    db.execute("COMMIT")
    plan, report = _plan_and_apply(db, _zip_for(tmp_path, {"items": [_record()]}))
    rec = plan["items"][0]
    assert (rec["verdict"], rec["basis"]) == ("restore", "upc")
    assert plan["summary"]["by_basis"]["upc"] == 0
    assert report["restored"] == 1 and report["drifted"] == 0


def test_unseen_isbn_with_a_title_twin_is_a_create_not_a_match(db, tmp_path):
    # R5 / G81: an ISBN miss never falls through to title/author.
    _insert_item(db, title="Dune", authors="Frank Herbert", isbn=None,
                 media_type="book")
    db.execute("COMMIT")
    library = {"items": [{"id": 1, "title": "Dune", "authors": "Frank Herbert",
                          "isbn": "9780441013593", "media_type": "book"}]}
    plan, report = _plan_and_apply(db, _zip_for(tmp_path, library))
    assert plan["items"][0]["verdict"] == "create"
    assert plan["items"][0]["basis"] is None
    assert report["imported"] == 1 and report["errors"] == []
