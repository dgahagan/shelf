"""The Readers card and its routes (managed readers, design §2, §4, §5; impl plan T9).

Six writes under `/api/library/readers`, each `require_role("editor")` plus the
guardian rule `app/services/guardians.py` re-checks under the write lock. Each
refusal is pinned by its visible channel (G145): a refusal the person can
correct is a 200 carrying the card with an inline error; a reader that is not
in this library is a 404 with an `HX-Trigger` toast, and it is answered before
any other field is judged (triage codex-R7). A success that changes the menu,
banner or Members answers `HX-Refresh: true`, and clears the reading-as cookie
when the link to the active reader is gone (triage codex-R2).

Every seed is committed before the first request (G48); the client fixtures
share one TestClient (G173).
"""

import json
import re

import pytest
from fastapi import Request

from app import household
from app.database import get_db
from app.row_ids import SQLITE_INT_MAX
from tests.conftest import _add_member, _create_reader, _create_user, _insert_item, signed_in

HX = {"HX-Request": "true"}
COOKIE = "shelf_reading_as"
NO_READER = {"showToast": {"message": "That reader is not in this library.", "type": "error"}}


# --- helpers ------------------------------------------------------------------


def _physical(sql, params=()):
    with household.household_scope(None), household.user_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(sql, params)]


def _guardians(reader):
    return sorted(r[0] for r in _physical(
        "SELECT guardian_id FROM reader_guardians WHERE reader_id = ?", (reader,)))


def _user(uid):
    rows = _physical("SELECT username, display_name, managed, token_version FROM users WHERE id = ?",
                     (uid,))
    return rows[0] if rows else None


def _readers():
    return sorted(_physical("SELECT id, display_name FROM users WHERE managed = 1"))


def _everything():
    return (_physical("SELECT id, username, display_name, managed, password FROM users ORDER BY id"),
            _physical("SELECT * FROM reader_guardians ORDER BY rowid"),
            _physical("SELECT * FROM household_members ORDER BY rowid"))


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])


def _set_cookies(resp, name=COOKIE):
    return [h for h in resp.headers.get_list("set-cookie") if h.split("=", 1)[0].strip() == name]


def _deletes_cookie(resp):
    headers = _set_cookies(resp)
    return bool(headers) and all("max-age=0" in h.lower() for h in headers)


def _post(client, path, data=None, **kwargs):
    return client.post(path, data=data or {}, headers=HX, follow_redirects=False, **kwargs)


def _row(html, reader):
    """One reader's `<li>`: from its id to the next reader's row."""
    return html.split(f'data-reader-id="{reader}"', 1)[1].split('data-testid="reader" ', 1)[0]


def _alert(resp):
    m = re.search(r'data-testid="readers-error"[^>]*>(.*?)</p>', resp.text, re.S)
    return m.group(1).strip().replace("&#39;", "'") if m else None


@pytest.fixture
def world(client):
    """Olive owns library 1; Max is a member who guards Mia; Vic is a viewer.
    Signed in as Max."""
    owner = _create_user("olive", "password123", "Olive", "admin")
    member = _create_user("max", "password123", "Max", "editor")
    viewer = _create_user("vic", "password123", "Vic", "viewer")
    reader = _create_reader("Mia", guardians=(member["id"],))
    signed_in(client, member)
    return {"owner": owner, "member": member, "viewer": viewer, "reader": reader, "client": client}


def _second_library():
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")


# --- the page, the menu, the gate ---------------------------------------------


def test_a_member_creates_a_reader_from_the_readers_page(world):
    client, member = world["client"], world["member"]
    page = client.get("/library/readers")
    assert page.status_code == 200
    assert page.headers["Cache-Control"] == "no-store"
    assert 'data-testid="readers-create-form"' in page.text and "Mia" in page.text

    resp = _post(client, "/api/library/readers", {"name": "  Leo  ", "household_id": "1"})

    assert resp.status_code == 200
    assert resp.headers["HX-Refresh"] == "true"
    assert resp.headers["Cache-Control"] == "no-store"
    leo = next(rid for rid, name in _readers() if name == "Leo")
    assert _guardians(leo) == [member["id"]]
    assert _physical("SELECT household_id, role FROM household_members WHERE user_id = ?",
                     (leo,)) == [(1, "viewer")]
    assert 'data-reader-id="%d"' % leo in resp.text


def test_a_viewer_gets_the_gates_refusal_on_the_page_and_every_route(world):
    client, reader = world["client"], world["reader"]
    signed_in(client, world["viewer"])
    before = _everything()
    page = client.get("/library/readers", follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"] == "/browse"
    assert client.get("/api/library/readers", headers=HX).status_code == 403
    for path, data in (
        ("/api/library/readers", {"name": "Sneaky", "household_id": "1"}),
        (f"/api/library/readers/{reader}/name", {"name": "Sneaky"}),
        (f"/api/library/readers/{reader}/guardians", {"user_id": str(world["viewer"]["id"])}),
        (f"/api/library/readers/{reader}/guardians/{world['member']['id']}/remove", {}),
        (f"/api/library/readers/{reader}/promote", {"username": "mia2", "password": "password123"}),
        (f"/api/library/readers/{reader}/delete", {}),
    ):
        assert _post(client, path, data).status_code == 403, path
    assert _everything() == before


def test_the_account_menu_links_readers_to_owners_and_members(world):
    client = world["client"]
    assert 'data-testid="account-menu-readers"' in client.get("/browse").text
    signed_in(client, world["owner"])
    assert 'data-testid="account-menu-readers"' in client.get("/browse").text
    signed_in(client, world["viewer"])
    assert 'data-testid="account-menu-readers"' not in client.get("/browse").text


def test_an_owner_who_is_no_guardian_sees_names_and_guardians_and_no_history(world):
    client, reader = world["client"], world["reader"]
    with get_db() as db:
        _insert_item(db, title="SecretDragonTitle", isbn="9780000000408",
                     reading_status="read", state_user=reader)
    signed_in(client, world["owner"])
    for path in ("/library/readers", "/library/sharing", "/api/library/readers"):
        html = client.get(path).text
        assert "Mia" in html and "Max" in html, path
        assert "SecretDragonTitle" not in html, path
        # Not a guardian: no rename, no promote; the owner may add a guardian.
        assert 'data-testid="reader-rename-form"' not in html, path
        assert 'data-testid="reader-promote-form"' not in html, path
        assert 'data-testid="reader-add-guardian-form"' in html, path


def test_a_reader_is_never_a_member_on_the_sharing_page(world):
    client = world["client"]
    signed_in(client, world["owner"])
    html = client.get("/library/sharing").text
    members = html.split('data-testid="sharing-member-list"', 1)[1].split("</ul>", 1)[0]
    assert "Mia" not in members
    assert 'data-testid="sharing-readers-card"' in html


# --- create -------------------------------------------------------------------


@pytest.mark.parametrize("name", ["", "   ", "x" * 41, "\u200b", " \u200b\u200d\ufeff "])
def test_a_bad_name_is_refused_inline_and_writes_nothing(world, name):
    before = _everything()
    resp = _post(world["client"], "/api/library/readers", {"name": name, "household_id": "1"})
    assert resp.status_code == 200
    assert "HX-Refresh" not in resp.headers
    assert _alert(resp) == "A reader's name must be 1 to 40 characters."
    assert _everything() == before


def test_a_forty_character_name_is_taken(world):
    resp = _post(world["client"], "/api/library/readers", {"name": "x" * 40, "household_id": "1"})
    assert resp.status_code == 200 and resp.headers["HX-Refresh"] == "true"
    assert ("x" * 40) in [n for _, n in _readers()]


@pytest.mark.parametrize("drawn_for", ["2", "", "1 ", "abc"])
def test_a_create_form_drawn_for_another_library_writes_nothing(world, drawn_for):
    """G226: the form names the library it was drawn for; the route compares
    it under the lock. The answer offers no form, only a reload link."""
    _second_library()
    before = _everything()
    resp = _post(world["client"], "/api/library/readers", {"name": "Leo", "household_id": drawn_for})
    assert resp.status_code == 200
    assert 'data-testid="readers-stale"' in resp.text
    assert "<form" not in resp.text
    assert "HX-Refresh" not in resp.headers
    assert _everything() == before


def test_a_form_drawn_for_a_then_posted_after_a_switch_to_b_writes_nothing(world):
    client, member = world["client"], world["member"]
    _second_library()
    with household.household_scope(None), get_db() as db:
        _add_member(db, member["id"], household_id=2, role="member")
    signed_in(client, member)
    page = client.get("/library/readers").text
    drawn_for = re.search(r'name="household_id" value="(\d+)"', page).group(1)
    assert drawn_for == "1"
    assert client.post("/api/libraries/2/switch", follow_redirects=False).status_code == 303
    before = _everything()
    resp = _post(client, "/api/library/readers", {"name": "Leo", "household_id": drawn_for})
    assert 'data-testid="readers-stale"' in resp.text
    assert _everything() == before


# --- rename -------------------------------------------------------------------


def test_a_guardian_renames(world):
    resp = _post(world["client"], f"/api/library/readers/{world['reader']}/name", {"name": "Mimi"})
    assert resp.status_code == 200 and resp.headers["HX-Refresh"] == "true"
    assert _user(world["reader"])[1] == "Mimi"


def test_only_a_guardian_renames(world):
    client = world["client"]
    signed_in(client, world["owner"])
    resp = _post(client, f"/api/library/readers/{world['reader']}/name", {"name": "Mimi"})
    assert resp.status_code == 200 and "HX-Refresh" not in resp.headers
    assert _alert(resp) == "Only a guardian of this reader can do that."
    assert _user(world["reader"])[1] == "Mia"


def test_a_bad_rename_is_inline_and_keeps_the_typed_value(world):
    resp = _post(world["client"], f"/api/library/readers/{world['reader']}/name", {"name": "y" * 41})
    assert resp.status_code == 200
    assert _alert(resp) == "A reader's name must be 1 to 40 characters."
    assert 'value="' + "y" * 41 + '"' in resp.text
    assert _user(world["reader"])[1] == "Mia"


# --- guardians ----------------------------------------------------------------


def test_a_guardian_adds_a_member_as_guardian(world):
    resp = _post(world["client"], f"/api/library/readers/{world['reader']}/guardians",
                 {"user_id": str(world["owner"]["id"])})
    assert resp.status_code == 200
    # Someone else's menu changes, not this page's.
    assert "HX-Refresh" not in resp.headers
    assert _guardians(world["reader"]) == sorted([world["owner"]["id"], world["member"]["id"]])


def test_an_owner_who_is_no_guardian_adopts_in_the_open(world):
    client = world["client"]
    signed_in(client, world["owner"])
    resp = _post(client, f"/api/library/readers/{world['reader']}/guardians",
                 {"user_id": str(world["owner"]["id"])})
    assert resp.status_code == 200 and resp.headers["HX-Refresh"] == "true"
    assert world["owner"]["id"] in _guardians(world["reader"])


def test_a_member_who_is_no_guardian_cannot_add_one(world):
    client = world["client"]
    other = _create_user("nell", "password123", "Nell", "editor")
    signed_in(client, other)
    resp = _post(client, f"/api/library/readers/{world['reader']}/guardians",
                 {"user_id": str(other["id"])})
    assert resp.status_code == 200
    assert _alert(resp) == "Only a guardian of this reader, or an owner, can add a guardian."
    assert _guardians(world["reader"]) == [world["member"]["id"]]


@pytest.mark.parametrize("who", ["viewer", "reader", "unknown", "garbage", "too_big", "blank"])
def test_only_an_owner_or_member_here_can_be_a_guardian(world, who):
    """A viewer, a reader, an unknown id, and an id that does not parse
    (triage codex-R6) get the same inline answer."""
    _second_library()
    value = {"viewer": str(world["viewer"]["id"]), "reader": str(world["reader"]),
             "unknown": "999999", "garbage": "abc", "too_big": str(SQLITE_INT_MAX + 1),
             "blank": ""}[who]
    resp = _post(world["client"], f"/api/library/readers/{world['reader']}/guardians",
                 {"user_id": value})
    assert resp.status_code == 200
    assert _alert(resp) == "Only an owner or member of this library can be a guardian."
    assert _guardians(world["reader"]) == [world["member"]["id"]]


def test_a_member_of_another_library_cannot_be_a_guardian(world):
    _second_library()
    stranger = _create_user("stan", "password123", "Stan", "editor")
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (stranger["id"],))
    resp = _post(world["client"], f"/api/library/readers/{world['reader']}/guardians",
                 {"user_id": str(stranger["id"])})
    assert _alert(resp) == "Only an owner or member of this library can be a guardian."
    assert _guardians(world["reader"]) == [world["member"]["id"]]


def test_a_guardian_removes_another_guardian(world):
    reader = _create_reader("Leo", guardians=(world["member"]["id"], world["owner"]["id"]))
    resp = _post(world["client"],
                 f"/api/library/readers/{reader}/guardians/{world['owner']['id']}/remove")
    assert resp.status_code == 200 and "HX-Refresh" not in resp.headers
    assert _guardians(reader) == [world["member"]["id"]]


def test_the_last_guardian_cannot_be_removed(world):
    resp = _post(world["client"],
                 f"/api/library/readers/{world['reader']}/guardians/{world['member']['id']}/remove")
    assert resp.status_code == 200
    assert _alert(resp) == "A reader needs at least one guardian. Add another guardian first."
    assert _guardians(world["reader"]) == [world["member"]["id"]]


def test_only_a_guardian_removes_one(world):
    client = world["client"]
    reader = _create_reader("Leo", guardians=(world["member"]["id"],
                                              _create_user("nell", "password123", "Nell", "editor")["id"]))
    signed_in(client, world["owner"])
    resp = _post(client, f"/api/library/readers/{reader}/guardians/{world['member']['id']}/remove")
    assert resp.status_code == 200
    assert _alert(resp) == "Only a guardian of this reader can do that."
    assert len(_guardians(reader)) == 2


def test_removing_someone_who_is_no_guardian_is_a_404_with_a_toast(world):
    resp = _post(world["client"],
                 f"/api/library/readers/{world['reader']}/guardians/{world['owner']['id']}/remove")
    assert resp.status_code == 404
    assert _toast(resp) == {"showToast": {"message": "That person is not a guardian of this reader.",
                                          "type": "error"}}


def test_removing_yourself_while_reading_as_reloads_and_ends_reading_as(world):
    client = world["client"]
    reader = _create_reader("Leo", guardians=(world["member"]["id"], world["owner"]["id"]))
    client.cookies.set(COOKIE, str(reader))
    resp = _post(client, f"/api/library/readers/{reader}/guardians/{world['member']['id']}/remove")
    assert resp.status_code == 200 and resp.headers["HX-Refresh"] == "true"
    assert _deletes_cookie(resp)
    assert _guardians(reader) == [world["owner"]["id"]]


# --- promote ------------------------------------------------------------------


def test_a_guardian_promotes_and_the_history_stays(world):
    reader = world["reader"]
    with get_db() as db:
        item = _insert_item(db, title="Kept", isbn="9780000000415", reading_status="read",
                            state_user=reader)
    tv = _user(reader)[3]
    resp = _post(world["client"], f"/api/library/readers/{reader}/promote",
                 {"username": "mia", "password": "a-good-password"})
    assert resp.status_code == 200 and resp.headers["HX-Refresh"] == "true"
    username, _name, managed, new_tv = _user(reader)
    assert (username, managed) == ("mia", 0) and new_tv == tv + 1
    assert _guardians(reader) == []
    assert _physical("SELECT reading_status FROM user_item_state WHERE user_id = ? AND item_id = ?",
                     (reader, item)) == [("read",)]
    # The promoted account is a member now, so the card no longer lists it.
    assert 'data-reader-id="%d"' % reader not in resp.text
    assert "a-good-password" not in resp.text


def test_promoting_the_reader_you_read_as_reloads_and_clears_the_cookie(world):
    client = world["client"]
    client.cookies.set(COOKIE, str(world["reader"]))
    resp = _post(client, f"/api/library/readers/{world['reader']}/promote",
                 {"username": "mia", "password": "a-good-password"})
    assert resp.status_code == 200 and resp.headers["HX-Refresh"] == "true"
    assert _deletes_cookie(resp)
    assert _user(world["reader"])[2] == 0


@pytest.mark.parametrize("data,message", [
    ({"username": "mia", "password": "short"}, "A password must be at least 8 characters."),
    ({"username": "m", "password": "a-good-password"}, "A username must be 2 to 64 characters."),
    ({"username": "u" * 65, "password": "a-good-password"}, "A username must be 2 to 64 characters."),
    ({"username": "olive", "password": "a-good-password"}, "That username is taken. Choose another."),
])
def test_a_correctable_promotion_refusal_is_inline_and_never_echoes_the_password(world, data, message):
    before = _everything()
    resp = _post(world["client"], f"/api/library/readers/{world['reader']}/promote", data)
    assert resp.status_code == 200 and "HX-Refresh" not in resp.headers
    assert _alert(resp) == message
    assert data["password"] not in resp.text
    assert f'value="{data["username"]}"' in resp.text
    assert not _deletes_cookie(resp)
    assert _everything() == before


def test_only_a_guardian_promotes(world):
    client = world["client"]
    signed_in(client, world["owner"])
    before = _everything()
    resp = _post(client, f"/api/library/readers/{world['reader']}/promote",
                 {"username": "mia", "password": "a-good-password"})
    assert _alert(resp) == "Only a guardian of this reader can do that."
    assert _everything() == before


# --- delete -------------------------------------------------------------------


def test_a_guardian_deletes_and_the_history_goes(world):
    reader = world["reader"]
    with get_db() as db:
        _insert_item(db, title="Gone", isbn="9780000000422", reading_status="read", state_user=reader)
    client = world["client"]
    client.cookies.set(COOKIE, str(reader))
    resp = _post(client, f"/api/library/readers/{reader}/delete")
    assert resp.status_code == 200 and resp.headers["HX-Refresh"] == "true"
    assert _deletes_cookie(resp)
    assert _user(reader) is None
    assert _physical("SELECT COUNT(*) FROM user_item_state WHERE user_id = ?", (reader,)) == [(0,)]


def test_an_orphan_shows_no_guardian_and_an_owner_may_adopt_or_delete_it(world):
    client = world["client"]
    orphan = _create_reader("Ollie")
    signed_in(client, world["owner"])
    html = client.get("/library/readers").text
    row = _row(html, orphan)
    assert "No guardian" in row
    assert 'data-testid="reader-adopt"' in row and 'data-testid="reader-delete"' in row
    resp = _post(client, f"/api/library/readers/{orphan}/delete")
    assert resp.status_code == 200 and resp.headers["HX-Refresh"] == "true"
    assert _user(orphan) is None


def test_a_member_cannot_delete_an_orphan(world):
    orphan = _create_reader("Ollie")
    html = world["client"].get("/library/readers").text
    row = _row(html, orphan)
    assert "No guardian" in row
    assert 'data-testid="reader-adopt"' not in row and 'data-testid="reader-delete"' not in row
    resp = _post(world["client"], f"/api/library/readers/{orphan}/delete")
    assert resp.status_code == 200
    assert _alert(resp) == "Only a guardian can delete a reader, or an owner when it has no guardian."
    assert _user(orphan) is not None


def test_an_owner_cannot_delete_a_guarded_reader_they_do_not_guard(world):
    client = world["client"]
    signed_in(client, world["owner"])
    resp = _post(client, f"/api/library/readers/{world['reader']}/delete")
    assert _alert(resp) == "Only a guardian can delete a reader, or an owner when it has no guardian."
    assert _user(world["reader"]) is not None


# --- a reader that is not here ------------------------------------------------


def _routes_for(reader, guardian_id):
    return (
        (f"/api/library/readers/{reader}/name", {"name": ""}),
        (f"/api/library/readers/{reader}/guardians", {"user_id": "abc"}),
        (f"/api/library/readers/{reader}/guardians/{guardian_id}/remove", {}),
        (f"/api/library/readers/{reader}/promote", {"username": "", "password": ""}),
        (f"/api/library/readers/{reader}/delete", {}),
    )


@pytest.mark.parametrize("kind", ["unknown", "other_library", "full_account"])
def test_a_reader_not_in_this_library_is_a_404_before_any_field_is_judged(world, kind):
    """Each body here is invalid, so a route that judged a field first would
    answer a 200 inline error instead (triage codex-R7)."""
    _second_library()
    target = {
        "unknown": lambda: 999999,
        "other_library": lambda: _create_reader("Far", household_id=2),
        "full_account": lambda: world["owner"]["id"],
    }[kind]()
    before = _everything()
    for path, data in _routes_for(target, world["member"]["id"]):
        resp = _post(world["client"], path, data)
        assert resp.status_code == 404, path
        assert _toast(resp) == NO_READER, path
    assert _everything() == before


# --- Members change -> the Readers section re-fetches -------------------------


def test_the_sections_listen_for_readers_changed(world):
    client = world["client"]
    for path in ("/library/readers",):
        html = client.get(path).text
        tag = re.search(r'<section id="sharing-readers"[^>]*>', html, re.S).group(0)
        assert 'hx-get="/api/library/readers"' in tag
        assert 'hx-trigger="readers-changed from:body"' in tag
        assert 'hx-target="#sharing-readers"' in tag


# --- structure ----------------------------------------------------------------


def test_every_control_names_its_target_and_syncs_on_the_section(world):
    client = world["client"]
    _create_reader("Leo", guardians=(world["member"]["id"], world["owner"]["id"]))
    html = client.get("/api/library/readers").text
    tags = re.findall(r"<(?:form|button|select)\b[^>]*hx-post=[^>]*>", html, re.S)
    assert len(tags) >= 6
    for tag in tags:
        assert 'hx-target="#sharing-readers"' in tag and 'hx-swap="innerHTML"' in tag, tag
        assert 'hx-sync="#sharing-readers:replace"' in tag, tag
        assert 'hx-post="/api/' in tag, tag  # every URL carries base_path (empty here)
    for testid in ("reader-delete", "reader-remove-guardian", "reader-promote-form"):
        tag = re.search(r'<[a-z]+\b[^>]*data-testid="%s"[^>]*>' % testid, html, re.S).group(0)
        assert "hx-confirm=" in tag, testid
    for testid in ("readers-create-form", "reader-rename-form", "reader-promote-form"):
        tag = re.search(r'<form\b[^>]*data-testid="%s"[^>]*>' % testid, html, re.S).group(0)
        assert "novalidate" in tag, testid
    for form in re.findall(r"<form\b.*?</form>", html, re.S):
        assert 'type="submit"' in form, form[:120]
    assert 'class="font-medium wrap-anywhere" data-testid="reader-name"' in html


# --- the actor deleted mid-request (G209, G210) -------------------------------


@pytest.mark.parametrize("path,data", [
    ("/api/library/readers", {"name": "Leo", "household_id": "1"}),
    ("/api/library/readers/{reader}/name", {"name": "Mimi"}),
    ("/api/library/readers/{reader}/delete", {}),
])
def test_an_actor_deleted_after_the_gate_is_an_expired_session(world, path, data):
    """The deletion lands after the gate, so the cascade has taken the actor's
    membership and guardian rows: without the in-lock `require_live_user`
    first, the library check would answer "stale" and the guardian check
    "only a guardian". It answers as an expired session and writes nothing."""
    from app.main import app
    from app.routers import readers

    async def _gate_then_delete(request: Request):
        user = await readers.EDITOR(request)
        with get_db() as db:
            db.execute("DELETE FROM users WHERE id = ?", (user["id"],))
        return user

    reader = world["reader"]
    app.dependency_overrides[readers.EDITOR] = _gate_then_delete
    try:
        resp = _post(world["client"], path.format(reader=reader), data)
    finally:
        app.dependency_overrides.pop(readers.EDITOR, None)
    assert resp.status_code == 401
    assert resp.headers.get("HX-Redirect") == "/login"
    assert _readers() == [(reader, "Mia")]
