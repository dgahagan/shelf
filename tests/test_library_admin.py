"""A server admin's repairs to a library (issue #292)."""

import json

import pytest

from app import household
from app.database import get_db
from app.services import audiobookshelf, invites
from tests.conftest import _add_member, _insert_item
from tests.test_library_delete import _snapshot


def _new_library(admin_client, name):
    """A library made the way the card makes one: no members, one owner link."""
    body = admin_client.post("/api/libraries", data={"name": name}).json()
    assert body["ok"] is True
    return body["library"]["id"], body["invite"]["token"]


def _peek(token):
    with get_db() as db:
        return invites.peek(db, token)


def _unused(library_id, role="owner"):
    with get_db() as db:
        return db.execute(
            "SELECT COUNT(*) FROM household_invites WHERE household_id = ? "
            "AND role = ? AND used_at IS NULL", (library_id, role)).fetchone()[0]


def _invite_rows():
    with get_db() as db:
        return [tuple(r) for r in db.execute("SELECT * FROM household_invites ORDER BY id")]


class TestOwnerInvite:
    def test_reissue_replaces_the_owner_link(self, admin_client):
        lib, old = _new_library(admin_client, "Lost Link")
        resp = admin_client.post(f"/api/libraries/{lib}/owner-invite")
        body = resp.json()
        assert body["ok"] is True
        assert resp.headers["cache-control"] == "no-store"
        assert body["library"] == {"id": lib, "name": "Lost Link"}
        new = body["invite"]["token"]
        assert len(new) > 20 and new != old
        assert _peek(old) is None  # the old link no longer joins
        granted = _peek(new)
        assert (granted["household_id"], granted["role"]) == (lib, "owner")
        assert _unused(lib) == 1

    def test_reissuing_twice_leaves_one_owner_link(self, admin_client):
        lib, _ = _new_library(admin_client, "Twice")
        first = admin_client.post(f"/api/libraries/{lib}/owner-invite").json()["invite"]["token"]
        second = admin_client.post(f"/api/libraries/{lib}/owner-invite").json()["invite"]["token"]
        assert _unused(lib) == 1
        assert _peek(first) is None and _peek(second)["role"] == "owner"

    def test_other_roles_and_other_libraries_survive(self, admin_client):
        lib, _ = _new_library(admin_client, "Target")
        other, other_owner = _new_library(admin_client, "Bystander")
        with get_db() as db:
            member = invites.create(db, lib, "member")
        admin_client.post(f"/api/libraries/{lib}/owner-invite")
        assert _peek(member["token"])["role"] == "member"
        assert _peek(other_owner) == {"household_id": other, "household_name": "Bystander",
                                      "role": "owner"}
        assert _unused(other) == 1

    def test_a_library_with_an_owner_is_refused_and_nothing_changes(self, admin_client):
        with get_db() as db:
            invites.create(db, 1, "owner")
            invites.create(db, 1, "member")
        before = _invite_rows()
        assert len(before) == 2
        resp = admin_client.post("/api/libraries/1/owner-invite")
        assert resp.status_code == 200
        assert resp.json() == {"ok": False, "message": (
            "This library has an owner. Its owners invite people from the library's own settings.")}
        assert _invite_rows() == before

    def test_an_unknown_library_is_404(self, admin_client):
        assert admin_client.post("/api/libraries/999999/owner-invite").status_code == 404

    def test_a_non_admin_owner_is_refused(self, owner_only_client):
        assert owner_only_client.post("/api/libraries/1/owner-invite").status_code == 403

    def test_anonymous_is_sent_to_login(self, client, admin_user):
        resp = client.post("/api/libraries/1/owner-invite", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login"

    def test_the_token_is_not_logged(self, admin_client, caplog):
        lib, _ = _new_library(admin_client, "Quiet")
        caplog.set_level("DEBUG")
        token = admin_client.post(f"/api/libraries/{lib}/owner-invite").json()["invite"]["token"]
        assert token not in caplog.text
        assert f"Library {lib} owner invite reissued" in caplog.text

    def test_a_failed_new_invite_keeps_the_old_one(self, admin_client, monkeypatch):
        """G118: the revoke and the new link commit together or not at all."""
        lib, old = _new_library(admin_client, "Atomic")
        before = _invite_rows()

        def boom(*a, **k):
            raise RuntimeError("invite insert failed")
        monkeypatch.setattr(invites, "create", boom)
        with pytest.raises(RuntimeError):
            admin_client.post(f"/api/libraries/{lib}/owner-invite")
        assert _peek(old)["household_id"] == lib
        assert _invite_rows() == before

    def test_a_full_invite_cap_is_refused_and_keeps_every_invite(self, admin_client):
        """diff-review codex-M1: 25 pending viewer invites and no owner link.
        The cap refuses the new owner link; the route answers a refusal, not a
        500, and the revoke rolls back with it."""
        lib, old = _new_library(admin_client, "Crowded")
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            invites.revoke_role(db, lib, "owner")
            for _ in range(invites.MAX_UNUSED):
                invites.create(db, lib, "viewer")
        before = _invite_rows()
        r = admin_client.post(f"/api/libraries/{lib}/owner-invite")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert str(invites.MAX_UNUSED) in body["message"]
        assert _invite_rows() == before
        assert _unused(lib, "viewer") == invites.MAX_UNUSED


# --- delete (T3) ------------------------------------------------------------------

def _seed_background_rows(lib):
    """What a background job leaves in a library no one has joined yet, plus a
    control row in library 1 that every test checks survives."""
    with household.household_scope(None), get_db() as db:
        for hid in (lib, 1):
            db.execute("INSERT INTO valuation_history (total_value, priced_count, household_id) "
                       "VALUES (12.5, 1, ?)", (hid,))
            db.execute("INSERT INTO scan_log (result, household_id) VALUES ('added', ?)", (hid,))


def _rows_of(table, hid):
    with get_db() as db:
        return [tuple(r) for r in db.execute(
            f"SELECT * FROM {table} WHERE household_id = ? ORDER BY id", (hid,))]


def _listed(admin_client):
    return [lib["id"] for lib in admin_client.get("/api/libraries").json()]


class TestDelete:
    @pytest.fixture
    def doomed(self, admin_client):
        lib, _ = _new_library(admin_client, "Doomed")
        _seed_background_rows(lib)
        return lib

    def _refused(self, admin_client, lib, message):
        before = _snapshot()
        resp = admin_client.post(f"/api/libraries/{lib}/delete")
        assert resp.status_code == 200
        assert resp.json() == {"ok": False, "message": message}
        assert _snapshot() == before
        assert lib in _listed(admin_client)

    def test_an_empty_library_is_deleted_with_its_rows(self, admin_client, doomed, caplog):
        lib = doomed
        assert _rows_of("valuation_history", lib) and _rows_of("scan_log", lib)
        ones = {t: _rows_of(t, 1) for t in ("valuation_history", "scan_log")}
        assert all(ones.values())
        caplog.set_level("INFO")
        resp = admin_client.post(f"/api/libraries/{lib}/delete")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True}
        assert lib not in _listed(admin_client)
        assert 1 in _listed(admin_client)
        assert _rows_of("valuation_history", lib) == [] and _rows_of("scan_log", lib) == []
        assert _unused(lib) == 0  # its owner link went with it (cascade)
        assert {t: _rows_of(t, 1) for t in ones} == ones
        assert f"Library {lib} deleted by user" in caplog.text

    def test_library_one_is_refused(self, admin_client, doomed):
        self._refused(admin_client, 1, (
            "The first library cannot be deleted. "
            "Shelf keeps it as the default home for new data."))

    def test_a_library_with_a_member_is_refused(self, admin_client, admin_user, doomed):
        with household.household_scope(None), get_db() as db:
            _add_member(db, admin_user["id"], household_id=doomed, role="viewer")
        self._refused(admin_client, doomed,
                      "Doomed has members. Only a library with no members can be deleted.")

    def test_a_library_with_a_live_item_is_refused(self, admin_client, doomed):
        with household.household_scope(None), get_db() as db:
            _insert_item(db, title="Kept", household_id=doomed)
        self._refused(admin_client, doomed, (
            "Doomed holds items, counting its Trash. "
            "Only a library with no items can be deleted."))

    def test_a_library_whose_only_item_is_in_trash_is_refused(self, admin_client, doomed):
        with household.household_scope(None), get_db() as db:
            _insert_item(db, title="Binned", household_id=doomed,
                         deleted_at="2026-12-01 00:00:00")
        self._refused(admin_client, doomed, (
            "Doomed holds items, counting its Trash. "
            "Only a library with no items can be deleted."))

    def test_an_unknown_library_is_404(self, admin_client):
        assert admin_client.post("/api/libraries/999999/delete").status_code == 404

    def test_a_non_admin_owner_is_refused(self, owner_only_client):
        assert owner_only_client.post("/api/libraries/1/delete").status_code == 403

    def test_anonymous_is_sent_to_login(self, client, admin_user):
        resp = client.post("/api/libraries/1/delete", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login"

    def test_an_abs_mapping_to_the_deleted_library_reads_as_unmapped(self, admin_client, doomed):
        with get_db() as db:
            db.execute("INSERT INTO settings (key, value) VALUES (?, ?)",
                       ("abs_library_households", json.dumps({"lib_x": doomed})))

        def target():
            with get_db() as db:
                stored = audiobookshelf.read_library_settings(db)
                return stored, audiobookshelf.library_targets(
                    ["lib_x"], stored.mapping, household.all_household_ids(db))["lib_x"]
        assert target()[1] == doomed
        assert admin_client.post(f"/api/libraries/{doomed}/delete").json() == {"ok": True}
        stored, after = target()
        assert (stored.mapping, stored.dropped) == ({"lib_x": doomed}, 0)  # still loads
        assert after is None
