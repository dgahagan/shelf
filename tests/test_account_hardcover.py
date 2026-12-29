"""Each reader connects their own Hardcover account (Households 2b, T11).

`POST /api/account/hardcover` saves or clears the caller's own token, and
`POST /api/account/hardcover-test` checks one. The item-detail push button and
the Integrations card's import and export follow the caller's *effective*
token (`has_personal_hardcover`, D14), not the instance token (D12).
"""
import json
import logging
import re
from unittest.mock import AsyncMock

import pytest

from app import crypto
from app.database import get_db
from app.services import hardcover as hc_svc
from app.services import provider_result, user_settings
from tests.conftest import _create_user, _insert_item, signed_in

SECRET = "hc-personal-secret-0123456789"
PUSH = 'x-data="hardcoverPush"'
NOTICE = 'data-testid="hc-connect-notice"'


def _raw(user_id):
    with get_db() as db:
        row = db.execute("SELECT value FROM user_settings WHERE user_id = ? AND key = 'hardcover_token'",
                         (user_id,)).fetchone()
    return row[0] if row else None


def _give_token(user_id, token=SECRET):
    with get_db() as db:
        user_settings.put(db, user_id, "hardcover_token", token)


@pytest.fixture
def stub_test(monkeypatch):
    stub = AsyncMock(return_value={"ok": True, "username": "hcreader", "user_id": 9})
    monkeypatch.setattr(hc_svc, "test_connection", stub)
    return stub


def _section(html):
    m = re.search(r'<section[^>]*data-testid="account-section-hardcover".*?</section>', html, re.S)
    assert m, "no Hardcover section on /account"
    return m.group(0)


def _rendered_form(html):
    """Every named control the Hardcover form rendered, with its rendered value (G36)."""
    return {name: value for name, value in re.findall(
        r'<input[^>]*\bname="([^"]+)"(?:[^>]*\bvalue="([^"]*)")?', _section(html))}


# --- save / keep / clear ------------------------------------------------------

def test_a_viewer_saves_a_token_encrypted_and_never_sees_it_again(viewer_client, viewer_user):
    resp = viewer_client.post("/api/account/hardcover", data={"hardcover_token": f"  {SECRET}  "})

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True and body["saved"] is True and body["effective"] is True
    assert SECRET not in resp.text
    raw = _raw(viewer_user["id"])
    assert raw and raw != SECRET and SECRET not in raw and crypto.is_fernet_token(raw)
    with get_db() as db:
        assert user_settings.get(db, viewer_user["id"], "hardcover_token") == SECRET
    page = viewer_client.get("/account").text
    assert SECRET not in page
    assert 'data-hc-saved="1"' in _section(page)


def test_the_form_as_rendered_posts_back_without_touching_the_saved_token(viewer_client, viewer_user):
    _give_token(viewer_user["id"])
    before = _raw(viewer_user["id"])
    form = _rendered_form(viewer_client.get("/account").text)
    assert form == {"hardcover_token": ""}  # write-only: no value rendered

    resp = viewer_client.post("/api/account/hardcover", data=form)

    assert resp.json()["ok"] is True and resp.json()["saved"] is True
    assert _raw(viewer_user["id"]) == before


def test_clear_removes_the_row(viewer_client, viewer_user):
    _give_token(viewer_user["id"])

    resp = viewer_client.post("/api/account/hardcover", data={"hardcover_token": "", "clear": "on"})

    assert resp.json() == {"ok": True, "message": resp.json()["message"], "saved": False, "effective": False}
    assert _raw(viewer_user["id"]) is None
    assert 'data-hc-saved=""' in _section(viewer_client.get("/account").text)


def test_a_token_belongs_to_its_saver_alone(client):
    a = _create_user("alice", "password123", "Alice", "editor")
    b = _create_user("bob", "password123", "Bob", "editor")

    signed_in(client, a).post("/api/account/hardcover", data={"hardcover_token": SECRET})

    assert _raw(a["id"]) is not None and _raw(b["id"]) is None


# --- test --------------------------------------------------------------------

def test_a_blank_test_uses_the_saved_token(viewer_client, viewer_user, stub_test):
    _give_token(viewer_user["id"])

    resp = viewer_client.post("/api/account/hardcover-test", json={"token": ""})

    assert resp.json() == {"ok": True, "username": "hcreader"}
    stub_test.assert_awaited_once_with(SECRET)


def test_a_typed_token_is_tested_over_the_saved_one(viewer_client, viewer_user, stub_test):
    _give_token(viewer_user["id"])

    viewer_client.post("/api/account/hardcover-test", json={"token": " typed-token "})

    stub_test.assert_awaited_once_with("typed-token")


def test_the_stand_in_admin_with_none_saved_tests_the_instance_token(admin_client, stub_test, monkeypatch):
    monkeypatch.setenv("HARDCOVER_TOKEN", "instance-token")

    admin_client.post("/api/account/hardcover-test", json={"token": ""})

    stub_test.assert_awaited_once_with("instance-token")
    page = admin_client.get("/account").text
    assert 'data-testid="account-hardcover-stand-in"' in page


def test_anyone_else_with_none_gets_no_token_without_a_call(client, admin_user, stub_test, monkeypatch):
    monkeypatch.setenv("HARDCOVER_TOKEN", "instance-token")
    editor = _create_user("editor2", "password123", "Editor Two", "editor")

    resp = signed_in(client, editor).post("/api/account/hardcover-test", json={})

    assert resp.json() == {"ok": False, "message": "No token provided"}
    stub_test.assert_not_awaited()
    page = client.get("/account").text
    assert 'data-testid="account-hardcover-stand-in"' not in page


def test_a_saved_token_ends_the_stand_in_notice(admin_client, admin_user, monkeypatch):
    """Hidden at load, yet rendered, so a Remove that brings the server's token
    back can show it without a reload (diff review m2)."""
    monkeypatch.setenv("HARDCOVER_TOKEN", "instance-token")
    _give_token(admin_user["id"])

    page = admin_client.get("/account").text
    notice = re.search(r'<p[^>]*data-testid="account-hardcover-stand-in"[^>]*>', page)
    assert notice, "the stand-in admin's notice must be in the page for a Remove to reveal"
    assert "x-cloak" in notice.group(0)
    assert 'x-show="effective && !saved"' in notice.group(0)


# --- what a personal token unlocks -------------------------------------------

def test_a_personal_token_without_an_instance_token_shows_push_and_runs_the_streams(
        client, admin_user, monkeypatch):
    monkeypatch.delenv("HARDCOVER_TOKEN", raising=False)
    owner = _create_user("owner2", "password123", "Owner Two", "admin")  # admin, not the stand-in
    with get_db() as db:
        item_id = _insert_item(db, title="Personal Push", isbn="9789000070015", media_type="book")
        db.execute("UPDATE users SET is_server_admin = 0 WHERE id = ?", (owner["id"],))
    _give_token(owner["id"])
    monkeypatch.setattr(hc_svc, "push_item_to_hardcover", AsyncMock(return_value={
        "ok": True, "status": "added", "hardcover_book_id": 1, "hardcover_user_book_id": 2}))
    monkeypatch.setattr(hc_svc, "get_user_id", AsyncMock(return_value=1))
    monkeypatch.setattr(hc_svc, "get_user_books", AsyncMock(return_value=[]))
    signed_in(client, owner)

    assert PUSH in client.get(f"/item/{item_id}").text
    settings = client.get("/settings").text
    assert 'data-hc-personal="1"' in settings
    assert NOTICE not in settings
    assert '"type": "done"' in client.get("/api/hardcover/export/stream").text


@pytest.mark.parametrize("editions", [
    [], [{"id": 7, "isbn_13": None, "isbn_10": "0441013597", "pages": 412}],
], ids=["no edition", "an ISBN-10 edition"])
def test_an_export_does_not_use_the_editions(client, monkeypatch, editions):
    """Through the client's own parsing: the account's entry is adopted by its
    book id, whatever numbers its editions carry."""
    owner = _create_user("owner2", "password123", "Owner Two", "admin")
    with get_db() as db:
        _insert_item(db, title="Dune", isbn="9780441013593", reading_status="read",
                     state_user=owner["id"])
    _give_token(owner["id"])
    reply = {"user_books": [{
        "id": 55, "book_id": 3, "status_id": 1, "rating": None, "edition_id": None,
        "user_book_reads": [], "book": {"id": 3, "title": "Dune", "editions": editions}}]}
    library = AsyncMock(return_value=provider_result.found("hardcover", reply))
    update, create = AsyncMock(return_value={"ok": True}), AsyncMock()
    for name, stub in {
        "_graphql_outcome": library,
        "get_user_id": AsyncMock(return_value=1),
        "find_book_id_by_isbn": AsyncMock(return_value=3),
        "update_user_book": update, "create_user_book": create,
    }.items():
        monkeypatch.setattr(hc_svc, name, stub)
    signed_in(client, owner)

    done = json.loads(client.get("/api/hardcover/export/stream").text.strip().split("data: ")[-1])

    assert (done["type"], done["updated"], done["pushed"], done["errors"]) == ("done", 1, 0, 0)
    # A book missing from the account's map is looked up again, one by one.
    assert library.await_count == 1
    assert update.await_count == 1 and update.await_args.args[1] == 55
    assert update.await_args.kwargs["status_id"] == 3
    assert create.await_count == 0
    with get_db() as db:
        row = db.execute("SELECT isbn, isbn10, page_count, hardcover_book_id, hardcover_edition_id "
                         "FROM items").fetchone()
        assert tuple(row) == ("9780441013593", None, None, 3, None)
        assert db.execute("SELECT hardcover_user_book_id FROM user_item_state").fetchone()[0] == 55


def test_a_member_with_neither_sees_the_notice_and_the_streams_refuse(client, admin_user, monkeypatch):
    monkeypatch.setenv("HARDCOVER_TOKEN", "instance-token")  # an instance token is not theirs
    owner = _create_user("owner3", "password123", "Owner Three", "admin")
    with get_db() as db:
        item_id = _insert_item(db, title="No Push", isbn="9789000070015", media_type="book")
        db.execute("UPDATE users SET is_server_admin = 0 WHERE id = ?", (owner["id"],))
    signed_in(client, owner)

    assert PUSH not in client.get(f"/item/{item_id}").text
    settings = client.get("/settings").text
    assert 'data-hc-personal=""' in settings
    assert settings.count(NOTICE) == 2  # import and export
    assert 'href="/account"' in settings
    for stream in ("/api/hardcover/export/stream", "/api/hardcover/import/stream"):
        resp = client.get(stream)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        frames = [f for f in resp.text.split("\n\n") if f]
        assert [json.loads(f.removeprefix("data: ")) for f in frames] == [
            {"type": "error", "message": "Connect your Hardcover account"}]


def test_the_stand_in_admin_keeps_import_and_export_on_the_instance_token(admin_client, monkeypatch):
    monkeypatch.setenv("HARDCOVER_TOKEN", "instance-token")

    settings = admin_client.get("/settings").text

    assert 'data-hc-personal="1"' in settings and NOTICE not in settings


# --- the gate and the logs ------------------------------------------------------

@pytest.mark.parametrize("path", ["/api/account/hardcover", "/api/account/hardcover-test"])
def test_an_anonymous_post_is_sent_to_login(client, admin_user, path):
    resp = client.post(path, data={"hardcover_token": SECRET}, follow_redirects=False)

    assert resp.status_code == 303
    assert resp.headers["location"].endswith("/login")


def test_no_log_line_carries_the_token(viewer_client, viewer_user, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    viewer_client.post("/api/account/hardcover", data={"hardcover_token": SECRET})
    monkeypatch.setattr(hc_svc, "test_connection", AsyncMock(
        return_value={"ok": True, "username": "hcreader", "user_id": 9}))
    viewer_client.post("/api/account/hardcover-test", json={"token": ""})
    monkeypatch.setattr(hc_svc, "test_connection", AsyncMock(
        return_value={"ok": False, "message": "Invalid token or connection failed"}))
    failed = viewer_client.post("/api/account/hardcover-test", json={"token": SECRET})

    assert failed.json()["ok"] is False and SECRET not in failed.text
    assert caplog.records, "nothing was captured, so the check below is vacuous"
    assert not [r for r in caplog.records if SECRET in r.getMessage()]


TWO_LINE = "hc-fixture-secret-part\nhc-fictional-second-line"


@pytest.mark.parametrize("route,send", [
    ("/api/account/hardcover", lambda c: c.post("/api/account/hardcover", data={"hardcover_token": TWO_LINE})),
    ("/api/account/hardcover-test", lambda c: c.post("/api/account/hardcover-test", json={"token": TWO_LINE})),
])
def test_a_token_with_a_line_break_is_refused_before_any_call(viewer_client, viewer_user, stub_test, route, send):
    """Diff review (codex M4): no header can carry it, and the transport's
    error would quote it."""
    resp = send(viewer_client)
    assert resp.json()["ok"] is False
    assert not stub_test.called
    assert _raw(viewer_user["id"]) is None


@pytest.mark.asyncio
async def test_a_transport_failure_logs_no_credential(monkeypatch, caplog):
    """The real client path: the transport raises with the Authorization
    header in its text, as httpcore does for an illegal header value. Neither
    the message nor a traceback may reach the log (G76)."""
    import httpx

    async def send(self, request, *args, **kwargs):
        raise httpx.LocalProtocolError(f"Illegal header value {request.headers['Authorization']!r}")

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    monkeypatch.setattr(hc_svc, "_rate_limit", AsyncMock())
    caplog.set_level(logging.DEBUG)
    result = await hc_svc.test_connection(SECRET)
    assert result["ok"] is False
    assert caplog.records, "nothing was captured, so the check below is vacuous"
    formatted = "\n".join(caplog.handler.format(r) for r in caplog.records)
    assert SECRET not in formatted



# --- diff review: import/export on /account, and the feature turned off -----

IMPORT = 'data-testid="hc-import"'
EXPORT = 'data-testid="hc-export"'
LIBRARY = 'data-testid="account-section-hardcover-library"'


def _set_feature(key, enabled):
    from app.features import set_feature_enabled
    with get_db() as conn:
        set_feature_enabled(conn, key, enabled)


def test_a_member_imports_and_exports_from_the_account_page(editor_client, editor_user):
    """Diff review M1: a plain member cannot open Settings, so the streams
    their own token runs need a control on /account."""
    _give_token(editor_user["id"])
    assert editor_client.get("/settings", follow_redirects=False).status_code == 303
    page = editor_client.get("/account").text
    assert LIBRARY in page and IMPORT in page and EXPORT in page
    section = re.search(r'<section[^>]*' + re.escape(LIBRARY) + r'.*?</section>', page, re.S).group(0)
    assert 'x-data="hardcoverPanel"' in section and 'data-hc-personal="1"' in section


def test_a_member_without_a_token_sees_the_controls_pointing_up_at_the_form(editor_client):
    page = editor_client.get("/account").text
    section = re.search(r'<section[^>]*' + re.escape(LIBRARY) + r'.*?</section>', page, re.S).group(0)
    assert 'data-hc-personal=""' in section
    assert NOTICE in section and 'href="/account"' not in section


def test_a_viewer_gets_no_import_or_export(viewer_client):
    assert LIBRARY not in viewer_client.get("/account").text


def test_with_hardcover_off_the_page_says_so_and_offers_no_streams_or_test(editor_client, editor_user):
    _give_token(editor_user["id"])
    _set_feature("hardcover", False)
    page = editor_client.get("/account").text
    assert 'data-testid="feature-off-note" data-feature="hardcover"' in page
    assert LIBRARY not in page and 'data-testid="account-hardcover-test"' not in page
    # Setting up ahead stays open, as on the Settings cards.
    assert editor_client.post("/api/account/hardcover", data={"hardcover_token": "next"}).json()["ok"] is True


def test_with_hardcover_off_the_test_route_makes_no_call(editor_client, stub_test):
    _set_feature("hardcover", False)
    resp = editor_client.post("/api/account/hardcover-test", json={"token": "typed"})
    assert resp.status_code >= 400 or resp.json().get("ok") is False
    stub_test.assert_not_awaited()


def test_with_lending_off_the_notify_section_says_so(editor_client):
    _set_feature("lending", False)
    assert 'data-testid="feature-off-note" data-feature="lending"' in editor_client.get("/account").text


@pytest.mark.asyncio
async def test_with_hardcover_off_a_status_change_pushes_nothing(monkeypatch):
    """Diff review M5: the toggle's background push makes no outbound call
    while the feature is off, whoever's token it would use."""
    from app import household
    from app.routers.items import _push_status_to_hardcover

    reader = _create_user("pushy", "password123", "Pushy", "editor")
    _give_token(reader["id"])
    with household.user_scope(reader["id"]), get_db() as db:
        item_id = _insert_item(db, title="Linked", isbn="9780000000017")
        db.execute("INSERT INTO user_item_state (user_id, item_id, reading_status, "
                   "hardcover_user_book_id) VALUES (?, ?, 'reading', 55)", (reader["id"], item_id))
    update = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(hc_svc, "update_user_book", update)
    monkeypatch.setattr(hc_svc, "get_user_id", AsyncMock(return_value=1))
    _set_feature("hardcover", False)
    with household.user_scope(reader["id"]):
        await _push_status_to_hardcover(item_id, "read")
    update.assert_not_awaited()
    _set_feature("hardcover", True)
    with household.user_scope(reader["id"]):
        await _push_status_to_hardcover(item_id, "read")
    update.assert_awaited_once()  # the control: on, the same call goes out


# --- what the export card promises --------------------------------------------

def _export_card(client):
    page = client.get("/account").text
    start = page.index(EXPORT)
    return page[start:page.index("</p>", start)]


def test_the_export_card_says_that_only_books_go(editor_client):
    card = _export_card(editor_client)
    assert ("Push your Shelf collection to your Hardcover library. "
            "Only books with an ISBN can be exported.") in card
    assert "Only items with an ISBN" not in card


@pytest.mark.parametrize("language, sentence", [
    ("de", "Sende deine Shelf-Sammlung an deine Hardcover-Bibliothek."),
    ("fr", "Envoie votre collection Shelf vers votre bibliothèque Hardcover."),
    ("it", "Invia la tua collezione Shelf alla tua libreria Hardcover."),
    ("zh_Hans", "将 Shelf 藏品推送到你的 Hardcover 书库。"),
])
def test_the_export_cards_first_sentence_stays_translated(editor_client, language, sentence):
    """G315: the old line's translation is carried to the sentence that kept its words."""
    editor_client.post("/api/account/language", data={"language": language})
    assert sentence in _export_card(editor_client)
