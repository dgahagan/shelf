"""Each owner or member sets their own notify URL (Households 2b, T12).

`POST /api/account/notify` saves or clears the caller's URL and format, and
`POST /api/account/notify-test` sends the fixed test message. Both are gated
viewer at the route and `auth.may_set_notify_url` in the handler (D17): an
owner or member of *any* library may, a user who is a viewer everywhere may
not. One URL check (D18) runs on all four notify routes: http(s) and a host,
private addresses allowed (G12).
"""
import logging
import re

import httpx
import pytest
import respx

from app import crypto
from app.database import get_db, get_setting
from app.services import user_settings
from tests.conftest import _add_member, _create_user, signed_in

URL = "https://ntfy.example/personal-topic-0123"
SECTION = 'data-testid="account-section-notify"'
SENT = "Test notification sent"
FAILED = "Send failed — check the URL and server logs"

BAD_URLS = (
    "ftp://x", "ntfy.sh/topic", "http://",
    # urlparse accepts these and httpx then raises InvalidURL (diff review B1).
    "http://ntfy.local:abc/topic", "http://host:99999/x", "http://example.com\r\nX-Injected: 1",
)
PRIVATE_URLS = ("http://192.168.1.20/topic", "http://localhost:8080/x")


def _raw(user_id, key="notify_url"):
    with get_db() as db:
        row = db.execute("SELECT value FROM user_settings WHERE user_id = ? AND key = ?",
                         (user_id, key)).fetchone()
    return row[0] if row else None


def _saved(user_id):
    with get_db() as db:
        return user_settings.get(db, user_id, "notify_url")


def _section(html):
    m = re.search(r'<section[^>]*data-testid="account-section-notify".*?</section>', html, re.S)
    assert m, "no Notifications section on /account"
    return m.group(0)


def _rendered_form(html):
    """Every named control the Notifications form rendered, as a browser submits it (G36)."""
    section = _section(html)
    form = {name: value for name, value in re.findall(
        r'<input[^>]*\bname="([^"]+)"(?:[^>]*\bvalue="([^"]*)")?', section)}
    for name, body in re.findall(r'<select[^>]*\bname="([^"]+)"[^>]*>(.*?)</select>', section, re.S):
        options = re.findall(r'<option value="([^"]*)"([^>]*)>', body)
        form[name] = next((v for v, attrs in options if "selected" in attrs), options[0][0])
    return form


@pytest.fixture
def target():
    """A stubbed notification target that answers 200 with a body of its own."""
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url__regex=r".*").mock(
            return_value=httpx.Response(200, text="TARGET-BODY-OK"))
        yield route


# --- who may --------------------------------------------------------------

@pytest.mark.parametrize("fixture", ["admin_client", "editor_client"])
def test_an_owner_and_a_member_each_save_a_url_stored_encrypted(request, fixture):
    client = request.getfixturevalue(fixture)
    user = request.getfixturevalue(fixture.replace("_client", "_user"))

    resp = client.post("/api/account/notify", data={"notify_url": f"  {URL}  ", "notify_format": "webhook"})

    body = resp.json()
    assert resp.status_code == 200 and body["ok"] is True
    assert body["saved"] is True and body["format"] == "webhook"
    assert URL not in resp.text
    raw = _raw(user["id"])
    assert raw and URL not in raw and crypto.is_fernet_token(raw)
    assert _saved(user["id"]) == URL
    assert _raw(user["id"], "notify_format") == "webhook"  # the format is not a secret
    page = client.get("/account").text
    assert URL not in page and "personal-topic" not in page
    section = _section(page)
    assert 'data-notify-saved="1"' in section and 'data-notify-format="webhook"' in section


def test_a_viewer_everywhere_gets_403_and_no_section(viewer_client, viewer_user, target):
    save = viewer_client.post("/api/account/notify", data={"notify_url": URL, "notify_format": "ntfy"})
    test = viewer_client.post("/api/account/notify-test", json={"url": URL, "format": "ntfy"})

    assert save.status_code == 403 and test.status_code == 403
    assert _raw(viewer_user["id"]) is None
    assert not target.called
    page = viewer_client.get("/account")
    assert page.status_code == 200 and SECTION not in page.text


def test_a_viewer_here_who_is_a_member_elsewhere_may_save(client):
    user = _create_user("split", "password123", "Split", "viewer")  # viewer of library 1, the active one
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, user["id"], household_id=2, role="member")
    signed_in(client, user)

    resp = client.post("/api/account/notify", data={"notify_url": URL, "notify_format": "ntfy"})

    assert resp.status_code == 200 and resp.json()["ok"] is True
    assert _saved(user["id"]) == URL
    assert SECTION in client.get("/account").text


def test_a_demotion_takes_effect_on_the_next_request(editor_client, editor_user):
    """G120: the role is re-read per request, so demoting the last member role
    to viewer makes the very next save 403 on the same session."""
    assert editor_client.post("/api/account/notify",
                              data={"notify_url": URL, "notify_format": "ntfy"}).status_code == 200
    with get_db() as db:
        db.execute("UPDATE household_members SET role = 'viewer' WHERE user_id = ?", (editor_user["id"],))

    resp = editor_client.post("/api/account/notify", data={"notify_url": URL + "-2", "notify_format": "ntfy"})

    assert resp.status_code == 403
    assert _saved(editor_user["id"]) == URL
    assert SECTION not in editor_client.get("/account").text


# --- keep / clear / format ------------------------------------------------

def test_the_form_as_rendered_posts_back_without_touching_the_saved_url(editor_client, editor_user):
    editor_client.post("/api/account/notify", data={"notify_url": URL, "notify_format": "webhook"})
    before = _raw(editor_user["id"])
    form = _rendered_form(editor_client.get("/account").text)
    assert form == {"notify_url": "", "notify_format": "webhook"}  # write-only: no URL rendered

    resp = editor_client.post("/api/account/notify", data=form)

    assert resp.json()["ok"] is True and resp.json()["saved"] is True
    assert _raw(editor_user["id"]) == before
    assert _raw(editor_user["id"], "notify_format") == "webhook"


def test_clear_deletes_the_url_and_format(editor_client, editor_user):
    editor_client.post("/api/account/notify", data={"notify_url": URL, "notify_format": "webhook"})

    resp = editor_client.post("/api/account/notify", data={"notify_url": "", "clear": "on"})

    assert resp.json()["ok"] is True and resp.json()["saved"] is False
    assert _raw(editor_user["id"]) is None and _raw(editor_user["id"], "notify_format") is None
    assert 'data-notify-saved=""' in _section(editor_client.get("/account").text)


def test_an_unknown_format_is_refused_and_nothing_written(editor_client, editor_user):
    resp = editor_client.post("/api/account/notify", data={"notify_url": URL, "notify_format": "smtp"})

    assert resp.json()["ok"] is False
    assert _raw(editor_user["id"]) is None and _raw(editor_user["id"], "notify_format") is None


def test_a_url_belongs_to_its_saver_alone(client):
    a = _create_user("alice", "password123", "Alice", "editor")
    b = _create_user("bob", "password123", "Bob", "editor")

    signed_in(client, a).post("/api/account/notify", data={"notify_url": URL, "notify_format": "ntfy"})

    assert _raw(a["id"]) is not None and _raw(b["id"]) is None
    with get_db() as db:
        assert get_setting(db, "notify_url") == ""  # the server-wide URL is untouched


# --- the URL check, on all four routes ------------------------------------

@pytest.mark.parametrize("bad", BAD_URLS)
def test_a_bad_url_is_refused_on_all_four_routes(admin_client, admin_user, target, bad):
    personal = admin_client.post("/api/account/notify", data={"notify_url": bad, "notify_format": "ntfy"})
    personal_test = admin_client.post("/api/account/notify-test", json={"url": bad, "format": "ntfy"})
    server = admin_client.post("/api/settings/lending", data={
        "lending_overdue_days": "21", "notify_url": bad, "notify_format": "ntfy"}, follow_redirects=False)
    server_test = admin_client.post("/api/settings/notify-test", json={"url": bad, "format": "ntfy"})

    for resp in (personal, personal_test, server, server_test):
        assert resp.status_code == 200 and resp.json()["ok"] is False, resp.text
        assert "http" in resp.json()["message"] or "Invalid URL" in resp.json()["message"]
    assert _raw(admin_user["id"]) is None
    with get_db() as db:
        assert get_setting(db, "notify_url") == ""
        assert get_setting(db, "lending_overdue_days") != "21"  # the lending save wrote nothing
    assert not target.called


@pytest.mark.parametrize("good", PRIVATE_URLS)
def test_a_private_or_localhost_url_is_accepted_on_all_four_routes(admin_client, admin_user, target, good):
    personal = admin_client.post("/api/account/notify", data={"notify_url": good, "notify_format": "ntfy"})
    personal_test = admin_client.post("/api/account/notify-test", json={"url": good, "format": "ntfy"})
    server = admin_client.post("/api/settings/lending", data={
        "lending_overdue_days": "28", "notify_url": good, "notify_format": "ntfy"}, follow_redirects=False)
    server_test = admin_client.post("/api/settings/notify-test", json={"url": good, "format": "ntfy"})

    assert personal.json()["ok"] is True and _saved(admin_user["id"]) == good
    assert personal_test.json() == {"ok": True, "message": SENT}
    assert server.status_code == 303
    with get_db() as db:
        assert get_setting(db, "notify_url") == good
    assert server_test.json()["ok"] is True
    assert target.call_count == 2


def test_a_blank_server_wide_url_still_keeps_the_saved_one(admin_client):
    admin_client.post("/api/settings/lending", data={
        "lending_overdue_days": "28", "notify_url": URL, "notify_format": "ntfy"}, follow_redirects=False)

    admin_client.post("/api/settings/lending", data={
        "lending_overdue_days": "28", "notify_url": "", "notify_format": "ntfy"}, follow_redirects=False)

    with get_db() as db:
        assert get_setting(db, "notify_url") == URL


# --- test sends -------------------------------------------------------------

def test_a_blank_test_sends_to_the_saved_url_in_the_saved_format(editor_client, target):
    editor_client.post("/api/account/notify", data={"notify_url": URL, "notify_format": "webhook"})

    resp = editor_client.post("/api/account/notify-test", json={"url": ""})

    assert resp.json() == {"ok": True, "message": SENT}
    assert target.call_count == 1
    sent = target.calls[0].request
    assert str(sent.url) == URL
    assert sent.headers["content-type"] == "application/json"  # webhook, not ntfy
    assert "TARGET-BODY" not in resp.text


def test_a_blank_test_with_nothing_saved_sends_nothing(editor_client, target):
    resp = editor_client.post("/api/account/notify-test", json={"url": "", "format": "ntfy"})

    assert resp.json() == {"ok": False, "message": "No URL provided"}
    assert not target.called


@pytest.mark.parametrize("payload", [[], {"url": 7}, {"url": URL, "format": 3}])
def test_a_malformed_test_request_is_refused(editor_client, target, payload):
    resp = editor_client.post("/api/account/notify-test", json=payload)

    assert resp.json() == {"ok": False, "message": "Invalid request"}
    assert not target.called


@pytest.mark.parametrize("answer", [
    httpx.Response(500, text="TARGET-SECRET-ERROR-BODY"),
    httpx.Response(403, text="TARGET-SECRET-ERROR-BODY", headers={"X-Leak": "TARGET-SECRET-HEADER"}),
])
def test_a_failed_test_answers_only_the_fixed_message(editor_client, answer):
    with respx.mock() as mock:
        mock.post(URL).mock(return_value=answer)
        resp = editor_client.post("/api/account/notify-test", json={"url": URL, "format": "ntfy"})

    assert resp.json() == {"ok": False, "message": FAILED}
    assert "TARGET-SECRET" not in resp.text and "X-Leak" not in resp.text


def test_an_unreachable_target_answers_the_fixed_message(editor_client):
    with respx.mock() as mock:
        mock.post(URL).mock(side_effect=httpx.ConnectError(f"cannot reach {URL}"))
        resp = editor_client.post("/api/account/notify-test", json={"url": URL, "format": "ntfy"})

    assert resp.json() == {"ok": False, "message": FAILED}
    assert "personal-topic" not in resp.text


# --- logging ------------------------------------------------------------------

def test_no_log_record_carries_the_url_path_or_userinfo(editor_client, caplog):
    secret_url = "https://alice:hunter2pw@ntfy.example:8443/very-secret-topic?auth=tok123"
    caplog.set_level(logging.DEBUG)
    with respx.mock() as mock:
        route = mock.post(url__regex=r"https://ntfy\.example.*")
        route.mock(return_value=httpx.Response(200))
        editor_client.post("/api/account/notify", data={"notify_url": secret_url, "notify_format": "ntfy"})
        editor_client.post("/api/account/notify-test", json={"url": "", "format": "ntfy"})
        editor_client.post("/api/account/notify-test", json={"url": secret_url, "format": "webhook"})
        route.mock(return_value=httpx.Response(502))
        editor_client.post("/api/account/notify-test", json={"url": "", "format": "ntfy"})
        route.mock(side_effect=httpx.ConnectError(secret_url))
        editor_client.post("/api/account/notify-test", json={"url": "", "format": "ntfy"})
        assert route.call_count == 4

    text = "\n".join(f"{r.name} {r.getMessage()}" for r in caplog.records)
    assert "ntfy.example" in text  # the warning paths did log, naming only the host
    for fragment in ("very-secret-topic", "hunter2pw", "alice:", "tok123"):
        assert fragment not in text, fragment


# --- G3: an undecryptable credential is read back after the write commits ---

class _LockProbe(logging.Handler):
    """Records, for each record, whether the database write lock was free at
    the moment it was logged — what `SQLiteHandler` needs to store it (G3).
    `timeout=0`, so a held lock answers at once instead of stalling."""

    def __init__(self):
        super().__init__()
        self.free = []

    def emit(self, record):
        import sqlite3

        import app.config as config
        conn = sqlite3.connect(config.DATABASE_PATH, timeout=0)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.rollback()
            self.free.append(True)
        except sqlite3.OperationalError:
            self.free.append(False)
        finally:
            conn.close()


def _stale():
    from cryptography.fernet import Fernet
    return Fernet(Fernet.generate_key()).encrypt(b"https://old.example/t").decode()


def _post_probed(client, monkeypatch, route, data):
    monkeypatch.setattr(crypto, "_warned_undecryptable", set())
    probe = _LockProbe()
    crypto_logger = logging.getLogger("app.crypto")
    crypto_logger.addHandler(probe)
    try:
        assert client.post(route, data=data).json()["ok"] is True
    finally:
        crypto_logger.removeHandler(probe)
    return probe.free


def test_a_notify_save_logs_an_undecryptable_url_outside_its_write(
        editor_client, editor_user, monkeypatch):
    """Diff review (gemini M1): the read-back after a save decrypts, and a
    ciphertext from a replaced key warns. That warning must not land while the
    save still holds the write lock."""
    with get_db() as db:
        db.execute("INSERT INTO user_settings (user_id, key, value) VALUES (?, 'notify_url', ?)",
                   (editor_user["id"], _stale()))
    free = _post_probed(editor_client, monkeypatch, "/api/account/notify",
                        {"notify_url": "", "notify_format": "webhook"})
    assert free and all(free), free


def test_a_hardcover_remove_logs_an_undecryptable_instance_token_outside_its_write(
        admin_client, admin_user, monkeypatch):
    """The stand-in admin's Remove falls back to the instance token, whose
    ciphertext no longer opens: the same G3 trap on the Hardcover route."""
    with get_db() as db:
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', ?) "
                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (_stale(),))
        user_settings.put(db, admin_user["id"], "hardcover_token", "own-token")
    free = _post_probed(admin_client, monkeypatch, "/api/account/hardcover", {"clear": "on"})
    assert free and all(free), free
