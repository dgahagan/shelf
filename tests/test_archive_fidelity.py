"""Archive format 3 — the location tree, game platforms and item visibility
carried through a round trip (plan archive-fidelity).

T1 pins the reader's contract: the version gate, and the structural checks
`ArchiveReader.library` runs on `locations` and `game_platforms` before any
planning, so a malformed file is refused with nothing written (G85).

T2 pins the tree's carry: export writes each node's label, parent and sort
order; import rebuilds the tree, reuses an existing path untouched, and writes
no location on behalf of a record it refuses or skips.

T3 pins the platform carry: export writes the platforms the items use; only a
server admin's import registers a missing one, after the record's preflight;
anyone else's refuses the record before its first write. Skip and restore
verdicts never consult the platform, and apply pairs plan records by `pos`.

T5 pins visibility: export writes it on every item; a private record is
created private; an unknown value refuses its record before any write; the
update path may tighten visibility and never widens it; a restore keeps the
row's own.

The disc format round trips, and an update writes one only on the edition the
record names: a title match may be the film's other edition. The digitization
state and its note follow the same rule, as one value.
"""
import itertools
import json
import logging
import re
import shutil
from contextlib import contextmanager

import pytest

from app.database import get_db, init_db
from app.services import archive_apply
from app.services import archive_format
from app.services import archive_match
from app.services import archive_messages
from app.services import archive_plan
from app.services import archive as archive_svc
from app.services import digitization
from app.services import disc_format
from app.services import item_copies
from app.services import item_write
from app.services import locations as locations_svc
from app.services.item_write import insert_item
from app.services.archive import (
    ArchiveError,
    apply_plan,
    build_archive,
    merge_archive,
    plan_archive,
    read_archive,
)
from tests.conftest import _insert_item, _insert_location, _redirect_stale_path_constants
from tests.test_archive import _rewrite_library, _write_zip


def _library(tmp_path, name="a.zip", **library):
    library.setdefault("items", [])
    return _write_zip(tmp_path / name, [], library=json.dumps(library))


def _locations(tmp_path, entries):
    path = _library(tmp_path, locations=entries)
    with read_archive(path) as reader:
        return reader.library["locations"]


def _platforms(tmp_path, **library):
    path = _library(tmp_path, **library)
    with read_archive(path) as reader:
        return reader.library["game_platforms"]


def _node(name, label, parent, sort_order=0):
    return {"name": name, "label": label, "parent": parent, "sort_order": sort_order}


# -- version gate -------------------------------------------------------------


def test_the_exporter_writes_format_3(db):
    assert archive_svc.FORMAT_VERSION == 3
    path = build_archive(db)
    with read_archive(path) as reader:
        assert reader.manifest["version"] == 3


def test_a_v3_archive_is_refused_by_a_v2_reader(db, monkeypatch):
    path = build_archive(db)
    monkeypatch.setattr(archive_format, "FORMAT_VERSION", 2)
    with pytest.raises(ArchiveError, match="newer version of Shelf"):
        read_archive(path)


# -- the location tree --------------------------------------------------------


class TestLocationTree:
    def test_a_legacy_entry_is_a_root_named_by_its_whole_name(self, tmp_path):
        out = _locations(tmp_path, [{"name": "Books / Comics", "sort_order": 0}])
        assert out == [{"name": "Books / Comics", "label": None, "parent": None,
                        "sort_order": 0}]

    def test_a_legacy_entry_without_sort_order_takes_zero(self, tmp_path):
        assert _locations(tmp_path, [{"name": "Attic"}])[0]["sort_order"] == 0

    def test_a_valid_tree_comes_back_parents_first(self, tmp_path):
        out = _locations(tmp_path, [
            _node("Office / Shelf 2 / Top", "Top", "Office / Shelf 2", 1),
            _node("Office / Shelf 2", "Shelf 2", "Office", 2),
            _node("Office", "Office", None, 3),
            {"name": "Garage"},
        ])
        names = [e["name"] for e in out]
        assert names.index("Office") < names.index("Office / Shelf 2") \
            < names.index("Office / Shelf 2 / Top")
        top = next(e for e in out if e["name"] == "Office / Shelf 2 / Top")
        assert top == _node("Office / Shelf 2 / Top", "Top", "Office / Shelf 2", 1)

    def test_names_labels_and_parents_are_stripped(self, tmp_path):
        out = _locations(tmp_path, [
            _node(" Office ", " Office ", None),
            _node("Office / Desk ", "Desk", " Office"),
        ])
        assert out[1] == _node("Office / Desk", "Desk", "Office")

    @pytest.mark.parametrize("entries", [
        pytest.param(["Office"], id="entry-not-an-object"),
        pytest.param([{"sort_order": 0}], id="no-name"),
        pytest.param([{"name": "   "}], id="blank-name"),
        pytest.param([{"name": 7}], id="name-not-a-string"),
        pytest.param([{"name": "Office", "label": "Office"}], id="label-without-parent"),
        pytest.param([{"name": "Office", "parent": None}], id="parent-without-label"),
        pytest.param([_node("Office", "", None)], id="empty-label"),
        pytest.param([_node("Office", 3, None)], id="label-not-a-string"),
        pytest.param([_node("Office", "Office", None),
                      _node("Office / Desk", "Desk", 1)], id="parent-not-a-string"),
        pytest.param([_node("Office / Desk", "Desk", "Office")], id="parent-not-listed"),
        pytest.param([_node("Office", "Office", None, "1")], id="sort-order-string"),
        pytest.param([_node("Office", "Office", None, True)], id="sort-order-bool"),
        pytest.param([{"name": "Office", "sort_order": 1.5}], id="legacy-sort-order-float"),
    ])
    def test_a_malformed_entry_is_refused(self, tmp_path, entries):
        with pytest.raises(ArchiveError):
            _locations(tmp_path, entries)

    def test_a_name_that_disagrees_with_parent_and_label_is_refused(self, tmp_path):
        with pytest.raises(ArchiveError, match="does not match its parent and label"):
            _locations(tmp_path, [
                _node("Office", "Office", None),
                _node("Office / Desk", "Drawer", "Office"),
            ])

    def test_a_root_whose_name_is_not_its_label_is_refused(self, tmp_path):
        with pytest.raises(ArchiveError, match="does not match its parent and label"):
            _locations(tmp_path, [_node("Office", "Study", None)])

    def test_a_cycle_is_refused(self, tmp_path):
        with pytest.raises(ArchiveError, match="its own ancestor"):
            _locations(tmp_path, [
                _node("A / x", "x", "B / y"),
                _node("B / y", "y", "A / x"),
            ])

    def test_a_self_parent_is_refused(self, tmp_path):
        with pytest.raises(ArchiveError, match="its own ancestor"):
            _locations(tmp_path, [_node("A", "A", "A")])

    def test_the_refusal_names_the_entry(self, tmp_path):
        with pytest.raises(ArchiveError, match="Office / Desk"):
            _locations(tmp_path, [_node("Office / Desk", "Desk", "Office")])

    def test_an_echoed_name_is_capped(self, tmp_path):
        long = "x" * 500
        with pytest.raises(ArchiveError) as caught:
            _locations(tmp_path, [_node(long, long, "Nowhere")])
        assert len(caught.value.args[0]) < 300


class TestLocationNameCase:
    """`locations.name`'s original key is BINARY, so an upgraded library can
    hold names that differ only by case; duplicates are refused only when
    exactly equal (rev 2, codex-R2a)."""

    def test_two_roots_differing_only_by_case_pass(self, tmp_path):
        out = _locations(tmp_path, [{"name": "Office"}, {"name": "office"}])
        assert sorted(e["name"] for e in out) == ["Office", "office"]

    def test_two_entries_with_exactly_the_same_name_are_refused(self, tmp_path):
        with pytest.raises(ArchiveError, match="twice"):
            _locations(tmp_path, [{"name": "Office"}, _node("Office", "Office", None)])

    def test_strasse_and_strasse_with_eszett_both_pass(self, tmp_path):
        out = _locations(tmp_path, [{"name": "Straße"}, {"name": "Strasse"}])
        assert len(out) == 2

    def test_a_parent_resolves_by_a_unique_case_insensitive_match(self, tmp_path):
        out = _locations(tmp_path, [
            _node("Office", "Office", None),
            _node("office / Desk", "Desk", "office"),
        ])
        assert out[1]["parent"] == "Office"

    def test_an_exact_parent_wins_over_a_case_variant(self, tmp_path):
        out = _locations(tmp_path, [
            _node("Office", "Office", None),
            _node("office", "office", None),
            _node("office / Desk", "Desk", "office"),
        ])
        assert next(e for e in out if e["name"] == "office / Desk")["parent"] == "office"

    def test_an_ambiguous_case_insensitive_parent_is_refused(self, tmp_path):
        with pytest.raises(ArchiveError, match="names a parent"):
            _locations(tmp_path, [
                _node("Office", "Office", None),
                _node("office", "office", None),
                _node("OFFICE / Desk", "Desk", "OFFICE"),
            ])

    def test_case_insensitive_parent_matching_folds_ascii_only(self, tmp_path):
        """NOCASE folds A-Z only, so `STRASSE` does not find `Straße`."""
        with pytest.raises(ArchiveError, match="names a parent"):
            _locations(tmp_path, [
                _node("Straße", "Straße", None),
                _node("STRASSE / Desk", "Desk", "STRASSE"),
            ])


# -- game platforms -----------------------------------------------------------


class TestGamePlatforms:
    def test_an_absent_list_is_none(self, tmp_path):
        assert _platforms(tmp_path) is None

    def test_a_null_list_is_none(self, tmp_path):
        assert _platforms(tmp_path, game_platforms=None) is None

    def test_an_empty_list_stays_empty(self, tmp_path):
        assert _platforms(tmp_path, game_platforms=[]) == []

    def test_entries_are_normalised(self, tmp_path):
        assert _platforms(tmp_path, game_platforms=[
            {"slug": " pc98 ", "name": " PC-98 ", "sort_order": 4},
            {"slug": "msx", "name": "MSX"},
        ]) == [
            {"slug": "pc98", "name": "PC-98", "sort_order": 4},
            {"slug": "msx", "name": "MSX", "sort_order": 0},
        ]

    @pytest.mark.parametrize("value", [
        pytest.param({}, id="object"),
        pytest.param("pc98", id="string"),
        pytest.param(3, id="number"),
        pytest.param(True, id="bool"),
    ])
    def test_a_list_that_is_not_a_list_is_an_archive_error(self, tmp_path, value):
        with pytest.raises(ArchiveError, match="game_platforms is not a list"):
            _platforms(tmp_path, game_platforms=value)

    @pytest.mark.parametrize("entries", [
        pytest.param(["pc98"], id="entry-not-an-object"),
        pytest.param([{"name": "PC-98"}], id="no-slug"),
        pytest.param([{"slug": " ", "name": "PC-98"}], id="blank-slug"),
        pytest.param([{"slug": 98, "name": "PC-98"}], id="slug-not-a-string"),
        pytest.param([{"slug": "pc98"}], id="no-name"),
        pytest.param([{"slug": "pc98", "name": ""}], id="empty-name"),
        pytest.param([{"slug": "pc98", "name": "PC-98", "sort_order": "1"}], id="sort-order-string"),
        pytest.param([{"slug": "pc98", "name": "PC-98", "sort_order": False}], id="sort-order-bool"),
        pytest.param([{"slug": "pc98", "name": "PC-98"},
                      {"slug": "pc98", "name": "NEC PC-98"}], id="duplicate-slug"),
    ])
    def test_a_malformed_entry_is_refused(self, tmp_path, entries):
        with pytest.raises(ArchiveError):
            _platforms(tmp_path, game_platforms=entries)


class TestSortOrderRange:
    """F2: `json.loads` returns an int of any size and SQLite stores 64 bits,
    so the reader refuses a sort order outside that range — before apply's
    top-level location pass, which no per-record `try` covers, can raise
    `OverflowError` out of the import as a 500."""

    @pytest.mark.parametrize("value", [1 << 63, -(1 << 63) - 1, 10 ** 30])
    def test_a_location_sort_order_out_of_range_is_refused(self, tmp_path, value):
        with pytest.raises(ArchiveError, match="out of range"):
            _locations(tmp_path, [_node("Office", "Office", None, value)])
        with pytest.raises(ArchiveError, match="out of range"):
            _locations(tmp_path, [{"name": "Office", "sort_order": value}])

    @pytest.mark.parametrize("value", [1 << 63, -(1 << 63) - 1])
    def test_a_platform_sort_order_out_of_range_is_refused(self, tmp_path, value):
        with pytest.raises(ArchiveError, match="out of range"):
            _platforms(tmp_path, game_platforms=[
                {"slug": "pc98", "name": "PC-98", "sort_order": value}])

    def test_the_range_ends_are_accepted(self, tmp_path):
        high, low = (1 << 63) - 1, -(1 << 63)
        out = _locations(tmp_path, [_node("A", "A", None, high), _node("B", "B", None, low)])
        assert [e["sort_order"] for e in out] == [high, low]
        assert _platforms(tmp_path, game_platforms=[
            {"slug": "pc98", "name": "PC-98", "sort_order": low}])[0]["sort_order"] == low

    def test_the_import_refuses_it_and_writes_nothing(self, db, tmp_path):
        before = _location_count(db)
        path = _library(tmp_path, locations=[_node("Overflow", "Overflow", None, 10 ** 30)])
        with read_archive(path) as reader, pytest.raises(ArchiveError):
            merge_archive(db, reader)
        assert _location_count(db) == before


# -- nothing written ----------------------------------------------------------


_CYCLIC = [_node("A / x", "x", "B / y"), _node("B / y", "y", "A / x")]
_ITEM = {"id": 1, "title": "Would Be Imported", "media_type": "book", "owned": 1,
         "location": "A / x", "tags": ["would-be-created"]}


def _counts(db):
    return {t: db.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"]
            for t in ("locations", "items", "tags")}


class TestARefusedTreeWritesNothing:
    def test_plan_archive(self, db, tmp_path):
        before = _counts(db)
        path = _library(tmp_path, items=[_ITEM], locations=_CYCLIC)
        with read_archive(path) as reader, pytest.raises(ArchiveError):
            plan_archive(db, reader)
        assert _counts(db) == before

    def test_merge_archive(self, db, tmp_path):
        before = _counts(db)
        path = _library(tmp_path, items=[_ITEM], locations=_CYCLIC)
        with read_archive(path) as reader, pytest.raises(ArchiveError):
            merge_archive(db, reader)
        assert _counts(db) == before

    def test_apply_plan_with_a_plan_staged_from_a_good_archive(self, db, tmp_path):
        """A plan made before the file was swapped cannot carry a bad tree
        past the reader: apply reads `library` through the same property."""
        good = _library(tmp_path, "good.zip", items=[_ITEM],
                        locations=[{"name": "A / x"}])
        with read_archive(good) as reader:
            plan = plan_archive(db, reader)
        before = _counts(db)
        bad = _library(tmp_path, "bad.zip", items=[_ITEM], locations=_CYCLIC)
        with read_archive(bad) as reader, pytest.raises(ArchiveError):
            apply_plan(db, reader, plan)
        assert _counts(db) == before


# -- T2: the location tree through export and import --------------------------


@contextmanager
def _fresh_destination(tmp_path, monkeypatch):
    """A second, separately initialised library to import into.

    `_wipe_library` cannot reset a tree — it deletes `locations` in one
    statement against the `parent_id … ON DELETE RESTRICT` self-reference — so
    a round trip re-points the data paths at a new tmp dir, initialises a
    database there the way the autouse fixture does, and yields a connection
    on it. The source zip must already sit outside both data dirs."""
    data_dir = tmp_path / "destination" / "data"
    covers_dir = data_dir / "covers"
    covers_dir.mkdir(parents=True)
    db_path = data_dir / "shelf.db"
    monkeypatch.setattr("app.config.DATA_DIR", data_dir)
    monkeypatch.setattr("app.config.DATABASE_PATH", db_path)
    monkeypatch.setattr("app.config.COVERS_DIR", covers_dir)
    _redirect_stale_path_constants(monkeypatch, data_dir, db_path, covers_dir)
    init_db()
    with get_db() as dest:
        yield dest


def _export(db, tmp_path, name="source.zip"):
    """Commit the source, export it, and move the zip out of its data dir."""
    db.execute("COMMIT")
    target = tmp_path / name
    shutil.copy(build_archive(db), target)
    return target


def _loc(db, name):
    return db.execute(
        "SELECT id, name, label, parent_id, sort_order FROM locations WHERE name = ?",
        (name,),
    ).fetchone()


def _item_place(db, title):
    """(items.location_id, sorted copy location ids) for the item `title`."""
    item = db.execute(
        "SELECT id, location_id FROM items_live WHERE title = ?", (title,)
    ).fetchone()
    copies = sorted(r["location_id"] for r in db.execute(
        "SELECT location_id FROM copies_live WHERE item_id = ?", (item["id"],)))
    return item["location_id"], copies


def _seed_office_tree(db):
    office = locations_svc.create_location(db, "Office", sort_order=2)
    shelf = locations_svc.create_location(db, "Shelf 2", parent_id=office, sort_order=5)
    item = insert_item(db, {"title": "Dune", "media_type": "book",
                            "source": "test", "location_id": shelf})
    item_copies.add_copy(db, item, {"location_id": shelf})
    return office, shelf


def test_the_export_writes_each_location_as_a_tree_node(db):
    _seed_office_tree(db)
    _insert_location(db, name="Raw Root")  # label NULL, as before migration 29
    db.execute("COMMIT")
    with read_archive(build_archive(db)) as reader:
        entries = {e["name"]: e for e in reader.library["locations"]}
    assert entries["Office"] == _node("Office", "Office", None, 2)
    assert entries["Office / Shelf 2"] == _node("Office / Shelf 2", "Shelf 2", "Office", 5)
    assert entries["Raw Root"] == _node("Raw Root", "Raw Root", None, 0)


class TestTreeRoundTrip:
    def test_the_tree_round_trips_into_an_empty_library(self, db, tmp_path, monkeypatch):
        _seed_office_tree(db)
        path = _export(db, tmp_path)
        with _fresh_destination(tmp_path, monkeypatch) as dest:
            assert _loc(dest, "Office") is None
            with read_archive(path) as reader:
                report = merge_archive(dest, reader)
            assert report["errors"] == []
            office = _loc(dest, "Office")
            shelf = _loc(dest, "Office / Shelf 2")
            assert (office["label"], office["parent_id"], office["sort_order"]) == (
                "Office", None, 2)
            assert (shelf["label"], shelf["parent_id"], shelf["sort_order"]) == (
                "Shelf 2", office["id"], 5)
            assert _item_place(dest, "Dune") == (shelf["id"], [shelf["id"], shelf["id"]])

            # A real parent link: renaming the parent rewrites the child's path.
            locations_svc.update_location(dest, office["id"], "Study", sort_order=2)
            assert dest.execute(
                "SELECT name FROM locations WHERE id = ?", (shelf["id"],)
            ).fetchone()["name"] == "Study / Shelf 2"

    def test_an_old_archive_location_arrives_as_one_root(self, db, tmp_path, monkeypatch):
        """G89's direction: a file written before the tree carries neither
        `label` nor `parent`, and its slash-containing name is not split."""
        flat = locations_svc.create_location(db, "Office / Shelf 2")
        insert_item(db, {"title": "Dune", "media_type": "book", "source": "test",
                         "location_id": flat})
        path = _export(db, tmp_path)

        def strip_tree(library):
            for entry in library["locations"]:
                entry.pop("label")
                entry.pop("parent")
        _rewrite_library(path, strip_tree)

        with _fresh_destination(tmp_path, monkeypatch) as dest:
            assert _loc(dest, "Office") is None
            with read_archive(path) as reader:
                merge_archive(dest, reader)
            row = _loc(dest, "Office / Shelf 2")
            assert (row["label"], row["parent_id"]) == ("Office / Shelf 2", None)
            assert _loc(dest, "Office") is None
            assert _item_place(dest, "Dune")[0] == row["id"]

    def test_an_existing_flat_root_is_reused_untouched(self, db, tmp_path, monkeypatch):
        _seed_office_tree(db)
        path = _export(db, tmp_path)
        with _fresh_destination(tmp_path, monkeypatch) as dest:
            flat = locations_svc.create_location(dest, "Office / Shelf 2", sort_order=9)
            dest.execute("COMMIT")
            assert _loc(dest, "Office") is None
            with read_archive(path) as reader:
                merge_archive(dest, reader)
            row = _loc(dest, "Office / Shelf 2")
            assert (row["id"], row["label"], row["parent_id"], row["sort_order"]) == (
                flat, "Office / Shelf 2", None, 9)
            assert _loc(dest, "Office") is None
            assert _item_place(dest, "Dune") == (flat, [flat, flat])


class TestUnreferencedLocations:
    def test_an_unreferenced_child_arrives_with_its_parent(self, db, tmp_path):
        path = _library(tmp_path, locations=[
            _node("Attic", "Attic", None, 1),
            _node("Barn / Loft", "Loft", "Barn", 4),
            _node("Barn", "Barn", None, 3),
        ])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader)
            assert plan["summary"]["would_create"]["locations"] == [
                "Attic", "Barn", "Barn / Loft"]
            merge_archive(db, reader)
        barn, loft = _loc(db, "Barn"), _loc(db, "Barn / Loft")
        assert _loc(db, "Attic")["sort_order"] == 1
        assert (barn["parent_id"], barn["sort_order"]) == (None, 3)
        assert (loft["label"], loft["parent_id"], loft["sort_order"]) == (
            "Loft", barn["id"], 4)


class TestRefusedRecordsCreateNoLocation:
    def test_a_refused_record_leaves_its_shelves_unwritten(self, db, tmp_path, monkeypatch):
        """codex-R1: the location a refused record names — on the item and on
        a copy — and that location's parent are never written. A rating out
        of range refuses the record before its location is resolved."""
        locations_svc.create_location(db, "Attic")
        garage = locations_svc.create_location(db, "Garage")
        bin3 = locations_svc.create_location(db, "Bin 3", parent_id=garage)
        cellar = locations_svc.create_location(db, "Cellar")
        rack = locations_svc.create_location(db, "Rack", parent_id=cellar)
        item = insert_item(db, {"title": "Refused", "media_type": "book",
                                "source": "test", "location_id": bin3})
        item_copies.add_copy(db, item, {"location_id": rack})
        path = _export(db, tmp_path)

        def out_of_range(library):
            library["items"][0]["rating"] = 11
        _rewrite_library(path, out_of_range)

        with _fresh_destination(tmp_path, monkeypatch) as dest:
            with read_archive(path) as reader:
                plan = plan_archive(dest, reader)
                assert plan["summary"]["would_create"]["locations"] == ["Attic"]
                report = merge_archive(dest, reader)
            assert len(report["errors"]) == 1, report
            names = {r["name"] for r in dest.execute("SELECT name FROM locations")}
            assert names == {"Attic"}

    def test_a_node_only_a_skipped_record_uses_is_not_created(self, db, tmp_path):
        """Pinned behaviour change: before the tree, the top-level pass
        created every listed location, even one only a skipped record named."""
        _insert_item(db, title="Dune", isbn="9780441013593")
        db.execute("COMMIT")
        path = _library(
            tmp_path,
            items=[{"id": 1, "title": "Dune", "isbn": "9780441013593",
                    "media_type": "book", "location": "Garage / Bin 3"}],
            locations=[_node("Garage", "Garage", None),
                       _node("Garage / Bin 3", "Bin 3", "Garage")],
        )
        with read_archive(path) as reader:
            plan = plan_archive(db, reader)
            assert plan["summary"]["would_create"]["locations"] == []
            report = merge_archive(db, reader)
        assert report["skipped"] == 1
        assert _loc(db, "Garage") is None
        assert _loc(db, "Garage / Bin 3") is None


class TestLocationNameCaseRoundTrip:
    def test_case_variant_roots_from_an_upgraded_library_import(
            self, db, tmp_path, monkeypatch):
        """The pre-tree BINARY key allowed `Office` beside `office`. Where the
        two land is deferred (codex-R2b); that both import is not."""
        upper = locations_svc.create_location(db, "Office")
        lower = db.execute(
            "INSERT INTO locations (name, label, sort_order) VALUES ('office', 'office', 0)"
        ).lastrowid
        insert_item(db, {"title": "Upper", "media_type": "book", "source": "test",
                         "location_id": upper})
        insert_item(db, {"title": "Lower", "media_type": "book", "source": "test",
                         "location_id": lower})
        path = _export(db, tmp_path)
        with _fresh_destination(tmp_path, monkeypatch) as dest:
            with read_archive(path) as reader:
                report = merge_archive(dest, reader)
            assert report["errors"] == [] and report["imported"] == 2, report
            located = dest.execute(
                "SELECT COUNT(*) AS n FROM items_live WHERE location_id IS NOT NULL"
            ).fetchone()["n"]
            assert located == 2

    def test_strasse_and_its_eszett_spelling_stay_two_rows(
            self, db, tmp_path, monkeypatch):
        for name in ("Straße", "Strasse"):
            loc = locations_svc.create_location(db, name)
            item = insert_item(db, {"title": f"On {name}", "media_type": "book",
                                    "source": "test", "location_id": loc})
            item_copies.add_copy(db, item, {"location_id": loc})
        path = _export(db, tmp_path)
        with _fresh_destination(tmp_path, monkeypatch) as dest:
            assert _loc(dest, "Straße") is None and _loc(dest, "Strasse") is None
            with read_archive(path) as reader:
                plan = plan_archive(dest, reader)
                assert sorted(plan["summary"]["would_create"]["locations"]) == [
                    "Strasse", "Straße"]
                merge_archive(dest, reader)
            for name in ("Straße", "Strasse"):
                row = _loc(dest, name)
                assert _item_place(dest, f"On {name}") == (row["id"], [row["id"], row["id"]])


# -- T3: referenced game platforms ---------------------------------------------


def _add_platform(db, slug, name, sort_order=0):
    db.execute("INSERT INTO game_platforms (slug, name, sort_order) VALUES (?, ?, ?)",
               (slug, name, sort_order))


def _platform_row(db, slug):
    return db.execute(
        "SELECT name, sort_order FROM game_platforms WHERE slug = ?", (slug,)
    ).fetchone()


def _platform_rows(db, slug):
    return db.execute(
        "SELECT COUNT(*) AS n FROM game_platforms WHERE slug = ?", (slug,)
    ).fetchone()["n"]


def _location_count(db):
    return db.execute("SELECT COUNT(*) AS n FROM locations").fetchone()["n"]


def _game(id_, title, platform, **extra):
    return {"id": id_, "title": title, "media_type": "video_game",
            "platform": platform, **extra}


_PC98 = {"slug": "pc98", "name": "PC-98", "sort_order": 50}
_PC99 = {"slug": "pc99", "name": "PC-99", "sort_order": 51}


def _seed_pc98_game(db):
    """A real source library: a game on custom platform `pc98` on
    `Garage / Bin 3`, beside a book on `Attic`."""
    _add_platform(db, "pc98", "PC-98", 50)
    garage = locations_svc.create_location(db, "Garage")
    bin3 = locations_svc.create_location(db, "Bin 3", parent_id=garage)
    attic = locations_svc.create_location(db, "Attic")
    insert_item(db, {"title": "Touhou", "media_type": "video_game", "source": "test",
                     "platform": "pc98", "location_id": bin3})
    insert_item(db, {"title": "Dune", "media_type": "book", "source": "test",
                     "location_id": attic})


class TestPlatformExport:
    def test_only_the_platforms_the_items_use_are_exported(self, db):
        _add_platform(db, "pc98", "PC-98", 50)
        _add_platform(db, "pc99", "PC-99", 51)
        insert_item(db, {"title": "Touhou", "media_type": "video_game",
                         "source": "test", "platform": "pc98"})
        db.execute("COMMIT")
        with read_archive(build_archive(db)) as reader:
            assert reader.library["game_platforms"] == [_PC98]

    def test_a_trashed_items_platform_is_exported_with_it(self, db):
        from app.services import item_write
        _add_platform(db, "pc98", "PC-98", 50)
        item = insert_item(db, {"title": "Touhou", "media_type": "video_game",
                                "source": "test", "platform": "pc98"})
        item_write.trash_item(db, item)
        db.execute("COMMIT")
        with read_archive(build_archive(db)) as reader:
            assert reader.library["game_platforms"] == [_PC98]


class TestServerAdminImport:
    def test_a_custom_platform_round_trips_once(self, db, tmp_path, monkeypatch):
        _seed_pc98_game(db)
        path = _export(db, tmp_path)
        with _fresh_destination(tmp_path, monkeypatch) as dest:
            assert _platform_rows(dest, "pc98") == 0
            with read_archive(path) as reader:
                plan = plan_archive(dest, reader, may_create_platforms=True)
                assert plan["summary"]["platforms_create"] == {
                    "create": ["pc98"], "update": []}
                assert plan["summary"]["platforms_refused"] == []
                report = merge_archive(dest, reader, may_create_platforms=True)
            assert report["errors"] == [] and report["imported"] == 2, report
            row = _platform_row(dest, "pc98")
            assert (row["name"], row["sort_order"]) == ("PC-98", 50)
            assert dest.execute(
                "SELECT platform FROM items_live WHERE title = 'Touhou'"
            ).fetchone()["platform"] == "pc98"
            dest.execute("COMMIT")

            with read_archive(path) as reader:
                again = merge_archive(dest, reader, may_create_platforms=True)
            assert again["errors"] == [] and again["skipped"] == 2, again
            assert _platform_rows(dest, "pc98") == 1

    def test_an_existing_slug_keeps_its_local_name(self, db, tmp_path, monkeypatch):
        _seed_pc98_game(db)
        path = _export(db, tmp_path)
        with _fresh_destination(tmp_path, monkeypatch) as dest:
            _add_platform(dest, "pc98", "My PC-98", 3)
            dest.execute("COMMIT")
            with read_archive(path) as reader:
                plan = plan_archive(dest, reader, may_create_platforms=True)
                assert plan["summary"]["platforms_create"] == {"create": [], "update": []}
                report = merge_archive(dest, reader, may_create_platforms=True)
            assert report["errors"] == [], report
            row = _platform_row(dest, "pc98")
            assert (row["name"], row["sort_order"]) == ("My PC-98", 3)


class TestNonAdminImport:
    def test_an_unknown_platform_refuses_its_record_and_writes_nothing_for_it(
            self, db, tmp_path, monkeypatch):
        """From a real v3 export that lists the record's location and its
        parent: neither is written, and neither is the platform (codex-R1)."""
        _seed_pc98_game(db)
        path = _export(db, tmp_path)
        with _fresh_destination(tmp_path, monkeypatch) as dest:
            assert _platform_rows(dest, "pc98") == 0
            with read_archive(path) as reader:
                plan = plan_archive(dest, reader)
            summary = plan["summary"]
            assert summary["platforms_refused"] == ["pc98"]
            assert summary["platforms_create"] == {"create": [], "update": []}
            assert len(summary["errors"]) == 1
            assert "pc98" in summary["errors"][0]
            assert "server admin" in summary["errors"][0]
            assert [r["title"] for r in plan["items"]] == ["Dune"]
            assert summary["would_create"]["locations"] == ["Attic"]

            with read_archive(path) as reader:
                report = apply_plan(dest, reader, plan)
            assert report["imported"] == 1 and report["drifted"] == 0, report
            assert len(report["errors"]) == 1 and "pc98" in report["errors"][0]
            assert _platform_rows(dest, "pc98") == 0
            assert _loc(dest, "Garage") is None
            assert _loc(dest, "Garage / Bin 3") is None
            assert _loc(dest, "Attic") is not None
            assert dest.execute(
                "SELECT COUNT(*) AS n FROM items WHERE title = 'Touhou'"
            ).fetchone()["n"] == 0

    def test_a_v2_archive_cannot_create_a_platform_even_for_an_admin(self, db, tmp_path):
        """No `game_platforms` list, no name to create the platform with."""
        path = _library(tmp_path, items=[_game(1, "Touhou", "pc98"),
                                         _game(2, "Mario", "snes")])
        with read_archive(path) as reader:
            report = merge_archive(db, reader, may_create_platforms=True)
        assert report["imported"] == 1, report
        assert len(report["errors"]) == 1 and "pc98" in report["errors"][0]
        assert "server admin" not in report["errors"][0]
        assert _platform_rows(db, "pc98") == 0


class TestVerdictsThePlatformCheckLeavesAlone:
    def test_a_restore_is_not_refused_over_the_archives_platform(self, db, tmp_path):
        from app.services import item_write
        twin = insert_item(db, {"title": "Zelda", "media_type": "video_game",
                                "source": "test", "platform": "snes"})
        item_write.trash_item(db, twin)
        db.execute("COMMIT")
        path = _library(tmp_path, items=[_game(1, "Zelda", "zz-x")])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader)
        assert [r["verdict"] for r in plan["items"]] == ["restore"]
        assert plan["summary"]["errors"] == []
        assert plan["summary"]["platforms_refused"] == []
        with read_archive(path) as reader:
            report = apply_plan(db, reader, plan)
        assert report["restored"] == 1 and report["errors"] == [], report
        assert _platform_rows(db, "zz-x") == 0

    def test_a_skip_is_not_refused_over_the_archives_platform(self, db, tmp_path):
        insert_item(db, {"title": "Zelda", "media_type": "video_game",
                         "source": "test", "platform": "snes"})
        db.execute("COMMIT")
        path = _library(tmp_path, items=[_game(1, "Zelda", "zz-x")])
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        assert report["skipped"] == 1 and report["errors"] == [], report

    def test_a_deselected_create_registers_nothing(self, db, tmp_path):
        insert_item(db, {"title": "Old Game", "media_type": "video_game",
                         "source": "test", "platform": "snes"})
        db.execute("COMMIT")
        path = _library(
            tmp_path,
            items=[_game(1, "New Game", "pc98"), _game(2, "Old Game", "pc99")],
            game_platforms=[_PC98, _PC99],
        )
        with read_archive(path) as reader:
            plan = plan_archive(db, reader, mode="update", may_create_platforms=True)
        assert plan["summary"]["platforms_create"] == {
            "create": ["pc98"], "update": ["pc99"]}
        with read_archive(path) as reader:
            report = apply_plan(db, reader, plan, {"include_creates": False},
                                may_create_platforms=True)
        assert report["deselected"]["creates"] == 1
        assert report["updated"] == 1 and report["errors"] == [], report
        assert _platform_rows(db, "pc99") == 1
        assert _platform_rows(db, "pc98") == 0


class TestPlanPairing:
    def test_a_refused_record_does_not_take_a_shared_ids_plan_record(self, db, tmp_path):
        path = _library(tmp_path, items=[_game(7, "Touhou", "zz-x"),
                                         _game(7, "Mario", "snes")])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader)
        assert [(r["title"], r["pos"]) for r in plan["items"]] == [("Mario", 1)]
        with read_archive(path) as reader:
            report = apply_plan(db, reader, plan)
        assert report["imported"] == 1 and report["drifted"] == 0, report
        assert len(report["errors"]) == 1 and "zz-x" in report["errors"][0]

    def test_a_record_without_an_id_fails_alone(self, db, tmp_path):
        game = _game(None, "Touhou", "zz-x")
        del game["id"]
        path = _library(tmp_path, items=[game, _game(2, "Mario", "snes")])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader)
        with read_archive(path) as reader:
            report = apply_plan(db, reader, plan)
        assert report["imported"] == 1 and report["drifted"] == 0, report
        assert len(report["errors"]) == 1 and "zz-x" in report["errors"][0]

    def test_a_non_string_platform_fails_only_its_record(self, db, tmp_path):
        path = _library(tmp_path, items=[_game(1, "Touhou", 1),
                                         _game(2, "Mario", "snes")])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader)
        assert plan["summary"]["platforms_refused"] == []
        assert len(plan["summary"]["errors"]) == 1
        with read_archive(path) as reader:
            report = apply_plan(db, reader, plan)
        assert report["imported"] == 1, report
        assert len(report["errors"]) == 1
        assert "Touhou" in report["errors"][0] and "1" in report["errors"][0]

    def test_a_plan_staged_without_pos_still_applies(self, db, tmp_path):
        path = _library(tmp_path, items=[_game(1, "Mario", "snes"),
                                         _game(2, "Zelda", "snes")])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader)
        for rec in plan["items"]:
            del rec["pos"]
        with read_archive(path) as reader:
            report = apply_plan(db, reader, plan)
        assert report["imported"] == 2 and report["drifted"] == 0, report


class TestPlatformPreflight:
    def test_an_update_refused_over_its_platform_writes_no_location(self, db, tmp_path):
        """G85 on the update path: the matched item has no location, so a
        record that got past the platform check would create `Garage`."""
        insert_item(db, {"title": "Zelda", "media_type": "video_game",
                         "source": "test", "platform": "snes"})
        db.execute("COMMIT")
        before = _location_count(db)
        path = _library(tmp_path, items=[_game(1, "Zelda", "zz-x", location="Garage")],
                        locations=[_node("Garage", "Garage", None)])
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="update")
        assert report["updated"] == 0 and len(report["errors"]) == 1, report
        assert _location_count(db) == before

    def test_a_create_refused_over_its_platform_writes_no_location(self, db, tmp_path):
        before = _location_count(db)
        path = _library(tmp_path, items=[_game(1, "Touhou", "zz-x", location="Garage")],
                        locations=[_node("Garage", "Garage", None)])
        with read_archive(path) as reader:
            report = merge_archive(db, reader)
        assert report["imported"] == 0 and len(report["errors"]) == 1, report
        assert _location_count(db) == before

    def test_a_create_a_stale_admin_plan_accepted_is_refused_before_its_location(
            self, db, tmp_path):
        """R5 and G85 on the create path: a plan staged by a server admin,
        applied without that status, refuses the record it had accepted —
        and does so before the record's location is written."""
        before = _location_count(db)
        path = _library(tmp_path, items=[_game(1, "Touhou", "pc98", location="Garage")],
                        locations=[_node("Garage", "Garage", None)],
                        game_platforms=[_PC98])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader, may_create_platforms=True)
        assert [r["verdict"] for r in plan["items"]] == ["create"]
        with read_archive(path) as reader:
            report = apply_plan(db, reader, plan)
        assert report["imported"] == 0 and len(report["errors"]) == 1, report
        assert "server admin" in report["errors"][0]
        assert _location_count(db) == before
        assert _platform_rows(db, "pc98") == 0

    def test_an_update_whose_platform_vanished_since_the_plan_writes_no_location(
            self, db, tmp_path):
        """G85 on the update path, reached through the plan: the platform was
        registered when the plan was made and deleted before apply."""
        _add_platform(db, "pc98", "PC-98", 50)
        insert_item(db, {"title": "Zelda", "media_type": "video_game",
                         "source": "test", "platform": "snes"})
        db.execute("COMMIT")
        before = _location_count(db)
        path = _library(tmp_path, items=[_game(1, "Zelda", "pc98", location="Garage")],
                        locations=[_node("Garage", "Garage", None)])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader, mode="update")
        assert [r["verdict"] for r in plan["items"]] == ["update"]
        db.execute("DELETE FROM game_platforms WHERE slug = 'pc98'")
        db.execute("COMMIT")
        with read_archive(path) as reader:
            report = apply_plan(db, reader, plan)
        assert report["updated"] == 0 and len(report["errors"]) == 1, report
        # The refusal's own words, not the funnel's: a record that fell
        # through to the write would be rolled back by its savepoint and
        # leave the same counts, reporting the funnel's raise instead (G190).
        assert report["errors"] == [
            "Archive item 1 ('Zelda'): unknown game platform 'pc98'"], report
        assert _location_count(db) == before

    def test_a_platform_is_registered_only_after_the_records_preflight(self, db, tmp_path):
        path = _library(tmp_path, items=[_game(1, "Touhou", "pc98", rating=11)],
                        game_platforms=[_PC98])
        with read_archive(path) as reader:
            report = merge_archive(db, reader, may_create_platforms=True)
        assert report["imported"] == 0 and len(report["errors"]) == 1, report
        assert _platform_rows(db, "pc98") == 0

    def test_an_update_registers_its_platform_after_its_preflight(self, db, tmp_path):
        insert_item(db, {"title": "Zelda", "media_type": "video_game",
                         "source": "test", "platform": "snes"})
        db.execute("COMMIT")
        path = _library(tmp_path, items=[_game(1, "Zelda", "pc98", rating=11)],
                        game_platforms=[_PC98])
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="update", may_create_platforms=True)
        assert report["updated"] == 0 and len(report["errors"]) == 1, report
        assert _platform_rows(db, "pc98") == 0


@pytest.mark.parametrize("bad", [{"owned": "maybe"}, {"rating": 11}])
@pytest.mark.parametrize("mode", ["update", "skip"])
def test_the_preview_counts_a_refused_record_as_an_error_only(db, tmp_path, mode, bad):
    """As the import does: one error, nothing updated or created, and no tag,
    read or loan promised for it. The good record beside it still counts."""
    if mode == "update":
        for title in ("Dune", "Emma"):
            insert_item(db, {"title": title, "media_type": "book", "source": "test"})
        db.execute("COMMIT")
    verdict = "update" if mode == "update" else "create"
    path = _library(tmp_path, items=[
        {"id": 1, "title": "Dune", "media_type": "book", "tags": ["Sand"], **bad},
        {"id": 2, "title": "Emma", "media_type": "book"}],
        reads=[{"item_id": 1, "status": "read", "date_finished": "2024-01-01"}])
    with read_archive(path) as reader:
        plan = plan_archive(db, reader, mode=mode)
        report = apply_plan(db, reader, plan)
    summary = plan["summary"]
    assert (summary["items_total"], summary[verdict], summary["error_count"]) == (1, 1, 1)
    assert sum(summary["by_basis"].values()) == (1 if mode == "update" else 0)
    assert (summary["reading_log"], summary["would_create"]["tags"]) == (0, [])
    assert report["updated" if mode == "update" else "imported"] == 1
    assert summary["errors"] == report["errors"] and report["drifted"] == 0


def test_apply_reads_the_platform_registry_under_the_write_lock(db, tmp_path, monkeypatch):
    """G18: the registry snapshot is a read-then-write, so it is taken with
    the write lock already held. A rival writer is locked out at the read."""
    import sqlite3

    from app import config

    path = _library(tmp_path, items=[_game(1, "Mario", "snes")])
    with read_archive(path) as reader:
        plan = plan_archive(db, reader)
    assert not db.in_transaction

    real = archive_apply.get_game_platforms
    probed = []

    def probe(conn):
        rival = sqlite3.connect(config.DATABASE_PATH, timeout=0)
        try:
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                rival.execute("BEGIN IMMEDIATE")
        finally:
            rival.close()
        probed.append(True)
        return real(conn)

    monkeypatch.setattr(archive_apply, "get_game_platforms", probe)
    with read_archive(path) as reader:
        report = apply_plan(db, reader, plan)
    assert probed == [True]
    assert report["imported"] == 1, report


def test_error_count_carries_the_total_beside_the_sample(db, tmp_path):
    path = _library(tmp_path, items=[_game(i, f"Game {i}", "zz-x") for i in range(25)])
    with read_archive(path) as reader:
        plan = plan_archive(db, reader)
    assert plan["summary"]["error_count"] == 25
    assert len(plan["summary"]["errors"]) == 20
    with read_archive(path) as reader:
        report = apply_plan(db, reader, plan)
    assert report["error_count"] == 25
    assert len(report["errors"]) == 20


_ODD = (5, 1.5, True, ["x"], {"a": 1}, [5], [[1]], 10 ** 30, "\ud800")
_PROGRAMMERS = re.compile(
    r"object|attribute|iterable|binding|codec|SQLite|Python|unhashable|set element|constraint|must be text, not|`|non-|integer|slug|null|[a-z]_[a-z]+ (?!has)")


def _odd_items():
    names = [c for c in archive_format._ITEM_COLUMNS if c != "id"] + [
        "tags", "cover", "location", "copies", "contents", "deleted_at"]
    return [{"id": n, "title": f"Odd {n}", "media_type": "book", name: value}
            for n, (name, value) in enumerate(itertools.product(names, _ODD), 1)]


def test_no_reason_is_written_for_programmers(db, tmp_path, monkeypatch):
    """Every field with every kind of wrong value: each line is a plain sentence and
    names the title, and the preview refuses what the import refuses."""
    monkeypatch.setattr(archive_messages, "logger", logging.getLogger("quiet"))
    items = _odd_items()
    refused = 0
    for item in items:
        path = _library(tmp_path, items=[item])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader)
            report = apply_plan(db, reader, plan)
        db.commit()
        shown, final = plan["summary"]["errors"], report["errors"]
        for line in shown + final:
            reason = line.split(": ", 1)[1]
            assert not _PROGRAMMERS.search(reason), (item, line)
            if isinstance(item["title"], str):
                assert f"Archive item {item['id']} ({item['title']!r}): " in line, (item, line)
        assert report["drifted"] == 0, item
        if report["imported"] or report["trashed"]:
            assert shown == [], item  # a line of the report says what was left out
        else:
            assert shown == final and len(final) == 1, item
            refused += 1
        db.execute("DELETE FROM items")
        db.commit()
    assert refused > 150


_RECORD = {"id": 1, "title": "Emma", "media_type": "book"}


@pytest.mark.parametrize("record, reason", [
    ({"copies": ["x"]}, "its field “copies” has a value that Shelf cannot read"),
    ({"copies": [{"copy_number": "x"}]},
     "one of its copies has a value in the field “copy_number” that Shelf cannot read"),
    ({"copies": [{"copy_number": 1, "acquisition_price": "x"}]},
     "one of its copies has a value in the field “acquisition_price” that Shelf cannot read"),
    ({"copies": [{"copy_number": 1, "notes": "\ud800"}]},
     "one of its copies has a value in the field “notes” that Shelf cannot read"),
    ({"copies": [{"copy_number": 2, "left_on": "2026-12-20", "left_reason": "sold", "left_note": "x" * 501}]},
     "the note on why copy 2 left is longer than 500 characters"),
    ({"contents": [5]}, "its field “contents” has a value that Shelf cannot read"),
    ({"contents": [{"title": "\ud800"}]}, "its field “contents” has a value that Shelf cannot read"),
    ({"page_count": float("inf")}, "its field “page_count” has a value that Shelf cannot read"),
])
def test_a_list_in_a_record_is_refused_in_plain_words(db, tmp_path, record, reason):
    path = _library(tmp_path, items=[{**_RECORD, **record}])
    with read_archive(path) as reader:
        plan = plan_archive(db, reader)
        report = apply_plan(db, reader, plan)
    assert plan["summary"]["errors"] == report["errors"] == [f"Archive item 1 ('Emma'): {reason}"]


@pytest.mark.parametrize("read, reason", [
    ({"outcome": "eaten"}, "a read has a value in the field “outcome” that Shelf cannot read"),
    ({"outcome": "finished", "ended_at": 5}, "a read has a value in the field “ended_at” that Shelf cannot read"),
    ({"outcome": None, "ended_at": "2024-01-01"}, "a read that is not finished has an end date"),
    ({"outcome": "finished", "entries": [5]}, "journal entry 1 has a value that Shelf cannot read"),
])
def test_a_read_is_refused_in_plain_words(admin_client, tmp_path, read, reason):
    path = _library(tmp_path, items=[_RECORD], reads=[{"item_id": 1, **read}])
    report = _post_zip(admin_client, "/api/import/archive", path).json()
    assert report["errors"] == [f"reads for archive item 1 ('Emma'): {reason}"]


_NUMBER_COLUMNS = ("publish_year", "page_count", "series_position", "duration_mins", "estimated_value", "manual_value",
                   "min_players", "max_players", "min_age", "bgg_id", "hardcover_book_id", "hardcover_edition_id")
_TEXT_COSTS_NOTHING = ("publish_year", "page_count", "series_position")


def _imported(db, tmp_path, **library):
    with read_archive(_library(tmp_path, **library)) as reader:
        plan = plan_archive(db, reader)
        report = apply_plan(db, reader, plan)
    db.commit()
    return plan["summary"]["errors"], report


@pytest.mark.parametrize("column", _NUMBER_COLUMNS)
def test_a_number_column_takes_only_numbers(db, tmp_path, column):
    refusal = f"Archive item 1 ('Emma'): its field “{column}” has a value that Shelf cannot read"
    bad = ["x", "1_0"]
    if not column.endswith("_value") and column not in _TEXT_COSTS_NOTHING:
        bad += [1.5, "1.5"]
    if column.endswith("_value"):
        bad += [-1, "1e999"]
    for value in bad:
        shown, report = _imported(db, tmp_path, items=[{**_RECORD, column: value}])
        if column in _TEXT_COSTS_NOTHING:
            line = f"Archive item 1 ('Emma'): imported without its field “{column}” — {value!r} is not a number"
            assert report["imported"] == 1 and shown == [], (value, report)
            assert report["errors"] == ([] if (column, value) == ("series_position", "1_0") or column == "publish_year"
                                        else [line])
        else:
            assert shown == report["errors"] == [refusal], value
        db.execute("DELETE FROM items")
        db.commit()
    for value, stored in [("", None), (" ", None), (None, None), ("4", 4), ("4.0", 4), (4, 4), (4.0, 4)]:
        shown, report = _imported(db, tmp_path, items=[{**_RECORD, column: value}])
        assert shown == report["errors"] == [], value
        assert db.execute(f"SELECT {column} FROM items").fetchone()[0] == stored, value
        db.execute("DELETE FROM items")
        db.commit()


def test_a_series_number_an_old_version_kept_as_text_is_read(db, tmp_path):
    _, report = _imported(db, tmp_path, items=[
        {**_RECORD, "series_name": "S", "series_position": "1-3"},
        {**_RECORD, "id": 2, "title": "Two", "series_name": "S", "series_position": "2"}])
    assert report["errors"] == []
    assert [tuple(r) for r in db.execute("SELECT series_position, series_label FROM items ORDER BY id")] == [
        (1.0, "1-3"), (2.0, None)]


def test_an_update_with_no_value_keeps_the_stored_number(db, tmp_path):
    insert_item(db, {"title": "Emma", "media_type": "book", "source": "test", "page_count": 7, "manual_value": 3})
    db.commit()
    path = _library(tmp_path, items=[{**_RECORD, "page_count": "x", "manual_value": ""}])
    with read_archive(path) as reader:
        assert merge_archive(db, reader, mode="update")["updated"] == 1
    assert tuple(db.execute("SELECT page_count, manual_value FROM items").fetchone()) == (7, 3)


def test_the_numbers_of_a_copy_a_series_and_the_valuation(db, tmp_path):
    _, report = _imported(
        db, tmp_path, items=[{**_RECORD, "copies": [
            {"copy_number": 1, "acquisition_price": "", "position_order": " "},
            {"copy_number": 2, "acquisition_price": "12.5", "position_order": "3"}]}],
        series=[{"name": "S", "complete": "x", "hc_total": "5", "hc_missing": [1]}],
        valuation_history=[{"total_value": "x", "priced_count": 1}])
    assert report["errors"] == [
        "The valuation history was not imported: its field “total_value” has a value that Shelf cannot read"]
    assert [tuple(r) for r in db.execute(
        "SELECT acquisition_price, position_order FROM item_copies ORDER BY copy_number")] == [(None, None), (12.5, 3)]
    assert tuple(db.execute("SELECT complete, hc_total, hc_missing FROM series_meta").fetchone()) == (None, 5, None)


@pytest.mark.parametrize("value", ["x", "", 1.5])
@pytest.mark.parametrize("column", ["estimated_value", "manual_value", "min_players", "max_players", "duration_mins"])
def test_a_bad_number_already_stored_breaks_no_page(admin_client, db, column, value):
    """An older import wrote such values, and one of them failed Browse for the whole library."""
    db.execute("INSERT INTO items (title, media_type, source, owned, min_players, max_players) "
               "VALUES ('Good', 'board_game', 'test', 1, 2, 3)")
    item_id = db.execute("INSERT INTO items (title, media_type, source, owned) "
                         "VALUES ('Odd', 'audiobook', 'test', 1) RETURNING id").fetchone()[0]
    db.execute(f"UPDATE items SET {column} = ? WHERE id = ?", (value, item_id))
    db.execute("INSERT INTO valuation_history (total_value, priced_count) VALUES ('x', 1)")
    db.commit()
    for page in ("/browse", "/browse?view=table", f"/item/{item_id}", f"/item/{item_id}/edit",
                 "/api/valuation/report", "/stats"):
        assert admin_client.get(page).status_code == 200, page


_HALF = "a\ud800b"  # half a Unicode character: legal in JSON, and no answer can carry it


def test_half_a_character_is_one_broken_record_among_the_others(admin_client, tmp_path):
    bad = [{"title": _HALF}, {"authors": _HALF}, {"notes": _HALF}, {"tags": [_HALF]}, {"location": _HALF},
           {"platform": _HALF, "media_type": "video_game"}, {"media_type": _HALF}, {"id": _HALF}]
    items = [{"id": n, "title": f"Bad {n}", "media_type": "book", **b} for n, b in enumerate(bad, 1)]
    path = _library(tmp_path, items=[*items, {"id": 99, "title": "Good", "media_type": "book"}])
    resp = _post_zip(admin_client, "/api/import/archive/plan", path)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    summary = body["plan"]["summary"]
    assert (summary["create"], summary["error_count"]) == (1, len(bad))
    assert summary["errors"][0] == (
        r"Archive item 1 ('a\ud800b'): its field “title” has a value that Shelf cannot read")
    report = admin_client.post("/api/import/archive/apply", data={
        "mode": "skip", "upload_id": body["upload_id"]}).json()
    assert (report["imported"], report["errors"], report["drifted"]) == (1, summary["errors"], 0)


def test_a_bad_identifier_still_does_not_cost_the_record(db, tmp_path):
    path = _library(tmp_path, items=[
        {**_RECORD, "isbn": _HALF, "isbn10": ["x"], "asin": ["x"], "hardcover_user_book_id": ["x"]}])
    with read_archive(path) as reader:
        plan = plan_archive(db, reader)
        report = apply_plan(db, reader, plan)
    assert plan["summary"]["errors"] == [] and report["imported"] == 1


def test_half_a_character_in_a_borrowers_name_costs_the_loan_only(admin_client, tmp_path):
    path = _library(tmp_path, items=[_RECORD], checkouts=[
        {"item_id": 1, "borrower": _HALF, "checked_out": "2024-01-01"}])
    resp = _post_zip(admin_client, "/api/import/archive/plan", path)
    assert resp.status_code == 200 and resp.json()["plan"]["summary"]["would_create"]["borrowers"] == []
    report = _post_zip(admin_client, "/api/import/archive", path).json()
    assert report["imported"] == 1 and report["errors"] == [
        "Checkout for archive item 1 ('Emma'): its field “borrower” has a value that Shelf cannot read"]


@pytest.mark.parametrize("key, entry", [
    ("tags", {"name": _HALF}), ("borrowers", {"name": _HALF}), ("locations", {"name": _HALF}),
    ("series", {"name": "S", "description": _HALF}), ("game_platforms", {"slug": "x", "name": _HALF})])
def test_half_a_character_in_a_list_of_names_refuses_the_file(admin_client, tmp_path, key, entry):
    """These lists belong to no record, as a name that is not text is refused."""
    path = _library(tmp_path, items=[_RECORD], **{key: [entry]})
    resp = _post_zip(admin_client, "/api/import/archive/plan", path)
    assert resp.json()["error"] == f"Entry 1 of {key} in library.json has a value that Shelf cannot read."


@pytest.mark.parametrize("bad, field", [
    ({"tags": 5}, "tags"), ({"isbn": ["x"]}, "isbn"), ({"authors": ["A"]}, "authors"), ({"title": ["T"]}, "title"),
    ({"publisher": ["P"]}, "publisher")])
def test_the_reason_names_the_field_at_fault(db, tmp_path, bad, field, caplog):
    path = _library(tmp_path, items=[{"id": 1, "title": "Emma", "media_type": "book", **bad}])
    with read_archive(path) as reader:
        report = apply_plan(db, reader, plan_archive(db, reader))
    name = "" if field == "title" else " ('Emma')"
    assert report["errors"] == [f"Archive item 1{name}: its field “{field}” has a value that Shelf cannot read"]
    if field in ("title", "isbn"):  # not met by the check, so the programmer's text is kept for a bug report
        assert "Archive record refused" in caplog.text
    db.rollback()
    assert db.execute("SELECT COUNT(*) FROM log_entries").fetchone()[0] == 0


def test_a_loan_that_is_refused_names_the_title_and_the_field(db, tmp_path):
    path = _library(tmp_path, items=[{"id": 1, "title": "Emma", "media_type": "book"}], checkouts=[
        {"item_id": 1, "borrower": ["Al"], "checked_out": "2024-01-01"}, {"item_id": 1, "borrower": ""}])
    with read_archive(path) as reader:
        report = merge_archive(db, reader, mode="skip")
    assert report["errors"] == [
        "Checkout for archive item 1 ('Emma'): its field “borrower” has a value that Shelf cannot read",
        "Checkout for archive item 1 ('Emma'): missing borrower name"]


# -- the routes pass the caller's server-admin status (T4) --------------------

_V3_MANIFEST = json.dumps({"format": "shelf-archive", "version": 3,
                           "exported_at": "2026-12-02T00:00:00Z",
                           "app_version": None, "counts": {}})


def _pc98_zip(tmp_path):
    """A hand-built v3 archive: a game on `pc98` (listed) and a book."""
    library = {"items": [_game(1, "Touhou", "pc98"),
                         {"id": 2, "title": "Dune", "media_type": "book"}],
               "game_platforms": [_PC98]}
    return _write_zip(tmp_path / "v3.zip", [], manifest=_V3_MANIFEST,
                      library=json.dumps(library))


def _post_zip(client, url, path, **data):
    with open(path, "rb") as fh:
        return client.post(url, files={"file": ("a.zip", fh, "application/zip")},
                           data={"mode": "skip", **data})


def _db_rows(sql, *args):
    with get_db() as conn:
        return conn.execute(sql, args).fetchall()


class TestArchiveRoutesPassTheCallersAdminStatus:
    def test_a_server_admin_creates_the_platform_through_plan_and_apply(
            self, admin_client, tmp_path):
        path = _pc98_zip(tmp_path)
        resp = _post_zip(admin_client, "/api/import/archive/plan", path)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["plan"]["summary"]["platforms_refused"] == []
        applied = admin_client.post("/api/import/archive/apply",
                                    data={"mode": "skip", "upload_id": body["upload_id"]})
        report = applied.json()
        assert report["errors"] == [] and report["imported"] == 2, report
        assert _db_rows("SELECT slug FROM game_platforms WHERE slug = 'pc98'")
        assert _db_rows("SELECT platform FROM items WHERE title = 'Touhou'")[0]["platform"] == "pc98"

    def test_a_server_admin_creates_the_platform_through_the_legacy_route(
            self, admin_client, tmp_path):
        report = _post_zip(admin_client, "/api/import/archive", _pc98_zip(tmp_path)).json()
        assert report["errors"] == [] and report["imported"] == 2, report
        assert _db_rows("SELECT slug FROM game_platforms WHERE slug = 'pc98'")

    def test_an_owner_who_is_not_a_server_admin_has_the_platform_refused(
            self, owner_only_client, tmp_path):
        path = _pc98_zip(tmp_path)
        resp = _post_zip(owner_only_client, "/api/import/archive/plan", path)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["plan"]["summary"]["platforms_refused"] == ["pc98"]
        applied = owner_only_client.post(
            "/api/import/archive/apply",
            data={"mode": "skip", "upload_id": body["upload_id"]})
        report = applied.json()
        assert report["imported"] == 1, report
        assert len(report["errors"]) == 1 and "pc98" in report["errors"][0]
        assert _db_rows("SELECT slug FROM game_platforms WHERE slug = 'pc98'") == []
        assert _db_rows("SELECT id FROM items WHERE title = 'Touhou'") == []
        assert _db_rows("SELECT id FROM items WHERE title = 'Dune'")

    def test_the_legacy_route_refuses_the_platform_for_that_owner_too(
            self, owner_only_client, tmp_path):
        report = _post_zip(owner_only_client, "/api/import/archive",
                           _pc98_zip(tmp_path)).json()
        assert report["imported"] == 1, report
        assert len(report["errors"]) == 1 and "pc98" in report["errors"][0]
        assert _db_rows("SELECT slug FROM game_platforms WHERE slug = 'pc98'") == []
        assert _db_rows("SELECT id FROM items WHERE title = 'Touhou'") == []

    def test_a_preview_staged_by_one_user_is_refused_when_another_applies_it(
            self, admin_client, owner_only_client, tmp_path):
        """A server admin's preview cannot be applied by another owner of the
        library: the staged upload is bound to the user who made it, so the
        apply is refused as expired and no pc98 platform is written. One
        TestClient serves both fixtures (G173), so stage as the admin first,
        then sign in as the owner."""
        path = _pc98_zip(tmp_path)
        # owner_only_client fixture already switched the cookie to the owner;
        # sign the admin back in to stage, then switch.
        from app.auth import create_token
        with get_db() as conn:
            row = conn.execute(
                "SELECT id, username, display_name, token_version FROM users "
                "WHERE is_server_admin = 1 ORDER BY id LIMIT 1").fetchone()
            owner = conn.execute(
                "SELECT id, username, display_name, token_version FROM users "
                "WHERE username = 'owneronly'").fetchone()
        client = owner_only_client

        def sign(u):
            client.cookies.set("access_token", create_token(
                u["id"], u["username"], "admin", u["display_name"], u["token_version"]))
        sign(row)
        body = _post_zip(client, "/api/import/archive/plan", path).json()
        assert body["plan"]["summary"]["platforms_refused"] == []
        sign(owner)
        report = client.post("/api/import/archive/apply",
                             data={"mode": "skip", "upload_id": body["upload_id"]}).json()
        # A staged preview is bound to the user who made it (import_staging),
        # so the owner's apply of the admin's preview is refused as expired
        # before anything is written — the admin's status cannot be borrowed.
        assert report["error"] == "Preview expired — upload the archive again."
        assert _db_rows("SELECT slug FROM game_platforms WHERE slug = 'pc98'") == []

    def test_apply_uses_the_applying_callers_status_not_the_plans(
            self, admin_client, admin_user, tmp_path):
        """One user stages the preview as a server admin, loses that status,
        then applies it. Same user and library, so the preview is theirs to
        apply; the platform decision follows their status at apply time.
        `is_server_admin` is read from the users row on every request
        (app/auth.py `get_current_user`), so the same cookie carries the
        demotion."""
        path = _pc98_zip(tmp_path)
        body = _post_zip(admin_client, "/api/import/archive/plan", path).json()
        assert body["plan"]["summary"]["platforms_refused"] == []
        with get_db() as conn:
            conn.execute("UPDATE users SET is_server_admin = 0 WHERE id = ?",
                         (admin_user["id"],))
        report = admin_client.post(
            "/api/import/archive/apply",
            data={"mode": "skip", "upload_id": body["upload_id"]}).json()
        assert "error" not in report, report
        assert report["imported"] == 1, report
        assert len(report["errors"]) == 1 and "pc98" in report["errors"][0], report
        assert _db_rows("SELECT slug FROM game_platforms WHERE slug = 'pc98'") == []
        assert _db_rows("SELECT id FROM items WHERE title = 'Touhou'") == []
        assert _db_rows("SELECT id FROM items WHERE title = 'Dune'")


# -- T5: item visibility -------------------------------------------------------


def _visibility(db, title):
    """The physical row's visibility (the test's `db` sees private rows)."""
    row = db.execute(
        "SELECT visibility FROM items WHERE title = ?", (title,)).fetchone()
    return row["visibility"] if row else None


def _make_private(db, item_id):
    from app.services.item_write import update_item_fields
    update_item_fields(db, item_id, {"visibility": "private"})


class TestVisibilityExport:
    def test_every_item_carries_its_visibility(self, db):
        insert_item(db, {"title": "Seen", "media_type": "book", "source": "test"})
        hidden = insert_item(db, {"title": "Hidden", "media_type": "book",
                                  "source": "test"})
        _make_private(db, hidden)
        db.execute("COMMIT")
        with read_archive(build_archive(db)) as reader:
            by_title = {i["title"]: i for i in reader.library["items"]}
        assert by_title["Seen"]["visibility"] == "household"
        assert by_title["Hidden"]["visibility"] == "private"


class TestVisibilityCreate:
    def test_a_private_item_round_trips_private(self, db, tmp_path, monkeypatch):
        """Including its own `updated_at` (R2): the funnel that makes the new
        row private stamps now, and the import puts the record's value back."""
        insert_item(db, {"title": "Seen", "media_type": "book", "source": "test"})
        hidden = insert_item(db, {"title": "Hidden", "media_type": "book",
                                  "source": "test"})
        _make_private(db, hidden)
        db.execute("UPDATE items SET updated_at = '2001-02-03 04:05:06' WHERE id = ?",
                   (hidden,))
        path = _export(db, tmp_path)
        with _fresh_destination(tmp_path, monkeypatch) as dest:
            assert _visibility(dest, "Hidden") is None
            with read_archive(path) as reader:
                report = merge_archive(dest, reader)
            assert report["errors"] == [] and report["imported"] == 2, report
            assert _visibility(dest, "Hidden") == "private"
            assert _visibility(dest, "Seen") == "household"
            assert dest.execute(
                "SELECT updated_at FROM items WHERE title = 'Hidden'"
            ).fetchone()["updated_at"] == "2001-02-03 04:05:06"

    @pytest.mark.parametrize("value", ["public", "Private", 1])
    def test_an_unknown_value_fails_its_record_and_writes_nothing_of_it(
            self, db, tmp_path, monkeypatch, value):
        """From a real v3 export that lists the record's location and that
        location's parent (codex-R1). A server admin's import, so the record's
        platform would be registered if the refusal came after it."""
        _seed_pc98_game(db)
        path = _export(db, tmp_path)

        def bad_visibility(library):
            for item in library["items"]:
                if item["title"] == "Touhou":
                    item["visibility"] = value
        _rewrite_library(path, bad_visibility)

        with _fresh_destination(tmp_path, monkeypatch) as dest:
            assert _location_count(dest) == 0
            with read_archive(path) as reader:
                plan = plan_archive(dest, reader, may_create_platforms=True)
                assert plan["summary"]["would_create"]["locations"] == ["Attic"]
                report = merge_archive(dest, reader, may_create_platforms=True)
            assert report["imported"] == 1, report
            assert len(report["errors"]) == 1 and "visibility" in report["errors"][0]
            assert _visibility(dest, "Touhou") is None
            assert _visibility(dest, "Dune") == "household"
            assert _loc(dest, "Garage") is None
            assert _loc(dest, "Garage / Bin 3") is None
            assert _loc(dest, "Attic") is not None
            assert _platform_rows(dest, "pc98") == 0


class TestVisibilityUpdate:
    """An import may make a matched item private and never makes a private
    one visible (the `item_merge.merge_fill` rule)."""

    def _update(self, db, tmp_path, **extra):
        path = _library(tmp_path, items=[{"id": 1, "title": "Dune",
                                          "media_type": "book", **extra}])
        with read_archive(path) as reader:
            return merge_archive(db, reader, mode="update")

    def _seed(self, db, private):
        item = insert_item(db, {"title": "Dune", "media_type": "book",
                                "source": "test"})
        if private:
            _make_private(db, item)
        db.execute("COMMIT")

    def test_a_household_item_becomes_private(self, db, tmp_path):
        self._seed(db, private=False)
        report = self._update(db, tmp_path, visibility="private")
        assert report["updated"] == 1 and report["errors"] == [], report
        assert _visibility(db, "Dune") == "private"

    def test_a_private_item_stays_private_against_household(self, db, tmp_path):
        self._seed(db, private=True)
        report = self._update(db, tmp_path, visibility="household", notes="new")
        assert report["updated"] == 1 and report["errors"] == [], report
        assert _visibility(db, "Dune") == "private"
        assert db.execute(
            "SELECT notes FROM items WHERE title = 'Dune'").fetchone()["notes"] == "new"

    def test_a_private_item_stays_private_when_the_key_is_absent(self, db, tmp_path):
        self._seed(db, private=True)
        report = self._update(db, tmp_path)
        assert report["updated"] == 1 and report["errors"] == [], report
        assert _visibility(db, "Dune") == "private"

    def test_an_unknown_value_refuses_the_update_before_its_location(self, db, tmp_path):
        """The matched item has no location, so the update would fill one in:
        the refusal must come first (G85)."""
        self._seed(db, private=False)
        before = _location_count(db)
        path = _library(tmp_path,
                        items=[{"id": 1, "title": "Dune", "media_type": "book",
                                "visibility": "public", "location": "Garage",
                                "notes": "new"}],
                        locations=[_node("Garage", "Garage", None)])
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="update")
        assert report["updated"] == 0 and len(report["errors"]) == 1, report
        assert _location_count(db) == before
        row = db.execute(
            "SELECT visibility, notes FROM items WHERE title = 'Dune'").fetchone()
        assert (row["visibility"], row["notes"]) == ("household", None)


def test_a_restored_twin_keeps_its_own_visibility(db, tmp_path):
    """A restore keeps the row's own fields, visibility included."""
    from app.services import item_write
    twin = insert_item(db, {"title": "Dune", "media_type": "book", "source": "test"})
    item_write.trash_item(db, twin)
    db.execute("COMMIT")
    path = _library(tmp_path, items=[{"id": 1, "title": "Dune", "media_type": "book",
                                      "visibility": "private"}])
    with read_archive(path) as reader:
        plan = plan_archive(db, reader)
    assert [r["verdict"] for r in plan["items"]] == ["restore"]
    with read_archive(path) as reader:
        report = apply_plan(db, reader, plan)
    assert report["restored"] == 1 and report["errors"] == [], report
    assert _visibility(db, "Dune") == "household"


def test_a_twin_the_insert_funnel_restores_keeps_its_own_visibility(
        db, tmp_path, monkeypatch):
    """The race backstop: classification saw no trashed twin, the insert
    funnel found one and restored it. The restored row is not new, so the
    archive's `private` is not applied to it either. Simulated by hiding the
    twin from `_classify`."""
    from app.services import item_write
    twin = insert_item(db, {"title": "Dune", "media_type": "book", "source": "test",
                            "isbn": "9780441013593"})
    item_write.trash_item(db, twin)
    db.execute("COMMIT")
    real_classify = archive_match._classify

    def blind(*args, **kwargs):
        verdict = real_classify(*args, **kwargs)
        if verdict.verdict == "restore":
            return verdict._replace(verdict="create", twin=None, basis=None)
        return verdict
    monkeypatch.setattr(archive_match, "_classify", blind)

    path = _library(tmp_path, items=[{"id": 1, "title": "Dune", "media_type": "book",
                                      "isbn": "9780441013593",
                                      "visibility": "private"}])
    with read_archive(path) as reader:
        report = merge_archive(db, reader)
    assert report["restored"] == 1 and report["errors"] == [], report
    assert _visibility(db, "Dune") == "household"


# -- diff-review F1 + F4 part 2: the funnel's own refusals come first ---------


_TREE = [_node("Garage", "Garage", None), _node("Garage / Bin 3", "Bin 3", "Garage")]

# Each refused only inside `insert_item`/`update_item_fields`, which used to
# run after the record's platform was registered and its location written.
_FUNNEL_REFUSALS = [
    pytest.param({"media_type": "bogus"}, "Unknown media type", id="media-type"),
    pytest.param({"reading_status": "bogus"}, "reading status", id="reading-status"),
    pytest.param({"owned": 7}, "Owned must be", id="owned"),
    pytest.param({"owned": 1, "wishlisted": True}, "cannot be on the wishlist",
                 id="owned-and-wishlisted"),
]


def _leftovers(db):
    return (_platform_rows(db, "pc98"),
            sorted(r["name"] for r in db.execute("SELECT name FROM locations")))


class TestFunnelRefusalsWriteNothing:
    @pytest.mark.parametrize("bad, message", _FUNNEL_REFUSALS)
    def test_a_create_registers_no_platform_and_writes_no_location(
            self, db, tmp_path, bad, message):
        path = _library(tmp_path, items=[_game(1, "Touhou", "pc98",
                                               location="Garage / Bin 3", **bad)],
                        locations=_TREE, game_platforms=[_PC98])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader, may_create_platforms=True)
        assert [r["verdict"] for r in plan["items"]] == ["create"]
        # F4 part 2: the preview names neither for a record apply refuses.
        assert plan["summary"]["platforms_create"] == {"create": [], "update": []}
        assert plan["summary"]["would_create"]["locations"] == []
        with read_archive(path) as reader:
            report = apply_plan(db, reader, plan, may_create_platforms=True)
        assert report["imported"] == 0 and len(report["errors"]) == 1, report
        assert message in report["errors"][0]
        assert _leftovers(db) == (0, [])

    @pytest.mark.parametrize("bad, message", [
        p for p in _FUNNEL_REFUSALS if p.id != "media-type"])
    def test_an_update_registers_no_platform_and_writes_no_location(
            self, db, tmp_path, bad, message):
        """The matched item has no location, so an accepted record would
        fill one in. (A bogus media type cannot match an existing item, so
        it never reaches the update path.)"""
        insert_item(db, {"title": "Zelda", "media_type": "video_game",
                         "source": "test", "platform": "snes"})
        db.execute("COMMIT")
        path = _library(tmp_path, items=[_game(1, "Zelda", "pc98",
                                               location="Garage / Bin 3", **bad)],
                        locations=_TREE, game_platforms=[_PC98])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader, mode="update", may_create_platforms=True)
        assert [r["verdict"] for r in plan["items"]] == ["update"]
        assert plan["summary"]["platforms_create"] == {"create": [], "update": []}
        assert plan["summary"]["would_create"]["locations"] == []
        with read_archive(path) as reader:
            report = apply_plan(db, reader, plan, may_create_platforms=True)
        assert report["updated"] == 0 and len(report["errors"]) == 1, report
        assert message in report["errors"][0]
        assert _leftovers(db) == (0, [])

    def test_the_preview_names_no_platform_for_a_record_its_visibility_refuses(
            self, db, tmp_path):
        path = _library(tmp_path, items=[_game(1, "Touhou", "pc98", visibility="public")],
                        game_platforms=[_PC98])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader, may_create_platforms=True)
        assert plan["summary"]["platforms_create"] == {"create": [], "update": []}

    def test_an_accepted_record_still_registers_its_platform(self, db, tmp_path):
        path = _library(tmp_path, items=[_game(1, "Touhou", "pc98",
                                               location="Garage / Bin 3")],
                        locations=_TREE, game_platforms=[_PC98])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader, may_create_platforms=True)
            assert plan["summary"]["platforms_create"] == {"create": ["pc98"], "update": []}
            report = apply_plan(db, reader, plan, may_create_platforms=True)
        assert report["imported"] == 1 and report["errors"] == [], report
        assert _leftovers(db) == (1, ["Garage", "Garage / Bin 3"])


# -- diff-review F4 part 1: a location that is not a name ---------------------


class TestANonStringLocation:
    @pytest.mark.parametrize("value", [123, {}, ["Garage"], True])
    def test_is_a_plan_error_that_apply_reports_as_one(self, db, tmp_path, value):
        path = _library(tmp_path, items=[_game(1, "Touhou", "pc98", location=value),
                                         _game(2, "Mario", "snes")],
                        game_platforms=[_PC98])
        with read_archive(path) as reader:
            plan = plan_archive(db, reader, may_create_platforms=True)
        summary = plan["summary"]
        assert [r["title"] for r in plan["items"]] == ["Mario"]
        assert len(summary["errors"]) == 1 and "location" in summary["errors"][0]
        assert summary["platforms_create"] == {"create": [], "update": []}
        with read_archive(path) as reader:
            report = apply_plan(db, reader, plan, may_create_platforms=True)
        assert report["imported"] == 1 and report["drifted"] == 0, report
        assert len(report["errors"]) == 1 and "location" in report["errors"][0]
        assert _platform_rows(db, "pc98") == 0


# -- diff-review F3: a case-variant reference to a tree node ------------------


class TestACaseVariantReference:
    def test_a_refused_records_nodes_are_not_seeded(self, db, tmp_path):
        path = _library(tmp_path, items=[_game(1, "Case Refused", "zz-missing",
                                               location="garage / bin 3")],
                        locations=_TREE)
        with read_archive(path) as reader:
            plan = plan_archive(db, reader)
            assert plan["summary"]["would_create"]["locations"] == []
            report = apply_plan(db, reader, plan)
        assert len(report["errors"]) == 1 and "zz-missing" in report["errors"][0]
        assert _location_count(db) == 0

    def test_an_accepted_record_lands_on_the_tree_node(self, db, tmp_path):
        """Not on a root named by its own spelling: the variant is the node."""
        path = _library(tmp_path, items=[{"id": 1, "title": "Dune", "media_type": "book",
                                          "location": "garage / bin 3"}],
                        locations=_TREE)
        with read_archive(path) as reader:
            plan = plan_archive(db, reader)
            assert plan["summary"]["would_create"]["locations"] == [
                "Garage", "Garage / Bin 3"]
            report = apply_plan(db, reader, plan)
        assert report["imported"] == 1 and report["errors"] == [], report
        garage, bin3 = _loc(db, "Garage"), _loc(db, "Garage / Bin 3")
        assert (bin3["label"], bin3["parent_id"]) == ("Bin 3", garage["id"])
        assert _location_count(db) == 2
        assert _item_place(db, "Dune")[0] == bin3["id"]


# -- diff-review F5 part 1: pairing by pos checks the record's ref ------------


def test_a_record_whose_ref_disagrees_with_its_position_is_drift(db, tmp_path):
    path = _library(tmp_path, items=[_game(1, "Mario", "snes")])
    with read_archive(path) as reader:
        plan = plan_archive(db, reader)
    assert [(r["ref"], r["pos"]) for r in plan["items"]] == [(1, 0)]
    plan["items"][0]["ref"] = 99
    with read_archive(path) as reader:
        report = apply_plan(db, reader, plan)
    assert report["drifted"] == 1 and report["imported"] == 0, report
    assert report["errors"] == []


# -- disc format --------------------------------------------------------------


UPC_A, UPC_B = "0012345678905", "0036000291452"
# Text an item can hold though the validator refuses it.
BAD_ISBN = "9780441013590"


class TestDiscFormat:
    def _film(self, db, **fields):
        item = insert_item(db, {"title": "Film", "authors": "Dir",
                                "media_type": "dvd", "source": "test", **fields})
        db.execute("COMMIT")
        return item

    @staticmethod
    def _formats(db, *ids):
        return [db.execute("SELECT disc_format FROM items WHERE id = ?", (i,)
                           ).fetchone()[0] for i in ids]

    def _update(self, db, tmp_path, *records):
        path = _library(tmp_path, items=[
            {"id": n, "title": "Film", "authors": "Dir", "media_type": "dvd", **r}
            for n, r in enumerate(records, 1)])
        with read_archive(path) as reader:
            return merge_archive(db, reader, mode="update")

    def test_it_round_trips_into_an_empty_library(self, db, tmp_path, monkeypatch):
        self._film(db, disc_format="bluray,uhd")
        db.execute("BEGIN")
        source = _export(db, tmp_path)
        with _fresh_destination(tmp_path, monkeypatch) as dest:
            with read_archive(source) as reader:
                report = merge_archive(dest, reader)
            assert report["errors"] == []
            assert dest.execute("SELECT disc_format FROM items").fetchone()[0] == "bluray,uhd"

    @pytest.mark.parametrize("formats", [
        ["dvd", "bluray"], ["bluray", "dvd"], [None, "bluray"], ["bluray", None]])
    @pytest.mark.parametrize("upcs,trash_second", [
        ((None, None), False), ((None, None), True), ((UPC_A, None), False),
        ((UPC_A, None), True), ((None, UPC_B), False), ((None, UPC_B), True)],
        ids=["no-upc", "no-upc-trash", "first-upc", "first-upc-trash", "second-upc",
             "second-upc-trash"])
    def test_two_editions_matched_by_title_keep_their_own(
            self, db, tmp_path, upcs, formats, trash_second):
        ids = [self._film(db, upc=u, disc_format=f) for u, f in zip(upcs, formats)]
        if trash_second:
            item_write.trash_item(db, ids[1])
            db.execute("COMMIT")
        db.execute("BEGIN")
        with read_archive(_export(db, tmp_path)) as reader:
            report = merge_archive(db, reader, mode="update")
        # The item in Trash is its own record's twin, and is left as it is.
        assert (report["errors"], report["updated"], report["skipped"]) == (
            [], 2 - trash_second, int(trash_second)), report
        assert self._formats(db, *ids) == formats

    @pytest.mark.parametrize("stored,record,after", [
        ({"upc": UPC_A}, {"upc": UPC_B}, None),
        ({"upc": UPC_A, "disc_format": "dvd"}, {"upc": UPC_B}, "dvd"),
        ({"upc": UPC_A, "disc_format": "dvd"}, {"upc": UPC_A}, "bluray"),
        ({"disc_format": "dvd"}, {}, "dvd"),
        ({"upc": UPC_A, "disc_format": "dvd"}, {}, "dvd"),
        ({}, {}, "bluray"),
        ({"upc": UPC_A}, {}, "bluray"),
    ], ids=["other-upc-empty", "other-upc", "same-upc", "title", "title-one-upc",
            "title-fills", "title-one-upc-fills"])
    def test_an_update_writes_it_only_on_the_same_edition(
            self, db, tmp_path, stored, record, after):
        item = self._film(db, **stored)
        report = self._update(db, tmp_path, {**record, "disc_format": "bluray"})
        assert report["updated"] == 1 and report["errors"] == [], report
        assert self._formats(db, item) == [after]

    @pytest.mark.parametrize("new", [{"disc_format": "bluray"}, {}],
                             ids=["format", "no-format-key"])
    def test_a_repeated_update_never_crosses_to_the_other_edition(self, db, tmp_path, new):
        """The first pass must not write the barcode the second would match on."""
        self._film(db, upc=UPC_A, disc_format="dvd")
        for archive in ({"upc": UPC_B, **new}, {"upc": UPC_B, "disc_format": "bluray"}):
            report = self._update(db, tmp_path, {**archive, "publisher": "Studio"})
            assert report["updated"] == 1 and report["errors"] == [], report
            assert [tuple(r) for r in db.execute(
                "SELECT upc, disc_format, publisher FROM items")] == [(UPC_A, "dvd", "Studio")]

    def test_a_repeated_update_leaves_a_film_with_no_barcode_alone(self, db, tmp_path):
        self._film(db, disc_format="dvd")
        for _ in range(2):
            self._update(db, tmp_path, {"upc": UPC_B, "disc_format": "bluray"})
            assert [tuple(r) for r in db.execute("SELECT upc, disc_format FROM items")] == [
                (None, "dvd")]

    def test_a_film_of_the_same_format_takes_the_records_barcode(self, db, tmp_path):
        self._film(db, disc_format="dvd")
        self._update(db, tmp_path, {"upc": UPC_B, "disc_format": "DVD"})
        assert [tuple(r) for r in db.execute("SELECT upc, disc_format FROM items")] == [
            (UPC_B, "dvd")]

    def test_a_film_with_no_barcode_takes_the_records(self, db, tmp_path):
        self._film(db)
        self._update(db, tmp_path, {"upc": UPC_B, "disc_format": "bluray"})
        assert [tuple(r) for r in db.execute("SELECT upc, disc_format FROM items")] == [
            (UPC_B, "bluray")]

    def test_another_media_type_still_takes_the_records_barcode(self, db, tmp_path):
        self._film(db, media_type="cd", upc=UPC_A)
        self._update(db, tmp_path, {"media_type": "cd", "upc": UPC_B})
        assert db.execute("SELECT upc FROM items").fetchone()[0] == UPC_B

    def test_a_film_by_another_director_is_no_second_edition(self, db, tmp_path):
        item = self._film(db)
        self._film(db, authors="Someone Else")
        self._update(db, tmp_path, {"title": "FILM", "disc_format": "bluray"})
        assert self._formats(db, item) == ["bluray"]

    @pytest.mark.parametrize("twin,after", [
        (None, "bluray"), ({"isbn": None}, None), ({"isbn": BAD_ISBN + "X"}, "bluray")],
        ids=["alone", "twin", "other-text"])
    def test_a_refused_isbn_counts_the_items_its_record_can_match(
            self, db, tmp_path, twin, after):
        """The film the record matched is one of the count, though it holds
        ISBN text; an item the record cannot match is not."""
        film = {"title": "Film", "authors": "Dir", "media_type": "dvd"}
        item = _insert_item(db, **film, isbn=BAD_ISBN)
        if twin is not None:
            _insert_item(db, **film, **twin)
        db.execute("COMMIT")
        for _ in range(2):
            report = self._update(db, tmp_path, {"isbn": BAD_ISBN, "disc_format": "bluray"})
            assert report["updated"] == 1 and report["errors"] == [], report
            assert self._formats(db, item) == [after]
            db.execute("COMMIT")

    def test_an_archive_without_the_key_sets_and_clears_nothing(self, db, tmp_path):
        item = self._film(db, upc=UPC_A, disc_format="dvd")
        report = self._update(db, tmp_path, {"upc": UPC_A},
                              {"title": "New Film"})
        assert report["updated"] == 1 and report["imported"] == 1, report
        assert report["errors"] == []
        new = db.execute("SELECT id FROM items WHERE title = 'New Film'").fetchone()["id"]
        assert self._formats(db, item, new) == ["dvd", None]

    def test_a_bad_value_fails_its_own_record_only(self, db, tmp_path):
        """A create, and an update on a row that would not have taken even a
        good value: both are reported and write nothing."""
        item = self._film(db, disc_format="dvd")
        path = _library(tmp_path, items=[
            {"id": 1, "title": "Bad", "media_type": "dvd", "disc_format": "vhs"},
            {"id": 2, "title": "Film", "authors": "Dir", "media_type": "dvd",
             "disc_format": "vhs", "publisher": "Studio"},
            {"id": 3, "title": "Good", "media_type": "dvd", "disc_format": "uhd"}])
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="update")
        assert len(report["errors"]) == 2 and report["imported"] == 1, report
        assert [tuple(r) for r in db.execute(
            "SELECT title, disc_format, publisher FROM items ORDER BY id")] == [
                ("Film", "dvd", None), ("Good", "uhd", None)]
        assert self._formats(db, item) == ["dvd"]


_BOTH, _FORMAT = {"upc", "disc_format"}, {"disc_format"}


@pytest.mark.parametrize("row,record,same_title,expected", [
    (("", "", "dvd"), {"isbn": "", "upc": ""}, 1, _FORMAT),
    ((None, "  ", "dvd"), {"isbn": None, "upc": "  "}, 1, _FORMAT),
    (("", "", None), {"isbn": "", "upc": ""}, 1, set()),
    (("", "", None), {"isbn": "", "upc": ""}, 2, _FORMAT),
    ((None, UPC_A, None), {"upc": ""}, 1, set()),
    ((None, UPC_A, None), {"upc": ""}, 2, _FORMAT),
    ((None, None, None), {"upc": UPC_B}, 1, set()),
    ((None, None, None), {"upc": UPC_B}, 2, _FORMAT),
    (("9780441013593", UPC_A, "dvd"), {"isbn": "9780441013593", "upc": UPC_B}, 2, set()),
    ((None, UPC_A, "dvd"), {"upc": UPC_A}, 2, set()),
    # One barcode, in its 12-digit and its stored 13-digit form.
    ((None, UPC_A, "dvd"), {"upc": UPC_A[1:]}, 2, set()),
    ((None, UPC_A, None), {"upc": UPC_B}, 1, _BOTH),
    ((None, UPC_A, None), {"upc": UPC_B, "media_type": "cd"}, 1, _FORMAT),
])
def test_what_a_record_may_not_write_on_the_film_it_matched(row, record, same_title, expected):
    stored = dict(zip(("isbn", "upc", "disc_format"), row))
    record = {"media_type": "dvd", **record}
    assert disc_format.withheld(stored, record, same_title) == expected


# -- digitization -------------------------------------------------------------


ISBN = "9780441013593"
DONE, SKIPPED = ("done", "ripped in May"), ("skipped", "scratched")
EMPTY = (None, None)


def _pair(state, note):
    """A record's or a row's two fields; a half that is None is left out."""
    both = {"digitization": state, "digitization_note": note}
    return {k: v for k, v in both.items() if v is not None}


class TestDigitization:
    def _disc(self, db, media_type="cd", **fields):
        item = insert_item(db, {"title": "Album", "authors": "Band",
                                "media_type": media_type, "source": "test", **fields})
        db.execute("COMMIT")
        return item

    @staticmethod
    def _row(db, item_id):
        """(upc, (state, note))"""
        upc, *pair = db.execute("SELECT upc, digitization, digitization_note "
                                "FROM items WHERE id = ?", (item_id,)).fetchone()
        return upc, tuple(pair)

    def _import(self, db, tmp_path, monkeypatch, *records):
        """Preview, then apply, in Update mode. The preview writes nothing, and
        both decide on the same writes for a single record."""
        path = _library(tmp_path, items=[
            {"id": n, "title": "Album", "authors": "Band", "media_type": "cd", **r}
            for n, r in enumerate(records, 1)])
        decided = []
        real = archive_plan._record_preflight

        def spy(*args, **kwargs):
            decided.append(None)  # stays None when the record is refused
            out = real(*args, **kwargs)
            decided[-1] = dict(out.get("updates") or {})
            return out

        monkeypatch.setattr(archive_plan, "_record_preflight", spy)
        with read_archive(path) as reader:
            before = [tuple(r) for r in db.execute("SELECT * FROM items ORDER BY id")]
            plan = plan_archive(db, reader, mode="update")
            assert [tuple(r) for r in db.execute("SELECT * FROM items ORDER BY id")] == before
            previewed = list(decided)
            decided.clear()
            report = apply_plan(db, reader, plan)
        monkeypatch.setattr(archive_plan, "_record_preflight", real)
        assert len(previewed) == len(decided) == len(records)
        if len(records) == 1:
            assert previewed == decided
        assert report["drifted"] == 0, report
        return report

    def _twice(self, db, tmp_path, monkeypatch, item_id, record, after):
        for run in (1, 2):
            report = self._import(db, tmp_path, monkeypatch,
                                  {**record, "publisher": f"Label {run}"})
            assert report["updated"] == 1 and report["errors"] == [], report
            assert self._row(db, item_id) == after, f"run {run}"
            # The record did match: its other fields land.
            assert db.execute("SELECT publisher FROM items WHERE id = ?", (item_id,)
                              ).fetchone()[0] == f"Label {run}"

    @pytest.mark.parametrize("twin,after", [(False, DONE), (True, (None, None))],
                             ids=["alone", "twin"])
    def test_a_refused_isbn_counts_the_items_its_record_can_match(
            self, db, tmp_path, monkeypatch, twin, after):
        disc = {"title": "Album", "authors": "Band", "media_type": "cd"}
        item = _insert_item(db, **disc, isbn=BAD_ISBN)
        if twin:
            _insert_item(db, **disc, isbn=None)
        db.execute("COMMIT")
        self._twice(db, tmp_path, monkeypatch, item,
                    {"isbn": BAD_ISBN, **_pair(*DONE)}, (None, after))

    def test_it_round_trips_into_an_empty_library(self, db, tmp_path, monkeypatch):
        self._disc(db, **_pair("verified", "two discs,\n=both checked"))
        db.execute("BEGIN")
        source = _export(db, tmp_path)
        with _fresh_destination(tmp_path, monkeypatch) as dest:
            with read_archive(source) as reader:
                report = merge_archive(dest, reader)
            assert report["errors"] == []
            assert self._row(dest, 1)[1] == ("verified", "two discs,\n=both checked")

    @pytest.mark.parametrize("key", [{"upc": UPC_A}, {"upc": UPC_A[1:]}, {"isbn": ISBN}],
                             ids=["upc", "upc-12-digits", "isbn"])
    @pytest.mark.parametrize("pair", [SKIPPED, ("verified", None), (None, "disc 2 missing")],
                             ids=["both", "state-only", "note-only"])
    def test_the_same_release_replaces_the_pair_whole(
            self, db, tmp_path, monkeypatch, key, pair):
        stored = {"upc": UPC_A} if "upc" in key else key
        item = self._disc(db, **stored, **_pair(*DONE))
        for run in (1, 2):
            report = self._import(db, tmp_path, monkeypatch, {**key, **_pair(*pair)})
            assert report["updated"] == 1 and report["errors"] == [], report
            assert self._row(db, item)[1] == pair, f"run {run}"

    def test_a_shared_isbn_settles_it_whatever_the_barcodes_say(
            self, db, tmp_path, monkeypatch):
        item = self._disc(db, isbn=ISBN, upc=UPC_A, **_pair(*DONE))
        self._twice(db, tmp_path, monkeypatch, item,
                    {"isbn": ISBN, "upc": UPC_B, **_pair(*SKIPPED)}, (UPC_B, SKIPPED))

    @pytest.mark.parametrize("row_upc,record_upc,after_upc", [
        (None, None, None), (UPC_A, None, UPC_A), (None, UPC_B, UPC_B)],
        ids=["no-upc", "row-upc", "record-upc"])
    @pytest.mark.parametrize("pair", [DONE, ("done", None), (None, "disc 2 missing")],
                             ids=["both", "state-only", "note-only"])
    def test_a_title_match_fills_an_item_with_neither_half(
            self, db, tmp_path, monkeypatch, row_upc, record_upc, after_upc, pair):
        item = self._disc(db, upc=row_upc)
        self._twice(db, tmp_path, monkeypatch, item,
                    {"upc": record_upc, **_pair(*pair)}, (after_upc, pair))

    @pytest.mark.parametrize("media_type", ["cd", "dvd"])
    @pytest.mark.parametrize("stored", [DONE, ("done", None), (None, "disc 2 missing")],
                             ids=["both", "state-only", "note-only"])
    @pytest.mark.parametrize("row_upc,record_upc", [
        (None, None), (UPC_A, None), (None, UPC_B), (UPC_A, UPC_B)],
        ids=["no-upc", "row-upc", "record-upc", "two-upcs"])
    def test_a_title_match_never_changes_a_stored_pair_or_its_barcode(
            self, db, tmp_path, monkeypatch, media_type, stored, row_upc, record_upc):
        item = self._disc(db, media_type, upc=row_upc, **_pair(*stored))
        self._twice(db, tmp_path, monkeypatch, item,
                    {"media_type": media_type, "upc": record_upc, **_pair(*SKIPPED)},
                    (row_upc, stored))

    @pytest.mark.parametrize("media_type", ["cd", "dvd"])
    def test_another_barcode_gives_an_empty_item_nothing(
            self, db, tmp_path, monkeypatch, media_type):
        item = self._disc(db, media_type, upc=UPC_A)
        self._twice(db, tmp_path, monkeypatch, item,
                    {"media_type": media_type, "upc": UPC_B, **_pair(*DONE)}, (UPC_A, EMPTY))

    def test_another_barcode_without_a_pair_leaves_no_proof_for_a_later_one(
            self, db, tmp_path, monkeypatch):
        """The first file has no state, so only its barcode could be wrong."""
        item = self._disc(db, upc=UPC_A, **_pair(*DONE))
        self._twice(db, tmp_path, monkeypatch, item, {"upc": UPC_B}, (UPC_A, DONE))
        self._twice(db, tmp_path, monkeypatch, item,
                    {"upc": UPC_B, **_pair(*SKIPPED)}, (UPC_A, DONE))

    @pytest.mark.parametrize("record_upc", [None, UPC_B], ids=["no-upc", "upc"])
    @pytest.mark.parametrize("title", ["Album", "ALBUM"])
    def test_a_same_title_item_in_trash_stops_the_fill(
            self, db, tmp_path, monkeypatch, record_upc, title):
        item = self._disc(db)
        item_write.trash_item(db, self._disc(db, title=title))
        db.execute("COMMIT")
        self._twice(db, tmp_path, monkeypatch, item,
                    {"upc": record_upc, **_pair(*DONE)}, (None, EMPTY))

    @pytest.mark.parametrize("record_upc", [None, UPC_B], ids=["no-upc", "upc"])
    def test_a_film_whose_disc_format_is_refused_takes_no_pair(
            self, db, tmp_path, monkeypatch, record_upc):
        item = self._disc(db, "dvd", disc_format="dvd")
        self._twice(db, tmp_path, monkeypatch, item,
                    {"media_type": "dvd", "upc": record_upc, "disc_format": "bluray",
                     **_pair(*DONE)}, (None, EMPTY))
        assert db.execute("SELECT disc_format FROM items").fetchone()[0] == "dvd"

    @pytest.mark.parametrize("pairs", [(DONE, SKIPPED), (EMPTY, DONE), (DONE, EMPTY)],
                             ids=["both", "first-empty", "second-empty"])
    @pytest.mark.parametrize("trash_second", [False, True])
    def test_a_librarys_own_export_changes_no_pair(
            self, db, tmp_path, pairs, trash_second):
        ids = [self._disc(db, **_pair(*p)) for p in pairs]
        if trash_second:
            item_write.trash_item(db, ids[1])
            db.execute("COMMIT")
        db.execute("BEGIN")
        source = _export(db, tmp_path)
        for _ in range(2):
            with read_archive(source) as reader:
                report = merge_archive(db, reader, mode="update")
            assert (report["errors"], report["updated"], report["skipped"]) == (
                [], 2 - trash_second, int(trash_second)), report
            assert [self._row(db, i) for i in ids] == [(None, p) for p in pairs]

    @pytest.mark.parametrize("keys", [{}, {"digitization": None, "digitization_note": None},
                                      {"digitization": " ", "digitization_note": " "}],
                             ids=["absent", "null", "blank"])
    def test_a_record_with_neither_half_sets_and_clears_nothing(
            self, db, tmp_path, monkeypatch, keys):
        item = self._disc(db, upc=UPC_A, **_pair(*DONE))
        report = self._import(db, tmp_path, monkeypatch,
                              {"upc": UPC_A, **keys}, {"title": "New", **keys})
        assert (report["updated"], report["imported"], report["errors"]) == (1, 1, []), report
        assert self._row(db, item) == (UPC_A, DONE)
        new = db.execute("SELECT id FROM items WHERE title = 'New'").fetchone()[0]
        assert self._row(db, new)[1] == EMPTY

    @pytest.mark.parametrize("bad,message", [
        ({"digitization": "ripped"}, "Unknown digitization state: 'ripped'"),
        ({"digitization": "todo"}, "Unknown digitization state: 'todo'"),
        ({"digitization": 0}, "Unknown digitization state: 0"),
        ({"digitization_note": "x" * 501}, "digitization note is longer than 500 characters"),
    ], ids=["state", "todo", "number", "long-note"])
    def test_a_bad_value_fails_its_own_record_only(
            self, db, tmp_path, monkeypatch, bad, message):
        """A create, and an update on a row that would not take a good value."""
        item = self._disc(db, **_pair(*DONE))
        report = self._import(db, tmp_path, monkeypatch, {"title": "Bad", **bad},
                              {"publisher": "Label", **bad}, {"title": "Good", **_pair(*SKIPPED)})
        assert len(report["errors"]) == 2 and report["imported"] == 1, report
        assert all(e.endswith(message) for e in report["errors"]), report["errors"]
        assert [tuple(r) for r in db.execute("SELECT title, publisher FROM items ORDER BY id")] == [
            ("Album", None), ("Good", None)]
        assert self._row(db, item) == (None, DONE)


_PAIR = {"digitization", "digitization_note"}


@pytest.mark.parametrize("stored,record,same_title,facts,expected", [
    (DONE, SKIPPED, 2, {"same_release": True}, set()),
    (EMPTY, DONE, 1, {}, set()),
    (EMPTY, DONE, 2, {}, {"upc", *_PAIR}),
    (EMPTY, DONE, 1, {"different_release": True}, {"upc", *_PAIR}),
    (EMPTY, DONE, 1, {"format_refused": True}, {"upc", *_PAIR}),
    (DONE, SKIPPED, 1, {}, {"upc", *_PAIR}),
    ((None, "note"), SKIPPED, 1, {}, {"upc", *_PAIR}),
    # A record with no pair of its own: only another release's barcode is refused.
    (DONE, EMPTY, 1, {}, _PAIR),
    (DONE, EMPTY, 1, {"different_release": True}, {"upc", *_PAIR}),
    (EMPTY, EMPTY, 1, {"different_release": True}, _PAIR),
])
def test_what_a_record_may_not_write_on_the_disc_it_matched(
        stored, record, same_title, facts, expected):
    facts = {"same_release": False, "different_release": False, "format_refused": False, **facts}
    row = dict(zip(digitization.COLUMNS, stored))
    assert digitization.withheld(row, _pair(*record), same_title, **facts) == expected


@pytest.mark.parametrize("stored,record,expected", [
    ((None, UPC_A), {"upc": UPC_A[1:]}, (True, False)),
    ((None, UPC_A), {"upc": UPC_B}, (False, True)),
    # A shared ISBN is the same release whatever the barcodes say.
    ((ISBN, UPC_A), {"isbn": ISBN, "upc": UPC_B}, (True, False)),
    ((None, UPC_A), {}, (False, False)),
    (("", ""), {"isbn": "", "upc": " "}, (False, False)),
])
def test_whether_a_record_and_a_row_are_one_release(stored, record, expected):
    assert disc_format.release_match(dict(zip(("isbn", "upc"), stored)), record) == expected


@pytest.mark.parametrize("sent,stored", [
    ("2016-12-13", (2016, "integer")), ("c. 2023", ("c. 2023", "text"))])
@pytest.mark.parametrize("existing", [False, True], ids=["create", "update"])
def test_an_archived_publication_date_becomes_its_year(db, tmp_path, existing, sent, stored):
    """An archive exported before Shelf stored years holds full dates."""
    book = {"title": "Dated", "authors": "Writer", "media_type": "book"}
    if existing:
        insert_item(db, {**book, "publish_year": 1984, "source": "test"})
        db.execute("COMMIT")
    path = _library(tmp_path, items=[{"id": 1, **book, "publish_year": sent}])

    with read_archive(path) as reader:
        report = merge_archive(db, reader, mode="update")

    assert (report["errors"], report["updated"]) == ([], int(existing)), report
    rows = db.execute("SELECT publish_year, typeof(publish_year) FROM items").fetchall()
    assert [tuple(r) for r in rows] == [stored]
