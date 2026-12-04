"""The visibility rule on the reads that bypass the views (row 14d, impl plan T3).

`/covers/{name}`, the share page and its covers, and the Komga and RomM
item actions read `items` without `items_live`, or (the share routes) read it
with no user in scope. Each one now refuses a `private` item to a connection
that may not see it: the cover lookup and `records_for_item` take
`household.visible_sql`, and the share routes open their connection inside
`household.public_scope()`. Plus two viewer-reachable paths that were
already guarded and are pinned here: the viewer reading-status write, and the
series check, which must not store a viewer's partial count (triage
gemini-R1).

One `TestClient` (G173): every user is created first, and each test switches
identity with `signed_in`, never by holding two clients.
"""

from unittest.mock import AsyncMock, patch

import pytest

from app.routers import share
from app.services import covers, komga_sync, romm_sync
from tests.conftest import _create_user, _insert_item, signed_in

JPEG = b"\xff\xd8\xff\xe0" + b"\x01" * 3000


@pytest.fixture
def people(client):
    return {
        "owner": _create_user("owner", "password123", "Owner", "admin"),
        "member": _create_user("member", "password123", "Member", "editor"),
        "viewer": _create_user("viewer", "password123", "Viewer", "viewer"),
    }


def _with_cover(db, item_id):
    path = covers.store_cover(f"{item_id}.jpg", JPEG)
    covers.set_item_cover(db, item_id, path, touch=False)


@pytest.fixture
def pair(people, db):
    """One `household` and one `private` owned book, each with a cover."""
    shown = _insert_item(db, title="Shown Volume", isbn="9780000000101", owned=1)
    hidden = _insert_item(db, title="Hidden Volume", isbn="9780000000202", owned=1,
                          visibility="private")
    _with_cover(db, shown)
    _with_cover(db, hidden)
    db.commit()  # G48
    return {"shown": shown, "hidden": hidden}


# --- /covers/{name} ----------------------------------------------------------


class TestCoverFiles:
    @pytest.mark.parametrize("method", ["GET", "HEAD"])
    @pytest.mark.parametrize("who", ["owner", "member"])
    def test_a_member_or_owner_gets_the_private_cover(self, client, people, pair, who, method):
        signed_in(client, people[who])
        assert client.request(method, f"/covers/{pair['hidden']}.jpg").status_code == 200

    @pytest.mark.parametrize("method", ["GET", "HEAD"])
    def test_a_viewer_gets_404_for_the_private_cover(self, client, people, pair, method):
        signed_in(client, people["viewer"])
        resp = client.request(method, f"/covers/{pair['hidden']}.jpg")
        assert resp.status_code == 404
        # The same answer as a cover that is no item's here.
        miss = client.request(method, "/covers/999999.jpg")
        assert (resp.status_code, resp.content) == (miss.status_code, miss.content)

    @pytest.mark.parametrize("method", ["GET", "HEAD"])
    def test_a_viewer_still_gets_the_visible_cover(self, client, people, pair, method):
        signed_in(client, people["viewer"])
        assert client.request(method, f"/covers/{pair['shown']}.jpg").status_code == 200


# --- /share/{token} and its covers ------------------------------------------


def _link(client, people):
    signed_in(client, people["owner"])
    resp = client.post("/api/share", data={"scope": "collection", "label": "L"},
                       follow_redirects=False)
    assert resp.status_code == 303
    from app.database import get_db
    with get_db() as db:
        return db.execute("SELECT token FROM share_links ORDER BY id DESC LIMIT 1").fetchone()[0]


def _anon(client):
    client.cookies.clear()
    return client


class TestSharePage:
    def test_the_page_omits_the_private_item(self, client, people, pair):
        token = _link(client, people)
        page = _anon(client).get(f"/share/{token}")
        assert page.status_code == 200
        assert "Shown Volume" in page.text
        assert "Hidden Volume" not in page.text

    def test_no_page_of_the_list_shows_it(self, client, people, pair, db, monkeypatch):
        for n in range(3):
            _insert_item(db, title=f"Filler {n}", isbn=f"978000000{n}303", owned=1)
        db.commit()
        monkeypatch.setattr(share, "SHARE_PAGE_SIZE", 1)
        token = _link(client, people)
        anon = _anon(client)
        seen = []
        for n in range(1, 7):
            text = anon.get(f"/share/{token}?page={n}").text
            assert "Hidden Volume" not in text
            seen.append(text)
        # Four visible items, one per page: the private one is not counted
        # either, so the list has four pages and not five.
        assert "Shown Volume" in "".join(seen)
        assert seen[4] == seen[3]  # page 5 clamps to the last page, page 4

    def test_an_owner_signed_in_on_the_same_browser_still_reads_the_public_page(
        self, client, people, pair
    ):
        token = _link(client, people)  # the owner's session stays on the client
        page = client.get(f"/share/{token}")
        assert page.status_code == 200
        assert "Shown Volume" in page.text
        assert "Hidden Volume" not in page.text

    @pytest.mark.parametrize("method", ["GET", "HEAD"])
    def test_the_private_items_share_cover_is_404(self, client, people, pair, method):
        token = _link(client, people)
        anon = _anon(client)
        hidden = anon.request(method, f"/share/{token}/cover/{pair['hidden']}")
        miss = anon.request(method, f"/share/{token}/cover/999999")
        assert hidden.status_code == 404
        assert hidden.content == miss.content
        assert anon.request(method, f"/share/{token}/cover/{pair['shown']}").status_code == 200

    def test_an_owner_signed_in_still_gets_404_for_the_private_share_cover(
        self, client, people, pair
    ):
        token = _link(client, people)
        assert client.get(f"/share/{token}/cover/{pair['hidden']}").status_code == 404


# --- Komga and RomM item actions ---------------------------------------------


@pytest.fixture
def remote(people, db):
    """A private and a visible item, each with a Komga and a RomM holding."""
    komga_sync.save_configuration(url="http://komga:25600", public_url="https://komga.example")
    romm_sync.save_configuration(url="http://romm:8080", public_url="https://romm.example",
                                 token="rmm_secret")
    ids = {}
    for key, vis in (("shown", "household"), ("hidden", "private")):
        item_id = _insert_item(db, title=f"{key} remote", isbn=None, upc=None,
                               media_type="comic", visibility=vis)
        db.execute(
            "INSERT INTO komga_records (komga_id, item_id, library_id, kind) "
            "VALUES (?, ?, 'lib', 'comic')", (f"k-{key}", item_id),
        )
        db.execute(
            "INSERT INTO romm_records (romm_id, item_id, platform_id) VALUES (?, ?, '1')",
            (f"r-{key}", item_id),
        )
        ids[key] = item_id
    db.commit()
    return ids


class TestRemoteActions:
    @pytest.mark.parametrize("service", ["komga", "romm"])
    def test_a_viewer_gets_the_missing_items_answer(self, client, people, remote, service):
        signed_in(client, people["viewer"])
        hidden = client.get(f"/api/{service}/items/{remote['hidden']}/action")
        miss = client.get(f"/api/{service}/items/999999/action")
        assert hidden.status_code == miss.status_code == 200
        assert hidden.json() == miss.json() == {"ok": False, "url": None}
        assert client.get(f"/api/{service}/items/{remote['shown']}/action").json()["ok"] is True

    @pytest.mark.parametrize("service", ["komga", "romm"])
    def test_an_owner_still_resolves_the_private_holding(self, client, people, remote, service):
        signed_in(client, people["owner"])
        assert client.get(f"/api/{service}/items/{remote['hidden']}/action").json()["ok"] is True

    def test_a_viewers_romm_open_degrades_as_for_a_missing_item(self, client, people, remote):
        signed_in(client, people["viewer"])
        hidden = client.get(f"/api/romm/items/{remote['hidden']}/open", follow_redirects=False)
        miss = client.get("/api/romm/items/999999/open", follow_redirects=False)
        assert hidden.status_code == miss.status_code == 303
        assert hidden.headers["location"] == f"/item/{remote['hidden']}"
        shown = client.get(f"/api/romm/items/{remote['shown']}/open", follow_redirects=False)
        assert shown.status_code == 302


# --- already-guarded viewer paths ---------------------------------------------


def test_a_viewers_reading_status_on_a_private_item_is_404_and_writes_nothing(
    client, people, pair, db
):
    signed_in(client, people["viewer"])
    resp = client.post(f"/api/items/{pair['hidden']}/reading-status", data={"status": "reading"})
    assert resp.status_code == 404
    assert db.execute(
        "SELECT COUNT(*) FROM user_item_state WHERE item_id = ?", (pair["hidden"],)
    ).fetchone()[0] == 0
    assert db.execute(
        "SELECT COUNT(*) FROM reading_log WHERE item_id = ?", (pair["hidden"],)
    ).fetchone()[0] == 0


class TestSeriesCheck:
    """Triage gemini-R1: `series_meta` is a library fact; a viewer's check
    answers from what the viewer sees and stores nothing."""

    _HC = [
        {"hardcover_book_id": 501, "title": "Saga One", "authors": "A", "cover_url": None,
         "year": 2001, "series_position": 1},
        {"hardcover_book_id": 502, "title": "Saga Two", "authors": "A", "cover_url": None,
         "year": 2002, "series_position": 2},
    ]

    def _check(self, client):
        with patch("app.services.hardcover.get_series_books",
                   new=AsyncMock(return_value=self._HC)):
            return client.get("/api/series/check", params={"name": "Saga"}).json()

    def _stored(self, db):
        return db.execute(
            "SELECT hc_total, hc_missing FROM series_meta WHERE name = 'Saga'"
        ).fetchone()

    def test_a_viewers_check_does_not_overwrite_the_owners_result(self, client, people, db):
        _insert_item(db, title="Saga One", isbn="9780000000501", owned=1,
                     series_name="Saga", series_position=1, hardcover_book_id=501)
        _insert_item(db, title="Saga Two", isbn="9780000000502", owned=1,
                     series_name="Saga", series_position=2, hardcover_book_id=502,
                     visibility="private")
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.commit()

        signed_in(client, people["owner"])
        assert self._check(client)["missing"] == 0
        assert tuple(self._stored(db)) == (2, 0)

        signed_in(client, people["viewer"])
        data = self._check(client)
        assert data["ok"] is True
        assert data["missing"] == 1  # the viewer's answer leaves the private volume out
        assert tuple(self._stored(db)) == (2, 0)  # and the library's stored fact is unchanged
