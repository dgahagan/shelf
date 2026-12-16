"""GET /start: the address the installed app opens, and where it sends each person.

Every request uses `follow_redirects=False` and an exact `location` (G102:
`/store` and `/start` share a prefix, so `startswith` cannot tell them apart).
The client fixtures are one TestClient (G173), so a two-user test re-mints the
cookie with `signed_in` between requests.
"""

import json

import pytest

from app import start_page
from app.database import get_db
from app.services import membership, user_settings
from tests.conftest import _create_user, signed_in
from tests.test_features_gate import off


def _store(user, name):
    with get_db() as db:
        user_settings.put(db, user["id"], start_page.SETTING_KEY, name)


def _stored(user):
    with get_db() as db:
        return user_settings.get(db, user["id"], start_page.SETTING_KEY)


def _go(client):
    return client.get("/start", follow_redirects=False)


def _lands(resp, path):
    assert resp.status_code == 303
    assert resp.headers["location"] == path
    assert resp.headers["cache-control"] == "no-store"


def test_no_row_goes_to_store(admin_client):
    _lands(_go(admin_client), "/store")


def test_no_row_goes_to_store_for_editor(editor_client):
    _lands(_go(editor_client), "/store")


def test_no_row_goes_to_store_for_viewer(viewer_client):
    _lands(_go(viewer_client), "/store")


@pytest.mark.parametrize("name,path", [
    ("store", "/store"), ("home", "/"), ("browse", "/browse"), ("scan", "/scan"),
])
def test_each_stored_name_reaches_its_page(admin_client, admin_user, name, path):
    _store(admin_user, name)
    _lands(_go(admin_client), path)


def test_two_users_each_get_their_own_page(client, admin_user):
    other = _create_user("second", "password123", "Second", "editor")
    _store(admin_user, "browse")
    _store(other, "home")
    signed_in(client, admin_user)
    _lands(_go(client), "/browse")
    signed_in(client, other)
    _lands(_go(client), "/")
    signed_in(client, admin_user)
    _lands(_go(client), "/browse")


def test_unknown_stored_value_reads_as_not_set(admin_client, admin_user):
    _store(admin_user, "../../evil")
    _lands(_go(admin_client), "/store")
    assert _stored(admin_user) == "../../evil"


def test_scan_for_a_viewer_goes_to_store_and_keeps_the_row(client, viewer_user):
    _store(viewer_user, "scan")
    signed_in(client, viewer_user)
    _lands(_go(client), "/store")
    assert _stored(viewer_user) == "scan"
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        membership.set_role(db, 1, viewer_user["id"], "member")
    # Role resolves from the membership on the next request (G120).
    _lands(_go(client), "/scan")


def test_store_off_goes_home(admin_client):
    off("store")
    _lands(_go(admin_client), "/")


def test_store_off_overrides_a_stored_store(admin_client, admin_user):
    _store(admin_user, "store")
    off("store")
    _lands(_go(admin_client), "/")
    assert _stored(admin_user) == "store"


def test_a_hidden_tab_is_still_open(admin_client, admin_user):
    from app.nav import invalidate_cache
    with get_db() as db:
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('nav_hidden_tabs', ?)",
            (json.dumps(["store", "scan"]),),
        )
    invalidate_cache()
    _lands(_go(admin_client), "/store")
    _store(admin_user, "scan")
    _lands(_go(admin_client), "/scan")


def test_signed_out_goes_to_login(client, admin_user):
    # With no user at all the app sends everyone to /setup instead.
    resp = _go(client)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login?next=start"


def test_choices_follow_role_and_feature(admin_user, viewer_user):
    admin = {**admin_user}
    viewer = {**viewer_user}
    assert [c["name"] for c in start_page.choices(admin)] == ["store", "home", "browse", "scan"]
    assert [c["name"] for c in start_page.choices(viewer)] == ["store", "home", "browse"]
    off("store")
    assert [c["name"] for c in start_page.choices(admin)] == ["home", "browse", "scan"]
