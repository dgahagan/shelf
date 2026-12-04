"""Borrow-request notifications (`app/services/borrow_notify.py`).

A new request goes to the item's library's own people; a decision goes to the
requester's own URL and never to the server-wide one. `send_notification` is
replaced by a recorder (G115: calls are recorded, a raising stub alone would
prove nothing). The unit suite never runs the real background send; the live
drive does (G33).
"""

import logging
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest
import respx

from app import household
from app.database import get_db
from app.services import user_settings
from tests.conftest import (
    _create_user,
    _insert_borrow_request,
    _insert_item,
    signed_in,
)

SERVER_URL = "https://server.example/topic"
MIA_URL = "https://mia.example/topic"
MAX_URL = "https://max.example/topic"
VIC_URL = "https://vic.example/topic"
SECRET_URL = "https://u:pw@secret.example/private-topic?auth=tok"


@contextmanager
def _seed(hid=1):
    with household.household_scope(hid), household.user_scope(None), get_db() as db:
        yield db


def _put(uid, url, fmt=None):
    with get_db() as db:
        user_settings.put(db, uid, "notify_url", url)
        if fmt:
            user_settings.put(db, uid, "notify_format", fmt)


def _server_wide(url):
    from app.crypto import encrypt_value, get_encryption_key

    with get_db() as db:
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('notify_url', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (encrypt_value(url, get_encryption_key()),),
        )


def _statuses():
    with household.household_scope(None), get_db() as db:
        return [r["status"] for r in db.execute("SELECT status FROM borrow_requests ORDER BY id")]


@pytest.fixture
def people():
    """Two members and a viewer of library 1, each with a URL. No server admin."""
    p = {
        "mia": _create_user("mia", "password123", "Mia", "editor"),
        "max": _create_user("max", "password123", "Max", "editor"),
        "vic": _create_user("vic", "password123", "Vic", "viewer"),
    }
    _put(p["mia"]["id"], MIA_URL)
    _put(p["max"]["id"], MAX_URL, "webhook")
    _put(p["vic"]["id"], VIC_URL)
    return p


@pytest.fixture
def book(people):
    with _seed() as db:
        return _insert_item(db, title="Dune", isbn="9780000000101")


@pytest.fixture
def pending(people, book):
    with _seed() as db:
        return _insert_borrow_request(db, book, people["vic"]["id"], note="secret note")


@pytest.fixture
def sent():
    """Record every send; each call also notes the request statuses a fresh
    connection sees at that moment."""
    calls = []

    async def recorder(url, title, message, fmt="ntfy"):
        calls.append({"url": url, "title": title, "body": message, "fmt": fmt,
                      "statuses": _statuses()})
        return True

    with patch("app.services.notify.send_notification", new=recorder):
        yield calls


def _post(client, path, data=None):
    return client.post(path, data=data or {}, follow_redirects=False)


def _own_library(uid, hid=2):
    """Make `uid` the owner of a library of their own (household `hid`)."""
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (?, 'Own')", (hid,))
        db.execute("INSERT INTO household_members (household_id, user_id, role) "
                   "VALUES (?, ?, 'owner')", (hid, uid))


def _rename_library(name="Riverside"):
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Other')")
        db.execute("UPDATE households SET name = ? WHERE id = 1", (name,))


class TestNewRequest:
    def test_goes_to_each_member_url_and_not_the_server_wide_one(self, client, people, book, sent):
        _server_wide(SERVER_URL)
        signed_in(client, people["vic"])
        resp = _post(client, f"/api/items/{book}/borrow-request", {"note": "secret note"})

        assert resp.status_code == 303
        assert [(c["url"], c["fmt"]) for c in sent] == [(MIA_URL, "ntfy"), (MAX_URL, "webhook")]
        assert all(c["title"] == "Shelf: borrow request" for c in sent)
        assert all(c["body"] == "Dune — requested by Vic" for c in sent)
        assert all("secret note" not in c["body"] for c in sent)

    def test_the_server_wide_url_is_added_when_a_server_admin_is_a_member(self, client, people, book, sent):
        _server_wide(SERVER_URL)
        _create_user("root", "password123", "Root", "admin")
        signed_in(client, people["vic"])
        _post(client, f"/api/items/{book}/borrow-request")

        assert [c["url"] for c in sent] == [MIA_URL, MAX_URL, SERVER_URL]

    def test_a_viewer_is_not_a_target(self, client, people, book, sent):
        signed_in(client, people["vic"])
        _post(client, f"/api/items/{book}/borrow-request")
        assert VIC_URL not in [c["url"] for c in sent]

    def test_a_duplicate_request_sends_nothing(self, client, people, book, pending, sent):
        signed_in(client, people["vic"])
        resp = _post(client, f"/api/items/{book}/borrow-request")
        assert resp.status_code == 303
        assert sent == []

    def test_a_refused_request_sends_nothing(self, client, people, book, sent):
        signed_in(client, people["mia"])
        assert _post(client, f"/api/items/{book}/borrow-request").status_code == 403
        assert sent == []

    def test_a_non_ascii_library_name_reaches_the_sender_unchanged(self, client, people, book, sent):
        _rename_library("Rivière · Nord")
        signed_in(client, people["vic"])
        _post(client, f"/api/items/{book}/borrow-request")
        assert {c["title"] for c in sent} == {"Shelf · Rivière · Nord: borrow request"}

    @respx.mock
    def test_the_real_sender_puts_an_ascii_header_on_the_wire(self, client, people, book):
        _rename_library("Rivière")
        route = respx.post(MIA_URL).mock(return_value=httpx.Response(200))
        respx.post(MAX_URL).mock(return_value=httpx.Response(200))
        signed_in(client, people["vic"])
        _post(client, f"/api/items/{book}/borrow-request")

        header = route.calls[0].request.headers["x-title"]
        assert header.isascii() and header.startswith("=?UTF-8?B?")
        import base64
        assert base64.b64decode(header[10:-2]).decode() == "Shelf · Rivière: borrow request"

    def test_the_row_is_committed_when_the_first_send_starts(self, client, people, book, sent):
        signed_in(client, people["vic"])
        _post(client, f"/api/items/{book}/borrow-request")
        assert sent and all(c["statuses"] == ["pending"] for c in sent)


class TestDecision:
    def test_approve_goes_to_the_requesters_own_url_only(self, client, people, book, pending, sent):
        _server_wide(SERVER_URL)
        _create_user("root", "password123", "Root", "admin")
        _put(people["vic"]["id"], VIC_URL)
        # The requester must be an owner or member somewhere now.
        with get_db() as db:
            db.execute("UPDATE household_members SET role = 'member' WHERE user_id = ?",
                       (people["vic"]["id"],))
        signed_in(client, people["mia"])
        resp = _post(client, f"/api/borrow-requests/{pending}/approve", {"due_days": "7"})

        assert resp.status_code == 303
        [call] = sent
        assert call["url"] == VIC_URL
        assert call["title"] == "Shelf: borrow request approved"
        assert call["body"].startswith("Dune — approved, due ")
        assert call["statuses"] == ["approved"]

    def test_decline_carries_the_reply_and_the_label(self, client, people, book, pending, sent):
        _rename_library("Riverside")
        with get_db() as db:
            db.execute("UPDATE household_members SET role = 'member' WHERE user_id = ?",
                       (people["vic"]["id"],))
        signed_in(client, people["mia"])
        _post(client, f"/api/borrow-requests/{pending}/decline", {"reply": "not this week"})

        [call] = sent
        assert call["url"] == VIC_URL
        assert call["title"] == "Shelf · Riverside: borrow request declined"
        assert call["body"] == "Dune — declined: not this week"

    def test_decline_without_a_reply(self, client, people, book, pending, sent):
        with get_db() as db:
            db.execute("UPDATE household_members SET role = 'owner' WHERE user_id = ?",
                       (people["vic"]["id"],))
        signed_in(client, people["mia"])
        _post(client, f"/api/borrow-requests/{pending}/decline")
        assert [c["body"] for c in sent] == ["Dune — declined"]

    def test_a_requester_who_is_only_a_viewer_hears_nothing(self, client, people, book, pending, sent):
        signed_in(client, people["mia"])
        _post(client, f"/api/borrow-requests/{pending}/approve")
        assert sent == []
        assert _statuses() == ["approved"]

    def test_a_requester_with_no_url_hears_nothing(self, client, people, book, pending, sent):
        with get_db() as db:
            db.execute("UPDATE household_members SET role = 'member' WHERE user_id = ?",
                       (people["vic"]["id"],))
            user_settings.clear(db, people["vic"]["id"], "notify_url")
        _server_wide(SERVER_URL)
        signed_in(client, people["mia"])
        _post(client, f"/api/borrow-requests/{pending}/decline")
        assert sent == []

    def test_the_server_wide_url_is_never_called_for_a_decision(self, client, people, book, pending, sent):
        """codex-M2: the requester is eligible (a viewer here, an owner of a
        library of their own, with a URL), and so is the server-wide URL (a
        server admin is a member here). The decline reaches the requester
        only: not the library's people, not the server-wide URL."""
        _server_wide(SERVER_URL)
        _create_user("root", "password123", "Root", "admin")
        _own_library(people["vic"]["id"])
        signed_in(client, people["mia"])
        _post(client, f"/api/borrow-requests/{pending}/decline")
        assert [c["url"] for c in sent] == [VIC_URL]

    def test_a_viewer_only_requester_hears_nothing_even_with_a_server_wide_url(
            self, client, people, book, pending, sent):
        _server_wide(SERVER_URL)
        _create_user("root", "password123", "Root", "admin")
        signed_in(client, people["mia"])
        _post(client, f"/api/borrow-requests/{pending}/decline")
        assert sent == []

    def test_a_requester_who_left_the_library_hears_nothing(self, client, people, book, pending, sent):
        """gemini-F2: declining a departed requester's stale request clears it
        silently, though they still own a library of their own with a URL."""
        _own_library(people["vic"]["id"])
        with get_db() as db:
            db.execute("DELETE FROM household_members WHERE user_id = ? AND household_id = 1",
                       (people["vic"]["id"],))
        signed_in(client, people["mia"])
        resp = _post(client, f"/api/borrow-requests/{pending}/decline", {"reply": "cleared"})
        assert resp.status_code == 303
        assert _statuses() == ["declined"]
        assert sent == []

    def test_a_decline_never_carries_a_title_made_private_since(self, client, people, book, pending, sent):
        """codex-B3: the owner declines from a page loaded before the item was
        renamed and made private. The requester hears the generic text."""
        _own_library(people["vic"]["id"])
        with get_db() as db:
            db.execute("UPDATE items SET title = 'Private renamed title', visibility = 'private' "
                       "WHERE id = ?", (book,))
        signed_in(client, people["mia"])
        resp = _post(client, f"/api/borrow-requests/{pending}/decline", {"reply": "no"})
        assert resp.headers["location"] == "/borrow-requests?notice=declined"
        assert [(c["url"], c["body"]) for c in sent] == [(VIC_URL, "an item — declined: no")]

    def test_a_refused_decision_sends_nothing(self, client, people, book, pending, sent):
        with get_db() as db:
            db.execute("UPDATE borrow_requests SET status = 'declined'")
        signed_in(client, people["mia"])
        _post(client, f"/api/borrow-requests/{pending}/approve")
        assert sent == []

    def test_cancel_sends_nothing(self, client, people, book, pending, sent):
        signed_in(client, people["vic"])
        resp = _post(client, f"/api/borrow-requests/{pending}/cancel")
        assert resp.status_code == 303
        assert sent == []


class TestAFailedSend:
    def test_the_second_target_is_still_sent_and_the_log_names_the_type_only(
            self, client, people, book, caplog):
        _put(people["mia"]["id"], SECRET_URL)
        calls = []

        async def flaky(url, title, message, fmt="ntfy"):
            calls.append(url)
            if len(calls) == 1:
                raise RuntimeError(f"boom {url}")
            return True

        signed_in(client, people["vic"])
        with patch("app.services.notify.send_notification", new=flaky), \
                caplog.at_level(logging.WARNING):
            resp = _post(client, f"/api/items/{book}/borrow-request")

        assert resp.status_code == 303
        assert calls == [SECRET_URL, MAX_URL]
        assert _statuses() == ["pending"]
        text = caplog.text
        assert "Borrow-request notification failed: RuntimeError" in text
        for secret in (SECRET_URL, "u:pw@", "?auth=tok", "private-topic"):
            assert secret not in text

    def test_a_failed_approval_send_leaves_the_loan_and_the_status(
            self, client, people, book, pending):
        with get_db() as db:
            db.execute("UPDATE household_members SET role = 'member' WHERE user_id = ?",
                       (people["vic"]["id"],))

        async def boom(*a, **k):
            raise RuntimeError("x")

        signed_in(client, people["mia"])
        with patch("app.services.notify.send_notification", new=boom):
            resp = _post(client, f"/api/borrow-requests/{pending}/approve")
        assert resp.status_code == 303
        assert _statuses() == ["approved"]
        with household.household_scope(None), get_db() as db:
            assert db.execute("SELECT COUNT(*) FROM checkouts").fetchone()[0] == 1

    def test_unreadable_targets_log_one_warning_and_change_nothing(
            self, client, people, book, sent, caplog):
        signed_in(client, people["vic"])
        with patch("app.services.notify.notify_targets", side_effect=ValueError("db " + SECRET_URL)), \
                caplog.at_level(logging.WARNING):
            resp = _post(client, f"/api/items/{book}/borrow-request")
        assert resp.status_code == 303
        assert sent == []
        assert caplog.text.count("targets unreadable: ValueError") == 1
        assert "u:pw@" not in caplog.text and "?auth=tok" not in caplog.text
        assert _statuses() == ["pending"]


@pytest.mark.asyncio
async def test_an_approved_requests_overdue_reminder_routes_by_lent_by(client, people, book, pending):
    from app.main import check_loan_reminders

    with get_db() as db:
        db.execute("UPDATE household_members SET role = 'member' WHERE user_id = ?",
                   (people["vic"]["id"],))
    signed_in(client, people["mia"])
    with patch("app.services.notify.send_notification", new=_noop):
        _post(client, f"/api/borrow-requests/{pending}/approve", {"due_days": "1"})
    with get_db() as db:
        db.execute("UPDATE checkouts SET due_date = date('now', '-30 days'), "
                   "checked_out = datetime('now', '-40 days')")
    calls = []

    async def recorder(url, title, message, fmt="ntfy"):
        calls.append((url, message))
        return True

    with patch("app.services.notify.send_notification", new=recorder):
        assert await check_loan_reminders() is True
    assert [c[0] for c in calls] == [MIA_URL]
    assert "Dune" in calls[0][1]


async def _noop(*a, **k):
    return True
