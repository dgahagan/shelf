"""Refused proxy sign-ins are logged once a minute per peer (T7).

One WARNING per `(peer, reason)` per 60 seconds, through the one log sanitiser
(`auth_routes._log_name`). An absent header and a good sign-in log nothing.
Seeded rows are committed before the first request (G48). Time is moved by
rewriting the stored monotonic stamp, never by `0.0` (G171).
"""

import logging
import time

import pytest
from fastapi.testclient import TestClient

from app import proxy_trust
from app.database import get_db
from tests.conftest import PROXY_PEER, _create_user

HEADER = "Remote-User"
OTHER_PEER = "10.0.0.6"
LOGGER = "app.proxy_trust"


@pytest.fixture
def member():
    return _create_user("member", "password123", "Member", "editor")


@pytest.fixture
def server_admin():
    return _create_user("admin", "password123", "Admin User", "admin")


def _lines(caplog):
    return [r.getMessage() for r in caplog.records
            if r.name == LOGGER and r.levelno == logging.WARNING]


def _two(c, headers):
    c.get("/", headers=headers, follow_redirects=False)
    c.get("/", headers=headers, follow_redirects=False)


CASES = {
    "unknown_user": [(HEADER, "stranger")],
    "duplicated": [(HEADER, "a"), (HEADER, "b")],
    "malformed": [(HEADER, "a,b")],
}


@pytest.mark.parametrize("reason", sorted(CASES))
def test_each_reason_logs_once_for_two_requests(proxied_client, member, caplog, reason):
    caplog.set_level(logging.WARNING)
    hdrs = CASES[reason]
    proxied_client.get("/", headers=hdrs, follow_redirects=False)
    proxied_client.get("/", headers=hdrs, follow_redirects=False)
    lines = _lines(caplog)
    assert len(lines) == 1
    assert reason in lines[0] and PROXY_PEER in lines[0]


def test_an_admin_without_the_opt_in_logs_once(proxied_client, server_admin, caplog):
    caplog.set_level(logging.WARNING)
    _two(proxied_client, {HEADER: "admin"})
    lines = _lines(caplog)
    assert len(lines) == 1 and "admin_not_allowed" in lines[0] and "'admin'" in lines[0]


def test_a_second_peer_logs_its_own(proxied_client, member, caplog):
    caplog.set_level(logging.WARNING)
    _two(proxied_client, {HEADER: "stranger"})
    # Only the trusted proxy reaches the reporter over HTTP, so the second
    # peer's key is driven through the reporter itself.
    assert proxy_trust.note_refusal(OTHER_PEER, "unknown_user", "'x'", "1.2.3.4")
    assert not proxy_trust.note_refusal(OTHER_PEER, "unknown_user", "'x'", "1.2.3.4")
    assert len(_lines(caplog)) == 2


def test_the_line_logs_again_after_the_interval(proxied_client, member, caplog):
    caplog.set_level(logging.WARNING)
    _two(proxied_client, {HEADER: "stranger"})
    key = (PROXY_PEER, "unknown_user")
    proxy_trust._last_refusal[key] = time.monotonic() - 61
    proxied_client.get("/", headers={HEADER: "stranger"}, follow_redirects=False)
    assert len(_lines(caplog)) == 2


def test_the_store_is_bounded():
    for i in range(proxy_trust.REFUSAL_MAX_KEYS + 50):
        proxy_trust.note_refusal(f"h{i}", "malformed", "'x'", "c")
    assert len(proxy_trust._last_refusal) == proxy_trust.REFUSAL_MAX_KEYS
    assert ("h0", "malformed") not in proxy_trust._last_refusal


def test_a_long_value_is_cut_and_marked(proxied_client, member, caplog):
    caplog.set_level(logging.WARNING)
    proxied_client.get("/", headers={HEADER: "x" * 200}, follow_redirects=False)
    (line,) = _lines(caplog)
    assert "'" + "x" * 64 + "' (truncated)" in line
    assert "x" * 65 not in line


def test_a_name_with_a_newline_cannot_start_a_log_line(caplog):
    from app.auth import Identity
    from app.routers.auth_routes import _log_name

    class Req:
        scope = {"shelf.socket_peer": (PROXY_PEER, 1)}
        client = None

    caplog.set_level(logging.WARNING)
    ident = Identity(user=None, via=None, refusal="unknown_user", proxy_peer=True,
                     name="bob\nWARNING forged")
    assert proxy_trust.report_refusal(Req, ident, _log_name)
    (line,) = _lines(caplog)
    assert "\n" not in line and "bob\\nWARNING forged" in line


def test_control_characters_in_a_bad_header_cannot_forge_a_line(proxied_client, member, caplog):
    caplog.set_level(logging.WARNING)
    proxied_client.get("/", headers={HEADER: "a\x01b\x7fc, forged"}, follow_redirects=False)
    (line,) = _lines(caplog)
    assert "\n" not in line and "\x01" not in line and "\x7f" not in line


def test_absent_header_and_good_sign_in_log_nothing(proxied_client, member, caplog):
    caplog.set_level(logging.WARNING)
    proxied_client.get("/", follow_redirects=False)
    proxied_client.get("/", headers={HEADER: "member"}, follow_redirects=False)
    assert _lines(caplog) == []


def test_a_direct_peer_with_a_bad_header_logs_nothing(member, caplog):
    from app.main import app
    caplog.set_level(logging.WARNING)
    c = TestClient(app, base_url="https://testserver", client=("192.168.1.20", 40000))
    c.get("/", headers={HEADER: "stranger"}, follow_redirects=False)
    assert _lines(caplog) == []


def test_a_refused_join_through_the_proxy_reports(proxied_client, member, caplog):
    from app import household
    from app.services import invites
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    with household.household_scope(None), get_db() as db:
        token = invites.create(db, 2, "member", created_by=member["id"])["token"]
    caplog.set_level(logging.WARNING)
    for _ in range(2):
        resp = proxied_client.get(f"/join/{token}", headers={HEADER: "stranger"}, follow_redirects=False)
        assert resp.status_code == 403
    lines = _lines(caplog)
    assert len(lines) == 1 and "unknown_user" in lines[0]
