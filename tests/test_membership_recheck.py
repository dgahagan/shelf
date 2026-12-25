"""Nine routes that write a person's reading read their membership again
under the write lock (`membership.actor_is_member`).

`removed_member` and `ghost_user` act after sign-in is checked and before the
write, so each request is admitted and only the route's own read can refuse
it. One `TestClient` (G173); every seed is committed first (G48).
"""

import json

import pytest

from app import household
from app.database import get_db
from app.services import membership
from tests.conftest import _create_reader, _create_user, _insert_item, signed_in

COOKIE = "shelf_reading_as"
KEY = "k" * 22
NOT_FOUND = {"showToast": {"message": "Not found", "type": "error"}}
ENTRY = {"entered_on": "2026-11-20", "progress": "", "progress_unit": "", "kind": "note",
         "body": "Written now", "quote_ref": ""}

#: Route name -> how it is sent for `w`, the seeded person's ids.
ROUTES = {
    "add a read": lambda c, w: c.post(
        f"/api/items/{w['book']}/reads", data={"started": "2019-01-01", "ended": "2019-02-01"}),
    "edit a read": lambda c, w: c.post(
        f"/api/items/{w['book']}/reads/{w['closed']}",
        data={"started": "2020-01-05", "ended": "2020-02-05"}),
    "delete a read": lambda c, w: c.post(
        f"/api/items/{w['book']}/reads/{w['closed']}/delete", data={"entries": "0"}),
    "reading status": lambda c, w: c.post(
        f"/api/items/{w['book']}/reading-status", data={"status": "read"}),
    "record a finish": lambda c, w: c.post(
        f"/api/items/{w['book']}/finish",
        data={"who": [str(w["person"])], "ended": "2026-03-10", "how": "own", "key": KEY}),
    "rate": lambda c, w: c.post(f"/api/items/{w['book']}/rating", data={"rating": "8"}),
    "add an entry": lambda c, w: c.post(
        "/api/journal/entries", data={**ENTRY, "item_id": str(w["book"])}),
    "edit an entry": lambda c, w: c.post(f"/api/journal/entries/{w['entry']}", data=ENTRY),
    "delete an entry": lambda c, w: c.post(f"/api/journal/entries/{w['entry']}/delete"),
}
every_route = pytest.mark.parametrize("route", ROUTES)


def _stored():
    """Every row the nine routes can write, for everybody."""
    with household.household_scope(None), get_db() as db:
        return {t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY rowid")]
                for t in ("user_reads", "user_item_state", "reading_entries")}


def _owners():
    """Who holds a read or a state."""
    with household.household_scope(None), get_db() as db:
        return {r[0] for t in ("user_reads", "user_item_state")
                for r in db.execute(f"SELECT user_id FROM {t}")}


def _seed(person, visibility="public"):
    """A book `person` is reading, with a closed read before it and one entry."""
    with get_db() as db:
        book = _insert_item(db, title="Goose Diary", isbn="9780000000309", page_count=300,
                            visibility=visibility, reading_status="reading",
                            date_started="2026-11-01", state_user=person)
        opened = db.execute("SELECT id FROM user_reads WHERE user_id = ?", (person,)).fetchone()[0]
        closed = db.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
            "VALUES (?, ?, '2020-01-01', '2020-02-01', 'finished') RETURNING id",
            (person, book)).fetchone()[0]
        entry = db.execute(
            "INSERT INTO reading_entries (read_id, entered_on, kind, body) "
            "VALUES (?, '2026-11-02', 'note', 'Before') RETURNING id", (opened,)).fetchone()[0]
    return {"person": person, "book": book, "closed": closed, "entry": entry}


@pytest.fixture
def people(client):
    """An owner who stays, a viewer, an editor, and a reader the editor guards."""
    _create_user("owner", "password123", "Owner", "admin")
    editor = _create_user("ed", "password123", "Ed", "editor")
    return {"viewer": _create_user("vera", "password123", "Vera", "viewer"),
            "editor": editor, "reader": _create_reader("Mia", guardians=(editor["id"],))}


@every_route
def test_someone_removed_meanwhile_writes_nothing(client, people, removed_member, route):
    w = _seed(people["viewer"]["id"])
    signed_in(client, people["viewer"])
    removed_member(people["viewer"])
    before = _stored()

    resp = ROUTES[route](client, w)

    assert resp.status_code == 404
    assert json.loads(resp.headers["HX-Trigger"]) == NOT_FOUND
    assert _stored() == before


@every_route
def test_a_deleted_account_answers_as_an_expired_session(client, people, ghost_user, route):
    """On a private book, which a lost membership would hide (G210)."""
    w = _seed(people["editor"]["id"], visibility="private")
    signed_in(client, people["editor"])
    ghost_user(people["editor"])

    resp = ROUTES[route](client, w)

    assert resp.status_code == 401
    # The account's own rows went with it, and no new one was made.
    assert _stored() == {"user_reads": [], "user_item_state": [], "reading_entries": []}


@every_route
def test_a_removed_guardian_writes_nothing_for_the_reader(client, people, removed_member, route):
    """The membership that counts is the guardian's: the reader still has one (G274)."""
    w = _seed(people["reader"])
    signed_in(client, people["editor"])
    client.cookies.set(COOKIE, str(people["reader"]))
    removed_member(people["editor"])
    before = _stored()

    resp = ROUTES[route](client, w)

    assert resp.status_code == 404
    assert json.loads(resp.headers["HX-Trigger"]) == NOT_FOUND
    assert _stored() == before


@every_route
def test_a_guardian_who_is_a_member_writes_for_the_reader(client, people, route):
    w = _seed(people["reader"])
    signed_in(client, people["editor"])
    client.cookies.set(COOKIE, str(people["reader"]))
    before = _stored()

    resp = ROUTES[route](client, w)

    assert resp.status_code == 200
    after = _stored()
    assert after != before
    assert _owners() == {people["reader"]}


def test_a_missing_item_shows_a_toast_on_the_status_route(client, people):
    signed_in(client, people["viewer"])
    resp = client.post("/api/items/9999/reading-status", data={"status": "read"})
    assert (resp.status_code, resp.text) == (404, "Not found")
    assert json.loads(resp.headers["HX-Trigger"]) == NOT_FOUND


def test_the_helper_needs_a_transaction_and_a_person(people):
    with household.user_scope(people["viewer"]["id"]), get_db() as db:
        with pytest.raises(RuntimeError):
            membership.actor_is_member(db)
        db.execute("BEGIN IMMEDIATE")
        assert membership.actor_is_member(db) is True
    with household.user_scope(None), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        assert membership.actor_is_member(db) is False
