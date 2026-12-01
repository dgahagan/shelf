"""Libraries a server admin creates (Households 2a, T11; design §3)."""

import pytest

from app.database import get_db
from app.services import invites


def _count(sql, *args):
    with get_db() as db:
        return db.execute(sql, args).fetchone()[0]


class TestCreate:
    def test_creates_one_household_and_one_unused_owner_invite(self, admin_client):
        before = _count("SELECT COUNT(*) FROM households")
        resp = admin_client.post("/api/libraries", data={"name": "  Lake House  "})
        body = resp.json()
        assert body["ok"] is True
        assert body["library"]["name"] == "Lake House"
        assert resp.headers["cache-control"] == "no-store"
        assert _count("SELECT COUNT(*) FROM households") == before + 1
        lib = body["library"]["id"]
        assert _count("SELECT COUNT(*) FROM household_invites WHERE household_id = ? "
                      "AND role = 'owner' AND used_at IS NULL", lib) == 1
        assert _count("SELECT COUNT(*) FROM household_members WHERE household_id = ?", lib) == 0
        assert len(body["invite"]["token"]) > 20

    @pytest.mark.parametrize("name", ["", "   ", "x" * 101])
    def test_bad_name_makes_nothing(self, admin_client, name):
        before = _count("SELECT COUNT(*) FROM households")
        body = admin_client.post("/api/libraries", data={"name": name}).json()
        assert body["ok"] is False
        assert _count("SELECT COUNT(*) FROM households") == before

    def test_a_failed_invite_leaves_no_household(self, admin_client, monkeypatch):
        def boom(*a, **k):
            raise RuntimeError("invite insert failed")
        monkeypatch.setattr(invites, "create", boom)
        before = _count("SELECT COUNT(*) FROM households")
        with pytest.raises(RuntimeError):
            admin_client.post("/api/libraries", data={"name": "Ghost"})
        assert _count("SELECT COUNT(*) FROM households") == before
        assert _count("SELECT COUNT(*) FROM households WHERE name = 'Ghost'") == 0

    def test_the_token_is_not_logged(self, admin_client, caplog):
        caplog.set_level("DEBUG")
        token = admin_client.post("/api/libraries", data={"name": "Quiet"}).json()["invite"]["token"]
        assert token not in caplog.text


class TestList:
    def test_counts(self, admin_client):
        rows = admin_client.get("/api/libraries").json()
        first = next(r for r in rows if r["id"] == 1)
        assert first["members"] >= 1 and first["owners"] >= 1

    def test_a_new_library_has_no_members(self, admin_client):
        lib = admin_client.post("/api/libraries", data={"name": "Empty"}).json()["library"]["id"]
        row = next(r for r in admin_client.get("/api/libraries").json() if r["id"] == lib)
        assert (row["members"], row["owners"]) == (0, 0)


class TestGate:
    def test_owner_only_is_refused(self, owner_only_client):
        assert owner_only_client.get("/api/libraries").status_code == 403
        assert owner_only_client.post("/api/libraries", data={"name": "Nope"}).status_code == 403

    def test_server_admin_viewer_creates_and_is_not_a_member(self, server_admin_viewer_client, server_admin_viewer):
        body = server_admin_viewer_client.post("/api/libraries", data={"name": "Theirs"}).json()
        assert body["ok"] is True
        assert _count("SELECT COUNT(*) FROM household_members WHERE household_id = ? AND user_id = ?",
                      body["library"]["id"], server_admin_viewer["id"]) == 0


class TestOwnerInvite:
    def test_the_invite_makes_the_signer_the_owner(self, admin_client, client):
        token = admin_client.post("/api/libraries", data={"name": "Cabin"}).json()["invite"]["token"]
        lib = next(r["id"] for r in admin_client.get("/api/libraries").json() if r["name"] == "Cabin")
        client.cookies.clear()
        resp = client.post(f"/join/{token}", data={
            "username": "cabinowner", "display_name": "Cabin", "password": "password123",
            "password_confirm": "password123",
        }, follow_redirects=False)
        assert resp.status_code == 303
        assert _count("SELECT COUNT(*) FROM household_members WHERE household_id = ? AND role = 'owner'", lib) == 1
