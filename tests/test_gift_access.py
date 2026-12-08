"""The gift-ideas flag in membership and the session (gift wishlists, T4).

`household_members.can_see_wishlist` counts only for a viewer (decision 9):
the service reads and writes it that way, `set_role` clears it on a change
away from viewer, and `resolve_memberships` carries it on every request, so a
change takes effect on the next one with no new sign-in (G120).

Service calls run on a `get_db()` connection under `BEGIN IMMEDIATE` (G18).
Seeds commit before any request (G48), and each seed for library 2 names it
(G200).
"""

import json

import pytest

import app.auth as auth_mod
from app import household
from app.auth import resolve_memberships
from app.database import get_db
from app.services import membership
from tests.conftest import _add_member, _create_user, _insert_item, signed_in


def _tx(fn, *args, **kwargs):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        return fn(db, *args, **kwargs)


def _flag(user_id, household_id=1):
    with get_db() as db:
        row = db.execute(
            "SELECT can_see_wishlist FROM household_members WHERE household_id = ? AND user_id = ?",
            (household_id, user_id),
        ).fetchone()
    return row[0] if row else None


def _force_flag(user_id, household_id=1, value=1):
    """Write the raw column, bypassing the service's viewer-only check."""
    with household.household_scope(None), get_db() as db:
        db.execute(
            "UPDATE household_members SET can_see_wishlist = ? WHERE household_id = ? AND user_id = ?",
            (value, household_id, user_id),
        )
        db.commit()


def _resolved(user_id, wanted=None):
    with get_db() as db:
        return resolve_memberships(db, user_id, wanted)


@pytest.fixture
def owner():
    return _create_user("own1", "password123", "Owner One", "admin")


@pytest.fixture
def member():
    return _create_user("mem1", "password123", "Member One", "editor")


@pytest.fixture
def viewer():
    return _create_user("view1", "password123", "Viewer One", "viewer")


@pytest.fixture
def library2():
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        db.commit()
    return 2


# --- set_wishlist_access -----------------------------------------------------

def test_set_wishlist_access_sets_and_clears_a_viewers_flag(owner, viewer):
    assert _flag(viewer["id"]) == 0
    _tx(membership.set_wishlist_access, 1, viewer["id"], True)
    assert _flag(viewer["id"]) == 1
    with get_db() as db:
        assert membership.can_see_wishlist(db, 1, viewer["id"]) is True
    _tx(membership.set_wishlist_access, 1, viewer["id"], False)
    assert _flag(viewer["id"]) == 0
    with get_db() as db:
        assert membership.can_see_wishlist(db, 1, viewer["id"]) is False


@pytest.mark.parametrize("who", ["owner", "member"])
def test_set_wishlist_access_refuses_a_non_viewer_and_writes_nothing(request, owner, member, who):
    target = request.getfixturevalue(who)
    with pytest.raises(membership.NotAViewer):
        _tx(membership.set_wishlist_access, 1, target["id"], True)
    assert _flag(target["id"]) == 0


def test_set_wishlist_access_refuses_a_non_member(owner, viewer, library2):
    with pytest.raises(membership.NotAMember):
        _tx(membership.set_wishlist_access, library2, viewer["id"], True)
    assert _flag(viewer["id"], library2) is None


def test_set_wishlist_access_needs_the_callers_transaction(viewer):
    with get_db() as db:
        with pytest.raises(RuntimeError, match="BEGIN IMMEDIATE"):
            membership.set_wishlist_access(db, 1, viewer["id"], True)


def test_can_see_wishlist_is_false_for_a_flagged_non_viewer(owner, member):
    _force_flag(member["id"])
    with get_db() as db:
        assert membership.can_see_wishlist(db, 1, member["id"]) is False
        rows = {r["id"]: r for r in membership.members(db, 1)}
    assert rows[member["id"]]["can_see_wishlist"] is False


def test_members_carries_a_viewers_flag(owner, viewer):
    _tx(membership.set_wishlist_access, 1, viewer["id"], True)
    with get_db() as db:
        rows = {r["id"]: r for r in membership.members(db, 1)}
    assert rows[viewer["id"]]["can_see_wishlist"] is True
    assert rows[owner["id"]]["can_see_wishlist"] is False


# --- set_role ----------------------------------------------------------------

def test_set_role_away_from_viewer_clears_the_flag(owner, viewer):
    _tx(membership.set_wishlist_access, 1, viewer["id"], True)
    _tx(membership.set_role, 1, viewer["id"], "member")
    assert _flag(viewer["id"]) == 0
    # Made a viewer again, they do not silently regain it.
    _tx(membership.set_role, 1, viewer["id"], "viewer")
    assert _flag(viewer["id"]) == 0


def test_set_role_to_viewer_leaves_the_flag_off(owner, member):
    _tx(membership.set_role, 1, member["id"], "viewer")
    assert _flag(member["id"]) == 0


def test_set_role_viewer_to_viewer_keeps_the_flag(owner, viewer):
    _tx(membership.set_wishlist_access, 1, viewer["id"], True)
    _tx(membership.set_role, 1, viewer["id"], "viewer")
    assert _flag(viewer["id"]) == 1


# --- revoke keeps claims -----------------------------------------------------

def test_revoke_keeps_the_viewers_claims(owner, viewer):
    _tx(membership.set_wishlist_access, 1, viewer["id"], True)
    with household.household_scope(None), get_db() as db:
        item = _insert_item(db, title="Wanted", isbn="9780000000201", household_id=1)
        db.execute(
            "INSERT INTO wishlist_claims (household_id, item_id, claimed_by) VALUES (1, ?, ?)",
            (item, viewer["id"]),
        )
        db.commit()

    def _claims():
        with household.household_scope(None), get_db() as db:
            return db.execute(
                "SELECT COUNT(*) FROM wishlist_claims WHERE claimed_by = ?", (viewer["id"],)
            ).fetchone()[0]

    assert _claims() == 1
    _tx(membership.set_wishlist_access, 1, viewer["id"], False)
    assert _flag(viewer["id"]) == 0
    assert _claims() == 1


# --- resolve_memberships -----------------------------------------------------

def test_a_flagged_viewer_resolves_with_the_flag(owner, viewer, library2):
    _tx(membership.set_wishlist_access, 1, viewer["id"], True)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _add_member(db, viewer["id"], household_id=library2, role="owner")
    got = _resolved(viewer["id"], 1)
    assert got["household_id"] == 1
    assert got["can_see_wishlist"] is True
    entries = {h["id"]: h for h in got["households"]}
    assert entries[1]["can_see_wishlist"] is True
    assert entries[library2]["can_see_wishlist"] is False

    # Active in the library they own: the top-level flag is that library's.
    other = _resolved(viewer["id"], library2)
    assert other["household_id"] == library2
    assert other["can_see_wishlist"] is False
    assert {h["id"]: h for h in other["households"]}[1]["can_see_wishlist"] is True


def test_a_forced_member_flag_resolves_false(owner, member):
    _force_flag(member["id"])
    got = _resolved(member["id"], 1)
    assert got["can_see_wishlist"] is False
    assert got["households"][0]["can_see_wishlist"] is False


def test_no_membership_resolves_false():
    user = _create_user("lonely", "password123", "Lonely", "viewer")
    with get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (user["id"],))
    assert _resolved(user["id"])["can_see_wishlist"] is False


# --- the next request --------------------------------------------------------

def test_the_flag_changes_on_the_next_request(client, monkeypatch, owner, viewer):
    """The session resolves from the membership row on every request (G120),
    so granting and revoking take effect with no new sign-in."""
    seen = []
    real_identify = auth_mod.identify

    def _spy(request):
        identity = real_identify(request)
        seen.append(identity.user)
        return identity

    # AuthMiddleware calls identify through the module attribute (G37).
    monkeypatch.setattr(auth_mod, "identify", _spy)
    signed_in(client, viewer)

    def _flag_on_request():
        seen.clear()
        client.get("/")
        users = [u for u in seen if u]
        assert users, "the request resolved no signed-in user"
        assert users[-1]["id"] == viewer["id"]
        return users[-1]["can_see_wishlist"]

    assert _flag_on_request() is False
    _tx(membership.set_wishlist_access, 1, viewer["id"], True)
    assert _flag_on_request() is True
    _tx(membership.set_wishlist_access, 1, viewer["id"], False)
    assert _flag_on_request() is False


# --- the Sharing checkbox and its route (T8) -----------------------------------

HX = {"HX-Request": "true"}


def _wishlist_post(client, user_id, on=True):
    data = {"on": "1"} if on else {}
    return client.post(f"/api/library/members/{user_id}/wishlist", data=data, headers=HX)


def _box(html, user_id):
    """The opening tag of one row's gift-ideas checkbox, or None."""
    import re
    m = re.search(rf'<input[^>]*id="gifts-{user_id}"[^>]*>', html, re.S)
    return m.group(0) if m else None


def _toast_type(resp):
    import json
    return json.loads(resp.headers["HX-Trigger"])["showToast"]["type"]


@pytest.fixture
def english(monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "off")


def test_the_owner_ticks_and_unticks_a_viewer(client, english, owner, viewer):
    signed_in(client, owner)
    resp = _wishlist_post(client, viewer["id"])
    assert resp.status_code == 200
    assert _flag(viewer["id"]) == 1
    box = _box(resp.text, viewer["id"])
    assert box and " checked" in box
    assert f'hx-post="/api/library/members/{viewer["id"]}/wishlist"' in box
    assert 'hx-target="#sharing-members"' in box and 'hx-swap="innerHTML"' in box  # G54
    assert "Can see gift ideas" in resp.text
    assert "You never see their claims." in resp.text

    # An unticked box posts no `on`: the route reads that as off.
    resp = _wishlist_post(client, viewer["id"], on=False)
    assert resp.status_code == 200
    assert _flag(viewer["id"]) == 0
    box = _box(resp.text, viewer["id"])
    assert box and " checked" not in box


def test_the_box_renders_on_viewer_rows_only(client, english, owner, member, viewer):
    html = signed_in(client, owner).get("/library/sharing").text
    assert _box(html, viewer["id"]) is not None
    assert _box(html, owner["id"]) is None
    assert _box(html, member["id"]) is None
    assert html.count('data-testid="sharing-gifts"') == 1


@pytest.mark.parametrize("who", ["owner", "member"])
def test_a_post_naming_a_non_viewer_is_refused_inline(request, client, english, owner, member, who):
    target = request.getfixturevalue(who)
    signed_in(client, owner)
    resp = _wishlist_post(client, target["id"])
    assert resp.status_code == 200
    assert 'data-testid="sharing-error"' in resp.text
    assert "Only a viewer can see gift ideas." in resp.text
    assert _flag(target["id"]) == 0


@pytest.mark.parametrize("who", ["member", "viewer"])
def test_a_non_owner_gets_the_role_refusal(request, client, owner, member, viewer, who):
    signed_in(client, request.getfixturevalue(who))
    resp = _wishlist_post(client, viewer["id"])
    assert resp.status_code == 403
    assert _flag(viewer["id"]) == 0


def test_another_librarys_viewer_answers_as_a_missing_one(client, owner, library2):
    stranger = _create_user("stranger", "password123", "Stranger", "viewer")
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (stranger["id"],))
        _add_member(db, stranger["id"], household_id=library2, role="viewer")
    signed_in(client, owner)
    theirs = _wishlist_post(client, stranger["id"])
    mine = _wishlist_post(client, 999999)
    assert theirs.status_code == mine.status_code == 404
    assert theirs.headers["HX-Trigger"] == mine.headers["HX-Trigger"]
    assert _toast_type(theirs) == "error"
    assert _flag(stranger["id"], library2) == 0


@pytest.mark.parametrize("path", ["wishlist", "role"])
def test_an_id_past_sqlite_integer_answers_as_a_missing_member(client, owner, path):
    """codex-R14: binding 2**63 raises OverflowError (a 500) unless the route
    refuses it first. `RowId` refuses it, and the handler in `app/main.py`
    answers the generic "Not found" toast."""
    signed_in(client, owner)
    data = {"on": "1"} if path == "wishlist" else {"role": "viewer"}
    huge = client.post(f"/api/library/members/{2 ** 63}/{path}", data=data, headers=HX)
    assert huge.status_code == 404
    assert huge.headers["HX-Trigger"] == json.dumps(
        {"showToast": {"message": "Not found", "type": "error"}})


def test_with_gifts_off_the_box_is_gone_and_the_post_is_refused(client, english, owner, viewer):
    from app.features import set_feature_enabled
    with get_db() as db:
        set_feature_enabled(db, "gifts", False)
    signed_in(client, owner)
    html = client.get("/library/sharing").text
    assert _box(html, viewer["id"]) is None
    resp = _wishlist_post(client, viewer["id"])
    assert resp.status_code == 403
    assert _toast_type(resp) == "error"
    assert _flag(viewer["id"]) == 0


def test_revoking_a_viewer_hides_the_page_and_keeps_their_claim(client, english, owner, viewer):
    """End to end in units: revoke → A's next request has no page and no nav
    tab; B still sees A's claim; re-granting restores *Claimed by you*."""
    bea = _create_user("view2", "password123", "Bea Viewer", "viewer")
    with get_db() as db:
        item = _insert_item(db, title="Wanted", isbn="9780000000401", owned=0, wishlisted=True)
        db.commit()
    signed_in(client, owner)
    assert _wishlist_post(client, viewer["id"]).status_code == 200
    assert _wishlist_post(client, bea["id"]).status_code == 200

    signed_in(client, viewer)
    assert client.post(f"/api/gifts/{item}/claim", headers=HX).status_code == 200
    assert "Claimed by you" in client.get("/gifts").text

    signed_in(client, owner)
    assert _wishlist_post(client, viewer["id"], on=False).status_code == 200

    signed_in(client, viewer)
    assert client.get("/gifts").status_code == 404
    assert 'data-nav-tab="gifts"' not in client.get("/browse").text

    signed_in(client, bea)
    assert "Claimed by Viewer One" in client.get("/gifts").text

    signed_in(client, owner)
    assert _wishlist_post(client, viewer["id"]).status_code == 200
    signed_in(client, viewer)
    assert "Claimed by you" in client.get("/gifts").text
    assert 'data-nav-tab="gifts"' in client.get("/browse").text


def test_the_role_select_clears_a_flagged_viewers_flag(client, english, owner, viewer):
    signed_in(client, owner)
    assert _wishlist_post(client, viewer["id"]).status_code == 200
    resp = client.post(f"/api/library/members/{viewer['id']}/role", data={"role": "member"}, headers=HX)
    assert resp.status_code == 200
    assert _flag(viewer["id"]) == 0
    assert _box(resp.text, viewer["id"]) is None
    resp = client.post(f"/api/library/members/{viewer['id']}/role", data={"role": "viewer"}, headers=HX)
    box = _box(resp.text, viewer["id"])
    assert box and " checked" not in box
