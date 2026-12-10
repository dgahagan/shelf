"""The journal's privacy contract as a render census (reading life, part 3b,
T8; design § 7): an entry belongs to its writer and no one else.

A unique marker is written into user A's entry. It must be absent from every
surface another person, a share link or a read-only API token can reach, and
present on `/journal` as A, which is the control: without it every absence
below would hold on an empty page (G48, G108).
"""

import pytest

from app import household
from app.database import get_db
from app.services import api_tokens, journal
from tests.conftest import _create_user, _insert_item, signed_in

MARKER = "MARKERJOURNALBODY7Q2X"
REF = "MARKERJOURNALREF9K4M"


@pytest.fixture
def world(client, db):
    a = _create_user("writer", "password123", "Writer", "admin")
    b = _create_user("reader", "password123", "Reader", "viewer")
    item_id = _insert_item(db, title="Shared Volume", isbn="9780000000501", owned=1,
                           page_count=200)
    db.commit()  # G48
    with get_db() as conn:
        read_id = conn.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at) VALUES (?, ?, '2026-01-01') "
            "RETURNING id", (a["id"], item_id)).fetchone()[0]
    fields = {"entered_on": "2026-02-01", "progress": 50, "progress_unit": "page",
              "kind": "quote", "body": MARKER, "quote_ref": REF}
    with household.household_scope(1), household.user_scope(a["id"]), get_db() as conn:
        assert journal.create(conn, a["id"], read_id, fields) is not None
    return {"a": a, "b": b, "item": item_id}


def _assert_absent(text):
    assert MARKER not in text and REF not in text


def test_the_writer_sees_the_entry_on_the_journal_page(client, world):
    """The control: the marker is really there for its owner."""
    signed_in(client, world["a"])
    html = client.get("/journal").text
    assert MARKER in html and REF in html
    assert MARKER in client.get(f"/item/{world['item']}").text
    assert MARKER in client.get(f"/api/items/{world['item']}/journal").text


def test_another_member_of_the_household_sees_none_of_it(client, world):
    signed_in(client, world["b"])
    item = world["item"]
    assert "Shared Volume" in client.get(f"/item/{item}").text
    for url in ("/journal", "/journal?kind=quote", f"/item/{item}",
                f"/api/items/{item}/journal", f"/api/items/{item}/journal?part=section"):
        resp = client.get(url)
        assert resp.status_code == 200, url
        _assert_absent(resp.text)


def test_a_collection_share_page_carries_no_entry(client, world, db):
    db.execute("INSERT INTO share_links (token, scope, label) "
               "VALUES ('journal-tok', 'collection', 'Journal Link')")
    db.commit()
    client.cookies.clear()
    resp = client.get("/share/journal-tok")
    assert resp.status_code == 200
    assert "Shared Volume" in resp.text
    _assert_absent(resp.text)


def _v1_gets():
    from app.main import app

    for route in app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/api/v1") and "GET" in (getattr(route, "methods", None) or ()):
            yield path


@pytest.mark.parametrize("who", ["a", "b"])
def test_no_api_v1_route_returns_an_entry_to_a_read_only_token(client, world, db, who):
    paths = sorted(set(_v1_gets()))
    assert len(paths) > 3  # the discovery found the routes (G31)
    created = api_tokens.create(db, world[who]["id"], "journal-census", household_id=1)
    db.execute("COMMIT")
    headers = {"Authorization": f"Bearer {created['token']}"}
    client.cookies.clear()
    reached = 0
    for path in paths:
        url = path
        while "{" in url:
            start = url.index("{")
            url = url[:start] + str(world["item"]) + url[url.index("}") + 1:]
        resp = client.get(url, headers=headers)
        reached += resp.status_code == 200
        _assert_absent(resp.text)
    assert reached > 0  # at least one route answered with data
