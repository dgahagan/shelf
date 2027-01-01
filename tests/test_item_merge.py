"""Merging one item into another: shelf, ownership, copies and fields.

The merge route is the entry point throughout, so the transaction and the
order of the steps are under test, not only `item_merge.merge_into`. `_merge`
checks the rules that hold after every merge; each test adds its own.
"""

import json
import sqlite3
import tempfile
import zipfile
from contextlib import contextmanager

import pytest

from app.database import get_db
from app.services import archive_export, covers, item_copies, item_merge, item_write, lists
from tests.conftest import _insert_borrower, _insert_item, _insert_location

ISBN = "9780306406157"


def _copies(db, *item_ids):
    """Every copy row of these items, live, trashed or departed: id -> facts a
    merge must not change. Numbers and the primary flag may change."""
    marks = ",".join("?" for _ in item_ids)
    return {r["id"]: (r["location_id"], r["deleted_at"], r["left_on"], r["left_reason"])
            for r in db.execute(
                f"SELECT * FROM item_copies WHERE item_id IN ({marks})", item_ids)}


def _item(db, item_id):
    return db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()


def _primary(db, item_id):
    return db.execute(
        "SELECT * FROM copies_live WHERE item_id = ? AND is_primary = 1", (item_id,)
    ).fetchone()


def _merge(client, keep, *others):
    with get_db() as db:
        before = _copies(db, keep, *others)
    body = client.post(
        "/api/items/merge", json={"keep_id": keep, "merge_ids": list(others)}).json()
    assert body == {"ok": True, "merged": len(others)}
    with get_db() as db:
        after = _copies(db, keep)
        # Every copy that existed is on the kept item, on its own shelf.
        assert {cid: after.get(cid) for cid in before} == before
        kept, primary = _item(db, keep), _primary(db, keep)
        if primary is not None:
            assert kept["location_id"] == primary["location_id"]
        if kept["owned"]:
            assert not lists.is_member(db, lists.WISHLIST, keep)
        for other in others:
            assert _item(db, other) is None


def _legacy(db, title, location_id, **fields):
    """An owned, located item with no copy row, as an old upgrade left some.
    The direct INSERT is the point: the write funnel would create the copy."""
    item_id = _insert_item(db, title=title, isbn=None, owned=1,
                           location_id=location_id, **fields)
    assert not _copies(db, item_id)
    return item_id


class TestShelf:
    def test_merge_gives_an_unplaced_keeper_the_copys_location(self, admin_client):
        with get_db() as db:
            shelf = _insert_location(db, "Shelf A")
            keep = item_write.insert_item(db, title="Kept")
            other = item_write.insert_item(db, title="Other", location_id=shelf)
        _merge(admin_client, keep, other)
        with get_db() as db:
            assert _item(db, keep)["location_id"] == shelf

    def test_edit_after_merge_keeps_the_copys_shelf(self, admin_client):
        with get_db() as db:
            shelf = _insert_location(db, "Shelf A")
            keep = item_write.insert_item(db, title="Kept")
            other = item_write.insert_item(db, title="Other", location_id=shelf)
        _merge(admin_client, keep, other)
        with get_db() as db:
            shown = _item(db, keep)["location_id"]
        # What the edit form posts: the location the page showed.
        resp = admin_client.post(
            f"/api/items/{keep}", data={"title": "Kept, fixed", "location_id": shown or ""},
            follow_redirects=False)
        assert resp.status_code == 303
        with get_db() as db:
            assert _item(db, keep)["title"] == "Kept, fixed"
            assert _primary(db, keep)["location_id"] == shelf

    def test_a_legacy_keeper_keeps_its_shelf_over_an_arriving_primary(self, admin_client):
        with get_db() as db:
            a, b = _insert_location(db, "A"), _insert_location(db, "B")
            keep = _legacy(db, "Kept", a)
            other = item_write.insert_item(db, title="Other", location_id=b)
            arriving = _primary(db, other)["id"]
        _merge(admin_client, keep, other)
        with get_db() as db:
            assert _item(db, keep)["location_id"] == a
            assert _primary(db, keep)["location_id"] == a
            assert _primary(db, keep)["id"] != arriving
            assert sorted(c[0] for c in _copies(db, keep).values()) == sorted([a, b])

    @pytest.mark.parametrize("keeper_placed", [True, False])
    def test_a_legacy_merged_away_record_keeps_its_shelf_as_a_copy(
            self, admin_client, keeper_placed):
        with get_db() as db:
            a, b = _insert_location(db, "A"), _insert_location(db, "B")
            keep = item_write.insert_item(
                db, title="Kept", location_id=a if keeper_placed else None)
            other = _legacy(db, "Other", b)
        _merge(admin_client, keep, other)
        with get_db() as db:
            assert _item(db, keep)["location_id"] == (a if keeper_placed else b)
            expected = [a, b] if keeper_placed else [b]
            assert sorted(c[0] for c in _copies(db, keep).values()) == sorted(expected)

    def test_two_legacy_records_become_two_copies(self, admin_client):
        with get_db() as db:
            a, b = _insert_location(db, "A"), _insert_location(db, "B")
            keep, other = _legacy(db, "Kept", a), _legacy(db, "Other", b)
        _merge(admin_client, keep, other)
        with get_db() as db:
            assert _item(db, keep)["location_id"] == a
            assert sorted(c[0] for c in _copies(db, keep).values()) == sorted([a, b])

    @pytest.mark.parametrize("gone", ["trashed", "departed"])
    @pytest.mark.parametrize("side", ["keep", "other"])
    def test_a_hidden_copy_is_not_joined_by_an_invented_one(self, admin_client, side, gone):
        """The shelf was recorded on the hidden copy, so nothing is seeded."""
        with get_db() as db:
            a = _insert_location(db, "A")
            ids = {"keep": item_write.insert_item(db, title="Kept"),
                   "other": item_write.insert_item(db, title="Other")}
            item_write.update_item_fields(db, ids[side], {"location_id": a})
            copy = _primary(db, ids[side])["id"]
            if gone == "trashed":
                item_copies.trash_copy(db, copy)
            else:
                item_copies.depart_copy(db, copy, on="2026-01-02", reason="sold", note=None)
            # The item can still name a shelf; removing the copy cleared it.
            db.execute("UPDATE items SET location_id = ? WHERE id = ?", (a, ids[side]))
        _merge(admin_client, ids["keep"], ids["other"])
        with get_db() as db:
            assert list(_copies(db, ids["keep"])) == [copy]
            assert _item(db, ids["keep"])["location_id"] == a

    def test_a_keeper_whose_primary_has_no_location_stays_without_one(self, admin_client):
        with get_db() as db:
            shelf = _insert_location(db, "Shelf A")
            keep = item_write.insert_item(db, title="Kept")
            own = item_copies.add_copy(db, keep)
            other = item_write.insert_item(db, title="Other", location_id=shelf)
        _merge(admin_client, keep, other)
        with get_db() as db:
            assert _primary(db, keep)["id"] == own
            assert _item(db, keep)["location_id"] is None

    @pytest.mark.parametrize("wished_shelf", [True, False])
    def test_the_location_follows_the_copy_that_arrives(self, admin_client, wished_shelf):
        """A wished-for shelf gives way to the real one, and a merged-away
        record that an older merge left with a placed copy and no location of
        its own still brings its copy's shelf."""
        with get_db() as db:
            a, b = _insert_location(db, "A"), _insert_location(db, "B")
            keep = _insert_item(db, title="Wish", isbn=None, owned=0,
                                location_id=a if wished_shelf else None)
            other = item_write.insert_item(db, title="Have", location_id=b)
            if not wished_shelf:
                db.execute("UPDATE items SET location_id = NULL WHERE id = ?", (other,))
        _merge(admin_client, keep, other)
        with get_db() as db:
            assert _item(db, keep)["location_id"] == b
            assert [c[0] for c in _copies(db, keep).values()] == [b]

    def test_a_wished_for_shelf_does_not_become_a_copy(self, admin_client):
        """The owned record has no shelf and no copy, so nothing says an object
        stands on the shelf the wish named."""
        with get_db() as db:
            shelf = _insert_location(db, "Shelf A")
            keep = item_write.insert_item(
                db, title="Wish", owned=0, wishlisted=True, location_id=shelf)
            other = item_write.insert_item(db, title="Have")
        _merge(admin_client, keep, other)
        with get_db() as db:
            assert _item(db, keep)["owned"] == 1
            assert _item(db, keep)["location_id"] == shelf
            assert not lists.is_member(db, lists.WISHLIST, keep)
            assert db.execute("SELECT COUNT(*) FROM item_copies").fetchone()[0] == 0

    def test_two_unowned_records_share_the_location_without_a_copy(self, admin_client):
        with get_db() as db:
            shelf = _insert_location(db, "Shelf A")
            keep = _insert_item(db, title="Kept", isbn=None, owned=0)
            other = _insert_item(db, title="Other", isbn=None, owned=0, location_id=shelf)
        _merge(admin_client, keep, other)
        with get_db() as db:
            assert _item(db, keep)["location_id"] == shelf
            assert not _item(db, keep)["owned"]
            assert db.execute("SELECT COUNT(*) FROM item_copies").fetchone()[0] == 0

    def test_an_unowned_keepers_own_location_stands(self, admin_client):
        with get_db() as db:
            a, b = _insert_location(db, "A"), _insert_location(db, "B")
            keep = _insert_item(db, title="Kept", isbn=None, owned=0, location_id=a)
            other = _insert_item(db, title="Other", isbn=None, owned=0, location_id=b)
        _merge(admin_client, keep, other)
        with get_db() as db:
            assert _item(db, keep)["location_id"] == a
            assert not _copies(db, keep)


class TestOwnership:
    def test_merge_of_an_owned_twin_makes_the_keeper_owned(self, admin_client):
        """The keeper's own wish goes, and the shelf arrives with the copy."""
        with get_db() as db:
            shelf = _insert_location(db, "Shelf A")
            keep = item_write.insert_item(db, title="Wish", owned=0, wishlisted=True)
            other = item_write.insert_item(db, title="Wish", location_id=shelf)
        _merge(admin_client, keep, other)
        with get_db() as db:
            assert _item(db, keep)["owned"] == 1
            assert _item(db, keep)["location_id"] == shelf

    def test_an_owned_keeper_drops_the_wish_it_inherits(self, admin_client):
        with get_db() as db:
            keep = item_write.insert_item(db, title="Have")
            other = item_write.insert_item(db, title="Have", owned=0, wishlisted=True)
        _merge(admin_client, keep, other)
        with get_db() as db:
            assert _item(db, keep)["owned"] == 1

    def test_ownership_is_raised_before_the_lists_move(self, admin_client, monkeypatch):
        """Watched from inside `lists.reparent`, which reads the kept row's
        `owned`. The end state cannot show the order: writing `owned = 1`
        afterwards would drop the wishlist entry too."""
        with get_db() as db:
            keep = item_write.insert_item(db, title="Neither", owned=0)
            other = item_write.insert_item(db, title="Have")
        seen = []
        real = lists.reparent

        def watching(db, keep_id, other_id):
            seen.append(_item(db, keep_id)["owned"])
            real(db, keep_id, other_id)

        monkeypatch.setattr(lists, "reparent", watching)
        _merge(admin_client, keep, other)
        assert seen == [1]

    def test_two_wishes_stay_a_wish(self, admin_client):
        with get_db() as db:
            keep = item_write.insert_item(db, title="Wish", owned=0)
            other = item_write.insert_item(db, title="Wish", owned=0, wishlisted=True)
        _merge(admin_client, keep, other)
        with get_db() as db:
            assert _item(db, keep)["owned"] == 0
            assert lists.is_member(db, lists.WISHLIST, keep)

    def test_a_wished_for_shelf_becomes_real_for_the_next_record(self, admin_client):
        """Pairs are applied in order. The first owned record has no shelf, so
        the keeper becomes owned at its own; the second then finds a real
        place there and does not replace it."""
        with get_db() as db:
            a, b = _insert_location(db, "A"), _insert_location(db, "B")
            keep = _insert_item(db, title="Wish", isbn=None, owned=0, location_id=a)
            first = item_write.insert_item(db, title="Wish")
            second = item_write.insert_item(db, title="Wish", location_id=b)
        _merge(admin_client, keep, first, second)
        with get_db() as db:
            assert _primary(db, keep)["location_id"] == a
            assert sorted(c[0] for c in _copies(db, keep).values()) == sorted([a, b])


class TestOwnEach:
    """The tick box "I own both of these" on the Duplicates page (`own_each`)."""

    @staticmethod
    def _merged(client, keep, others, **sent):
        """The kept item's live copies as (number, location, primary), after a merge."""
        body = client.post("/api/items/merge", json={
            "keep_id": keep, "merge_ids": others, **sent}).json()
        assert body == {"ok": True, "merged": len(others)}
        with get_db() as db:
            return [tuple(r) for r in db.execute(
                "SELECT copy_number, location_id, is_primary FROM copies_live "
                "WHERE item_id = ? ORDER BY copy_number", (keep,))]

    def test_ticked_gives_two_records_without_a_copy_one_each(self, admin_client):
        with get_db() as db:
            keep, other = (item_write.insert_item(db, title="Same") for _ in range(2))
        assert self._merged(admin_client, keep, [other], own_each=True) == [
            (1, None, 1), (2, None, 0)]

    @pytest.mark.parametrize("sent", [
        {}, {"own_each": False}, {"own_each": None}, {"own_each": "true"}, {"own_each": 1},
        {"own_each": [True]}])
    def test_anything_but_true_adds_no_copy(self, admin_client, sent):
        with get_db() as db:
            keep, other = (item_write.insert_item(db, title="Same") for _ in range(2))
        assert self._merged(admin_client, keep, [other], **sent) == []

    @pytest.mark.parametrize("placed", ["keep", "other"])
    def test_a_copy_with_a_place_is_primary_before_a_new_one_without(self, admin_client, placed):
        with get_db() as db:
            shelf = _insert_location(db, "Shelf A")
            keep = item_write.insert_item(
                db, title="Same", location_id=shelf if placed == "keep" else None)
            other = item_write.insert_item(
                db, title="Same", location_id=shelf if placed == "other" else None)
        expected = [(1, shelf, 1), (2, None, 0)] if placed == "keep" else [(1, None, 0), (2, shelf, 1)]
        assert self._merged(admin_client, keep, [other], own_each=True) == expected
        with get_db() as db:
            assert _item(db, keep)["location_id"] == shelf

    @pytest.mark.parametrize("order", [(0, 1, 2), (1, 0, 2), (1, 2, 0)])
    def test_a_record_with_only_a_location_gives_it_to_a_group(self, admin_client, order):
        with get_db() as db:
            shelf = _insert_location(db, "Shelf A")
            ids = [_legacy(db, "Same", shelf),
                   *(item_write.insert_item(db, title="Same") for _ in range(2))]
        keep, *others = (ids[n] for n in order)
        copies = self._merged(admin_client, keep, others, own_each=True)
        assert sorted((loc or 0, primary) for _, loc, primary in copies) == [(0, 0), (0, 0), (shelf, 1)]
        with get_db() as db:
            assert _item(db, keep)["location_id"] == shelf

    def test_the_arriving_records_own_primary_wins_among_its_copies(self, admin_client):
        with get_db() as db:
            a, b = _insert_location(db, "A"), _insert_location(db, "B")
            keep, other = (item_write.insert_item(db, title="Same") for _ in range(2))
            for number, place in ((1, a), (2, b)):
                item_copies.insert_copy(db, {"item_id": other, "copy_number": number,
                                             "location_id": place, "is_primary": number - 1})
        assert self._merged(admin_client, keep, [other], own_each=True) == [
            (1, None, 0), (2, a, 0), (3, b, 1)]
        with get_db() as db:
            assert _item(db, keep)["location_id"] == b

    def test_a_group_of_four_with_a_wish_in_it(self, admin_client):
        """Two copies, none, none, and a wish: 2 + 1 + 1, and nothing for the wish."""
        with get_db() as db:
            a, b, wished = (_insert_location(db, n) for n in "ABW")
            two = item_write.insert_item(db, title="Same", location_id=a)
            item_copies.add_copy(db, two, {"location_id": b})
            none, bare = (item_write.insert_item(db, title="Same") for _ in range(2))
            wish = item_write.insert_item(
                db, title="Same", owned=0, wishlisted=True, location_id=wished)
        assert self._merged(admin_client, wish, [two, none, bare], own_each=True) == [
            (1, a, 1), (2, b, 0), (3, None, 0), (4, None, 0)]
        with get_db() as db:
            assert _item(db, wish)["location_id"] == a

    def test_one_owned_record_and_a_wish_have_nothing_to_ask(self, admin_client):
        with get_db() as db:
            keep = item_write.insert_item(db, title="Same")
            wish = item_write.insert_item(db, title="Same", owned=0, wishlisted=True)
        assert self._merged(admin_client, keep, [wish], own_each=True) == []

    @pytest.mark.parametrize("fields", [
        {"media_type": "ebook"}, {"media_type": "digital_music"},
        {"media_type": "audiobook", "source": "audiobookshelf"},
        {"media_type": "audiobook", "source": "audible_import"},
        {"media_type": "audiobook", "abs_id": "li_1"},
        {"media_type": "comic", "source": "komga"}, {"media_type": "audiobook", "source": "kavita"},
        {"media_type": "video_game", "source": "romm"},
    ], ids=lambda f: "-".join(f.values()))
    def test_a_file_never_gets_a_copy(self, admin_client, fields):
        """Beside two owned objects of its type, so that the box is there."""
        with get_db() as db:
            keep, other = (item_write.insert_item(
                db, title="Same", media_type=fields["media_type"]) for _ in range(2))
            digital = item_write.insert_item(db, title="Same", **fields)
        objects = 0 if fields["media_type"] in ("ebook", "digital_music") else 2
        assert len(self._merged(admin_client, keep, [digital, other], own_each=True)) == objects

    def test_a_loan_follows_and_a_trashed_copy_keeps_its_number(self, admin_client):
        with get_db() as db:
            keep, other = (item_write.insert_item(db, title="Same") for _ in range(2))
            item_copies.trash_copy(db, item_copies.add_copy(db, keep))
            db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)",
                       (other, _insert_borrower(db)))
        assert self._merged(admin_client, keep, [other], own_each=True) == [
            (2, None, 1), (3, None, 0)]
        with get_db() as db:
            assert item_merge.active_loan_ids(db, [keep]) == {keep}

    def test_a_refused_merge_leaves_no_new_copy(self, admin_client):
        with get_db() as db:
            blocker = item_write.insert_item(db, title="Blocker", isbn=ISBN, media_type="audiobook")
            item_write.trash_item(db, blocker)
            keep = item_write.insert_item(db, title="Same", media_type="audiobook")
            other = item_write.insert_item(db, title="Same", isbn=ISBN)
        body = admin_client.post("/api/items/merge", json={
            "keep_id": keep, "merge_ids": [other], "own_each": True}).json()
        assert body["ok"] is False
        with get_db() as db:
            assert not _copies(db, keep, other)

    def test_an_editor_may_not_merge(self, editor_client):
        with get_db() as db:
            keep, other = (item_write.insert_item(db, title="Same") for _ in range(2))
        resp = editor_client.post("/api/items/merge", json={
            "keep_id": keep, "merge_ids": [other], "own_each": True})
        assert resp.status_code == 403
        with get_db() as db:
            assert not _copies(db, keep, other)


def test_a_refused_second_target_rolls_back_the_first(admin_client):
    with get_db() as db:
        a, b = _insert_location(db, "A"), _insert_location(db, "B")
        # Holds (ISBN, 'audiobook') from Trash, so the last target is refused.
        blocker = item_write.insert_item(db, title="Blocker", isbn=ISBN, media_type="audiobook")
        item_write.trash_item(db, blocker)
        keep = item_write.insert_item(
            db, title="Wish", media_type="audiobook", owned=0, wishlisted=True)
        first = _legacy(db, "First", a, media_type="audiobook")
        second = item_write.insert_item(db, title="Second", isbn=ISBN, location_id=b)

    def snapshot():
        with get_db() as db:
            return [[tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY 1, 2")]
                    for t in ("items", "item_copies", "list_items")]

    before = snapshot()
    body = admin_client.post(
        "/api/items/merge", json={"keep_id": keep, "merge_ids": [first, second]}).json()
    assert body["ok"] is False
    assert body["item_id"] == second
    assert f'"Second" (#{second})' in body["message"]
    assert "Blocker" in body["message"]
    assert snapshot() == before


def test_a_target_that_is_gone_is_not_counted(admin_client):
    with get_db() as db:
        keep = item_write.insert_item(db, title="Kept")
        other = item_write.insert_item(db, title="Other")
        trashed = item_write.insert_item(db, title="Trashed")
        item_write.trash_item(db, trashed)
    body = admin_client.post(
        "/api/items/merge", json={"keep_id": keep, "merge_ids": [trashed, 99999, other]}).json()
    assert body == {"ok": True, "merged": 1}
    with get_db() as db:
        assert _item(db, trashed) is not None


def test_the_location_helper_writes_nothing_on_an_item_with_a_copy(admin_client):
    with get_db() as db:
        a, b = _insert_location(db, "A"), _insert_location(db, "B")
        placed = item_write.insert_item(db, title="Placed", location_id=a)
        assert item_write.set_location_without_copy(db, placed, b) is False
        assert _item(db, placed)["location_id"] == a
        assert _primary(db, placed)["location_id"] == a


def test_the_merge_holds_the_write_lock_from_its_first_read(admin_client, monkeypatch):
    """A rival writer must be shut out while the kept row is being read, or the
    values to copy are computed from a row that can still change (G18)."""
    import app.config
    from app.routers import items as items_router

    with get_db() as db:
        keep = item_write.insert_item(db, title="Kept")
        other = item_write.insert_item(db, title="Other")

    probes = []
    real_get_db = items_router.get_db

    class Probing:
        def __init__(self, conn):
            self._conn = conn

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def execute(self, sql, *args):
            result = self._conn.execute(sql, *args)
            if "FROM items_live" in sql and not probes:
                rival = sqlite3.connect(str(app.config.DATABASE_PATH), timeout=0)
                try:
                    rival.execute("BEGIN IMMEDIATE")
                    probes.append("acquired")
                    rival.rollback()
                except sqlite3.OperationalError as exc:
                    probes.append(str(exc))
                finally:
                    rival.close()
            return result

    @contextmanager
    def probing_get_db():
        with real_get_db() as conn:
            yield Probing(conn)

    monkeypatch.setattr(items_router, "get_db", probing_get_db)
    body = admin_client.post(
        "/api/items/merge", json={"keep_id": keep, "merge_ids": [other]}).json()
    assert body["ok"] is True
    assert probes == ["database is locked"]


# ---------------------------------------------------------------------------
# Which fields come across
# ---------------------------------------------------------------------------

# One stored value and a different one for every column that fills when empty.
FILL_VALUES = {
    "subtitle": ("A subtitle", "Another"),
    "authors": ("Ann Author", "Ben Writer"),
    "publisher": ("Ace", "Gollancz"),
    "publish_year": (1965, 1990),
    "page_count": (412, 500),
    "description": ("Sand.", "More sand."),
    "narrator": ("Nora Reader", "Sam Speaker"),
    "isbn": (ISBN, "9780441013593"),
    "asin": ("B0D1234567", "B0D7654321"),
    "disc_format": ("bluray", "dvd"),
    "manual_value": (12.5, 30.0),
    "language": ("en", "de"),
    "original_title": ("Der Titel", "Le titre"),
    "upc": ("0012345678905", "0036000291452"),
    "platform": ("ps5", "switch"),
    "duration_mins": (90, 120),
    "min_players": (2, 1),
    "max_players": (4, 6),
    "min_age": (10, 12),
    "piece_count": (500, 1000),
    "bgg_id": (13, 42),
}


def _pair(kept: dict, other: dict, **shared):
    """Seed two records with exactly these stored values and return their ids."""
    with get_db() as db:
        return tuple(
            _insert_item(db, **{"title": title, "isbn": None, **shared, **fields})
            for title, fields in (("Kept", kept), ("Other", other)))


def _stored(item_id, *columns):
    with get_db() as db:
        row = _item(db, item_id)
        return tuple(row[c] for c in columns)


class TestEveryColumnHasARule:
    def test_the_rules_name_exactly_the_live_columns(self, db):
        live = {r["name"] for r in db.execute("PRAGMA table_info(items)")}
        assert live - set(item_merge.MERGE_RULES) == set(), "give the new column a merge rule"
        assert set(item_merge.MERGE_RULES) - live == set(), "not a column of items"

    def test_every_filled_column_has_a_value_to_test_with(self):
        assert set(FILL_VALUES) == item_merge.MERGE_FILLABLE

    def test_the_groups(self):
        assert item_merge.MERGE_GROUPS == {
            "digitization": ("digitization", "digitization_note"),
            "series": ("series_name", "series_position", "series_label"),
            "audiobookshelf": ("abs_id", "abs_library_id"),
            "hardcover": ("hardcover_book_id", "hardcover_edition_id"),
            "cover": ("cover_path", "cover_edition_isbn", "cover_edition_language"),
        }

    def test_the_fill_never_holds_what_is_settled_elsewhere(self):
        """The shelf, ownership and the cover each need more than a copied
        value, so none may arrive through the plain fill."""
        kept = dict.fromkeys(item_merge.MERGE_RULES)
        other = dict.fromkeys(item_merge.MERGE_RULES, "x")
        copied = {c for c, rule in item_merge.MERGE_RULES.items()
                  if rule in (item_merge.FILL, item_merge.JOIN)
                  or isinstance(rule, item_merge.Group)}
        assert set(item_merge.merge_fill(kept, other)) == (
            copied - set(item_merge.MERGE_GROUPS["cover"]))


class TestFill:
    @pytest.mark.parametrize("empty", [None, ""])
    @pytest.mark.parametrize("column", sorted(FILL_VALUES))
    def test_an_empty_field_takes_the_others_value(self, admin_client, column, empty):
        value = FILL_VALUES[column][0]
        keep, other = _pair({column: empty}, {column: value})
        _merge(admin_client, keep, other)
        assert _stored(keep, column) == (value,)

    @pytest.mark.parametrize("column", sorted(FILL_VALUES))
    def test_a_set_field_is_kept(self, admin_client, column):
        value, theirs = FILL_VALUES[column]
        keep, other = _pair({column: value}, {column: theirs})
        _merge(admin_client, keep, other)
        assert _stored(keep, column) == (value,)

    @pytest.mark.parametrize("kept, other, expected", [(0, 25.0, 0), (None, 0, 0)])
    def test_a_value_of_zero_is_a_value(self, admin_client, kept, other, expected):
        keep, gone = _pair({"manual_value": kept}, {"manual_value": other})
        _merge(admin_client, keep, gone)
        assert _stored(keep, "manual_value") == (expected,)

    def test_the_fetched_estimate_stays_behind(self, admin_client):
        keep, other = _pair({}, {"estimated_value": 9.0, "value_updated_at": "2026-01-01"})
        _merge(admin_client, keep, other)
        assert _stored(keep, "estimated_value", "value_updated_at") == (None, None)


class TestPlayerLimits:
    """Each limit fills on its own, unless the pair would read "5 to 4 players"."""

    @pytest.mark.parametrize("kept, others, expected", [
        pytest.param((5, None), [(None, 4)], (5, None), id="maximum too low"),
        pytest.param((None, 4), [(5, None)], (None, 4), id="minimum too high"),
        pytest.param((5, None), [(None, 6)], (5, 6), id="fits"),
        pytest.param((5, None), [(None, 4), (None, 6)], (5, 6), id="a later record fits"),
        pytest.param((None, None), [(5, None), (None, 4)], (5, None),
                     id="judged against what the first one gave"),
    ])
    def test_a_limit_that_would_invert_the_pair_stays_behind(
            self, admin_client, kept, others, expected):
        columns = ("min_players", "max_players")
        with get_db() as db:
            keep, *gone = [
                _insert_item(db, title="Game", isbn=None, media_type="board_game",
                             publisher=publisher, **dict(zip(columns, limits)))
                for publisher, limits in ((None, kept), *(("KOSMOS", o) for o in others))]
            steps = item_merge.preview(_item(db, keep), [_item(db, i) for i in gone])
        planned = dict(zip(columns, kept))
        for _, fill, _ in steps:
            planned.update({c: fill[c] for c in columns if c in fill})
        _merge(admin_client, keep, *gone)
        assert _stored(keep, *columns, "publisher") == (*expected, "KOSMOS")
        assert tuple(planned.values()) == expected


class TestGroups:
    @pytest.mark.parametrize("columns, theirs, half", [
        (("abs_id", "abs_library_id"), ("li_1", "lib_1"), (None, "lib_9")),
        (("hardcover_book_id", "hardcover_edition_id"), (11, 22), (99, None)),
    ])
    def test_ids_move_as_a_set_or_not_at_all(self, admin_client, columns, theirs, half):
        keep, other = _pair({}, dict(zip(columns, theirs)))
        _merge(admin_client, keep, other)
        assert _stored(keep, *columns) == theirs

        keep, other = _pair(dict(zip(columns, half)), dict(zip(columns, theirs)))
        _merge(admin_client, keep, other)
        assert _stored(keep, *columns) == half

    @pytest.mark.parametrize("kept, other, expected", [
        pytest.param((None, None, None), ("Dune", 2, "Book Two"), ("Dune", 2, "Book Two"),
                     id="no series takes all three"),
        pytest.param((None, None, None), ("Dune", 0, None), ("Dune", 0, None),
                     id="a number of 0 comes across"),
        pytest.param(("dune ", None, None), ("Dune", 2, "Two"), ("dune ", 2, "Two"),
                     id="same series spelled differently takes the place"),
        pytest.param(("Dune", None, None), ("Dune", 0, None), ("Dune", 0, None),
                     id="same series takes a 0"),
        pytest.param(("Dune", None, None), ("Dune", None, "Prequel"), ("Dune", None, "Prequel"),
                     id="same series takes a label alone"),
        pytest.param(("Dune", 0, None), ("Dune", 2, "Two"), ("Dune", 0, None),
                     id="a kept 0 stands"),
        pytest.param(("Dune", None, "One"), ("Dune", 2, None), ("Dune", None, "One"),
                     id="a kept label stands"),
        pytest.param(("Dune", None, None), ("Dune Chronicles", 2, "Two"), ("Dune", None, None),
                     id="another series gives nothing"),
    ])
    def test_series(self, admin_client, kept, other, expected):
        columns = item_merge.MERGE_GROUPS["series"]
        keep, gone = _pair(dict(zip(columns, kept)), dict(zip(columns, other)))
        _merge(admin_client, keep, gone)
        assert _stored(keep, *columns) == expected

    @pytest.mark.parametrize("name", [None, "", "Dune"])
    def test_a_series_with_nothing_to_give_fills_nothing(self, name):
        blank = dict.fromkeys(item_merge.MERGE_RULES)
        row = {**blank, "series_name": name}
        assert item_merge.merge_fill(row, row) == {}
        assert item_merge.merge_fill({**blank, "series_name": "Dune"}, row) == {}


class TestNotes:
    @pytest.mark.parametrize("kept, others, expected", [
        pytest.param(None, ["Signed"], "Signed", id="only the other has notes"),
        pytest.param("Mine", [None], "Mine", id="only the kept has notes"),
        pytest.param("Mine", ["Signed"], "Mine\n\nSigned", id="joined"),
        pytest.param("Signed", ["Signed"], "Signed", id="identical"),
        pytest.param("Mine", ["Signed", "Signed"], "Mine\n\nSigned", id="third repeats second"),
        pytest.param("Mine", ["A", "B"], "Mine\n\nA\n\nB", id="three different"),
        pytest.param("Unsigned", ["signed"], "Unsigned\n\nsigned", id="part of a word"),
        pytest.param("Signed copy", ["Signed"], "Signed copy\n\nSigned", id="part of a line"),
        pytest.param("Mine\r\n\r\nSigned", ["Signed"], "Mine\r\n\r\nSigned",
                     id="a block typed in the form"),
    ])
    def test_notes(self, admin_client, kept, others, expected):
        with get_db() as db:
            keep = _insert_item(db, title="Kept", isbn=None, notes=kept)
            gone = [_insert_item(db, title="Other", isbn=None, notes=n) for n in others]
        _merge(admin_client, keep, *gone)
        assert _stored(keep, "notes") == (expected,)


class TestIdentifierHeldByAThirdRecord:
    """The kept row's slot for the identifier is another record's, which only a
    merge across media types, or an ISBN stored in its short form, can meet."""

    @pytest.mark.parametrize("column, stored, held", [
        ("upc", "0012345678905", "0012345678905"),
        ("isbn", "9780441013593", "9780441013593"),
        ("isbn", "0441013597", "9780441013593"),
    ])
    def test_a_live_holder_keeps_it(self, admin_client, column, stored, held):
        with get_db() as db:
            third = _insert_item(db, **{"title": "Third", "isbn": None, column: held})
            keep = _insert_item(db, title="Kept", isbn=None)
            other = _insert_item(db, **{"title": "Other", "isbn": None, column: stored,
                                        "media_type": "audiobook", "publisher": "Ace"})
        _merge(admin_client, keep, other)
        assert _stored(keep, "isbn", "isbn10", "upc", "publisher") == (None, None, None, "Ace")
        assert _stored(third, column) == (held,)

    def test_a_holder_of_another_media_type_does_not_matter(self, admin_client):
        with get_db() as db:
            _insert_item(db, title="Third", isbn=ISBN, media_type="ebook")
            keep = _insert_item(db, title="Kept", isbn=None)
            other = _insert_item(db, title="Other", isbn=ISBN)
        _merge(admin_client, keep, other)
        assert _stored(keep, "isbn") == (ISBN,)

    def test_the_isbn_arrives_with_the_record_that_holds_it(self, admin_client):
        """One book three times, as the Duplicates page groups it. The second
        record's short ISBN is the third's in full, so the second merges
        without it and the third then brings it."""
        with get_db() as db:
            keep = _insert_item(db, title="Dune", isbn=None, upc="9780441013593")
            short = _insert_item(db, title="Dune", isbn="0441013597")
            full = _insert_item(db, title="Dune", isbn="9780441013593")
        _merge(admin_client, keep, short, full)
        assert _stored(keep, "isbn", "isbn10") == ("9780441013593", "0441013597")

    @pytest.mark.parametrize("column, value", [("upc", "0012345678905"), ("isbn", ISBN)])
    def test_a_trashed_holder_refuses_the_merge(self, admin_client, column, value):
        with get_db() as db:
            third = _insert_item(db, **{"title": "Third", "isbn": None, column: value})
            item_write.trash_item(db, third)
            keep = _insert_item(db, title="Kept", isbn=None)
            other = _insert_item(db, **{"title": "Other", "isbn": None, column: value,
                                        "media_type": "audiobook", "notes": "Signed"})
            before = [tuple(r) for r in db.execute("SELECT * FROM items ORDER BY id")]
        body = admin_client.post(
            "/api/items/merge", json={"keep_id": keep, "merge_ids": [other]}).json()
        assert body["ok"] is False
        assert body["item_id"] == other
        assert "Third" in body["message"]
        with get_db() as db:
            assert [tuple(r) for r in db.execute("SELECT * FROM items ORDER BY id")] == before


# ---------------------------------------------------------------------------
# The cover
# ---------------------------------------------------------------------------

RED = b"\xff\xd8\xff\xe0" + b"\x01" * 3000
BLUE = b"\x89PNG\r\n\x1a\n" + b"\x02" * 3000
NO_COVER = (None, None, None)


def _record(title, content=None, *, path=None, edition=(None, None), **fields):
    """A record whose cover file holds `content`. With `path` alone, a record
    that names a file nobody wrote."""
    with get_db() as db:
        item_id = _insert_item(db, title=title, isbn=None, **fields)
        if content is not None:
            path = f"covers/{item_id}.jpg"
            (covers.COVERS_DIR / f"{item_id}.jpg").write_bytes(content)
        db.execute(
            "UPDATE items SET cover_path = ?, cover_edition_isbn = ?, "
            "cover_edition_language = ? WHERE id = ?", (path, *edition, item_id))
    return item_id


def _cover(item_id):
    return _stored(item_id, "cover_path", "cover_edition_isbn", "cover_edition_language")


def _files():
    """Everything in the covers folder, so a leftover temp file shows too."""
    return {f.name: f.read_bytes() for f in covers.COVERS_DIR.iterdir()}


def _failing_commit(monkeypatch, error):
    """Make the merge route's own commit raise `error`."""
    from app.routers import items as items_router
    real_get_db = items_router.get_db

    class Failing:
        def __init__(self, conn):
            self._conn = conn

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def commit(self):
            raise error

    @contextmanager
    def failing_get_db():
        with real_get_db() as conn:
            yield Failing(conn)

    monkeypatch.setattr(items_router, "get_db", failing_get_db)


class TestCover:
    def test_the_file_and_its_edition_are_copied(self, admin_client):
        keep = _record("Kept")
        other = _record("Other", RED, edition=(ISBN, "eng"))
        _merge(admin_client, keep, other)
        assert _cover(keep) == (f"covers/{keep}.jpg", ISBN, "eng")
        assert _files() == {f"{keep}.jpg": RED, f"{other}.jpg": RED}

        with get_db() as db:
            path = archive_export.build_archive(db)
        try:
            with zipfile.ZipFile(path) as zf:
                item, = json.loads(zf.read("library.json"))["items"]
                assert zf.read(item["cover"]) == RED
        finally:
            path.unlink()

    def test_a_kept_cover_is_never_replaced(self, admin_client):
        keep = _record("Kept", BLUE, edition=(None, "ger"))
        other = _record("Other", RED, edition=(ISBN, "eng"))
        before = _files()
        _merge(admin_client, keep, other)
        assert _cover(keep) == (f"covers/{keep}.jpg", None, "ger")
        assert _files() == before

    @pytest.mark.parametrize("first", [
        {"path": "covers/99999.jpg"},
        {"path": "covers/../outside.jpg"},
        {"path": ""},
        {"content": b"not an image" * 500},
    ])
    def test_a_cover_that_cannot_be_copied_leaves_it_to_the_next(self, admin_client, first):
        # A real image, so only the check on the name can refuse it.
        (covers.COVERS_DIR.parent / "outside.jpg").write_bytes(BLUE)
        keep = _record("Kept")
        bad = _record("Bad", **first, edition=("9780441013593", "fre"))
        good = _record("Good", RED, edition=(ISBN, "eng"))
        late = _record("Late", BLUE)
        _merge(admin_client, keep, bad, good, late)
        assert _cover(keep) == (f"covers/{keep}.jpg", ISBN, "eng")
        assert _files()[f"{keep}.jpg"] == RED

    @pytest.mark.parametrize("cover", [
        {},
        {"path": "covers/99999.jpg"},
        {"content": b"not an image" * 500},
        {"content": RED[:50]},
    ])
    def test_a_merge_without_a_usable_cover_still_merges(self, admin_client, cover):
        keep = _record("Kept")
        other = _record("Other", **cover, edition=(ISBN, "eng"), publisher="Ace")
        before = _files()
        _merge(admin_client, keep, other)
        assert _cover(keep) == NO_COVER
        assert _stored(keep, "publisher") == ("Ace",)
        assert _files() == before

    def test_an_oversized_file_is_refused_not_cut_short(self, admin_client, monkeypatch):
        monkeypatch.setattr(covers, "MAX_COVER_SIZE", len(RED) - 1)
        keep, other = _record("Kept"), _record("Other", RED)
        _merge(admin_client, keep, other)
        assert _cover(keep) == NO_COVER
        assert f"{keep}.jpg" not in _files()

    def test_a_full_disk_does_not_fail_the_merge(self, admin_client, monkeypatch):
        keep, other = _record("Kept"), _record("Other", RED)

        def full(*args, **kwargs):
            raise OSError("No space left on device")

        monkeypatch.setattr(covers.tempfile, "mkstemp", full)
        _merge(admin_client, keep, other)
        assert _cover(keep) == NO_COVER
        assert _files() == {f"{other}.jpg": RED}

    def test_a_refused_merge_touches_no_file(self, admin_client):
        with get_db() as db:
            blocker = item_write.insert_item(db, title="Blocker", isbn=ISBN, media_type="audiobook")
            item_write.trash_item(db, blocker)
        keep = _record("Kept", media_type="audiobook")
        first = _record("First", RED)
        with get_db() as db:
            second = _insert_item(db, title="Second", isbn=ISBN)
        before = _files()
        body = admin_client.post(
            "/api/items/merge", json={"keep_id": keep, "merge_ids": [first, second]}).json()
        assert (body["ok"], body["item_id"]) == (False, second)
        assert _files() == before
        assert _cover(keep) == NO_COVER
        assert _cover(first) == (f"covers/{first}.jpg", None, None)

    @pytest.mark.parametrize("orphan", [None, BLUE])
    @pytest.mark.parametrize("error", [
        sqlite3.OperationalError("disk I/O error"), OSError("disk I/O error")])
    def test_a_failed_commit_undoes_the_file_and_the_merge(
            self, admin_client, monkeypatch, error, orphan):
        """An OSError here is not a cover that cannot be read: going on to the
        next record would answer ok for a merge that did not commit."""
        keep = _record("Kept")
        first, second = _record("First", RED), _record("Second", RED)
        if orphan is not None:
            (covers.COVERS_DIR / f"{keep}.jpg").write_bytes(orphan)
        before = _files()
        with monkeypatch.context() as patched:
            _failing_commit(patched, error)
            with pytest.raises(type(error), match="disk I/O error"):
                admin_client.post(
                    "/api/items/merge", json={"keep_id": keep, "merge_ids": [first, second]})
        assert _files() == before
        assert _cover(keep) == NO_COVER
        assert _cover(first) == (f"covers/{first}.jpg", None, None)
        assert _cover(second) == (f"covers/{second}.jpg", None, None)

    def test_an_error_after_the_commit_is_not_a_failed_merge(self, admin_client, monkeypatch):
        keep = _record("Kept")
        first, second = _record("First", RED), _record("Second", BLUE)
        raised = []

        class Untidy(tempfile.TemporaryDirectory):
            def __exit__(self, *exc):
                super().__exit__(*exc)
                raised.append(exc)
                raise OSError("cannot remove the backup")

        monkeypatch.setattr(covers.tempfile, "TemporaryDirectory", Untidy)
        _merge(admin_client, keep, first, second)
        assert raised == [(None, None, None)]
        assert _cover(keep) == (f"covers/{keep}.jpg", None, None)
        assert _files()[f"{keep}.jpg"] == RED


class TestEditLocation:
    """The edit form posts its location on every save, blank or not."""

    def _damaged(self):
        """A placed primary copy under an item with no location, as a merge used
        to leave it. The direct UPDATE is the point: no route produces it now."""
        with get_db() as db:
            shelf = _insert_location(db, "Shelf A")
            item_id = item_write.insert_item(db, title="Damaged", location_id=shelf)
            db.execute("UPDATE items SET location_id = NULL WHERE id = ?", (item_id,))
        return item_id, shelf

    def _save(self, client, item_id, location_id):
        resp = client.post(
            f"/api/items/{item_id}", data={"title": "Saved", "location_id": location_id},
            follow_redirects=False)
        assert resp.status_code == 303 and "error=" not in resp.headers["location"]
        with get_db() as db:
            assert _item(db, item_id)["title"] == "Saved"

    def test_a_blank_over_a_blank_leaves_the_copys_shelf(self, admin_client):
        item_id, shelf = self._damaged()
        self._save(admin_client, item_id, "")
        with get_db() as db:
            assert _item(db, item_id)["location_id"] is None
            assert _primary(db, item_id)["location_id"] == shelf

    def test_picking_a_location_repairs_the_item_and_the_copy(self, admin_client):
        item_id, _ = self._damaged()
        with get_db() as db:
            picked = _insert_location(db, "Shelf B")
        self._save(admin_client, item_id, picked)
        with get_db() as db:
            assert _item(db, item_id)["location_id"] == picked
            assert _primary(db, item_id)["location_id"] == picked

    def test_clearing_a_set_location_clears_both(self, admin_client):
        with get_db() as db:
            shelf = _insert_location(db, "Shelf A")
            item_id = item_write.insert_item(db, title="Placed", location_id=shelf)
        self._save(admin_client, item_id, "")
        with get_db() as db:
            assert _item(db, item_id)["location_id"] is None
            assert _primary(db, item_id)["location_id"] is None

    def test_a_blank_location_creates_no_copy(self, admin_client):
        with get_db() as db:
            item_id = _insert_item(db, title="No copy", isbn=None)
        self._save(admin_client, item_id, "")
        with get_db() as db:
            assert _item(db, item_id)["location_id"] is None
            assert not _copies(db, item_id)


@pytest.mark.parametrize("kept, other, expected", [
    (None, None, None),
    (0, None, 0), (1, None, 1), (None, 0, 0), (None, 1, 1),
    (0, 0, 0), (0, 1, 1), (1, 0, 1), (1, 1, 1),
])
def test_the_packing_list_follows_the_merge(admin_client, kept, other, expected):
    """None is not listed, 0 is listed, 1 is packed (G208)."""
    with get_db() as db:
        keep, gone = (_insert_item(db, title="Same", isbn=None) for _ in range(2))
        for item_id, packed in ((keep, kept), (gone, other)):
            if packed is not None:
                db.execute("INSERT INTO trip_items (item_id, household_id, packed) VALUES (?, 1, ?)",
                           (item_id, packed))
    _merge(admin_client, keep, gone)
    with get_db() as db:
        rows = [tuple(r) for r in db.execute("SELECT item_id, packed FROM trip_items")]
    assert rows == ([] if expected is None else [(keep, expected)])


def test_a_removed_tag_stays_removed_after_the_merge(admin_client):
    """What a person took off the merged-away record is remembered on the kept
    one, so a sync cannot bring it back (#342, G208)."""
    from app.services import tags as tags_svc
    with get_db() as db:
        keep, gone = (_insert_item(db, title="Same", isbn=None) for _ in range(2))
        ids = {}
        for item_id, names in ((keep, ["Both"]), (gone, ["Both", "Theirs"])):
            tags_svc.attach_tags(db, item_id, names)
            ids.update({n: tags_svc.tag_ids_for_names(db, [n])[0] for n in names})
            tags_svc.detach_tags(db, item_id, [ids[n] for n in names])
    _merge(admin_client, keep, gone)
    with get_db() as db:
        rows = [tuple(r) for r in db.execute("SELECT item_id, tag_id FROM item_tags_removed")]
    assert sorted(rows) == sorted([(keep, ids["Both"]), (keep, ids["Theirs"])])
