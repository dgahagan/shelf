"""Reading as a managed reader (managed readers, design §3; impl plan T7).

`AuthMiddleware` reads the `shelf_reading_as` cookie after the signed-in
person resolves. Only a guardian row joining that person to a managed reader
in the active library makes it count; then every connection the route opens
reads as the reader, with the guardian as the actor. Anything else is stale:
ignored, and deleted on the response. A write may carry the person its page
was drawn for (`X-Shelf-Reading-As`, or `reading_as=` in the query); a word
naming anyone but the resolved person is refused before the route runs
(triage codex-R3).

Each rule is proved by where a real reading-status write lands
(`user_item_state`). Cookie attributes are read from the raw Set-Cookie
headers, with the scheme named on both branches (G123). Every seed is
committed before the first request (G48); the client fixtures share one
TestClient (G173).
"""

import re

import pytest

from app import household
from app.database import get_db
from app.row_ids import SQLITE_INT_MAX
from tests.conftest import _add_member, _create_reader, _create_user, _insert_item, signed_in

COOKIE = "shelf_reading_as"
HEADER = "X-Shelf-Reading-As"


# --- helpers ------------------------------------------------------------------


def _physical(sql, params=()):
    with household.household_scope(None), household.user_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(sql, params)]


def _states(item):
    """{user_id: reading_status} for every user_item_state row of `item`."""
    return dict(_physical("SELECT user_id, reading_status FROM user_item_state WHERE item_id = ?",
                          (item,)))


def _set_cookies(resp, name=COOKIE):
    return [h for h in resp.headers.get_list("set-cookie") if h.split("=", 1)[0].strip() == name]


def _attrs(header):
    out = {}
    for part in header.split(";")[1:]:
        k, _, v = part.strip().partition("=")
        out[k.lower()] = v
    return out


def _deletes(resp, name=COOKIE):
    """True when the response deletes `name` (and does not set it)."""
    headers = _set_cookies(resp, name)
    return bool(headers) and all(_attrs(h).get("max-age") == "0" for h in headers)


def _status(client, item, status="reading", **kwargs):
    return client.post(f"/api/items/{item}/reading-status", data={"status": status},
                       follow_redirects=False, **kwargs)


@pytest.fixture
def world(client):
    """An owner (Olive) signed in, guarding Mia; one book Olive has read."""
    owner = _create_user("olive", "password123", "Olive", "admin")
    reader = _create_reader("Mia", guardians=(owner["id"],))
    with get_db() as db:
        item = _insert_item(db, title="Moon", isbn="9780000000111",
                            reading_status="read", state_user=owner["id"])
    signed_in(client, owner)
    return {"owner": owner, "reader": reader, "item": item}


def _reading_as(client, reader):
    client.cookies.set(COOKIE, str(reader))


# --- the cookie decides whose reading state a request writes ------------------


def test_a_guardians_valid_cookie_puts_the_write_on_the_reader(client, world):
    _reading_as(client, world["reader"])
    resp = _status(client, world["item"])
    assert resp.status_code == 200, resp.text[:200]
    assert not _set_cookies(resp)
    assert _states(world["item"]) == {world["owner"]["id"]: "read", world["reader"]: "reading"}


def test_without_the_cookie_the_write_is_the_guardians(client, world):
    resp = _status(client, world["item"])
    assert resp.status_code == 200
    assert _states(world["item"]) == {world["owner"]["id"]: "reading"}


def _assert_ignored_and_cleared(client, world, value):
    client.cookies.set(COOKIE, value)
    resp = _status(client, world["item"])
    assert resp.status_code == 200, resp.text[:200]
    assert _deletes(resp), resp.headers.get_list("set-cookie")
    assert _states(world["item"]) == {world["owner"]["id"]: "reading"}


def test_a_reader_someone_else_guards_is_ignored_and_cleared(client, world):
    other = _create_user("otto", "password123", "Otto", "editor")
    theirs = _create_reader("Theo", guardians=(other["id"],))
    _assert_ignored_and_cleared(client, world, str(theirs))


def test_a_guardian_row_removed_since_is_ignored_and_cleared(client, world):
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM reader_guardians WHERE reader_id = ?", (world["reader"],))
    _assert_ignored_and_cleared(client, world, str(world["reader"]))


def test_a_promoted_reader_is_ignored_and_cleared(client, world):
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE users SET managed = 0 WHERE id = ?", (world["reader"],))
    _assert_ignored_and_cleared(client, world, str(world["reader"]))


@pytest.mark.parametrize("value", ["abc", "-1", "0", " 1", str(SQLITE_INT_MAX + 1), ""])
def test_an_unparseable_value_is_ignored_and_cleared(client, world, value):
    _assert_ignored_and_cleared(client, world, value)


def test_a_normal_users_id_is_ignored_and_cleared_even_with_a_guardian_row(client, world):
    """`acting_reader` asks for `managed = 1`: a guardian row naming an
    account that can sign in grants nothing."""
    normal = _create_user("nora", "password123", "Nora", "viewer")
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO reader_guardians (reader_id, guardian_id, household_id) "
                   "VALUES (?, ?, 1)", (normal["id"], world["owner"]["id"]))
    _assert_ignored_and_cleared(client, world, str(normal["id"]))


def test_a_reader_of_another_library_is_ignored_after_a_switch(client, world):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second Shelf')")
        _add_member(db, world["owner"]["id"], household_id=2, role="owner")
    with household.household_scope(2), get_db() as db:
        item2 = _insert_item(db, title="Sun", isbn="9780000000222", household_id=2)
    client.cookies.set("shelf_library", "2")
    _reading_as(client, world["reader"])
    resp = _status(client, item2)
    assert resp.status_code == 200, resp.text[:200]
    assert _deletes(resp)
    assert _states(item2) == {world["owner"]["id"]: "reading"}


def test_a_bearer_request_carrying_the_cookie_reads_as_the_tokens_owner(
    client, world, db, monkeypatch
):
    """`_bearer_dispatch` never reads the cookie; it answers before the user block."""
    from app.services import api_tokens

    created = api_tokens.create(db, world["owner"]["id"], "dashboard", household_id=1)
    db.execute("COMMIT")
    seen = []
    original = household.open_scope

    def recording(conn):
        original(conn)
        seen.extend(tuple(r) for r in conn.execute("SELECT user_id, actor_id FROM temp._scope"))

    monkeypatch.setattr(household, "open_scope", recording)
    client.cookies.delete("access_token")
    _reading_as(client, world["reader"])
    resp = client.get("/api/v1/items", headers={"Authorization": f"Bearer {created['token']}"})
    assert resp.status_code == 200
    assert seen and all(row == (world["owner"]["id"], None) for row in seen), seen
    assert not _set_cookies(resp)


def test_a_proxy_header_session_honours_the_cookie(proxied_client):
    """A member guardian (proxy sign-in refuses a server admin by default)."""
    guardian = _create_user("gwen", "password123", "Gwen", "editor")
    reader = _create_reader("Mia", guardians=(guardian["id"],))
    with get_db() as db:
        item = _insert_item(db, title="Moon", isbn="9780000000111")
    proxied_client.cookies.set("csrf_token", "proxy-csrf")
    proxied_client.cookies.set(COOKIE, str(reader))
    resp = proxied_client.post(
        f"/api/items/{item}/reading-status", data={"status": "reading"},
        headers={"Remote-User": "gwen", "X-CSRF-Token": "proxy-csrf"}, follow_redirects=False)
    assert resp.status_code == 200, resp.text[:200]
    assert _states(item) == {reader: "reading"}


def test_an_owner_guardian_still_passes_an_owner_only_route_while_reading_as(client, world):
    _reading_as(client, world["reader"])
    resp = client.get("/library/sharing", follow_redirects=False)
    assert resp.status_code == 200
    assert not _set_cookies(resp)


def test_request_state_and_the_template_context_carry_the_reader(client, world, monkeypatch):
    """`request.state.reading_as` is `{"id", "name"}`; templates get it as
    `reading_as`, and `readers_nav` lists whom the signed-in person guards."""
    from app import main

    captured = {}
    original = main._original_template_response

    def spy(*args, **kwargs):
        ctx = kwargs.get("context") or next((a for a in args if isinstance(a, dict)), {})
        if "readers_nav" in ctx and "reading_as" not in captured:
            captured["reading_as"] = ctx["reading_as"]
            captured["readers_nav"] = list(ctx["readers_nav"])
        return original(*args, **kwargs)

    monkeypatch.setattr(main, "_original_template_response", spy)
    _reading_as(client, world["reader"])
    assert client.get("/").status_code == 200
    assert captured["reading_as"] == {"id": world["reader"], "name": "Mia"}
    assert captured["readers_nav"] == [{"id": world["reader"], "name": "Mia"}]

    captured.clear()
    client.cookies.delete(COOKIE)
    assert client.get("/").status_code == 200
    assert captured["reading_as"] is None
    assert captured["readers_nav"] == [{"id": world["reader"], "name": "Mia"}]


# --- the marker: a write drawn for someone else (codex-R3) --------------------


def test_a_write_marked_for_the_reader_while_reading_as_lands(client, world):
    _reading_as(client, world["reader"])
    resp = _status(client, world["item"], headers={HEADER: str(world["reader"])})
    assert resp.status_code == 200
    assert _states(world["item"])[world["reader"]] == "reading"


STALE_TEXT = ("This page is open for another person or library. Nothing was saved. "
              "Reload the page to go on as you are now.")


def test_an_htmx_write_marked_self_while_reading_as_writes_nothing(client, world):
    """htmx gets the text and redraws the page (diff triage claude-m1)."""
    _reading_as(client, world["reader"])
    resp = _status(client, world["item"], headers={HEADER: "self", "HX-Request": "true"})
    assert resp.status_code == 409
    assert resp.headers["HX-Refresh"] == "true"
    assert resp.headers["content-type"].startswith("text/plain")
    assert resp.text == STALE_TEXT
    assert _states(world["item"]) == {world["owner"]["id"]: "read"}


def test_a_raw_fetch_write_marked_self_while_reading_as_gets_json(client, world):
    """The header with no HX-Request is a raw fetch(): it reads JSON, and
    every such caller shows `message` or `error` (diff triage claude-m1)."""
    _reading_as(client, world["reader"])
    resp = _status(client, world["item"], headers={HEADER: "self"})
    assert resp.status_code == 409
    assert resp.headers["content-type"].startswith("application/json")
    assert "HX-Refresh" not in resp.headers
    assert resp.json() == {"ok": False, "error": STALE_TEXT, "message": STALE_TEXT}
    assert _states(world["item"]) == {world["owner"]["id"]: "read"}


def test_a_plain_form_drawn_for_someone_else_gets_the_notice_page(client, world):
    """The query word alone is a plain form's navigation: a standalone page
    that links home and never says to reload (diff triage claude-m2)."""
    _reading_as(client, world["reader"])
    resp = client.post(f"/api/items/{world['item']}/reading-status?reading_as=self",
                       data={"status": "reading"}, follow_redirects=False)
    assert resp.status_code == 409
    assert resp.headers["content-type"].startswith("text/html")
    assert "HX-Refresh" not in resp.headers
    assert 'data-testid="reading-as-stale"' in resp.text
    assert 'href="/"' in resp.text
    assert "This page was open for another person or library, so nothing was done." in resp.text
    assert "reload" not in resp.text.lower()
    assert _states(world["item"]) == {world["owner"]["id"]: "read"}


def test_a_write_marked_for_the_reader_while_reading_as_yourself_writes_nothing(client, world):
    resp = _status(client, world["item"], headers={HEADER: str(world["reader"])})
    assert resp.status_code == 409 and resp.json()["ok"] is False
    assert _states(world["item"]) == {world["owner"]["id"]: "read"}


def test_a_write_marked_self_while_reading_as_yourself_lands(client, world):
    resp = _status(client, world["item"], headers={HEADER: "self"})
    assert resp.status_code == 200
    assert _states(world["item"]) == {world["owner"]["id"]: "reading"}


def test_after_the_guardian_row_goes_a_write_marked_for_the_reader_writes_nothing(client, world):
    """An edit form left open, saved after the guardian was removed."""
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM reader_guardians WHERE reader_id = ?", (world["reader"],))
    _reading_as(client, world["reader"])
    resp = _status(client, world["item"], headers={HEADER: str(world["reader"]), "HX-Request": "true"})
    assert resp.status_code == 409 and resp.headers["HX-Refresh"] == "true"
    assert _deletes(resp)
    assert _states(world["item"]) == {world["owner"]["id"]: "read"}


def test_the_query_word_is_compared_too(client, world):
    """A plain form carries the word on its action; the body is never read (G9)."""
    _reading_as(client, world["reader"])
    resp = client.post(f"/api/items/{world['item']}/reading-status?reading_as=self",
                       data={"status": "reading"}, follow_redirects=False)
    assert resp.status_code == 409
    resp = client.post(f"/api/items/{world['item']}/reading-status",
                       data={"status": "reading", "reading_as": "self"}, follow_redirects=False)
    assert resp.status_code == 200
    assert _states(world["item"])[world["reader"]] == "reading"
    resp = client.post(f"/api/items/{world['item']}/reading-status?reading_as={world['reader']}",
                       data={"status": "dnf"}, follow_redirects=False)
    assert resp.status_code == 200
    assert _states(world["item"])[world["reader"]] == "dnf"


@pytest.mark.parametrize("word", ["", "abc", "0", "-1", str(SQLITE_INT_MAX + 1)])
def test_an_unparseable_word_is_a_mismatch(client, world, word):
    _reading_as(client, world["reader"])
    resp = _status(client, world["item"], headers={HEADER: word})
    assert resp.status_code == 409
    assert _states(world["item"]) == {world["owner"]["id"]: "read"}


def test_a_safe_method_is_never_refused_for_its_word(client, world):
    resp = client.get("/", headers={HEADER: "999"})
    assert resp.status_code == 200


def test_the_switch_and_sign_out_stay_usable_with_any_word(client, world):
    _reading_as(client, world["reader"])
    resp = client.post("/reading-as", data={"reader_id": ""}, headers={HEADER: "self"},
                       follow_redirects=False)
    assert resp.status_code == 303 and _deletes(resp)
    resp = client.post("/logout", headers={HEADER: "123"}, follow_redirects=False)
    assert resp.status_code == 303


# --- the page's owner: a write from a page drawn for another person or library --

OWNER_HEADER = "X-Shelf-Page-Owner"


@pytest.fixture
def owners(client, world):
    """The page-owner values: Olive's own, and four that are not hers now."""
    other = _create_user("otto", "password123", "Otto", "editor")
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second Shelf')")
        _add_member(db, world["owner"]["id"], household_id=2, role="owner")
    me = world["owner"]["id"]
    return {"own": f"1:{me}:", "person": f"1:{other['id']}:", "library": f"2:{me}:",
            "reader": f"1:{me}:{world['reader']}", "empty": ""}


@pytest.mark.parametrize("who", ["person", "library", "reader", "empty"])
@pytest.mark.parametrize("htmx", [True, False], ids=["htmx", "fetch"])
def test_a_write_from_a_page_drawn_for_somebody_else_writes_nothing(client, world, owners, who, htmx):
    headers = {OWNER_HEADER: owners[who], HEADER: "self"} | ({"HX-Request": "true"} if htmx else {})
    resp = _status(client, world["item"], headers=headers)
    assert resp.status_code == 409
    if htmx:
        assert resp.headers["HX-Refresh"] == "true" and resp.text == STALE_TEXT
    else:
        assert "HX-Refresh" not in resp.headers
        assert resp.json() == {"ok": False, "error": STALE_TEXT, "message": STALE_TEXT}
    assert _states(world["item"]) == {world["owner"]["id"]: "read"}


def test_each_page_owner_passes_for_its_own_person_library_and_reader(client, world, owners):
    assert _status(client, world["item"], headers={OWNER_HEADER: owners["own"]}).status_code == 200
    _reading_as(client, world["reader"])
    assert _status(client, world["item"], headers={OWNER_HEADER: owners["reader"]}).status_code == 200
    assert _status(client, world["item"], headers={OWNER_HEADER: owners["own"]}).status_code == 409
    client.cookies.delete(COOKIE)
    client.cookies.set("shelf_library", "2")
    with household.household_scope(2), get_db() as db:
        item2 = _insert_item(db, title="Sun", isbn="9780000000222", household_id=2)
    assert _status(client, item2, headers={OWNER_HEADER: owners["library"]}).status_code == 200
    assert _status(client, item2, headers={OWNER_HEADER: owners["own"]}).status_code == 409


def test_a_write_without_a_page_owner_behaves_as_before(client, world, owners):
    """An older page, another page, or a client of its own."""
    assert _status(client, world["item"]).status_code == 200
    assert _states(world["item"]) == {world["owner"]["id"]: "reading"}


def test_a_matching_page_owner_does_not_excuse_a_wrong_reading_as_word(client, world, owners):
    """Both checks must pass, and the owner value replaces no other check."""
    resp = _status(client, world["item"],
                   headers={OWNER_HEADER: owners["own"], HEADER: str(world["reader"])})
    assert resp.status_code == 409
    resp = _status(client, world["item"], headers={OWNER_HEADER: owners["own"], "X-CSRF-Token": "wrong"})
    assert resp.status_code == 403
    assert _states(world["item"]) == {world["owner"]["id"]: "read"}


def test_the_page_owner_alone_gets_json_for_a_fetch(client, world, owners):
    resp = _status(client, world["item"], headers={OWNER_HEADER: owners["person"]})
    assert resp.status_code == 409 and resp.json()["ok"] is False


def test_the_page_owner_query_word_is_compared_too(client, world, owners):
    def post(value, **kwargs):
        return client.post(f"/api/items/{world['item']}/reading-status", params={"page_owner": value},
                           data={"status": "reading"}, follow_redirects=False, **kwargs)

    for who in ("person", "library", "reader"):
        resp = post(owners[who])
        assert resp.status_code == 409 and 'data-testid="reading-as-stale"' in resp.text
        assert owners[who] not in resp.text
    assert post(owners["person"], headers={OWNER_HEADER: owners["own"]}).status_code == 409
    assert _states(world["item"]) == {world["owner"]["id"]: "read"}
    assert post(owners["own"]).status_code == 200


def test_a_signed_out_write_with_a_page_owner_is_told_to_sign_in(client, world, owners):
    client.cookies.delete("access_token")
    headers = {OWNER_HEADER: owners["own"]}
    resp = _status(client, world["item"], headers=headers | {"HX-Request": "true"})
    assert resp.status_code == 401 and resp.headers["HX-Redirect"] == "/login"
    resp = _status(client, world["item"], headers=headers)
    assert resp.status_code == 303 and resp.headers["location"] == "/login"


def test_the_switch_sign_out_and_reads_ignore_the_page_owner(client, world, owners):
    headers = {OWNER_HEADER: owners["person"]}
    assert client.get("/scan?page_owner=9:9:", headers=headers).status_code == 200
    resp = client.post("/reading-as", data={"reader_id": ""}, headers=headers, follow_redirects=False)
    assert resp.status_code == 303
    assert client.post("/logout", headers=headers, follow_redirects=False).status_code == 303


@pytest.mark.parametrize("page", ["/scan", "/shelf-fill"])
@pytest.mark.parametrize("as_reader", [False, True], ids=["self", "reader"])
def test_the_value_a_page_is_drawn_with_is_the_value_the_check_accepts(client, world, page, as_reader):
    if as_reader:
        _reading_as(client, world["reader"])
    [drawn] = re.findall(r'data-scan-owner="([^"]*)"', client.get(page).text)
    assert _status(client, world["item"], headers={OWNER_HEADER: drawn}).status_code == 200


# --- POST /reading-as ---------------------------------------------------------


def test_choosing_a_guarded_reader_sets_the_cookie(client, world):
    resp = client.post("/reading-as", data={"reader_id": str(world["reader"])},
                       follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"
    [cookie] = _set_cookies(resp)
    assert cookie.split(";")[0] == f"{COOKIE}={world['reader']}"
    attrs = _attrs(cookie)
    assert attrs["samesite"].lower() == "strict"
    assert attrs["path"] == "/"
    assert "httponly" not in attrs  # the page script reads it (finding 4)
    assert "max-age" not in attrs and "expires" not in attrs  # a session cookie
    # And the next request reads as the reader.
    assert _status(client, world["item"]).status_code == 200
    assert _states(world["item"])[world["reader"]] == "reading"


def test_choosing_a_reader_over_a_stale_cookie_keeps_the_routes_cookie(client, world):
    """The middleware's stale-cookie delete never follows the route's own
    Set-Cookie (G242): the last one wins in the browser."""
    client.cookies.set(COOKIE, "abc")
    resp = client.post("/reading-as", data={"reader_id": str(world["reader"])},
                       follow_redirects=False)
    assert resp.status_code == 303
    [cookie] = _set_cookies(resp)
    assert cookie.split(";")[0] == f"{COOKIE}={world['reader']}"
    assert _status(client, world["item"]).status_code == 200
    assert _states(world["item"])[world["reader"]] == "reading"


def test_an_empty_choice_clears_the_cookie(client, world):
    _reading_as(client, world["reader"])
    resp = client.post("/reading-as", data={"reader_id": ""}, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/"
    assert _deletes(resp)


def test_another_librarys_reader_and_an_unknown_id_answer_404(client, world):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second Shelf')")
    stranger = _create_user("stan", "password123", "Stan", "editor")
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (stranger["id"],))
        _add_member(db, stranger["id"], household_id=2, role="owner")
    elsewhere = _create_reader("Eli", household_id=2, guardians=(stranger["id"],))
    other = _create_user("otto", "password123", "Otto", "editor")
    theirs = _create_reader("Theo", guardians=(other["id"],))
    for value in (str(elsewhere), str(theirs), "999999", "abc", str(SQLITE_INT_MAX + 1)):
        resp = client.post("/reading-as", data={"reader_id": value}, follow_redirects=False)
        assert resp.status_code == 404, value
        assert not _set_cookies(resp), value


@pytest.mark.parametrize("scheme,secure", [("http", False), ("https", True)])
def test_the_cookies_secure_flag_follows_the_scheme(client, world, scheme, secure):
    resp = client.post(f"{scheme}://testserver/reading-as",
                       data={"reader_id": str(world["reader"])}, follow_redirects=False)
    assert resp.status_code == 303
    [cookie] = _set_cookies(resp)
    assert ("secure" in _attrs(cookie)) is secure


# --- the cookie is cleared where a session changes ----------------------------


def test_logout_clears_it(client, world):
    _reading_as(client, world["reader"])
    resp = client.post("/logout", follow_redirects=False)
    assert resp.status_code == 303 and _deletes(resp)


def test_a_library_switch_clears_it(client, world):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second Shelf')")
        _add_member(db, world["owner"]["id"], household_id=2, role="member")
    _reading_as(client, world["reader"])
    resp = client.post("/api/libraries/2/switch", follow_redirects=False)
    assert resp.status_code == 303 and _deletes(resp)


def test_a_successful_login_clears_it(client, world):
    client.cookies.delete("access_token")
    _reading_as(client, world["reader"])
    resp = client.post("/login", data={"username": "olive", "password": "password123"},
                       follow_redirects=False)
    assert resp.status_code == 303
    assert _set_cookies(resp, "access_token")
    assert _deletes(resp)


def test_a_failed_login_leaves_it(client, world):
    client.cookies.delete("access_token")
    _reading_as(client, world["reader"])
    resp = client.post("/login", data={"username": "olive", "password": "wrong-password"},
                       follow_redirects=False)
    assert resp.status_code == 401
    assert not _set_cookies(resp)


def test_under_a_base_path_the_cookie_is_scoped_and_cleared_at_both_paths(client, world, with_base_path):
    from app import config as app_config

    base = app_config.BASE_PATH
    assert base
    resp = client.post("/reading-as", data={"reader_id": str(world["reader"])},
                       follow_redirects=False)
    [cookie] = _set_cookies(resp)
    assert _attrs(cookie)["path"] == base
    _reading_as(client, world["reader"])
    resp = client.post("/logout", follow_redirects=False)
    headers = _set_cookies(resp)
    assert sorted(_attrs(h)["path"] for h in headers) == sorted(["/", base])
    assert all(_attrs(h)["max-age"] == "0" for h in headers)
