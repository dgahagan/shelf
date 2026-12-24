"""Archive import of records and items that share a title, an author and a type.

Every case is previewed and applied, which must say the same, and then imported
again, which must change nothing. The rule itself is `test_title_pairs.py`'s.
"""

import json

import pytest

from app import config
from app.services import item_write
from app.services.archive import apply_plan, merge_archive, plan_archive, read_archive
from tests.test_archive import _write_zip
from tests.test_same_title_csv import (
    BAD, P, Q, _said, _seed, _table, _years, both_modes, both_orders)


def _rec(n, **fields):
    return {"id": n, "title": "Twin", "authors": "A", "media_type": "book", "owned": 1,
            "source": "manual", **fields}


def _records(*rows):
    """A record for each row. `trashed` is a record from its library's Trash."""
    out = []
    for n, row in enumerate(rows, 1):
        row = dict(row)
        if row.pop("trashed", False):
            row["deleted_at"] = "2026-01-02 03:04:05"
        out.append(_rec(n, **row))
    return out


def _zip(tmp_path, records, covers=(), **library):
    return _write_zip(tmp_path / "a.zip", list(covers),
                      library=json.dumps({"items": records, **library}))


def _import(db, path, mode="update", between=None, **selection):
    """Preview, then apply what was previewed."""
    with read_archive(path) as reader:
        plan = plan_archive(db, reader, mode=mode)
    if between is not None:
        between()
        db.commit()
    with read_archive(path) as reader:
        report = apply_plan(db, reader, plan, selection)
    db.commit()
    return plan, report


def _agree(plan, report):
    summary = plan["summary"]
    assert report["drifted"] == 0 and report["errors"] == summary["errors"]
    assert (report["imported"] + report["trashed"], report["skipped"], report["updated"],
            report["restored"]) == tuple(
                summary[v] for v in ("create", "skip", "update", "restore"))
    for key in ("set_aside", "set_aside_count"):
        assert report[key] == summary[key]
    assert summary["set_aside"] == [
        {"title": r["title"], "reason": r["aside"]} for r in plan["items"] if r["aside"]]


def _twice(db, path, mode):
    """The first import's plan. An item it restores keeps its own details, and
    the next Update refreshes them, so then only the items are compared."""
    plan, report = _import(db, path, mode)
    _agree(plan, report)
    held = _table(db)
    again, second = _import(db, path, mode)
    _agree(again, second)
    if report["restored"]:
        assert _said(db, "id") == [(r["id"], r["deleted_at"] is not None) for r in held]
    else:
        assert _table(db) == held
    assert (second["imported"], second["trashed"], second["restored"]) == (0, 0, 0)
    assert second["set_aside"] == report["set_aside"]
    return plan


def _verdicts(plan):
    return [r["aside"] or r["verdict"] for r in plan["items"]]


@both_modes
@both_orders
class TestPairs:
    def test_an_owned_item_and_a_wished_twin_stay_as_they_are(self, db, tmp_path, mode, step):
        _seed(db, {**P, "source": "manual"},
              {**Q, "source": "manual", "owned": 0, "wishlisted": True})
        before = _table(db)
        rows = [P, {**Q, "owned": 0, "wishlisted": True}][::step]
        plan = _twice(db, _zip(tmp_path, _records(*rows)), mode)
        assert _verdicts(plan) == [mode, mode]
        assert _table(db) == before
        assert _said(db, "owned") == [(1, False), (0, False)]

    def test_a_pair_comes_back_into_an_empty_library(self, db, tmp_path, mode, step):
        plan = _twice(db, _zip(tmp_path, _records(*[P, Q][::step])), mode)
        assert _verdicts(plan) == ["create", "create"]
        assert sorted(_years(db)) == [(2001, "P1", False), (2019, "P2", False)]

    def test_the_missing_one_is_added(self, db, tmp_path, mode, step):
        _seed(db, Q)
        _twice(db, _zip(tmp_path, _records(*[P, Q][::step])), mode)
        assert _years(db) == [(2019, "P2", False), (2001, "P1", False)]

    def test_one_in_trash_comes_back(self, db, tmp_path, mode, step):
        _seed(db, P, {**Q, "trashed": True})
        plan = _twice(db, _zip(tmp_path, _records(*[P, Q][::step])), mode)
        assert sorted(_verdicts(plan)) == sorted([mode, "restore"])
        assert _years(db) == [(2001, "P1", False), (2019, "P2", False)]

    def test_one_in_trash_stays_there_with_the_current_archive(self, db, tmp_path, mode, step):
        _seed(db, P, {**Q, "trashed": True})
        _twice(db, _zip(tmp_path, _records(*[P, {**Q, "trashed": True}][::step])), mode)
        assert _years(db) == [(2001, "P1", False), (2019, "P2", True)]

    def test_two_deleted_records_and_one_refused_isbn(self, db, tmp_path, mode, step):
        rows = [{"isbn": BAD, "trashed": True}, {"trashed": True}][::step]
        plan = _records(*rows)
        path = _zip(tmp_path, plan)
        report = _import(db, path, mode)[1]
        assert (report["trashed"], report["skipped"]) == (2, 0)
        assert _import(db, path, mode)[1]["skipped"] == 2

    def test_twins_alike_in_everything(self, db, tmp_path, mode, step):
        path = _zip(tmp_path, _records({}, {}))
        assert _verdicts(_twice(db, path, mode)) == ["create", "create"]

    def test_two_platforms(self, db, tmp_path, mode, step):
        _seed(db, {"platform": "ps4"}, {"platform": "switch"}, media="video_game")
        rows = [{"platform": p, "media_type": "video_game"} for p in ("ps4", "switch", "ps5")]
        plan = _twice(db, _zip(tmp_path, _records(*rows[::step])), mode)
        assert sorted(_verdicts(plan)) == sorted([mode, mode, "create"])
        assert _said(db, "platform") == [("ps4", False), ("switch", False), ("ps5", False)]

    def test_two_asins(self, db, tmp_path, mode, step):
        """The cleaned ASIN is compared, as it is written."""
        ids = _seed(db, {"asin": "B0AAAAAAA1"}, {"asin": "B0AAAAAAA2"})
        before = _said(db, "asin")
        rows = [{"asin": " b0aaaaaaa1"}, {"asin": "B0AAAAAAA2"}][::step]
        plan = _twice(db, _zip(tmp_path, _records(*rows)), mode)
        assert _verdicts(plan) == [mode, mode]
        assert [r["twin"] for r in plan["items"]] == ids[::step]
        assert _said(db, "asin") == before

    @pytest.mark.parametrize("numbers", [((1, None), (2, None)), ((44, "44a"), (44, None))])
    def test_a_series_number_stays_on_its_own_item(self, db, tmp_path, mode, step, numbers):
        rows = [{"series_name": "S", "series_position": n, "series_label": label}
                for n, label in numbers]
        _seed(db, *({**r, "source": "manual"} for r in rows))
        before = _table(db)
        plan = _twice(db, _zip(tmp_path, _records(*rows[::step])), mode)
        assert (_verdicts(plan), _table(db)) == ([mode, mode], before)

    @pytest.mark.parametrize("isbn, pad", [(None, " "), (None, "\t"), (BAD, "\t")])
    def test_white_space_in_the_library_is_no_difference(
            self, db, tmp_path, mode, step, isbn, pad):
        _seed(db, {"isbn": f"{isbn}{pad}"} if isbn else {"title": f"Twin{pad}"})
        path = _zip(tmp_path, _records({"isbn": isbn} if isbn else {}))
        assert _verdicts(_import(db, path, mode)[0]) == [mode]
        assert len(_table(db)) == 1

    @pytest.mark.parametrize("year", ["2016-12", "2016-12-05", 2016])
    def test_a_partial_date_is_the_year_it_is_stored_as(self, db, tmp_path, mode, step, year):
        _seed(db, *[{"publish_year": 2001}, {"publish_year": 2016}][::step])
        ids = [r["id"] for r in _table(db) if r["publish_year"] == 2016]
        plan, _report = _import(db, _zip(tmp_path, _records({"publish_year": year})), mode)
        assert [r["twin"] for r in plan["items"]] == ids


@both_modes
class TestSetAside:
    def test_a_third_edition_in_a_bulk_import_is_named(self, db, tmp_path, mode):
        """Every item has one `created_at`, which proves nothing."""
        at = "2026-01-01 00:00:00"
        _seed(db, {**P, "created_at": at}, {**Q, "created_at": at})
        before = _table(db)
        rec = _rec(1, publish_year=2010, publisher="P3", created_at=at)
        plan = _twice(db, _zip(tmp_path, [rec]), mode)
        assert plan["summary"]["set_aside"] == [{"title": "Twin", "reason": "unsure"}]
        assert plan["summary"]["by_basis"] == {"isbn": 0, "upc": 0, "title_authors": 0}
        assert _table(db) == before

    def test_it_makes_no_location_and_no_platform(self, db, tmp_path, mode):
        _seed(db, {**P, "platform": "ps4"}, {**Q, "platform": "switch"}, media="video_game")
        rec = _rec(1, media_type="video_game", publish_year=2010, publisher="P3",
                   location="Only Here", platform="pc98")
        before = _table(db)
        plan = _twice(db, _zip(tmp_path, [rec], game_platforms=[
            {"slug": "pc98", "name": "PC-98"}]), mode)
        assert _verdicts(plan) == ["unsure"]
        assert db.execute(
            "SELECT COUNT(*) FROM game_platforms WHERE slug = 'pc98'").fetchone()[0] == 0
        assert plan["summary"]["would_create"]["locations"] == []
        assert db.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 0
        assert _table(db) == before

    def test_a_second_record_with_one_barcode_is_a_repeat(self, db, tmp_path, mode):
        recs = _records({**P, "upc": "5012345678900"}, {**Q, "upc": "5012345678900"})
        plan = _twice(db, _zip(tmp_path, recs), mode)
        assert _verdicts(plan) == ["create", "repeat"]
        assert _years(db) == [(2001, "P1", False)]

    def test_the_one_shot_import_names_them_too(self, db, tmp_path, mode):
        _seed(db, P, Q)
        recs = [_rec(n, publish_year=1900 + n, publisher="P3") for n in range(1, 26)]
        with read_archive(_zip(tmp_path, recs)) as reader:
            report = merge_archive(db, reader, mode=mode)
        assert (report["skipped"], report["set_aside_count"], len(report["set_aside"])) == (
            25, 25, 20)


class TestDrift:
    """A record whose partner changed since the preview is left alone."""

    def test_an_edit_that_changes_the_partner(self, db, tmp_path):
        first, second = _seed(db, P, Q)
        path = _zip(tmp_path, _records({**P, "notes": "new"}))

        def swap():
            for item, year, publisher in ((first, 2019, "P2"), (second, 2001, "P1")):
                db.execute("UPDATE items SET publish_year = ?, publisher = ? WHERE id = ?",
                           (year, publisher, item))
        plan, report = _import(db, path, between=swap)
        assert plan["items"][0]["twin"] == first
        assert (report["drifted"], report["updated"]) == (1, 0)
        assert _said(db, "notes") == [(None, False), (None, False)]

    def test_an_added_item_that_takes_the_record(self, db, tmp_path):
        _seed(db, {"publisher": "P1"})
        path = _zip(tmp_path, _records({**P, "page_count": 100}))
        _plan, report = _import(db, path, between=lambda: _seed(db, {**P, "page_count": 100}))
        assert (report["drifted"], report["updated"]) == (1, 0)

    def test_an_edit_that_keeps_the_partner(self, db, tmp_path):
        first, _second = _seed(db, P, Q)
        path = _zip(tmp_path, _records({**P, "notes": "new"}))
        _plan, report = _import(db, path, between=lambda: db.execute(
            "UPDATE items SET page_count = 5 WHERE id = ?", (first,)))
        assert (report["drifted"], report["updated"]) == (0, 1)

    def test_a_plan_made_before_partners_were_recorded_applies(self, db, tmp_path):
        _seed(db, P, Q)
        path = _zip(tmp_path, _records({**P, "notes": "new"}))
        with read_archive(path) as reader:
            plan = plan_archive(db, reader, mode="update")
            for record in plan["items"]:
                del record["twin"], record["aside"]
            report = apply_plan(db, reader, plan)
        assert (report["drifted"], report["updated"]) == (0, 1)
        assert _said(db, "notes") == [("new", False), (None, False)]


@both_modes
@pytest.mark.parametrize("stored", ["9780441013593\t", "9780441013593\u00a0"])
@pytest.mark.parametrize("trashed", [False, True], ids=["live", "in trash"])
def test_a_valid_isbn_stored_with_white_space_is_found(db, tmp_path, mode, stored, trashed):
    [item] = _seed(db, {"isbn": stored, "title": "Another title", "trashed": trashed})
    path = _zip(tmp_path, _records({"isbn": "9780441013593"}))
    plan, report = _import(db, path, mode)
    _agree(plan, report)
    assert [(r["verdict"], r["basis"], r["twin"]) for r in plan["items"]] == [
        ("restore" if trashed else mode, "isbn", item)]
    assert _said(db, "id") == [(item, False)]
    # The same item the next time, whatever the update stored.
    plan, report = _import(db, path, mode)
    _agree(plan, report)
    assert (plan["items"][0]["twin"], len(_table(db))) == (item, 1)


@both_orders
def test_each_cover_lands_on_its_own_item(db, tmp_path, step):
    _seed(db, P, Q)
    jpeg = {y: b"\xff\xd8\xff\xe0" + str(y).encode() * 100 for y in (2001, 2019)}
    recs = _records(*[{**P, "cover": "covers/2001.jpg"}, {**Q, "cover": "covers/2019.jpg"}][::step])
    _plan, report = _import(db, _zip(
        tmp_path, recs, [(f"covers/{y}.jpg", data) for y, data in jpeg.items()]))
    assert report["covers_installed"] == 2
    for row in _table(db):
        path = config.COVERS_DIR / f"{row['id']}.jpg"
        assert path.read_bytes() == jpeg[row["publish_year"]]


@both_orders
def test_a_record_that_fails_leaves_its_item_and_its_twins_alone(db, tmp_path, step):
    """Only a write can find this fault, after the pairing: the twin's record
    still goes to its own item, and not to the one the failed record left."""
    _seed(db, P, Q)
    rows = [{**P, "rating": 99, "notes": "bad"}, {**Q, "notes": "good"}][::step]
    _plan, report = _import(db, _zip(tmp_path, _records(*rows)))
    assert (report["updated"], report["error_count"], report["drifted"]) == (1, 1, 0)
    assert _said(db, "publish_year", "notes") == [(2001, None, False), (2019, "good", False)]


@both_modes
def test_a_malformed_record_is_reported_and_the_rest_imported(db, tmp_path, mode):
    recs = [_rec(1, title=5), _rec(2, authors=["A", "B"]), _rec(3, **P)]
    plan, report = _import(db, _zip(tmp_path, recs), mode)
    assert report["drifted"] == 0
    assert (report["imported"], report["error_count"]) == (1, 2)
    assert plan["summary"]["error_count"] == 2
    assert _years(db) == [(2001, "P1", False)]


def test_a_live_title_beats_a_barcode_in_trash(db, tmp_path):
    """As before the pairing: the live item is the match, and the update is
    refused by name because the item in Trash holds the barcode."""
    _seed(db, {"title": "Other", "upc": "5012345678900", "trashed": True}, P)
    before = _table(db)
    plan, report = _import(db, _zip(tmp_path, _records({**P, "upc": "5012345678900"})))
    assert plan["items"][0]["verdict"] == "update"
    assert report["error_count"] == 1 and "Trash" in report["errors"][0]
    assert _table(db) == before


def test_a_restore_never_takes_ownership_away(db, tmp_path):
    """The item is the only one of its title. The next import pairs it on what
    the restore left, so the projection must know what that is."""
    _seed(db, {**P, "owned": 0, "wishlisted": True, "trashed": True})
    _twice(db, _zip(tmp_path, _records(P)), "skip")
    assert _said(db, "owned") == [(1, False)]


def test_the_preview_reads_one_snapshot(admin_client, db, tmp_path, monkeypatch):
    """The route opens the transaction, so all of the preview's reads see one
    library. `plan_archive` itself opens none."""
    from app.routers import archive as route
    seen = []

    def spy(conn, *args, **kwargs):
        seen.append(conn.in_transaction)
        return plan_archive(conn, *args, **kwargs)
    monkeypatch.setattr(route, "plan_archive", spy)
    resp = admin_client.post("/api/import/archive/plan", data={"mode": "skip"}, files={
        "file": ("a.zip", _zip(tmp_path, _records(P)).read_bytes(), "application/zip")})
    assert resp.json()["plan"]["summary"]["create"] == 1
    assert seen == [True]


def test_another_households_twin_is_no_partner(db, tmp_path):
    from app import household
    from app.database import get_db
    other = db.execute("INSERT INTO households (name) VALUES ('Other')").lastrowid
    db.commit()
    with household.household_scope(other), get_db() as conn:
        item_write.insert_item(conn, title="Twin", authors="A", publish_year=2001)
    plan, report = _import(db, _zip(tmp_path, _records(P)))
    assert plan["items"][0]["verdict"] == "create" and report["imported"] == 1


def test_a_refused_record_takes_no_part(db, tmp_path):
    """One bad location: the other record gets the lone item."""
    _seed(db, {})
    recs = [_rec(1, location=["x"], **P), _rec(2, **Q)]
    plan, report = _import(db, _zip(tmp_path, recs))
    assert [r["verdict"] for r in plan["items"]] == ["update"]
    assert (report["updated"], report["error_count"]) == (1, 1)


CODE = "5012345678900"


@pytest.mark.parametrize("first, updated", [
    ({"title": "Renamed"}, "update"),            # the item leaves the title
    ({"isbn": "9780441013593"}, "update"),       # a title match cannot reach it now
    ({}, "unsure")])
@both_modes
def test_an_item_found_by_its_barcode_counts_for_the_title_it_will_have(
        db, tmp_path, mode, first, updated):
    """The second record is the title's one item only when the first item is
    not one of the title any more. Skip changes nothing, so there it always is."""
    _seed(db, {"upc": CODE}, {"publish_year": 2019})
    recs = [_rec(1, **{"upc": CODE, **first}), _rec(2, publish_year=2010)]
    plan = _twice(db, _zip(tmp_path, recs), mode)
    assert _verdicts(plan) == (["skip", "unsure"] if mode == "skip" else ["update", updated])


@both_orders
@pytest.mark.parametrize("fault", [{"rating": 99}, {"platform": "nowhere"}, {"reading_status": "x"}])
@pytest.mark.parametrize("other", [P, {"publish_year": 1990}], ids=["alike", "neither"])
def test_a_refused_rename_leaves_the_item_under_its_old_title(db, tmp_path, step, fault, other):
    """Its update never lands, so the other record is not the title's only one."""
    _seed(db, {**P, "upc": CODE}, Q, media="video_game")
    before = _table(db)
    recs = [{"title": "Moved", "upc": CODE, "media_type": "video_game", **P, **fault},
            {"media_type": "video_game", **other}][::step]
    plan, report = _import(db, _zip(tmp_path, _records(*recs)))
    assert [r["aside"] for r in plan["items"] if r["title"] == "Twin"] == ["unsure"]
    assert (report["updated"], report["error_count"], report["drifted"]) == (0, 1, 0)
    assert report["set_aside"] == plan["summary"]["set_aside"]
    assert _table(db) == before


@both_modes
@both_orders
@pytest.mark.parametrize("trashed", [False, True], ids=["live", "in trash"])
def test_two_records_that_lead_to_one_item_are_not_both_written(
        db, tmp_path, mode, step, trashed):
    """One by its ISBN and one by its barcode."""
    isbn = "9780441013593"
    _seed(db, {**P, "isbn": isbn, "upc": CODE, "trashed": trashed})
    recs = [{**P, "isbn": isbn}, {**Q, "upc": CODE, "owned": 0}][::step]
    plan, report = _import(db, _zip(tmp_path, _records(*recs)), mode)
    _agree(plan, report)
    assert _verdicts(plan) == ["restore" if trashed else mode, "repeat"]
    year = 2001 if step == 1 or mode == "skip" or trashed else 2019
    assert _said(db, "publish_year") == [(year, False)]


def test_a_deleted_record_found_by_its_barcode_is_no_live_edition(db, tmp_path):
    _seed(db, {"upc": CODE, "trashed": True}, {"publish_year": 2019})
    recs = _records({"upc": CODE, "trashed": True}, {"publish_year": 2010})
    plan = _twice(db, _zip(tmp_path, recs), "update")
    assert _verdicts(plan) == ["skip", "update"]


@both_modes
def test_a_barcode_in_trash_names_the_item_where_the_title_cannot(db, tmp_path, mode):
    _seed(db, {"title": "Other", "upc": CODE, "trashed": True}, P, Q)
    _restored_by_barcode(db, tmp_path, mode)


@both_modes
def test_a_barcode_brings_back_the_titles_only_item(db, tmp_path, mode):
    _seed(db, {"upc": CODE, "trashed": True})
    _restored_by_barcode(db, tmp_path, mode)


def _restored_by_barcode(db, tmp_path, mode):
    plan, report = _import(db, _zip(tmp_path, _records(
        {"publish_year": 1990, "publisher": "P3", "upc": CODE})), mode)
    _agree(plan, report)
    assert _verdicts(plan) == ["restore"] and report["restored"] == 1


def test_a_value_the_write_refuses_stops_only_its_own_record(db, tmp_path):
    _seed(db, {**P, "media_type": "dvd"}, {**Q, "media_type": "dvd"})
    recs = [_rec(1, media_type="dvd", digitization="nonsense", **P),
            _rec(2, media_type="dvd", notes="good", **Q)]
    _plan, report = _import(db, _zip(tmp_path, recs))
    assert (report["updated"], report["error_count"]) == (1, 1)
    assert _said(db, "notes") == [(None, False), ("good", False)]
