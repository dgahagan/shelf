"""Reading state is per user (Households 2b, T6).

`items_live` shows the scope user's row in `user_item_state` in place of the
frozen `items` columns, and the write funnel puts every personal field
there for the scope user. These pin the design's isolation and funnel
contracts: two members of one library never see each other's status, a
connection with no user sees none, and every write path lands on the acting
user's row.
"""

import re
import sqlite3
from unittest.mock import AsyncMock, patch

import pytest

from app import household
from app.database import get_db
from app.household import PERSONAL_ITEM_COLUMNS, UserScopeMissing
from app.services import api_tokens, item_write, reading, user_settings
from tests.conftest import _create_user, _insert_item, personal_state, signed_in

TITLE = "Isolation Book"
ISBN = "9780441013593"


def _state_rows(db):
    return [tuple(r) for r in db.execute(
        "SELECT user_id, item_id, reading_status, date_started, date_finished, "
        "hardcover_user_book_id FROM user_item_state ORDER BY user_id, item_id")]


def _frozen(db, item_id):
    return tuple(db.execute(
        f"SELECT {', '.join(PERSONAL_ITEM_COLUMNS)} FROM items WHERE id = ?", (item_id,)
    ).fetchone())


def _bearer(user):
    with get_db() as db:
        created = api_tokens.create(db, user["id"], "script", household_id=1)
    return {"Authorization": f"Bearer {created['token']}"}


@pytest.fixture
def pair(client):
    """Two members of household 1: A (editor) and B (viewer), each signed in
    on demand through the one `client`. The item's `created_at` is fixed: the
    default is UTC now, and the wrap-up picks its month from the local date."""
    a = _create_user("alice", "password123", "Alice", "editor")
    b = _create_user("bob", "password123", "Bob", "viewer")
    with get_db() as db:
        item_id = _insert_item(db, title=TITLE, isbn=ISBN, created_at="2026-06-15 12:00:00")
    return a, b, item_id


# --- isolation ----------------------------------------------------------------

class TestTwoMembersOfOneLibrary:

    @pytest.fixture
    def marked(self, client, pair):
        a, b, item_id = pair
        resp = signed_in(client, a).post(f"/api/items/{item_id}/reading-status",
                                         data={"status": "read"})
        assert resp.status_code == 200
        return a, b, item_id

    def test_the_toggle_writes_only_the_togglers_row(self, marked):
        a, b, item_id = marked
        with get_db() as db:
            assert personal_state(db, item_id, a["id"])["reading_status"] == "read"
            assert personal_state(db, item_id, b["id"])["reading_status"] is None
            assert _frozen(db, item_id) == (None,) * len(PERSONAL_ITEM_COLUMNS)

    def test_item_detail(self, client, marked):
        a, b, item_id = marked
        assert 'title="Clear status"' in signed_in(client, a).get(f"/item/{item_id}").text
        assert 'title="Clear status"' not in signed_in(client, b).get(f"/item/{item_id}").text

    def test_browse_status_filter(self, client, marked):
        a, b, _ = marked
        assert TITLE in signed_in(client, a).get("/api/search?reading_status=read").text
        assert TITLE not in signed_in(client, b).get("/api/search?reading_status=read").text

    def test_status_counts(self, client, marked):
        a, b, _ = marked
        read_option = re.compile(r'<option value="read"[^>]*>[^<]*\((\d+)\)</option>')
        assert read_option.search(signed_in(client, a).get("/api/search").text).group(1) == "1"
        assert read_option.search(signed_in(client, b).get("/api/search").text) is None

    def test_stats_page(self, client, marked):
        a, b, _ = marked
        block = re.compile(r'data-testid="stats-finished-year">.*?<p class="text-3xl font-bold">(.*?)</p>',
                           re.S)
        assert block.search(signed_in(client, a).get("/stats").text).group(1).startswith("1 ")
        assert block.search(signed_in(client, b).get("/stats").text).group(1) == "0"

    def test_wrapup(self, client, marked):
        """A's opens on this month, with the book under "Finished in"; B has
        finished nothing, so B's opens on the month the item was added, under
        "Added in"."""
        a, b, _ = marked
        heading = re.compile(r'<h2 class="text-lg font-semibold mb-3">(Finished|Added) in ')
        assert heading.search(signed_in(client, a).get("/stats/wrapup").text).group(1) == "Finished"
        assert heading.search(signed_in(client, b).get("/stats/wrapup").text).group(1) == "Added"

    def test_api_v1_list_and_detail(self, client, marked):
        a, b, item_id = marked
        client.cookies.clear()
        for user, want in ((a, "read"), (b, None)):
            headers = _bearer(user)
            listed = client.get("/api/v1/items", headers=headers).json()["items"]
            assert [i["reading_status"] for i in listed if i["id"] == item_id] == [want]
            detail = client.get(f"/api/v1/items/{item_id}", headers=headers).json()
            assert detail["reading_status"] == want


class TestNoUserInScope:
    """With no user the personal columns read NULL: the share page and a
    background connection open exactly this shape (a household, no user)."""

    def test_items_live_reads_null_for_every_personal_column(self, pair):
        a, _, item_id = pair
        with get_db() as db:
            db.execute(
                "INSERT INTO user_item_state (user_id, item_id, reading_status, date_started, "
                "date_finished, hardcover_user_book_id) VALUES (?, ?, 'read', '2026-01-01', "
                "'2026-01-02', 9)", (a["id"], item_id))
        with household.household_scope(1), household.user_scope(None), get_db() as db:
            row = db.execute(
                f"SELECT {', '.join(PERSONAL_ITEM_COLUMNS)} FROM items_live WHERE id = ?",
                (item_id,)).fetchone()
        assert tuple(row) == (None,) * len(PERSONAL_ITEM_COLUMNS)
        with household.household_scope(1), household.user_scope(a["id"]), get_db() as db:
            row = db.execute(
                f"SELECT {', '.join(PERSONAL_ITEM_COLUMNS)} FROM items_live WHERE id = ?",
                (item_id,)).fetchone()
        assert tuple(row) == ("read", "2026-01-01", "2026-01-02", 9, None)


class TestTheViewsShape:

    def test_same_column_names_in_the_same_order_as_the_table(self, reader, db):
        """`SELECT * FROM items_live` answered with the table's own columns
        before 2b; it still does, personal columns in their own places."""
        table = [r[1] for r in db.execute("PRAGMA table_info(items)")]
        view = [d[0] for d in db.execute("SELECT * FROM items_live").description]
        assert view == table
        assert set(PERSONAL_ITEM_COLUMNS) <= set(view)


# --- the funnel ---------------------------------------------------------------

def _no_user_db():
    """A connection in household 1 with no user: the background shape."""
    return household.household_scope(1), household.user_scope(None)


class TestTheFunnelRefusesPersonalStateWithNoUser:

    @pytest.fixture
    def seeded(self, pair):
        _, _, item_id = pair
        with get_db() as db:
            before = (_state_rows(db), db.execute("SELECT COUNT(*) FROM items").fetchone()[0],
                      tuple(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()))
        return item_id, before

    def _after(self, item_id):
        with get_db() as db:
            return (_state_rows(db), db.execute("SELECT COUNT(*) FROM items").fetchone()[0],
                    tuple(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()))

    def test_insert_item(self, seeded):
        item_id, before = seeded
        hh, us = _no_user_db()
        with hh, us, get_db() as db:
            with pytest.raises(UserScopeMissing):
                item_write.insert_item(db, title="Orphan", isbn="9780000000705",
                                       reading_status="reading")
        assert self._after(item_id) == before

    def test_update_item_fields(self, seeded):
        item_id, before = seeded
        hh, us = _no_user_db()
        with hh, us, get_db() as db:
            with pytest.raises(UserScopeMissing):
                item_write.update_item_fields(db, item_id, {"notes": "x", "reading_status": "read"})
        assert self._after(item_id) == before

    def test_update_items_fields(self, seeded):
        item_id, before = seeded
        hh, us = _no_user_db()
        with hh, us, get_db() as db:
            with pytest.raises(UserScopeMissing):
                item_write.update_items_fields(db, [item_id], {"date_finished": None})
        assert self._after(item_id) == before

    def test_an_insert_whose_personal_keys_are_all_none_needs_no_user(self, pair):
        hh, us = _no_user_db()
        with hh, us, get_db() as db:
            new_id = item_write.insert_item(db, title="Plain", isbn="9780000000712",
                                            **dict.fromkeys(PERSONAL_ITEM_COLUMNS))
        with get_db() as db:
            assert db.execute("SELECT 1 FROM items WHERE id = ?", (new_id,)).fetchone()
            assert not db.execute("SELECT 1 FROM user_item_state WHERE item_id = ?",
                                  (new_id,)).fetchone()


class TestTheFunnelWritesTheScopeUsersRow:

    def _as(self, user):
        return household.household_scope(1), household.user_scope(user["id"])

    def test_insert_lands_in_user_item_state_and_not_on_items(self, pair):
        a, b, _ = pair
        hh, us = self._as(a)
        with hh, us, get_db() as db:
            new_id = item_write.insert_item(db, title="Mine", isbn="9780000000729",
                                            reading_status="reading", date_started="2026-02-01",
                                            hardcover_user_book_id=44)
        with get_db() as db:
            assert personal_state(db, new_id, a["id"]) == {
                "reading_status": "reading", "date_started": "2026-02-01",
                "date_finished": None, "hardcover_user_book_id": 44, "rating": None}
            assert personal_state(db, new_id, b["id"]) == dict.fromkeys(PERSONAL_ITEM_COLUMNS)
            assert _frozen(db, new_id) == (None,) * len(PERSONAL_ITEM_COLUMNS)

    @pytest.mark.parametrize("bulk", [False, True])
    def test_update_lands_in_user_item_state_and_stamps_the_item(self, pair, bulk):
        a, _, item_id = pair
        with get_db() as db:
            db.execute("UPDATE items SET updated_at = '2000-01-01 00:00:00' WHERE id = ?", (item_id,))
        hh, us = self._as(a)
        with hh, us, get_db() as db:
            if bulk:
                item_write.update_items_fields(db, [item_id], {"reading_status": "read"})
            else:
                item_write.update_item_fields(db, item_id, {"reading_status": "read"})
        with get_db() as db:
            assert personal_state(db, item_id, a["id"])["reading_status"] == "read"
            assert _frozen(db, item_id) == (None,) * len(PERSONAL_ITEM_COLUMNS)
            assert db.execute("SELECT updated_at FROM items WHERE id = ?",
                              (item_id,)).fetchone()[0] != "2000-01-01 00:00:00"

    def test_a_none_clears_this_users_status_and_no_one_elses(self, pair):
        a, b, item_id = pair
        for user in (a, b):
            hh, us = self._as(user)
            with hh, us, get_db() as db:
                item_write.update_item_fields(db, item_id, {"reading_status": "reading"})
        hh, us = self._as(a)
        with hh, us, get_db() as db:
            item_write.update_item_fields(db, item_id, {"reading_status": None})
        with get_db() as db:
            assert personal_state(db, item_id, a["id"])["reading_status"] is None
            assert personal_state(db, item_id, b["id"])["reading_status"] == "reading"

    def test_a_partial_update_keeps_the_other_columns(self, pair):
        a, _, item_id = pair
        hh, us = self._as(a)
        # The seed is `dnf`, not `reading`: since reading life 3a a write that
        # moves an item into `reading` clears a carried finish date (an open
        # read has no end), which is not what this pin is about.
        with hh, us, get_db() as db:
            item_write.update_item_fields(db, item_id, {
                "reading_status": "dnf", "date_started": "2026-03-01",
                "date_finished": "2026-03-09", "hardcover_user_book_id": 7})
        hh, us = self._as(a)
        with hh, us, get_db() as db:
            item_write.update_item_fields(db, item_id, {"reading_status": "read"})
        with get_db() as db:
            assert personal_state(db, item_id, a["id"]) == {
                "reading_status": "read", "date_started": "2026-03-01",
                "date_finished": "2026-03-09", "hardcover_user_book_id": 7, "rating": None}

    def test_a_bad_status_is_refused_before_any_write(self, pair):
        a, _, item_id = pair
        hh, us = self._as(a)
        with hh, us, get_db() as db:
            with pytest.raises(item_write.InvalidReadingStatus):
                item_write.update_item_fields(db, item_id, {"reading_status": "nope"})
            assert _state_rows(db) == []


# --- every write path lands on the acting user ---------------------------------
# A bystander is created first, so the acting user is never the lowest id —
# a write that fell back to "the first user" would land on the bystander.

@pytest.fixture
def actor(client):
    bystander = _create_user("bystander", "password123", "Bystander", "admin")
    acting = _create_user("actor", "password123", "Actor", "admin")
    return bystander, signed_in(client, acting), acting


def _only_actor_has(item_id, actor_user, bystander, **expected):
    with get_db() as db:
        mine = personal_state(db, item_id, actor_user["id"])
        theirs = personal_state(db, item_id, bystander["id"])
    for key, value in expected.items():
        assert mine[key] == value, (key, mine)
    assert theirs == dict.fromkeys(PERSONAL_ITEM_COLUMNS)


def _item_id(isbn):
    with get_db() as db:
        row = db.execute("SELECT id FROM items WHERE isbn = ?", (isbn,)).fetchone()
    assert row is not None, "no row filed"
    return row[0]


class TestEveryWritePathLandsOnTheActingUser:

    def test_scan_default_status(self, actor):
        bystander, client, acting = actor
        from app.services import provider_result

        async def _lookup(*args, **kwargs):
            meta = {"title": "Scanned", "authors": "Someone"}
            return meta, "openlibrary", {}, provider_result.found("openlibrary", meta)

        with patch("app.routers.items_common._lookup_metadata", new=_lookup), \
                patch("app.routers.items.cover_queue.enqueue"):
            resp = client.post("/api/scan", data={"isbn": ISBN, "media_type": "book",
                                                  "mode": "add", "reading_status": "reading"})
        assert 'data-scan-status="added"' in resp.text
        _only_actor_has(_item_id(ISBN), acting, bystander, reading_status="reading")

    def test_quick_rate(self, actor):
        bystander, client, acting = actor
        with get_db() as db:
            item_id = _insert_item(db, title="Rate Me", isbn="9780000000705")
        resp = client.post("/api/scan", data={"isbn": "9780000000705", "mode": "quick_rate"})
        assert resp.status_code == 200
        _only_actor_has(item_id, acting, bystander, reading_status="read")

    def test_edit_form(self, actor):
        bystander, client, acting = actor
        with get_db() as db:
            item_id = _insert_item(db, title="Edit Me", isbn="9780000000712")
        resp = client.post(f"/api/items/{item_id}", data={
            "title": "Edit Me", "media_type": "book", "reading_status": "reading",
            "date_started": "2026-04-01"}, follow_redirects=False)
        assert resp.status_code == 303
        _only_actor_has(item_id, acting, bystander, reading_status="reading",
                        date_started="2026-04-01")

    def test_bulk_update(self, actor):
        bystander, client, acting = actor
        with get_db() as db:
            item_id = _insert_item(db, title="Bulk Me", isbn="9780000000729")
        resp = client.post("/api/items/bulk-update", json={
            "item_ids": [item_id], "updates": {"reading_status": "want_to_read"}})
        assert resp.json()["ok"] is True
        _only_actor_has(item_id, acting, bystander, reading_status="want_to_read")

    def test_csv_import(self, actor):
        bystander, client, acting = actor
        from tests.test_reading_imports import GOODREADS_HEADER, _gr_row, _post_csv
        data = _post_csv(client, GOODREADS_HEADER + "\n" + _gr_row()).json()
        assert data["imported"] == 1
        _only_actor_has(_item_id(ISBN), acting, bystander, reading_status="read",
                        date_finished="2023-08-15")

    def test_hardcover_import(self, actor, monkeypatch):
        bystander, client, acting = actor
        from app.services import hardcover
        with get_db() as db:
            user_settings.put(db, acting["id"], "hardcover_token", "actor-token")
        monkeypatch.setattr(hardcover, "get_user_id", AsyncMock(return_value=1))
        monkeypatch.setattr(hardcover, "get_user_books", AsyncMock(return_value=[{
            "title": "From Hardcover", "isbn": ISBN, "hardcover_book_id": 77,
            "hardcover_user_book_id": 5, "reading_status": "reading"}]))
        monkeypatch.setattr("app.routers.hardcover._download_cover_with_fallback",
                            AsyncMock(return_value=None))
        resp = client.get("/api/hardcover/import/stream")
        assert '"type": "done"' in resp.text, resp.text
        _only_actor_has(_item_id(ISBN), acting, bystander, reading_status="reading",
                        hardcover_user_book_id=5)


class TestHardcoverPush:

    def test_push_stores_the_user_book_id_on_the_callers_row(self, client, monkeypatch):
        from app.services import hardcover
        monkeypatch.setenv("HARDCOVER_TOKEN", "instance-token")  # neither editor's (D12)
        a = _create_user("alice", "password123", "Alice", "editor")
        b = _create_user("bob", "password123", "Bob", "editor")
        with get_db() as db:
            item_id = _insert_item(db, title=TITLE, isbn=ISBN)
            user_settings.put(db, a["id"], "hardcover_token", "alice-token")
            # Bob needs his own token to see the button at all (T11, D14).
            user_settings.put(db, b["id"], "hardcover_token", "bob-token")
        monkeypatch.setattr(hardcover, "push_item_to_hardcover", AsyncMock(return_value={
            "ok": True, "hardcover_book_id": 31, "hardcover_user_book_id": 32}))
        monkeypatch.setattr(hardcover, "get_user_id", AsyncMock(return_value=1))

        resp = signed_in(client, a).post(f"/api/hardcover/push/{item_id}")

        assert resp.json()["ok"] is True
        with get_db() as db:
            assert personal_state(db, item_id, a["id"])["hardcover_user_book_id"] == 32
            assert personal_state(db, item_id, b["id"])["hardcover_user_book_id"] is None
            assert db.execute("SELECT hardcover_book_id FROM items WHERE id = ?",
                              (item_id,)).fetchone()[0] == 31
            assert _frozen(db, item_id) == (None,) * len(PERSONAL_ITEM_COLUMNS)
        assert "Synced to Hardcover" in signed_in(client, a).get(f"/item/{item_id}").text
        other = signed_in(client, b).get(f"/item/{item_id}").text
        assert "Push to Hardcover" in other and "Synced to Hardcover" not in other


    def test_the_export_stream_stores_it_on_the_callers_row(self, client, monkeypatch):
        """The stream's own store, separate from push's (G31: one pin per copy)."""
        from app.services import hardcover
        a = _create_user("alice", "password123", "Alice", "editor")
        b = _create_user("bob", "password123", "Bob", "editor")
        with get_db() as db:
            item_id = _insert_item(db, title=TITLE, isbn=ISBN)
            user_settings.put(db, a["id"], "hardcover_token", "alice-token")
        monkeypatch.setattr(hardcover, "push_item_to_hardcover", AsyncMock(return_value={
            "ok": True, "status": "added", "hardcover_book_id": 31, "hardcover_user_book_id": 32}))
        monkeypatch.setattr(hardcover, "get_user_id", AsyncMock(return_value=1))
        monkeypatch.setattr(hardcover, "get_user_books", AsyncMock(return_value=[]))

        resp = signed_in(client, a).get("/api/hardcover/export/stream")

        assert '"type": "done"' in resp.text, resp.text
        with get_db() as db:
            assert personal_state(db, item_id, a["id"])["hardcover_user_book_id"] == 32
            assert personal_state(db, item_id, b["id"])["hardcover_user_book_id"] is None
            assert _frozen(db, item_id) == (None,) * len(PERSONAL_ITEM_COLUMNS)


def test_a_write_through_the_view_still_fails(reader, db):
    with pytest.raises(sqlite3.OperationalError, match="cannot modify items_live"):
        db.execute("UPDATE items_live SET reading_status = 'read'")


# --- reading history and merge (T8) ---------------------------------------------

class TestReadingHistoryIsPersonal:

    def test_a_reread_shows_to_the_reader_alone(self, client, pair):
        """Read pressed twice is one read; a re-read (Read again, then Read)
        is a second. Either way the history is the reader's alone."""
        a, b, item_id = pair
        for status in ("read", "read", "reading", "read"):
            assert signed_in(client, a).post(f"/api/items/{item_id}/reading-status",
                                             data={"status": status}).status_code == 200
        with get_db() as db:
            rows = [tuple(r) for r in db.execute(
                "SELECT user_id, outcome FROM user_reads WHERE item_id = ? ORDER BY id",
                (item_id,))]
        assert rows == [(a["id"], "finished"), (a["id"], "finished")]
        mine = signed_in(client, a).get(f"/item/{item_id}").text
        assert 'data-testid="reading-history"' in mine
        assert "Read 2 times" in mine
        theirs = signed_in(client, b).get(f"/item/{item_id}").text
        assert 'data-testid="reading-history"' not in theirs
        assert "Read 2 times" not in theirs

    def test_read_pressed_twice_is_one_read(self, client, pair):
        a, _b, item_id = pair
        for _ in range(2):
            assert signed_in(client, a).post(f"/api/items/{item_id}/reading-status",
                                             data={"status": "read"}).status_code == 200
        with household.household_scope(1), household.user_scope(a["id"]), get_db() as db:
            history = reading.history(db, item_id)
        assert history["finished"] == 1
        assert [r["outcome"] for r in history["reads"]] == ["finished"]

    def test_the_history_helper_filters_on_the_scope_user(self, pair):
        a, b, item_id = pair
        with get_db() as db:
            for user, ended in ((a, "2025-01-20"), (b, "2026-02-10")):
                db.execute("INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
                           "VALUES (?, ?, NULL, ?, 'finished')", (user["id"], item_id, ended))
        for user, ended in ((a, "2025-01-20"), (b, "2026-02-10")):
            with household.household_scope(1), household.user_scope(user["id"]), get_db() as db:
                history = reading.history(db, item_id)
            assert [r["ended_at"] for r in history["reads"]] == [ended]
            assert history["finished"] == 1
        with household.household_scope(1), household.user_scope(None), get_db() as db:
            assert reading.history(db, item_id) == {"reads": [], "finished": 0, "years": []}


class TestMergeFoldsStatePerUser:

    def _state(self, db, user, item, status=None, started=None, hc=None):
        db.execute(
            "INSERT INTO user_item_state (user_id, item_id, reading_status, date_started, "
            "hardcover_user_book_id) VALUES (?, ?, ?, ?, ?)",
            (user["id"], item, status, started, hc))

    def _rows(self, db, item):
        return {r[0]: (r[1], r[2]) for r in db.execute(
            "SELECT user_id, reading_status, hardcover_user_book_id FROM user_item_state "
            "WHERE item_id = ?", (item,))}

    def test_fold(self, pair):
        from app.services import item_merge
        a, b, keep = pair
        c = _create_user("carol", "password123", "Carol", "editor")
        d = _create_user("dave", "password123", "Dave", "editor")
        with get_db() as db:
            other = _insert_item(db, title="Twin", isbn="9780000000800")
            # both have state for A: the kept row wins
            self._state(db, a, keep, "reading", "2026-01-01")
            self._state(db, a, other, "read")
            # only the other has state for B: it moves
            self._state(db, b, other, "want_to_read", hc=7)
            # kept row all NULL for C: it must not block the move
            self._state(db, c, keep)
            self._state(db, c, other, "read")
            # D has nothing on either
            for user in (a, b):
                db.execute("INSERT INTO user_reads (user_id, item_id, outcome) "
                           "VALUES (?, ?, 'finished')", (user["id"], other))
            with household.household_scope(1):
                item_merge.reparent_children(db, keep, other)
            assert self._rows(db, keep) == {
                a["id"]: ("reading", None), b["id"]: ("want_to_read", 7), c["id"]: ("read", None)}
            assert self._rows(db, other) == {}
            assert d["id"] not in self._rows(db, keep)
            assert {r[0] for r in db.execute(
                "SELECT user_id FROM user_reads WHERE item_id = ?", (keep,))} == {
                a["id"], b["id"], c["id"]}  # C's `read` summary, no read: fitted
            assert db.execute("SELECT COUNT(*) FROM user_reads WHERE item_id = ?",
                              (other,)).fetchone()[0] == 0


class TestMergeFoldsEveryPersonalColumn:
    """codex-R1: a user with a row on both items merges per column. The kept
    row wins a conflict and nothing non-NULL on either side is lost."""

    def _put(self, db, user, item, **cols):
        names = ", ".join(cols)
        db.execute(
            f"INSERT INTO user_item_state (user_id, item_id, {names}) "
            f"VALUES (?, ?, {', '.join('?' for _ in cols)})",
            (user["id"], item, *cols.values()))

    def _row(self, db, user, item):
        return db.execute(
            f"SELECT {', '.join(PERSONAL_ITEM_COLUMNS)} FROM user_item_state "
            "WHERE user_id = ? AND item_id = ?", (user["id"], item)).fetchone()

    def _fold(self, db, keep, other):
        from app.services import item_merge
        with household.household_scope(1):
            item_merge.reparent_children(db, keep, other)

    def test_a_kept_rating_does_not_block_the_others_status_and_dates(self, pair):
        a, _b, keep = pair
        with get_db() as db:
            other = _insert_item(db, title="Twin", isbn="9780000000801")
            self._put(db, a, keep, rating=7)
            self._put(db, a, other, reading_status="read", date_started="2026-01-01",
                      date_finished="2026-01-09", hardcover_user_book_id=5)
            self._fold(db, keep, other)
            assert tuple(self._row(db, a, keep)) == (
                "read", "2026-01-01", "2026-01-09", 5, 7)
            assert self._row(db, a, other) is None

    def test_a_kept_status_still_receives_the_others_only_rating(self, pair):
        a, _b, keep = pair
        with get_db() as db:
            other = _insert_item(db, title="Twin", isbn="9780000000802")
            self._put(db, a, keep, reading_status="reading")
            self._put(db, a, other, rating=9)
            self._fold(db, keep, other)
            row = self._row(db, a, keep)
            assert row["reading_status"] == "reading" and row["rating"] == 9

    def test_the_kept_row_wins_a_conflict_per_column(self, pair):
        a, _b, keep = pair
        with get_db() as db:
            other = _insert_item(db, title="Twin", isbn="9780000000803")
            self._put(db, a, keep, rating=3)
            self._put(db, a, other, rating=8, reading_status="read")
            self._fold(db, keep, other)
            row = self._row(db, a, keep)
            assert row["rating"] == 3 and row["reading_status"] == "read"

    def test_two_users_each_keep_their_own_rating(self, pair):
        a, b, keep = pair
        with get_db() as db:
            other = _insert_item(db, title="Twin", isbn="9780000000804")
            self._put(db, a, keep, rating=2)
            self._put(db, b, other, rating=10)
            self._fold(db, keep, other)
            assert self._row(db, a, keep)["rating"] == 2
            assert self._row(db, b, keep)["rating"] == 10
