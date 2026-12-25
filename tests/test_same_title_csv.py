"""CSV import of rows and items that share a title, an author and a type.

Each file is imported twice, and the second import must change nothing. The
rule itself is `test_title_pairs.py`'s; these go through the route.
"""

import csv
import io

import pytest

from app.services import item_write
from tests.conftest import _insert_item, _insert_location
from tests.test_audible_import_route import ASIN_A, ASIN_B, _cli_tsv
from tests.test_catalogue_imports import LIBIB_COLUMNS
from tests.test_csv_roundtrip import _export, _import, _wipe_library

BAD, OTHER_BAD = "9780441013590", "9780441013591"
P = {"publish_year": 2001, "publisher": "P1"}
Q = {"publish_year": 2019, "publisher": "P2"}
#: Shelf's own CSV carries `source`; the same header without it is any other.
HAND = ("title", "authors", "media_type", "isbn", "publish_year", "publisher", "page_count",
        "platform", "disc_format", "location", "deleted", "tags")
OWN = (*HAND, "source")

both_modes = pytest.mark.parametrize("mode", ["skip", "update"])
both_orders = pytest.mark.parametrize("step", [1, -1], ids=["in order", "reversed"])


def _seed(db, *items, media="book"):
    ids = []
    for item in items:
        fields = {"title": "Twin", "authors": "A", "isbn": None, "media_type": media, **item}
        trashed = fields.pop("trashed", False)
        ids.append(_insert_item(db, **fields))
        if trashed:
            item_write.trash_item(db, ids[-1])
    db.commit()
    return ids


def _file(*rows, header=OWN, media="book"):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=header, restval="", extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({"title": "Twin", "authors": "A", "media_type": media,
                         "source": "manual", **row})
    return out.getvalue()


def _table(db):
    rows = db.execute("SELECT i.*, (SELECT COUNT(*) FROM item_copies c WHERE c.item_id = i.id) "
                      "AS copies FROM items i ORDER BY id").fetchall()
    return [{k: r[k] for k in r.keys() if k != "updated_at"} for r in rows]


def _said(db, *names):
    """Each item as `names`, and whether it is in Trash."""
    return [(*(r[n] for n in names), r["deleted_at"] is not None) for r in _table(db)]


def _reasons(result):
    assert result["set_aside_count"] == len(result["set_aside"]) <= result["skipped"]
    return [(e["row"], e["reason"]) for e in result["set_aside"]]


def _twice(client, db, content, mode):
    """Import, check that every row is counted once and that a second import
    of the file changes nothing, and return the first answer."""
    first = _import(client, content, mode)
    assert first["errors"] == []
    dialect = "excel-tab" if "\t" in content.splitlines()[0] else "excel"
    rows = len(list(csv.DictReader(io.StringIO(content), dialect=dialect)))
    assert sum(first[k] for k in ("imported", "skipped", "restored", "trashed")) == rows
    held = _table(db)
    second = _import(client, content, mode)
    assert second["errors"] == []
    assert _table(db) == held
    assert [e["row"] for e in second["set_aside"]] == [e["row"] for e in first["set_aside"]]
    return first


def _years(db):
    return _said(db, "publish_year", "publisher")


@both_modes
@both_orders
class TestShelfsOwnFile:
    def test_a_pair_in_both_stays_as_it_is(self, admin_client, db, mode, step):
        _seed(db, P, Q)
        before = _table(db)
        result = _twice(admin_client, db, _file(*[P, Q][::step]), mode)
        assert _reasons(result) == []
        assert _table(db) == before

    def test_a_pair_comes_back_into_an_empty_library(self, admin_client, db, mode, step):
        result = _twice(admin_client, db, _file(*[P, Q][::step]), mode)
        assert result["imported"] == 2
        assert sorted(_years(db)) == [(2001, "P1", False), (2019, "P2", False)]

    def test_the_missing_one_is_added(self, admin_client, db, mode, step):
        _seed(db, Q)
        result = _twice(admin_client, db, _file(*[P, Q][::step]), mode)
        assert _reasons(result) == []
        assert _years(db) == [(2019, "P2", False), (2001, "P1", False)]

    def test_one_in_trash_comes_back_from_an_older_file(self, admin_client, db, mode, step):
        _seed(db, P, {**Q, "trashed": True})
        result = _twice(admin_client, db, _file(*[P, Q][::step]), mode)
        assert result["restored"] == 1
        assert _years(db) == [(2001, "P1", False), (2019, "P2", False)]

    def test_one_in_trash_stays_there_with_the_current_file(self, admin_client, db, mode, step):
        _seed(db, P, {**Q, "trashed": True})
        _twice(admin_client, db, _file(*[P, {**Q, "deleted": 1}][::step]), mode)
        assert _years(db) == [(2001, "P1", False), (2019, "P2", True)]

    def test_a_live_and_a_deleted_twin_come_back_as_they_were(self, admin_client, db, mode, step):
        result = _twice(admin_client, db, _file(*[P, {**Q, "deleted": 1}][::step]), mode)
        assert (result["imported"], result["trashed"]) == (1, 1)
        assert _years(db) == [(2001, "P1", False), (2019, "P2", True)]

    def test_two_deleted_rows_and_one_refused_isbn(self, admin_client, db, mode, step):
        rows = [{"isbn": BAD, "deleted": 1}, {"deleted": 1}][::step]
        result = _twice(admin_client, db, _file(*rows), mode)
        assert (result["trashed"], result["skipped"]) == (2, 0)

    def test_a_refused_twin_beside_the_plain_item(self, admin_client, db, mode, step):
        _seed(db, {"publisher": "P2"})
        rows = [{"isbn": BAD, "publisher": "P1"}, {"publisher": "P2"}][::step]
        _twice(admin_client, db, _file(*rows), mode)
        assert _said(db, "publisher") == [("P2", False), ("P1", False)]

    @pytest.mark.parametrize("media, field, values", [
        ("dvd", "disc_format", ("dvd", "bluray")), ("video_game", "platform", ("ps4", "switch"))])
    def test_two_releases(self, admin_client, db, mode, step, media, field, values):
        _seed(db, {field: values[0]}, media=media)
        rows = [{field: v} for v in values][::step]
        _twice(admin_client, db, _file(*rows, media=media), mode)
        assert _said(db, field) == [(values[0], False), (values[1], False)]

    def test_a_source_and_its_tags_stay_together(self, admin_client, db, mode, step):
        """`source` is all that tells the two apart, and it is never written."""
        ids = _seed(db, {"source": "manual"}, {"source": "openlibrary"})
        rows = [{"source": "manual", "tags": "mine"},
                {"source": "openlibrary", "tags": "theirs"}][::step]
        _twice(admin_client, db, _file(*rows), mode)
        got = [[r["name"] for r in db.execute(
            "SELECT t.name FROM tags t JOIN item_tags x ON x.tag_id = t.id WHERE x.item_id = ?",
            (i,))] for i in ids]
        assert got == ([["mine"], ["theirs"]] if mode == "update" else [[], []])
        assert _said(db, "source") == [("manual", False), ("openlibrary", False)]

    def test_a_source_only_pair_into_an_empty_library(self, admin_client, db, mode, step):
        rows = [{"source": "manual"}, {"source": "openlibrary"}][::step]
        assert _twice(admin_client, db, _file(*rows), mode)["imported"] == 2

    def test_one_source_is_the_imports_own(self, admin_client, db, mode, step):
        """Both new items are stored with it, so it tells the next import nothing."""
        rows = [{"source": "manual", "tags": "mine"},
                {"source": "csv_import", "tags": "theirs"}][::step]
        result = _twice(admin_client, db, _file(*rows), mode)
        assert (result["imported"], _reasons(result)) == (2, [])
        got = [tuple(r) for r in db.execute(
            "SELECT x.item_id, t.name FROM tags t JOIN item_tags x ON x.tag_id = t.id "
            "ORDER BY x.item_id, t.name")]
        assert got == [(r["id"], row["tags"]) for r, row in zip(_table(db), rows)]

    @pytest.mark.parametrize("titles", [("twin", "Twin"), ("Twin", "Twin")])
    @pytest.mark.parametrize("numbers", [((1, None), (2, None)), ((3.1, None), (3.1, "3.10")),
                                         ((44, "44a"), (44, None))])
    def test_a_series_number_stays_on_its_own_item(
            self, admin_client, db, mode, step, titles, numbers):
        _seed(db, *({"title": t, "series_name": "S", "series_position": n, "series_label": label,
                     "source": "manual"} for t, (n, label) in zip(titles, numbers)))
        before = _table(db)
        head, *rows = _export(admin_client).splitlines()
        result = _twice(admin_client, db, "\n".join([head, *rows[::step]]), mode)
        assert (_reasons(result), _table(db)) == ([], before)

    @pytest.mark.parametrize("isbn, pad", [(None, " "), (None, "\t"), (None, "\u00a0"), (BAD, "\t")])
    def test_white_space_in_the_library_is_no_difference(
            self, admin_client, db, mode, step, isbn, pad):
        _seed(db, {"isbn": f"{isbn}{pad}"} if isbn else {"title": f"Twin{pad}"})
        result = _twice(admin_client, db, _file({"isbn": isbn or ""}), mode)
        assert result["imported"] == (mode == "update")
        assert len(_table(db)) == 1


GOOD, GOOD_10 = "9780441013593", "0441013597"


@both_modes
class TestAValidIsbnStoredWithWhiteSpace:
    @pytest.mark.parametrize("stored", [GOOD + "\t", GOOD + "\u00a0", " " + GOOD, GOOD_10 + "\t"])
    @pytest.mark.parametrize("title", ["Twin", "Another title"])
    def test_it_is_found(self, admin_client, db, mode, stored, title):
        [item] = _seed(db, {"isbn": stored})
        result = _twice(admin_client, db, _file({"isbn": GOOD, "title": title, **P}), mode)
        assert result["imported"] == (mode == "update") and _reasons(result) == []
        [row] = _table(db)
        assert (row["id"], row["isbn"]) == (item, stored)
        assert row["publisher"] == ("P1" if mode == "update" else None)

    def test_one_in_trash_comes_back(self, admin_client, db, mode):
        _seed(db, {"isbn": GOOD + "\t", "trashed": True})
        assert _twice(admin_client, db, _file({"isbn": GOOD}), mode)["restored"] == 1
        assert _said(db, "isbn") == [(GOOD + "\t", False)]

    @pytest.mark.parametrize("exact_in_trash, item", [(False, 0), (True, 1)])
    def test_a_live_item_goes_first_and_then_the_exact_text(
            self, admin_client, db, mode, exact_in_trash, item):
        ids = _seed(db, {"isbn": GOOD, "trashed": exact_in_trash}, {"isbn": GOOD + "\t"})
        _twice(admin_client, db, _file({"isbn": GOOD, **P}), mode)
        assert _said(db, "id") == [(ids[0], exact_in_trash), (ids[1], False)]
        if mode == "update":
            assert [r["id"] for r in _table(db) if r["publisher"]] == [ids[item]]


@both_modes
class TestRowsLeftOut:
    def test_an_edition_that_fits_neither_item_is_named(self, admin_client, db, mode):
        _seed(db, P, Q)
        before = _table(db)
        result = _twice(admin_client, db, _file({"publish_year": 2010, "publisher": "P3"}), mode)
        assert result["set_aside"] == [{"row": 2, "title": "Twin", "reason": "unsure"}]
        assert (result["skipped"], _table(db)) == (1, before)

    @both_orders
    def test_a_file_that_is_not_shelfs_lists_one_book_twice(self, admin_client, db, mode, step):
        rows = [P, Q][::step]
        result = _twice(admin_client, db, _file(*rows, header=HAND), mode)
        assert (result["imported"], _reasons(result)) == (1, [(3, "repeat")])
        assert len(_table(db)) == 1

    def test_a_deleted_row_beside_its_live_twin_in_such_a_file(self, admin_client, db, mode):
        rows = [{**Q, "deleted": 1}, P]
        result = _twice(admin_client, db, _file(*rows, header=HAND), mode)
        assert _reasons(result) == [(2, "deleted")]
        assert _years(db) == [(2001, "P1", False)]

    def test_a_goodreads_repeat_is_named(self, admin_client, db, mode):
        content = ("Title,Author,Exclusive Shelf,Year Published\n"
                   "Twin,A,read,2001\nTwin,A,read,2019\n")
        result = _twice(admin_client, db, content, mode)
        assert (result["imported"], _reasons(result)) == (1, [(3, "repeat")])

    @pytest.mark.parametrize("second", [
        {"publish_year": 2001, "publisher": "P2"}, {"publish_year": 2001}], ids=["other", "alike"])
    def test_a_goodreads_row_listed_twice_is_written_once(self, admin_client, db, mode, second):
        first = {"publish_year": 2001, "publisher": "P1"} if "publisher" in second else second
        _seed(db, first, second)
        content = ("Title,Author,Exclusive Shelf,Publisher,Year Published\n"
                   + "Twin,A,read,P1,2001\n" * 2)
        result = _twice(admin_client, db, content, mode)
        assert _reasons(result) == [(3, "repeat")]
        assert _years(db)[1] == (2001, second.get("publisher"), False)

    def test_a_second_row_with_one_isbn_is_named(self, admin_client, db, mode):
        rows = [{"isbn": "9780441013593"}, {"isbn": "0441013597", "title": "Other"}]
        result = _twice(admin_client, db, _file(*rows), mode)
        assert result["set_aside"] == [{"row": 3, "title": "Other", "reason": "repeat"}]

    def test_a_deleted_row_matched_by_its_isbn_is_not_named(self, admin_client, db, mode):
        _seed(db, {"isbn": "9780441013593"})
        result = _import(admin_client, _file({"isbn": "9780441013593", "deleted": 1}), mode)
        assert (result["skipped"], _reasons(result)) == (1, [])

    def test_the_list_is_capped_and_the_count_is_not(self, admin_client, db, mode):
        rows = [{"title": f"T{n}", "publish_year": year} for year in (2001, 2002) for n in range(25)]
        result = _import(admin_client, _file(*rows, header=HAND), mode)
        assert (result["imported"], result["skipped"], result["set_aside_count"]) == (25, 25, 25)
        assert [e["row"] for e in result["set_aside"]] == list(range(27, 47))

    @pytest.mark.parametrize("location", ["New Room", "Missing / Shelf"])
    def test_a_row_left_out_makes_no_location(self, admin_client, db, mode, location):
        _seed(db, P, Q)
        before = db.execute("SELECT COUNT(*) FROM locations").fetchone()[0]
        result = _import(admin_client, _file(
            {"publish_year": 2010, "publisher": "P3", "location": location}), mode)
        assert (_reasons(result), result["errors"]) == ([(2, "unsure")], [])
        assert db.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == before


@both_modes
class TestFailedRows:
    @pytest.fixture(autouse=True)
    def _boom(self, monkeypatch):
        """A row tagged `boom` fails after its item is written. Skip mode writes
        no tag to an item it matches, so there only a new item's row fails."""
        from app.services import tags
        real = tags.attach_tags

        def attach(conn, item_id, names):
            if "boom" in names:
                raise ValueError("no tags today")
            return real(conn, item_id, names)
        monkeypatch.setattr(tags, "attach_tags", attach)

    def test_its_item_goes_to_the_next_row(self, admin_client, db, mode):
        _seed(db, {})
        result = _import(admin_client, _file({**P, "tags": "boom"}, Q), mode)
        if mode == "update":
            assert result["errors"] == ["Row 2: no tags today"]
            assert _years(db) == [(2019, "P2", False)]
        else:
            assert (result["errors"], len(_table(db))) == ([], 2)

    def test_a_repeat_of_it_lands(self, admin_client, db, mode):
        result = _import(admin_client, _file({**P, "tags": "boom"}, Q, P, header=HAND), mode)
        assert result["errors"] == ["Row 2: no tags today"]
        assert (result["imported"], _reasons(result)) == (1, [(4, "repeat")])
        assert _years(db) == [(2019, "P2", False)]

    @pytest.mark.parametrize("fault", [
        {"publisher": "x" * 5001}, {"location": "Missing / Shelf"}, {"platform": "x" * 5001}])
    @both_orders
    def test_a_row_sure_to_fail_hides_no_good_row(self, admin_client, db, mode, fault, step):
        rows = [P, {**P, **fault}][::step]
        result = _import(admin_client, _file(*rows, header=HAND), mode)
        # The bad row is a repeat or an error; the good one is always there.
        assert _years(db) == [(2001, "P1", False)]
        assert result["imported"] == 1
        assert len(result["errors"]) + result["set_aside_count"] == 1


    def test_a_row_sure_to_fail_takes_no_item_from_a_good_one(self, admin_client, db, mode):
        """The bad row agrees best with the item. The good one is matched all
        the same, and not called a repeat of a row that never lands."""
        _seed(db, P)
        result = _import(admin_client, _file(
            Q, {**P, "location": "Missing / Shelf"}, header=HAND), mode)
        assert _reasons(result) == [] and len(result["errors"]) == 1
        assert _years(db) == [
            (2019, "P2", False) if mode == "update" else (2001, "P1", False)]


def _libib(*rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=LIBIB_COLUMNS, restval="")
    writer.writeheader()
    writer.writerows({"item_type": "movie", **row} for row in rows)
    return out.getvalue()


@both_modes
def test_a_new_barcode_makes_the_title_more_than_one_item(admin_client, db, mode):
    """Libib carries barcodes. The first row is a new release, so the second
    is not simply the title's one item."""
    _seed(db, {"authors": "", "publish_year": 2001}, media="dvd")
    content = _libib({"title": "Twin", "ean_isbn13": "5012345678900", "publish_date": "2010"},
                     {"title": "Twin", "publish_date": "2019"})
    result = _twice(admin_client, db, content, mode)
    assert _reasons(result) == [(3, "unsure")]
    assert _said(db, "publish_year") == [(2001, False), (2010, False)]


@both_modes
def test_a_barcode_row_that_fails_gives_its_item_back(admin_client, db, mode, monkeypatch):
    from app.services import csv_import
    real = csv_import.import_row

    def late(conn, row, **kw):
        out = real(conn, row, **kw)
        if row.get("ean_isbn13"):
            raise ValueError("late")
        return out
    monkeypatch.setattr(csv_import, "import_row", late)
    _seed(db, {"authors": "", "publish_year": 2001, "upc": "5012345678900"}, media="dvd")
    content = _libib({"title": "Twin", "ean_isbn13": "5012345678900", "publish_date": "2001"},
                     {"title": "Twin", "publish_date": "2001", "publisher": "New"})
    result = _import(admin_client, content, mode)
    assert (result["errors"], _reasons(result)) == (["Row 2: late"], [])
    assert _said(db, "upc", "publish_year") == [("5012345678900", 2001, False)]


TWO = {"asin": ASIN_A, "release_date": "2001-01-01", "narrators": "N1"}, {
    "asin": ASIN_B, "release_date": "2019-01-01", "narrators": "N2"}


@both_modes
class TestAudibleRows:
    @staticmethod
    def _seed(db, *items):
        return _seed(db, *({"title": "Dune", "authors": "Frank Herbert", **i} for i in items),
                     media="audiobook")

    @staticmethod
    def _asins(db):
        return [r["asin"] for r in _table(db)]

    @both_orders
    @pytest.mark.parametrize("isbns", [(None, None), ("9780441013593", None)])
    def test_each_edition_gains_its_own_asin(self, admin_client, db, mode, step, isbns):
        self._seed(db, {"publish_year": 2001, "isbn": isbns[0]},
                   {"publish_year": 2019, "isbn": isbns[1]})
        _twice(admin_client, db, _cli_tsv(*TWO[::step]), mode)
        assert _said(db, "publish_year", "asin") == [
            (2001, ASIN_A, False), (2019, ASIN_B, False)]

    def test_one_edition_leaves_the_other_alone(self, admin_client, db, mode):
        self._seed(db, {"publish_year": 2001}, {"publish_year": 2019})
        _twice(admin_client, db, _cli_tsv(TWO[1]), mode)
        assert _said(db, "publish_year", "asin") == [(2001, None, False), (2019, ASIN_B, False)]

    def test_items_with_no_details_go_in_file_order(self, admin_client, db, mode):
        self._seed(db, {}, {})
        _twice(admin_client, db, _cli_tsv(*TWO), mode)
        assert self._asins(db) == [ASIN_A, ASIN_B]

    def test_a_lone_item_with_another_year_gains_the_asin(self, admin_client, db, mode):
        self._seed(db, {"publish_year": 1965})
        _twice(admin_client, db, _cli_tsv(TWO[0]), mode)
        assert _said(db, "publish_year", "asin") == [
            (2001 if mode == "update" else 1965, ASIN_A, False)]

    def test_years_that_fit_nothing_are_named(self, admin_client, db, mode):
        self._seed(db, {"publish_year": 1965}, {"publish_year": 1970})
        result = _twice(admin_client, db, _cli_tsv(*TWO), mode)
        assert _reasons(result) == [(2, "unsure"), (3, "unsure")]
        assert self._asins(db) == [None, None]

    @both_orders
    def test_the_edition_in_trash_comes_back(self, admin_client, db, mode, step):
        self._seed(db, {"publish_year": 2001}, {"publish_year": 2019, "trashed": True})
        _twice(admin_client, db, _cli_tsv(*TWO[::step]), mode)
        assert _said(db, "publish_year", "asin") == [
            (2001, ASIN_A, False), (2019, ASIN_B, False)]

    def test_two_rows_with_one_new_asin_take_one_item(self, admin_client, db, mode):
        self._seed(db, {}, {})
        result = _twice(admin_client, db, _cli_tsv(TWO[0], TWO[0]), mode)
        assert _reasons(result) == [(3, "repeat")]
        assert self._asins(db) == [ASIN_A, None]

    def test_a_row_with_no_usable_asin_can_be_an_item_that_has_one(self, admin_client, db, mode):
        self._seed(db, {"asin": ASIN_A, "publish_year": 2001})
        _twice(admin_client, db, _cli_tsv({**TWO[0], "asin": ""}), mode)
        assert self._asins(db) == [ASIN_A]


def test_a_full_export_into_an_empty_library_brings_every_item_back(admin_client, db):
    den = _insert_location(db, "Den")
    _seed(db, P, Q, {}, {}, {"isbn": BAD}, {**P, "trashed": True}, {"location_id": den})
    names = ("title", "isbn", "publish_year", "publisher", "owned")
    before = sorted(map(str, _said(db, *names)))
    content = _export(admin_client)
    _wipe_library(db)
    result = _import(admin_client, content)
    assert (result["imported"], result["trashed"], result["errors"]) == (6, 1, [])
    assert sorted(map(str, _said(db, *names))) == sorted(
        b.replace(repr(BAD), "None") for b in before)
