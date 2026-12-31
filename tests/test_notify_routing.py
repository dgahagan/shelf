"""Which saved URLs a library's digest reaches (Households 3, notify routing).

`notify.server_wide_reaches`, `notify.notify_targets` and
`notify.library_label`, plus the ntfy `X-Title` encoding a library-labelled
title needs.
"""
import base64
import json

import httpx
import pytest
import respx

from app.crypto import encrypt_value, get_encryption_key
from app.database import get_db
from app.services import notify, user_settings
from tests.conftest import _add_member, _create_user

SERVER_URL = "https://ntfy.example/server-topic"


@pytest.fixture
def riverside():
    """A second library, household 2."""
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Riverside')")


def _user(name, role="viewer"):
    """A committed user; `role` is the gate role ("admin" makes a server
    admin who owns library 1, anything else a non-admin)."""
    return _create_user(name, "password123", name.title(), role)["id"]


def _member(uid, hid, role):
    with get_db() as db:
        _add_member(db, uid, household_id=hid, role=role)


def _set_role(uid, hid, role):
    with get_db() as db:
        db.execute(
            "UPDATE household_members SET role = ? WHERE user_id = ? AND household_id = ?",
            (role, uid, hid),
        )


def _personal(uid, url, fmt=None):
    with get_db() as db:
        user_settings.put(db, uid, "notify_url", url)
        if fmt:
            user_settings.put(db, uid, "notify_format", fmt)


def _server_wide(url, fmt=None):
    with get_db() as db:
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('notify_url', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (encrypt_value(url, get_encryption_key()),),
        )
        if fmt:
            db.execute(
                "INSERT INTO settings (key, value) VALUES ('notify_format', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (fmt,),
            )


def _reaches(hid):
    with get_db() as db:
        return notify.server_wide_reaches(db, hid)


def _targets(hid):
    with get_db() as db:
        return notify.notify_targets(db, hid)


# --- 1. server_wide_reaches -------------------------------------------------


class TestServerWideReaches:
    def test_true_where_a_server_admin_owns_the_library(self, riverside):
        admin = _user("admin", "admin")
        _member(admin, 2, "owner")
        assert _reaches(2) is True

    def test_true_where_a_server_admin_is_a_member(self, riverside):
        admin = _user("admin", "admin")
        _member(admin, 2, "member")
        assert _reaches(2) is True

    def test_false_where_a_server_admin_is_only_a_viewer(self, riverside):
        admin = _user("admin", "admin")
        _member(admin, 2, "viewer")
        assert _reaches(2) is False

    def test_false_where_the_server_admin_holds_no_row(self, riverside):
        _user("admin", "admin")
        assert _reaches(1) is True
        assert _reaches(2) is False

    def test_false_where_the_owner_is_not_a_server_admin(self, riverside):
        owner = _user("olive")
        _member(owner, 2, "owner")
        assert _reaches(2) is False

    def test_the_flag_decides_not_the_legacy_role_column(self, riverside):
        """`membership.set_server_admin` writes only `is_server_admin`, so the
        two columns can diverge (G120)."""
        flagged = _user("flagged")
        _member(flagged, 2, "owner")
        legacy = _user("legacy")
        _member(legacy, 2, "member")
        with get_db() as db:
            db.execute("UPDATE users SET role = 'viewer', is_server_admin = 1 WHERE id = ?", (flagged,))
            db.execute("UPDATE users SET role = 'admin', is_server_admin = 0 WHERE id = ?", (legacy,))
        assert _reaches(2) is True
        with get_db() as db:
            db.execute("UPDATE users SET is_server_admin = 0 WHERE id = ?", (flagged,))
        assert _reaches(2) is False


# --- notify_targets -----------------------------------------------------------


class TestNotifyTargets:
    def test_owners_and_members_in_user_id_order_and_no_viewer(self, riverside):
        owner = _user("olive")
        member = _user("milo")
        viewer = _user("vera")
        _member(owner, 2, "owner")
        _member(member, 2, "member")
        _member(viewer, 2, "viewer")
        _personal(member, "https://hook.example/milo", "webhook")
        _personal(viewer, "https://ntfy.example/vera")
        _personal(owner, "https://ntfy.example/olive")
        assert owner < member
        assert _targets(2) == [
            ("https://ntfy.example/olive", "ntfy", "en"),
            ("https://hook.example/milo", "webhook", "en"),
        ]

    def test_a_viewer_here_who_owns_another_library_is_not_a_target(self, riverside):
        user = _user("olive")
        _set_role(user, 1, "owner")
        _member(user, 2, "viewer")
        _personal(user, "https://ntfy.example/olive")
        assert _targets(1) == [("https://ntfy.example/olive", "ntfy", "en")]
        assert _targets(2) == []

    def test_server_wide_only_where_a_server_admin_belongs(self, riverside):
        _user("admin", "admin")
        _server_wide(SERVER_URL, "webhook")
        assert _targets(1) == [(SERVER_URL, "webhook", "en")]
        assert _targets(2) == []

    def test_no_server_wide_pair_when_none_is_set(self, riverside):
        admin = _user("admin", "admin")
        _member(admin, 2, "owner")
        assert _targets(1) == []
        assert _targets(2) == []

    def test_a_member_url_equal_to_the_server_wide_one_is_sent_once(self, riverside):
        admin = _user("admin", "admin")
        _member(admin, 2, "owner")
        member = _user("milo")
        _member(member, 2, "member")
        _personal(member, SERVER_URL)
        _server_wide(f"  {SERVER_URL} \n")
        assert _targets(2) == [(SERVER_URL, "ntfy", "en")]

    def test_a_padded_url_is_returned_stripped_and_the_clean_twin_is_not_lost(self, riverside):
        first = _user("alma")
        second = _user("bert")
        _member(first, 2, "owner")
        _member(second, 2, "member")
        _personal(second, SERVER_URL)
        # `user_settings.put` strips, so a padded row is a legacy one: write it raw.
        with get_db() as db:
            db.execute(
                "INSERT INTO user_settings (user_id, key, value) VALUES (?, 'notify_url', ?)",
                (first, encrypt_value(f"  {SERVER_URL} \n", get_encryption_key())),
            )
        assert _targets(2) == [(SERVER_URL, "ntfy", "en")]

    def test_a_demotion_applies_on_the_next_call(self, riverside):
        member = _user("milo")
        _member(member, 2, "member")
        _personal(member, "https://ntfy.example/milo")
        assert _targets(2) == [("https://ntfy.example/milo", "ntfy", "en")]
        _set_role(member, 2, "viewer")
        assert _targets(2) == []

    def test_a_call_writes_nothing(self, riverside):
        admin = _user("admin", "admin")
        _member(admin, 2, "member")
        _personal(admin, "https://ntfy.example/admin")
        _server_wide(SERVER_URL)

        def counts():
            with get_db() as db:
                return tuple(
                    db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                    for t in ("log_entries", "user_settings", "settings")
                )

        before = counts()
        assert _targets(2) == [("https://ntfy.example/admin", "ntfy", "en"), (SERVER_URL, "ntfy", "en")]
        assert counts() == before


# --- library_label -------------------------------------------------------------


def test_library_label_is_none_with_one_library():
    with get_db() as db:
        assert notify.library_label(db, 1) is None


def test_library_label_names_the_library_with_two(riverside):
    with get_db() as db:
        assert notify.library_label(db, 2) == "Riverside"


# --- the ntfy title encoding ------------------------------------------------------


def _decode_encoded_word(value: str) -> str:
    assert value.startswith("=?UTF-8?B?") and value.endswith("?=")
    return base64.b64decode(value[len("=?UTF-8?B?"):-2]).decode("utf-8")


class TestNtfyTitleEncoding:
    @pytest.mark.asyncio
    @respx.mock
    async def test_a_non_ascii_title_is_sent_as_an_encoded_word(self):
        route = respx.post("https://ntfy.example/topic").mock(return_value=httpx.Response(200))
        title = "Shelf · Riverside: 3 price drops"
        ok = await notify.send_notification("https://ntfy.example/topic", title, "body · ü", "ntfy")
        assert ok is True
        assert route.call_count == 1
        req = route.calls[0].request
        header = req.headers.raw  # the bytes on the wire, before any decode
        sent = dict((k.lower(), v) for k, v in header)[b"x-title"].decode("ascii")
        assert _decode_encoded_word(sent) == title
        assert req.content == "body · ü".encode()

    @pytest.mark.asyncio
    @respx.mock
    async def test_an_ascii_title_is_sent_byte_for_byte(self):
        route = respx.post("https://ntfy.example/topic").mock(return_value=httpx.Response(200))
        title = "Shelf: 3 price drops"
        assert await notify.send_notification("https://ntfy.example/topic", title, "m", "ntfy")
        raw = dict((k.lower(), v) for k, v in route.calls[0].request.headers.raw)
        assert raw[b"x-title"] == title.encode("ascii")

    @pytest.mark.asyncio
    @respx.mock
    async def test_the_webhook_body_carries_the_raw_title(self):
        route = respx.post("https://hook.example/x").mock(return_value=httpx.Response(204))
        title = "Shelf · Riverside: 3 price drops"
        assert await notify.send_notification("https://hook.example/x", title, "m", "webhook")
        assert json.loads(route.calls[0].request.content) == {"title": title, "message": "m"}
