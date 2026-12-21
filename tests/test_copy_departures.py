"""Recording that a copy left: the three writers and the two reads.

`depart_copy`, `edit_departure` and `return_copy` in
`app/services/item_copies.py`, and `departed_for_item` / `departed_copy`.
What a person may record, and what they are asked, is not judged here: these
functions trust their values. The live readers that must stop seeing a
departed copy are in `tests/test_copies_live_contract.py`.
"""

import pytest

from app import household
from app.database import get_db
from app.services import item_copies, lists, trash
from app.services.item_write import restore_item, trash_item
from tests.conftest import _create_user, _insert_borrower, _insert_item, _insert_location

GONE = {"on": "2026-12-20", "reason": "donated", "note": "To the school fair"}


def _row(db, copy_id):
    """One physical copy row as a dict, whether or not it is live."""
    return dict(db.execute(
        "SELECT * FROM item_copies WHERE id = ?", (copy_id,)).fetchone())


def _item(db, item_id):
    return dict(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())


def _dump(db, *tables):
    return {t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY rowid")]
            for t in tables}


def _without(row, *names):
    return {k: v for k, v in row.items() if k not in names}


@pytest.fixture
def pair(db):
    """An owned item with a primary in the den and a secondary in the loft."""
    den = _insert_location(db, "Den")
    loft = _insert_location(db, "Loft")
    item = _insert_item(db, title="Two Copies", owned=1)
    first = item_copies.add_copy(db, item, {
        "location_id": den, "position_order": 2, "condition": "Good",
        "acquisition_price": "9.50", "provenance": "Signed", "notes": "Dog-eared",
        "copy_barcode": "SHF-000001",
    })
    second = item_copies.add_copy(db, item, {"location_id": loft, "position_order": 7})
    db.commit()
    return {"den": den, "loft": loft, "item": item, "first": first, "second": second}


@pytest.fixture
def only(db):
    """An owned item whose one copy is in the study."""
    study = _insert_location(db, "Study")
    item = _insert_item(db, title="One Copy", isbn="9780000010025", owned=1)
    copy = item_copies.add_copy(db, item, {"location_id": study, "position_order": 3})
    db.commit()
    return {"study": study, "item": item, "copy": copy}


class TestDepart:
    def test_a_secondary_leaves_and_nothing_else_changes(self, db, pair):
        first, item = _row(db, pair["first"]), _item(db, pair["item"])

        result = item_copies.depart_copy(db, pair["second"], **GONE)

        assert result == {"item_id": pair["item"], "was_primary": False,
                          "promoted_copy_id": None, "remaining": 1}
        assert _row(db, pair["first"]) == first
        assert _item(db, pair["item"]) == item
        gone = _row(db, pair["second"])
        assert (gone["left_on"], gone["left_reason"], gone["left_note"]) == (
            "2026-12-20", "donated", "To the school fair")
        assert gone["location_id"] == pair["loft"]
        assert gone["position_order"] is None
        assert gone["deleted_at"] is None

    def test_the_primary_leaves_and_the_survivor_is_promoted_in_place(self, db, pair):
        before = _row(db, pair["first"])

        result = item_copies.depart_copy(db, pair["first"], **GONE)

        assert result["was_primary"] is True
        assert result["promoted_copy_id"] == pair["second"]
        survivor = _row(db, pair["second"])
        assert (survivor["is_primary"], survivor["location_id"],
                survivor["position_order"]) == (1, pair["loft"], 7)
        assert _item(db, pair["item"])["location_id"] == pair["loft"]
        changed = ("left_on", "left_reason", "left_note", "is_primary",
                   "position_order", "updated_at")
        gone = _row(db, pair["first"])
        assert gone["is_primary"] == 0
        assert _without(gone, *changed) == _without(before, *changed)

    def test_the_only_copy_leaves_no_location_and_no_new_copy(self, db, only):
        result = item_copies.depart_copy(db, only["copy"], **GONE)

        assert result["remaining"] == 0
        assert item_copies.copies_for_item(db, only["item"]) == []
        assert db.execute("SELECT COUNT(*) FROM item_copies").fetchone()[0] == 1
        item = _item(db, only["item"])
        assert (item["location_id"], item["owned"]) == (None, 1)

    def test_a_missing_copy_that_left_is_no_longer_missing(self, db, pair):
        for copy_id in (pair["first"], pair["second"]):
            assert item_copies.mark_missing(db, copy_id)
        still_missing = _row(db, pair["first"])

        item_copies.depart_copy(db, pair["second"], on="2026-12-20", reason="lost", note=None)

        assert _row(db, pair["second"])["missing_since"] is None
        assert still_missing["missing_since"] is not None
        assert _row(db, pair["first"]) == still_missing

    def test_loans_reads_and_ownership_are_untouched(self, db, only):
        user = _create_user("reader", "password123", "Reader", "editor")
        borrower = _insert_borrower(db, "Pat")
        db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)",
                   (only["item"], borrower))
        db.execute("INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
                   "VALUES (?, ?, '2020-01-01', '2020-02-01', 'finished')",
                   (user["id"], only["item"]))
        tables = ("checkouts", "user_reads", "user_item_state", "list_items")
        before = _dump(db, *tables)
        assert before["checkouts"] and before["user_reads"]

        assert item_copies.depart_copy(db, only["copy"], **GONE)

        assert _dump(db, *tables) == before
        assert _item(db, only["item"])["owned"] == 1

    def test_a_second_departure_keeps_the_first(self, db, only):
        item_copies.depart_copy(db, only["copy"], **GONE)
        before = _dump(db, "item_copies", "items")

        assert item_copies.depart_copy(
            db, only["copy"], on="2026-12-21", reason="sold", note=None) is None
        assert _dump(db, "item_copies", "items") == before

    def test_an_unknown_or_trashed_copy_cannot_leave(self, db, pair):
        item_copies.trash_copy(db, pair["second"])
        before = _dump(db, "item_copies")
        assert item_copies.depart_copy(db, pair["second"], **GONE) is None
        assert item_copies.depart_copy(db, 9999, **GONE) is None
        assert _dump(db, "item_copies") == before


class TestAfterwards:
    def test_a_copy_added_after_the_only_one_left_is_the_primary(self, db, only):
        """The physical unique index on the primary sees the departed row, so
        this fails unless the departure demoted it."""
        item_copies.depart_copy(db, only["copy"], **GONE)

        new = _row(db, item_copies.add_copy(db, only["item"], {"location_id": only["study"]}))

        assert (new["copy_number"], new["is_primary"]) == (2, 1)
        assert _item(db, only["item"])["location_id"] == only["study"]

    def test_the_departed_barcode_is_still_refused(self, admin_client, db, pair):
        item_copies.depart_copy(db, pair["first"], **GONE)
        db.commit()

        resp = admin_client.post(f"/api/items/{pair['item']}/copies",
                                 data={"copy_barcode": "SHF-000001"})

        assert resp.status_code == 400
        assert "already used" in resp.text

    def test_trash_never_touches_a_departed_copy(self, admin_client, db, pair):
        # A copy trashed as long ago proves Empty expired ran at all.
        expired = item_copies.add_copy(db, pair["item"], {})
        item_copies.trash_copy(db, expired, at="2020-01-01 00:00:00")
        item_copies.depart_copy(db, pair["second"], on="2020-01-01", reason="sold", note=None)
        db.commit()
        before = _row(db, pair["second"])

        assert item_copies.trash_copy(db, pair["second"]) is None
        assert item_copies.restore_copy(db, pair["second"]) is None
        assert item_copies.purge_copy(db, pair["second"]) is False
        listed = trash.listing(db, expired_only=False, days=30)["copy_groups"]
        assert [c["id"] for g in listed for c in g["copies"]] == [expired]
        db.commit()

        assert admin_client.post("/api/trash/empty-expired").status_code == 200

        ids = {r["id"] for r in db.execute("SELECT id FROM item_copies")}
        assert ids == {pair["first"], pair["second"]}
        assert _row(db, pair["second"]) == before


class TestEdit:
    def test_corrects_the_three_values_and_nothing_else(self, db, pair):
        item_copies.depart_copy(db, pair["first"], **GONE)
        before = _row(db, pair["first"])

        assert item_copies.edit_departure(
            db, pair["first"], on="2026-12-01", reason="gifted", note=None) is True

        after = _row(db, pair["first"])
        changed = ("left_on", "left_reason", "left_note", "updated_at")
        assert [after[n] for n in changed[:3]] == ["2026-12-01", "gifted", None]
        assert _without(after, *changed) == _without(before, *changed)

    def test_a_copy_that_is_still_here_is_not_written(self, db, pair):
        before = _dump(db, "item_copies")
        assert item_copies.edit_departure(db, pair["first"], **GONE) is False
        assert item_copies.edit_departure(db, 9999, **GONE) is False
        assert _dump(db, "item_copies") == before


class TestReturn:
    def test_comes_back_as_the_primary_when_none_is_live(self, db, only):
        before = _row(db, only["copy"])
        item_copies.depart_copy(db, only["copy"], **GONE)

        result = item_copies.return_copy(db, only["copy"])

        assert result == {"item_id": only["item"], "copy_id": only["copy"],
                          "is_primary": True, "remaining": 1, "became_owned": False}
        assert _without(_row(db, only["copy"]), "position_order", "updated_at") == \
            _without(before, "position_order", "updated_at")
        assert _item(db, only["item"])["location_id"] == only["study"]
        assert db.execute("SELECT COUNT(*) FROM item_copies").fetchone()[0] == 1

    def test_comes_back_as_a_secondary_when_another_was_added(self, db, only):
        item_copies.depart_copy(db, only["copy"], **GONE)
        hall = _insert_location(db, "Hall")
        added = item_copies.add_copy(db, only["item"], {"location_id": hall})

        result = item_copies.return_copy(db, only["copy"])

        assert (result["is_primary"], result["remaining"]) == (False, 2)
        back = _row(db, only["copy"])
        assert (back["is_primary"], back["location_id"], back["left_on"]) == (
            0, only["study"], None)
        assert _row(db, added)["is_primary"] == 1
        assert _item(db, only["item"])["location_id"] == hall

    def test_a_second_return_changes_nothing(self, db, only):
        item_copies.depart_copy(db, only["copy"], **GONE)
        assert item_copies.return_copy(db, only["copy"])
        before = _dump(db, "item_copies", "items")
        assert item_copies.return_copy(db, only["copy"]) is None
        assert item_copies.return_copy(db, 9999) is None
        assert _dump(db, "item_copies", "items") == before

    def test_an_unowned_wishlisted_item_becomes_owned(self, db, only):
        item_copies.depart_copy(db, only["copy"], **GONE)
        db.execute("UPDATE items SET owned = 0 WHERE id = ?", (only["item"],))
        lists.add(db, lists.WISHLIST, only["item"])
        assert lists.is_member(db, lists.WISHLIST, only["item"])

        result = item_copies.return_copy(db, only["copy"])

        assert result["became_owned"] is True
        item = _item(db, only["item"])
        assert (item["owned"], item["location_id"]) == (1, only["study"])
        assert not lists.is_member(db, lists.WISHLIST, only["item"])


class TestReads:
    def test_lists_only_departed_copies_in_number_order(self, db, pair):
        third = item_copies.add_copy(db, pair["item"], {})
        fourth = item_copies.add_copy(db, pair["item"], {})
        item_copies.trash_copy(db, fourth)
        item_copies.depart_copy(db, third, **GONE)
        item_copies.depart_copy(db, pair["first"], **GONE)

        rows = item_copies.departed_for_item(db, pair["item"])

        assert [r["id"] for r in rows] == [pair["first"], third]
        assert rows[0]["left_note"] == "To the school fair"

    def test_one_copy_needs_both_ids(self, db, pair, only):
        item_copies.depart_copy(db, pair["first"], **GONE)
        assert item_copies.departed_copy(db, pair["item"], pair["first"])["id"] == pair["first"]
        assert item_copies.departed_copy(db, only["item"], pair["first"]) is None
        assert item_copies.departed_copy(db, pair["item"], pair["second"]) is None


def _assert_out_of_reach(db, item_id, copy_id):
    before = _dump(db, "item_copies", "items")
    assert item_copies.departed_for_item(db, item_id) == []
    assert item_copies.departed_copy(db, item_id, copy_id) is None
    assert item_copies.edit_departure(db, copy_id, on="2026-01-01", reason="sold", note=None) is False
    assert item_copies.return_copy(db, copy_id) is None
    assert _dump(db, "item_copies", "items") == before


class TestReach:
    def test_a_trashed_items_departed_copy(self, db, only):
        item_copies.depart_copy(db, only["copy"], **GONE)
        trash_item(db, only["item"])
        _assert_out_of_reach(db, only["item"], only["copy"])

        restore_item(db, only["item"])
        assert len(item_copies.departed_for_item(db, only["item"])) == 1

    def test_a_copy_both_departed_and_in_trash(self, db, only):
        """Shelf never makes one; the guards still name both columns."""
        item_copies.depart_copy(db, only["copy"], **GONE)
        db.execute("UPDATE item_copies SET deleted_at = datetime('now')")
        _assert_out_of_reach(db, only["item"], only["copy"])

    def test_another_librarys_copy(self, db, pair):
        item_copies.depart_copy(db, pair["first"], **GONE)
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        db.commit()
        with household.household_scope(2), get_db() as other:
            _assert_out_of_reach(other, pair["item"], pair["first"])
            assert item_copies.depart_copy(other, pair["second"], **GONE) is None
        with household.household_scope(1), get_db() as own:
            assert len(item_copies.departed_for_item(own, pair["item"])) == 1

    def test_a_private_items_copy_for_someone_who_cannot_see_it(self, db, only):
        viewer = _create_user("viewer", "password123", "Viewer", "viewer")["id"]
        editor = _create_user("editor", "password123", "Editor", "editor")["id"]
        item_copies.depart_copy(db, only["copy"], **GONE)
        db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (only["item"],))
        db.commit()
        with household.household_scope(1), household.user_scope(viewer), get_db() as conn:
            _assert_out_of_reach(conn, only["item"], only["copy"])
        with household.household_scope(1), household.user_scope(editor), get_db() as conn:
            assert len(item_copies.departed_for_item(conn, only["item"])) == 1
