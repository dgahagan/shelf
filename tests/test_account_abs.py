"""Each reader connects their own Audiobookshelf account on the Account page.

`POST /api/account/audiobookshelf` saves or clears the caller's own key with
the server address it is for, and `POST /api/account/audiobookshelf-test` says
whose account a key opens. A key goes only to the address it was saved for.
"""
import logging
import re
import sqlite3

import httpx
import pytest
import respx

from app import crypto
from app.database import get_db, set_setting
from app.services import user_settings
from tests.conftest import _create_user, signed_in

SECRET = "abs-personal-secret-0123456789"
ACCOUNT_TOKEN = "abs-account-own-token-9876543210"
ABS = "http://abs.example:13378/books"
SAVE = "/api/account/audiobookshelf"
TEST = "/api/account/audiobookshelf-test"
NO_SERVER = "Ask a server administrator to connect Audiobookshelf first"
MOVED = "The Audiobookshelf server address has changed since you saved your key. Enter your key again."
SECTION = 'data-testid="account-section-abs"'


def _row(user_id, key):
    with get_db() as db:
        return user_settings.raw(db, user_id, key)


def _set_url(url):
    with get_db() as db:
        set_setting(db, "abs_url", url)


def _set_feature(enabled):
    from app.features import set_feature_enabled
    with get_db() as db:
        set_feature_enabled(db, "abs_sync", enabled)


def _section(html):
    m = re.search(r'<section[^>]*' + SECTION + r'.*?</section>', html, re.S)
    assert m, "no Audiobookshelf section on /account"
    return m.group(0)


def _me(username="listener"):
    return httpx.Response(200, json={
        "id": "usr_1", "username": username, "token": ACCOUNT_TOKEN, "mediaProgress": []})


@pytest.fixture(autouse=True)
def server(monkeypatch):
    monkeypatch.delenv("ABS_URL", raising=False)
    monkeypatch.delenv("ABS_TOKEN", raising=False)


@pytest.fixture
def abs_url(server, client):
    _set_url(ABS)
    return ABS


@pytest.fixture
def abs_server():
    """Every outbound request is caught here, so "no request" can be counted."""
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ABS}/api/me").mock(return_value=_me())
        router.route().mock(return_value=httpx.Response(500))
        yield router


# --- save / keep / clear -------------------------------------------------------

def test_a_viewer_saves_a_key_encrypted_and_never_sees_it_again(abs_url, viewer_client, viewer_user):
    resp = viewer_client.post(SAVE, data={"abs_token": f"  {SECRET}  "})

    assert resp.json() == {"ok": True, "message": "Audiobookshelf key saved", "saved": True, "usable": True}
    stored = _row(viewer_user["id"], "abs_token")
    assert crypto.is_fernet_token(stored) and SECRET not in stored
    assert _row(viewer_user["id"], "abs_token_url") == ABS
    with get_db() as db:
        assert user_settings.get(db, viewer_user["id"], "abs_token") == SECRET
    page = viewer_client.get("/account").text
    assert SECRET not in page
    assert 'data-abs-saved="1" data-abs-usable="1"' in _section(page)
    assert MOVED not in page


def test_a_second_key_replaces_the_first_with_its_address(abs_url, viewer_client, viewer_user):
    viewer_client.post(SAVE, data={"abs_token": SECRET})
    _set_url("http://new.example")

    assert viewer_client.post(SAVE, data={"abs_token": "second-key"}).json()["usable"] is True

    with get_db() as db:
        assert user_settings.abs_key_for(db, viewer_user["id"]) == (
            "ready", "http://new.example", "second-key")


def test_a_blank_key_keeps_the_saved_one(abs_url, viewer_client, viewer_user):
    viewer_client.post(SAVE, data={"abs_token": SECRET})
    before = _row(viewer_user["id"], "abs_token")

    body = viewer_client.post(SAVE, data={"abs_token": "  "}).json()

    assert body["ok"] is True and body["saved"] is True
    assert _row(viewer_user["id"], "abs_token") == before


def test_remove_deletes_both_rows(abs_url, viewer_client, viewer_user):
    viewer_client.post(SAVE, data={"abs_token": SECRET})

    body = viewer_client.post(SAVE, data={"clear": "on"}).json()

    assert body == {"ok": True, "message": "Audiobookshelf key removed", "saved": False, "usable": False}
    assert _row(viewer_user["id"], "abs_token") == "" and _row(viewer_user["id"], "abs_token_url") == ""
    assert 'data-abs-saved="" data-abs-usable=""' in _section(viewer_client.get("/account").text)


def test_two_readers_do_not_see_each_others_state(abs_url, client):
    a = _create_user("alice", "password123", "Alice", "editor")
    b = _create_user("bob", "password123", "Bob", "viewer")
    signed_in(client, a).post(SAVE, data={"abs_token": SECRET})

    page = signed_in(client, b).get("/account").text

    assert 'data-abs-saved="" data-abs-usable=""' in _section(page)
    assert _row(a["id"], "abs_token") and not _row(b["id"], "abs_token")


def test_the_key_input_has_no_name(abs_url, viewer_client):
    """Without Alpine the form submits by GET, and a named input would put the
    key in the address bar and the access log."""
    [field] = re.findall(r'<input[^>]*data-testid="account-abs-token"[^>]*>',
                         _section(viewer_client.get("/account").text))
    assert not re.search(r"\sname=", field)


@pytest.mark.parametrize("key,why", [
    ("first-half\nsecond-half", "a line break in it"), ("with space", "a space in it"),
    ("bell\x07key", "a character in it"), ("kéy", "a character in it"), ("del\x7fkey", "a character in it")])
def test_a_key_no_header_can_carry_is_refused_before_any_call(
        abs_url, viewer_client, viewer_user, abs_server, key, why):
    for resp in (viewer_client.post(SAVE, data={"abs_token": key}),
                 viewer_client.post(TEST, json={"token": key})):
        assert resp.json()["ok"] is False and why in resp.json()["message"]
    assert not abs_server.calls
    assert _row(viewer_user["id"], "abs_token") == ""


# --- no server address ----------------------------------------------------------

def test_with_no_server_address_the_card_is_hidden_and_both_routes_refuse(
        viewer_client, viewer_user, abs_server):
    assert SECTION not in viewer_client.get("/account").text
    for resp in (viewer_client.post(SAVE, data={"abs_token": SECRET}),
                 viewer_client.post(TEST, json={"token": SECRET})):
        assert resp.json() == {"ok": False, "message": NO_SERVER}
    assert _row(viewer_user["id"], "abs_token") == ""
    assert not abs_server.calls


def test_an_address_from_the_environment_counts(viewer_client, viewer_user, monkeypatch, abs_server):
    monkeypatch.setenv("ABS_URL", ABS + "/")
    assert SECTION in viewer_client.get("/account").text

    assert viewer_client.post(SAVE, data={"abs_token": SECRET}).json()["usable"] is True
    assert viewer_client.post(TEST, json={"token": ""}).json() == {"ok": True, "username": "listener"}


def test_a_saved_key_is_not_usable_once_the_address_is_gone(abs_url, viewer_client, viewer_user):
    """`may_use_stored` says yes to a blank address, so it is asked second."""
    viewer_client.post(SAVE, data={"abs_token": SECRET})
    _set_url("")

    with get_db() as db:
        assert user_settings.abs_key_for(db, viewer_user["id"]) == ("no_server", "", "")


# --- a moved server ---------------------------------------------------------------

@pytest.mark.parametrize("moved_to", [
    "https://abs.example:13378/books", "http://abs.example:13379/books",
    "http://abs.example:13378/other", "http://elsewhere.example:13378/books"])
def test_a_key_is_not_sent_to_a_moved_server(abs_url, viewer_client, viewer_user, abs_server, moved_to):
    viewer_client.post(SAVE, data={"abs_token": SECRET})
    _set_url(moved_to)

    assert viewer_client.post(TEST, json={"token": ""}).json() == {"ok": False, "message": MOVED}

    assert not abs_server.calls
    section = _section(viewer_client.get("/account").text)
    assert MOVED in section
    # Saved, so it can be removed, but not usable, so Test does not offer it.
    assert 'data-abs-saved="1" data-abs-usable=""' in section


def test_a_trailing_slash_is_not_a_move(abs_url, viewer_client, abs_server):
    viewer_client.post(SAVE, data={"abs_token": SECRET})
    _set_url(ABS + "/")

    assert viewer_client.post(TEST, json={}).json() == {"ok": True, "username": "listener"}
    assert MOVED not in viewer_client.get("/account").text


def test_a_typed_key_goes_to_the_address_in_force(abs_url, viewer_client):
    viewer_client.post(SAVE, data={"abs_token": SECRET})
    _set_url("http://new.example")
    with respx.mock as router:
        route = router.get("http://new.example/api/me").mock(return_value=_me("newcomer"))
        body = viewer_client.post(TEST, json={"token": " typed-key "}).json()

    assert body == {"ok": True, "username": "newcomer"}
    assert route.calls.last.request.headers["authorization"] == "Bearer typed-key"


# --- test ----------------------------------------------------------------------------

def test_a_blank_test_sends_the_saved_key_and_answers_the_username_only(abs_url, viewer_client, abs_server):
    viewer_client.post(SAVE, data={"abs_token": SECRET})

    resp = viewer_client.post(TEST, json={"token": ""})

    assert resp.json() == {"ok": True, "username": "listener"}
    assert [c.request.headers["authorization"] for c in abs_server.calls] == [f"Bearer {SECRET}"]


def test_with_nothing_saved_or_typed_no_call_is_made(abs_url, viewer_client, abs_server, monkeypatch):
    """The server's own token is never used for a reader."""
    monkeypatch.setenv("ABS_TOKEN", "the-servers-token")
    assert viewer_client.post(TEST, json={"token": ""}).json() == {"ok": False, "message": "No key provided"}
    assert not abs_server.calls


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"token": 5}'])
def test_a_malformed_body_is_refused(abs_url, viewer_client, abs_server, body):
    resp = viewer_client.post(TEST, content=body, headers={"Content-Type": "application/json"})
    assert resp.json() == {"ok": False, "message": "Invalid request"}
    assert not abs_server.calls


@pytest.mark.parametrize("answer, message", [
    ({"return_value": httpx.Response(401, text="Unauthorized")},
     "Audiobookshelf refused this key. Use an API key: the token that the Audiobookshelf web app "
     "uses stops working after an hour."),
    ({"side_effect": httpx.ConnectError("refused")}, "Could not reach Audiobookshelf"),
    ({"return_value": httpx.Response(302, headers={"Location": "http://other.example/"})},
     "Audiobookshelf sent an unexpected reply"),
], ids=["refused", "unreachable", "unexpected"])
def test_each_failure_has_its_own_message(abs_url, viewer_client, answer, message):
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ABS}/api/me").mock(**answer)
        resp = viewer_client.post(TEST, json={"token": SECRET})
    assert resp.json() == {"ok": False, "message": message}


def test_an_unusable_server_address_is_named_without_a_call(abs_url, viewer_client, abs_server):
    _set_url("ftp://abs.example")
    body = viewer_client.post(TEST, json={"token": SECRET}).json()
    assert body == {"ok": False, "message": "URL must use http:// or https://"}
    assert not abs_server.calls


def test_the_key_is_read_in_one_transaction_closed_before_the_call(abs_url, viewer_client, monkeypatch):
    from app.routers import account
    from app.services import audiobookshelf
    seen = []
    real = user_settings.abs_key_for

    def watched(db, user_id):
        seen.append((db, db.in_transaction))
        return real(db, user_id)

    async def answer(url, key):
        [(db, in_transaction)] = seen
        assert in_transaction, "the key and its address must be one read"
        with pytest.raises(sqlite3.ProgrammingError):  # closed
            db.execute("SELECT 1")
        return audiobookshelf.FinishedListens("usr_1", "listener", [], 0)

    monkeypatch.setattr(account.user_settings, "abs_key_for", watched)
    monkeypatch.setattr(audiobookshelf, "finished_listens", answer)
    assert viewer_client.post(TEST, json={"token": SECRET}).json()["ok"] is True


# --- the feature, the gate and the logs -------------------------------------------------

def test_with_the_feature_off_saving_stays_open_and_test_is_refused(
        abs_url, viewer_client, viewer_user, abs_server):
    _set_feature(False)
    section = _section(viewer_client.get("/account").text)
    assert 'data-testid="feature-off-note" data-feature="abs_sync"' in section
    assert 'data-testid="account-abs-test"' not in section

    assert viewer_client.post(SAVE, data={"abs_token": SECRET}).json()["ok"] is True
    assert viewer_client.post(TEST, json={"token": ""}).status_code == 403
    assert not abs_server.calls


@pytest.mark.parametrize("path", [SAVE, TEST])
def test_an_anonymous_post_is_sent_to_login(client, admin_user, path):
    resp = client.post(path, data={"abs_token": SECRET}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].endswith("/login")


def test_no_reply_or_log_line_carries_a_credential(abs_url, viewer_client, caplog):
    caplog.set_level(logging.DEBUG)
    replies = [viewer_client.post(SAVE, data={"abs_token": SECRET})]
    for answer in ({"return_value": _me()},
                   {"return_value": httpx.Response(401, text=f"bad token {SECRET}")},
                   {"side_effect": httpx.LocalProtocolError(f"Illegal header value b'Bearer {SECRET}'")}):
        with respx.mock(assert_all_called=False) as router:
            router.get(f"{ABS}/api/me").mock(**answer)
            replies.append(viewer_client.post(TEST, json={"token": ""}))
    replies.append(viewer_client.get("/account"))

    assert [r.json()["ok"] for r in replies[:4]] == [True, True, False, False]
    logged = "\n".join(caplog.handler.format(r) for r in caplog.records)
    assert "LocalProtocolError" in logged, "nothing was captured, so the check below is vacuous"
    for secret in (SECRET, ACCOUNT_TOKEN):
        assert secret not in logged
        assert not [r for r in replies if secret in r.text]
