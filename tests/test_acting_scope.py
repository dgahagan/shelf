"""The acting person on the scope (managed readers, impl plan T6).

While a guardian reads as a managed reader, `temp._scope.user_id` is the
reader and `temp._scope.actor_id` the guardian. Reading state follows the
reader; what is the person's own stays the guardian's: the role behind
`sees_private`, saved searches, gift claims, the audit columns
(`decided_by`, `started_by`, `scanned_by`) and the membership re-check of a
library-keyed write. With no actor set, `ACTOR_SQL` falls back to the scope
user, so nothing reads differently.

Every connection is opened *inside* the scope it means (G174), and every seed
is committed before the first read (G48).
"""

from contextlib import contextmanager

import pytest

from app import household
from app.database import get_db
from tests.conftest import _create_reader, _create_user, _insert_item, _insert_location, signed_in


@pytest.fixture
def world():
    """An owner, a member and a viewer of library 1; Mia, a reader the owner guards."""
    people = {
        "owner": _create_user("owner", "password123", "Owner", "admin")["id"],
        "member": _create_user("member", "password123", "Member", "editor")["id"],
        "viewer": _create_user("viewer", "password123", "Viewer", "viewer")["id"],
    }
    people["reader"] = _create_reader("Mia", guardians=(people["owner"],))
    return people


@contextmanager
def _acting(reader, actor, household_id=1):
    """A connection reading as `reader` while `actor` acts, under the write lock."""
    with household.household_scope(household_id), household.acting_scope(reader, actor), \
            get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        yield db


def _physical(sql, params=()):
    with household.household_scope(None), household.user_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(sql, params)]


def _sees_private():
    with get_db() as db:
        return db.execute(f"SELECT {household.SEES_PRIVATE_SQL}").fetchone()[0]


# --- the scope itself ---------------------------------------------------------


def test_an_owner_guardian_reading_as_a_viewer_reader_sees_private(world):
    """The role is the actor's: Mia alone would read 0."""
    with household.household_scope(1), household.user_scope(world["reader"]):
        assert _sees_private() == 0
    with household.household_scope(1), household.acting_scope(world["reader"], world["owner"]):
        assert _sees_private() == 1


def test_a_viewer_actor_reads_0(world):
    with household.household_scope(1), household.acting_scope(world["reader"], world["viewer"]):
        assert _sees_private() == 0


def test_public_scope_still_reads_0_while_acting(world):
    with household.household_scope(1), household.acting_scope(world["reader"], world["owner"]), \
            household.public_scope():
        assert _sees_private() == 0


def test_user_scope_none_still_reads_1_while_acting(world):
    with household.household_scope(1), household.acting_scope(world["reader"], world["viewer"]), \
            household.user_scope(None):
        assert _sees_private() == 1


def test_the_scope_row_carries_the_reader_and_the_actor(world):
    with _acting(world["reader"], world["owner"]) as db:
        assert tuple(db.execute("SELECT user_id, actor_id FROM temp._scope").fetchone()) == (
            world["reader"], world["owner"])
        assert household.scope_user(db) == world["reader"]
        assert household.actor(db) == world["owner"]
        assert db.execute(f"SELECT {household.ACTOR_SQL}").fetchone()[0] == world["owner"]


def test_with_no_actor_the_actor_is_the_scope_user(world):
    with household.household_scope(1), household.user_scope(world["viewer"]), get_db() as db:
        assert db.execute("SELECT actor_id FROM temp._scope").fetchone()[0] is None
        assert household.actor(db) == world["viewer"]
        assert db.execute(f"SELECT {household.ACTOR_SQL}").fetchone()[0] == world["viewer"]


def test_with_no_household_there_is_no_actor():
    with household.household_scope(None), get_db() as db:
        assert household.actor(db) is None


def test_user_scope_inside_clears_the_actor_and_restores_it(world):
    with household.household_scope(1), household.acting_scope(world["reader"], world["owner"]):
        with household.user_scope(world["member"]):
            assert household.current_actor.get() is None
            with get_db() as db:
                assert tuple(db.execute("SELECT user_id, actor_id FROM temp._scope").fetchone()) \
                    == (world["member"], None)
        assert household.current_actor.get() == world["owner"]
        assert household.current_user.get() == world["reader"]
    assert household.current_actor.get() is None


def test_the_cross_library_helpers_open_as_the_named_user_alone(world):
    """`each_library` and `abs_finished.open_library` need no change (G263):
    their `user_scope` clears the actor."""
    from app.services import abs_finished, cross_library

    owner = {"id": world["owner"], "household_id": 1,
             "households": [{"id": 1, "name": "Home"}]}
    with household.household_scope(1), household.acting_scope(world["reader"], world["owner"]):
        found = cross_library.each_library(owner, lambda db: [tuple(
            db.execute("SELECT user_id, actor_id FROM temp._scope").fetchone())])
        assert [rows for _, rows in found] == [[(world["owner"], None)]]
        with abs_finished.open_library(owner, 1) as db:
            assert tuple(db.execute("SELECT user_id, actor_id FROM temp._scope").fetchone()) \
                == (world["owner"], None)


def test_the_boot_connections_set_scope_leaves_the_actor_null(world):
    with household.household_scope(None), get_db() as db:
        household.set_scope(db, 1)
        assert tuple(db.execute("SELECT user_id, actor_id FROM temp._scope").fetchone()) \
            == (None, None)
        assert household.actor(db) is None
        db.rollback()


def test_actor_sql_on_an_e2e_scoped_connection_returns_its_user(world):
    """`tests/e2e/conftest.py::scoped_connect` builds its table from
    `household._SCOPE_DDL` and inserts three columns; `actor_id` stays NULL."""
    from app import config
    from tests.e2e.conftest import scoped_connect

    conn = scoped_connect(config.DATABASE_PATH, 1, world["viewer"])
    try:
        assert conn.execute(f"SELECT {household.ACTOR_SQL}").fetchone()[0] == world["viewer"]
        assert conn.execute("SELECT actor_id FROM temp._scope").fetchone()[0] is None
    finally:
        conn.close()


@pytest.fixture
def scope_log(monkeypatch):
    """Every `(user_id, actor_id)` row a request's connections open with."""
    seen: list[tuple] = []
    original = household.open_scope

    def recording(conn):
        original(conn)
        seen.extend(tuple(r) for r in conn.execute("SELECT user_id, actor_id FROM temp._scope"))

    monkeypatch.setattr(household, "open_scope", recording)
    return seen


def test_an_ambient_actor_never_reaches_a_session_request(admin_client, admin_user, world, scope_log):
    """AuthMiddleware resets `current_actor` beside the other three."""
    with household.acting_scope(world["reader"], admin_user["id"]):
        resp = admin_client.get("/api/v1/items")
    assert resp.status_code == 200
    assert scope_log and all(row == (admin_user["id"], None) for row in scope_log), scope_log


# --- what stays the guardian's ------------------------------------------------


def test_saved_searches_are_the_guardians(world):
    from starlette.datastructures import QueryParams

    from app.services import browse_query, saved_searches

    def values(q):
        return browse_query.read_values(QueryParams(f"q={q}"))

    with household.household_scope(1), household.user_scope(world["reader"]), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        assert saved_searches.save(db, "Mia's", values("mia")).outcome == saved_searches.SAVED
    with _acting(world["reader"], world["owner"]) as db:
        saved = saved_searches.save(db, "Mine", values("moon"))
        assert saved.outcome == saved_searches.SAVED
        assert [r["name"] for r in saved_searches.panel(db)["rows"]] == ["Mine"]
    with _acting(world["reader"], world["owner"]) as db:
        assert saved_searches.rename(db, saved.id, "Renamed").outcome == saved_searches.SAVED
    rows = _physical("SELECT user_id, name FROM saved_searches ORDER BY id")
    assert rows == [(world["reader"], "Mia's"), (world["owner"], "Renamed")]
    with _acting(world["reader"], world["owner"]) as db:
        assert saved_searches.delete(db, saved.id).outcome == saved_searches.DELETED
    assert _physical("SELECT user_id, name FROM saved_searches") == [(world["reader"], "Mia's")]


@pytest.fixture
def reading_as(monkeypatch):
    """Simulate T7's middleware: every connection opened for `guardian`
    reads as `reader` instead, with the guardian as the actor."""
    def install(guardian, reader):
        original = household.open_scope

        def acting(conn):
            original(conn)
            conn.execute("UPDATE temp._scope SET actor_id = user_id, user_id = ? "
                         "WHERE user_id = ?", (reader, guardian))
            conn.commit()

        monkeypatch.setattr(household, "open_scope", acting)
    return install


def test_the_saved_search_routes_recheck_the_guardian_not_the_reader(
    client, admin_user, reading_as
):
    """Each route re-checks the actor under the lock: a reader deleted
    mid-session does not answer the guardian's own write as an expired
    session."""
    reader = _create_reader("Mia", guardians=(admin_user["id"],))
    signed_in(client, admin_user)
    reading_as(admin_user["id"], reader)
    resp = client.post("/api/saved-searches", data={"household_id": "1", "name": "Moon", "q": "moon"})
    assert resp.status_code == 200 and "Search saved" in resp.headers["HX-Trigger"]
    [(search_id, user_id)] = _physical("SELECT id, user_id FROM saved_searches")
    assert user_id == admin_user["id"]

    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM users WHERE id = ?", (reader,))

    resp = client.post("/api/saved-searches", data={"household_id": "1", "name": "Sun", "q": "sun"},
                       follow_redirects=False)
    assert resp.status_code == 200 and "Search saved" in resp.headers["HX-Trigger"]
    resp = client.post(f"/api/saved-searches/{search_id}/rename",
                       data={"household_id": "1", "name": "Star"}, follow_redirects=False)
    assert resp.status_code == 200 and "Search renamed" in resp.headers["HX-Trigger"]
    resp = client.delete(f"/api/saved-searches/{search_id}", params={"household_id": "1"},
                         follow_redirects=False)
    assert resp.status_code == 200 and "Search deleted" in resp.headers["HX-Trigger"]
    assert _physical("SELECT user_id, name FROM saved_searches") == [(admin_user["id"], "Sun")]


def _flag_wishlist(*user_ids):
    with household.household_scope(None), get_db() as db:
        for uid in user_ids:
            db.execute("UPDATE household_members SET can_see_wishlist = 1 "
                       "WHERE household_id = 1 AND user_id = ?", (uid,))


def _claim(item_id, user_id):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO wishlist_claims (household_id, item_id, claimed_by) "
                   "VALUES (1, ?, ?)", (item_id, user_id))


def test_gift_claims_are_read_as_the_guardian(world):
    """The view admits the actor: a flagged viewer guardian reading as an
    unflagged reader still reads the claims."""
    gifter = _create_user("gifter", "password123", "Gifter", "viewer")["id"]
    _flag_wishlist(gifter)
    with get_db() as db:
        item = _insert_item(db, title="Wished", isbn="9780000000111", owned=0, wishlisted=True)
    _claim(item, gifter)
    with _acting(world["reader"], gifter) as db:
        assert db.execute("SELECT COUNT(*) FROM wishlist_claims_live").fetchone()[0] == 1


def test_gone_claims_are_the_guardians(world):
    from app.services import gifts

    gifter = _create_user("gifter", "password123", "Gifter", "viewer")["id"]
    _flag_wishlist(gifter, world["reader"])
    with get_db() as db:
        mine = _insert_item(db, title="Mine", isbn="9780000000111", owned=1)
        hers = _insert_item(db, title="Hers", isbn="9780000000222", owned=1)
    _claim(mine, gifter)
    _claim(hers, world["reader"])
    with _acting(world["reader"], gifter) as db:
        assert [c["item_id"] for c in gifts.gone(db)] == [mine]


def _pending_request(item_id, requester):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO borrow_requests (household_id, item_id, requester_id) "
                   "VALUES (1, ?, ?)", (item_id, requester))


def test_a_decline_by_hiding_names_the_guardian(world):
    from app.services import item_write

    with get_db() as db:
        item = _insert_item(db, title="Lent", isbn="9780000000111")
    _pending_request(item, world["viewer"])
    with _acting(world["reader"], world["owner"]) as db:
        item_write.update_item_fields(db, item, {"visibility": "private"})
    assert _physical("SELECT status, decided_by FROM borrow_requests") == [
        ("declined", world["owner"])]


def test_a_decline_by_hiding_rechecks_the_guardian_not_the_reader(world):
    """A reader deleted since does not refuse the guardian's privacy write."""
    from app.services import item_write

    with get_db() as db:
        item = _insert_item(db, title="Lent", isbn="9780000000111")
    _pending_request(item, world["viewer"])
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM users WHERE id = ?", (world["reader"],))
    with _acting(world["reader"], world["owner"]) as db:
        item_write.update_item_fields(db, item, {"visibility": "private"})
    assert _physical("SELECT status, decided_by FROM borrow_requests") == [
        ("declined", world["owner"])]


def test_shelf_fill_names_the_guardian(world):
    from app.services import fill_sessions

    with get_db() as db:
        shelf = _insert_location(db, "Hall")
        item = _insert_item(db, title="Filed", isbn="9780000000111")
    with _acting(world["reader"], world["owner"]) as db:
        session_id = fill_sessions.create_session(db, name=None, location_id=shelf)
        session = fill_sessions.get_session(db, session_id)
        fill_sessions.record(db, session, key="k1", barcode="9780000000111", location_id=shelf,
                             result="added", item_id=item)
    assert _physical("SELECT started_by FROM fill_sessions") == [(world["owner"],)]
    assert _physical("SELECT scanned_by FROM fill_entries") == [(world["owner"],)]


def test_the_library_recheck_asks_the_guardians_membership(world):
    """A guardian who has left the library fails the re-check, though the
    reader is still a member."""
    from app.services import membership

    with _acting(world["reader"], world["owner"]) as db:
        assert membership.is_current_member_library(db, "1") is True
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE household_id = 1 AND user_id = ?",
                   (world["owner"],))
    with _acting(world["reader"], world["owner"]) as db:
        assert membership.is_current_member_library(db, "1") is False


# --- what follows the reader --------------------------------------------------


def test_a_reading_status_and_its_read_land_on_the_reader(world):
    from app.services import item_write

    with get_db() as db:
        item = _insert_item(db, title="Read", isbn="9780000000111")
    with _acting(world["reader"], world["owner"]) as db:
        item_write.update_item_fields(db, item, {"reading_status": "reading"})
    assert _physical("SELECT user_id, reading_status FROM user_item_state WHERE item_id = ?",
                     (item,)) == [(world["reader"], "reading")]
    assert _physical("SELECT user_id, outcome FROM user_reads WHERE item_id = ?",
                     (item,)) == [(world["reader"], None)]


def test_an_up_next_row_lands_on_the_reader(world):
    from app.services import up_next

    with get_db() as db:
        item = _insert_item(db, title="Next", isbn="9780000000111")
    with _acting(world["reader"], world["owner"]) as db:
        row = db.execute("SELECT * FROM items_live WHERE id = ?", (item,)).fetchone()
        assert up_next.add(db, row) is None
    assert _physical("SELECT user_id, item_id FROM user_up_next") == [(world["reader"], item)]
