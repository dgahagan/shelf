"""Share links that expire and say who made them (Households 4, part 2).

An expired link answers exactly as an unknown token does: same status, same
bytes, same headers, on the page and on the cover route. Create accepts only
the fixed set of durations, computes `expires_at` on SQLite's clock, and
records the creating owner in `created_by`.
"""
import pytest

from tests.conftest import _create_user, _insert_item
from tests.test_features_gate import assert_json_403, off

JPEG = b"\xff\xd8\xff\xe0" + b"\x02" * 3000


# Copied from tests/test_share_links.py, which stays unedited (design contract 2).
def _create_link(admin_client, scope="wishlist", label="Test Link", **extra):
    resp = admin_client.post("/api/share", data={"scope": scope, "label": label, **extra},
                             follow_redirects=False)
    assert resp.status_code == 303
    from app.database import get_db
    with get_db() as db:
        return dict(db.execute(
            "SELECT * FROM share_links ORDER BY id DESC LIMIT 1").fetchone())


def _with_cover(db, item_id, body=JPEG):
    from app.services import covers
    path = covers.store_cover(f"{item_id}.jpg", body)
    covers.set_item_cover(db, item_id, path, touch=False)
    return path


def _snap(client, url, method="GET"):
    r = client.request(method, url)
    return (r.status_code, r.content, r.headers.get("x-robots-tag"),
            r.headers.get("content-type"))


def _set_expiry(db, link_id, modifier):
    db.execute("UPDATE share_links SET expires_at = datetime('now', ?) WHERE id = ?",
               (modifier, link_id))
    db.commit()  # G48: the request opens its own connection


def _count(db):
    return db.execute("SELECT COUNT(*) FROM share_links").fetchone()[0]


def _sign_in(client, user):
    from app.auth import create_token
    client.cookies.set("access_token", create_token(
        user["id"], user["username"], user["role"], user["display_name"]))


class TestExpiredIsUnknown:
    def test_expired_page_is_the_unknown_token_bytes(self, admin_client, db):
        _insert_item(db, title="Wish Book", isbn="9789040000119", owned=0, wishlisted=True)
        db.commit()
        a = _create_link(admin_client, label="Expired")
        b = _create_link(admin_client, label="Tomorrow")
        c = _create_link(admin_client, label="Forever")
        _set_expiry(db, a["id"], "-1 minute")
        _set_expiry(db, b["id"], "+1 day")
        admin_client.cookies.clear()  # G173: every admin request is done
        anon = admin_client

        unknown = _snap(anon, "/share/nope")
        assert unknown[0] == 404
        for url in (f"/share/{a['token']}", f"/share/{a['token']}?page=2",
                    f"/share/{a['token']}?page=abc"):
            assert _snap(anon, url) == unknown, url

        for link in (b, c):
            r = anon.get(f"/share/{link['token']}")
            assert r.status_code == 200
            assert "Wish Book" in r.text

    def test_expired_cover_is_the_unknown_token_bytes(self, admin_client, db):
        item_id = _insert_item(db, title="Wanted", isbn=None, upc="000000009871", owned=0,
                               wishlisted=True)
        _with_cover(db, item_id)
        db.commit()
        a = _create_link(admin_client)
        b = _create_link(admin_client)
        _set_expiry(db, a["id"], "-1 minute")
        _set_expiry(db, b["id"], "+1 day")
        admin_client.cookies.clear()
        anon = admin_client

        for method in ("GET", "HEAD"):
            unknown = _snap(anon, f"/share/nope/cover/{item_id}", method)
            assert unknown[0] == 404
            assert _snap(anon, f"/share/{a['token']}/cover/{item_id}", method) == unknown
            live = anon.request(method, f"/share/{b['token']}/cover/{item_id}")
            assert live.status_code == 200
            assert live.headers["content-type"] == "image/jpeg"
        assert anon.get(f"/share/{b['token']}/cover/{item_id}").content == JPEG

    def test_a_future_expiry_serves(self, admin_client, db):
        link = _create_link(admin_client)
        _set_expiry(db, link["id"], "+1 day")
        admin_client.cookies.clear()
        assert admin_client.get(f"/share/{link['token']}").status_code == 200


class TestCreate:
    @pytest.mark.parametrize("choice,days", [("7", 7), ("30", 30), ("90", 90), ("365", 365)])
    def test_each_duration_is_computed_server_side(self, admin_client, db, choice, days):
        link = _create_link(admin_client, expires_in=choice)
        assert link["expires_at"] is not None
        drift = db.execute(
            "SELECT abs(strftime('%s', ?) - strftime('%s', datetime('now', ?)))",
            (link["expires_at"], f"+{days} days"),
        ).fetchone()[0]
        assert drift <= 60

    def test_never_and_no_field_store_null(self, admin_client):
        assert _create_link(admin_client, expires_in="")["expires_at"] is None
        assert _create_link(admin_client)["expires_at"] is None

    @pytest.mark.parametrize("bad", ["1", "-7", "7 days", "2027-01-01", "abc"])
    def test_an_expiry_outside_the_set_writes_nothing(self, admin_client, db, bad):
        before = _count(db)
        resp = admin_client.post("/api/share", data={"scope": "wishlist", "expires_in": bad},
                                 follow_redirects=False)
        assert _count(db) == before
        assert resp.status_code == 400
        assert resp.json() == {"ok": False, "message": "Invalid share expiry"}

    def test_the_scope_is_checked_first(self, admin_client, db):
        # Both fields invalid: the scope's message proves the scope check runs first.
        before = _count(db)
        resp = admin_client.post("/api/share", data={"scope": "everything", "expires_in": "abc"},
                                 follow_redirects=False)
        assert _count(db) == before
        assert resp.status_code == 400
        assert resp.json() == {"ok": False, "message": "Invalid share scope"}


class TestCreatedBy:
    def test_the_creator_is_recorded_and_its_deletion_keeps_the_link(
        self, admin_client, admin_user, db
    ):
        from app.auth import TOKEN_VERSION_HIGH_WATER
        from app.database import get_db
        from app.services import membership

        mine = _create_link(admin_client, label="Admin's")
        assert mine["created_by"] == admin_user["id"]

        # A second owner of library 1, signed in on the same client.
        other = _create_user("owner2", "password123", "Second Owner", "admin")
        _sign_in(admin_client, other)
        theirs = _create_link(admin_client, label="Owner2's")
        assert theirs["created_by"] == other["id"]
        assert theirs["created_by"] != admin_user["id"]

        # As DELETE /api/users/{id} does it (auth_routes.delete_user, G18), on
        # a get_db() connection so ON DELETE SET NULL fires (G149).
        db.commit()
        with get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            membership.delete_user(conn, other["id"], high_water_key=TOKEN_VERSION_HIGH_WATER)

        admin_client.cookies.clear()
        assert admin_client.get(f"/share/{theirs['token']}").status_code == 200
        row = db.execute("SELECT created_by FROM share_links WHERE id = ?",
                         (theirs["id"],)).fetchone()
        assert row is not None
        assert row["created_by"] is None


class TestRefusalsUnchanged:
    def test_a_viewer_is_refused(self, viewer_client, db):
        before = _count(db)
        resp = viewer_client.post("/api/share", data={"scope": "wishlist", "expires_in": "7"})
        assert resp.status_code == 403
        assert _count(db) == before

    def test_sharing_off_is_refused(self, admin_client, db):
        off("share")
        before = _count(db)
        resp = admin_client.post("/api/share", data={"scope": "wishlist", "expires_in": "7"})
        assert_json_403(resp, "share", "Sharing")
        assert _count(db) == before


def test_the_probe_counts_only_live_links(admin_client, db):
    from app import features

    expired = _create_link(admin_client)
    _create_link(admin_client)
    _create_link(admin_client, expires_in="30")
    _set_expiry(db, expired["id"], "-1 minute")
    assert features._probe_share_links()[0] == 2


# ---------------------------------------------------------------------------
# Settings list: creator and expiry
# ---------------------------------------------------------------------------


def _rows(admin_client, monkeypatch):
    """The Sharing card's rows from /settings, English (G166)."""
    import re
    monkeypatch.setenv("SHELF_I18N", "off")
    html = admin_client.get("/settings").text
    parts = re.split(r'(?=data-testid="share-link-row")', html)[1:]
    return [p.split("data-testid=\"share-create\"")[0] for p in parts]


class TestSettingsList:
    def test_an_expired_row_is_listed_with_a_badge_and_revoke(
        self, admin_client, db, monkeypatch
    ):
        link = _create_link(admin_client, label="Gone")
        _set_expiry(db, link["id"], "-1 day")
        rows = _rows(admin_client, monkeypatch)
        assert len(rows) == 1
        assert 'data-testid="share-link-expired"' in rows[0]
        assert f'action="/api/share/{link["id"]}/delete"' in rows[0]
        assert 'data-testid="share-link-expiry"' not in rows[0]

    def test_a_future_row_shows_its_date_and_a_forever_row_neither(
        self, admin_client, db, monkeypatch
    ):
        soon = _create_link(admin_client, label="Soon")
        _create_link(admin_client, label="Forever")
        _set_expiry(db, soon["id"], "+10 days")
        date = db.execute("SELECT expires_at FROM share_links WHERE id = ?",
                          (soon["id"],)).fetchone()[0][:10]
        rows = _rows(admin_client, monkeypatch)
        by_label = {("Soon" if "Soon" in r else "Forever"): r for r in rows}
        assert f"Expires {date}" in by_label["Soon"]
        assert 'data-testid="share-link-expired"' not in by_label["Soon"]
        for marker in ("share-link-expired", "share-link-expiry"):
            assert f'data-testid="{marker}"' not in by_label["Forever"]

    def test_the_creator_shows_and_a_null_creator_does_not(
        self, admin_client, admin_user, db, monkeypatch
    ):
        mine = _create_link(admin_client, label="Mine")
        orphan = _create_link(admin_client, label="Orphan")
        db.execute("UPDATE share_links SET created_by = NULL WHERE id = ?", (orphan["id"],))
        db.commit()
        rows = _rows(admin_client, monkeypatch)
        by_label = {("Mine" if "Mine" in r else "Orphan"): r for r in rows}
        assert mine["created_by"] == admin_user["id"]
        assert f"by {admin_user['display_name']}" in by_label["Mine"]
        assert 'data-testid="share-link-creator"' in by_label["Mine"]
        assert 'data-testid="share-link-creator"' not in by_label["Orphan"]
