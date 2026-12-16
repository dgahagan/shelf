"""The "Installed app opens on" control: the Account page and its save route.

The client fixtures are one TestClient (G173), so a two-user test re-mints the
cookie with `signed_in`. A refusal answers 200 with `ok: false` and leaves the
row alone.
"""

import re

import pytest

from app import start_page
from app.database import get_db
from app.services import user_settings
from tests.conftest import signed_in
from tests.test_features_gate import off


def _stored(user):
    with get_db() as db:
        return user_settings.get(db, user["id"], start_page.SETTING_KEY)


def _store(user, name):
    with get_db() as db:
        user_settings.put(db, user["id"], start_page.SETTING_KEY, name)


def _options(html):
    select = re.search(r'<select id="account-start-page".*?</select>', html, re.S).group(0)
    return re.findall(r'<option value="([^"]*)"', select)


def _save(client, value):
    return client.post("/api/account/start-page", data={"start_page": value}).json()


@pytest.mark.parametrize("fixture, expected", [
    ("admin_client", ["store", "home", "browse", "scan"]),
    ("editor_client", ["store", "home", "browse", "scan"]),
    ("viewer_client", ["store", "home", "browse"]),
])
def test_the_page_lists_the_open_pages(request, fixture, expected):
    html = request.getfixturevalue(fixture).get("/account").text
    assert _options(html) == expected
    assert 'data-testid="account-start-page-hint"' in html
    assert 'aria-describedby="account-start-page-hint"' in html


def test_store_off_lists_no_store_and_no_hint(admin_client):
    off("store")
    html = admin_client.get("/account").text
    assert _options(html) == ["home", "browse", "scan"]
    assert "account-start-page-hint" not in html


def test_the_root_names_the_page_in_effect(admin_client):
    assert 'data-start-page="store"' in admin_client.get("/account").text


def test_a_stored_name_is_the_one_in_effect(admin_client, admin_user):
    _store(admin_user, "browse")
    assert 'data-start-page="browse"' in admin_client.get("/account").text


def test_a_viewer_with_scan_stored_sees_store(client, viewer_user):
    _store(viewer_user, "scan")
    signed_in(client, viewer_user)
    assert 'data-start-page="store"' in client.get("/account").text


def test_the_save_lands_and_start_follows_it(viewer_client, viewer_user):
    assert _save(viewer_client, "browse") == {"ok": True, "message": "Start page saved"}
    assert _stored(viewer_user) == "browse"
    resp = viewer_client.get("/start", follow_redirects=False)
    assert resp.headers["location"] == "/browse"


def test_choosing_store_stores_the_word(admin_client, admin_user):
    _store(admin_user, "home")
    assert _save(admin_client, "store")["ok"] is True
    assert _stored(admin_user) == "store"


@pytest.mark.parametrize("value", ["", "nope", "../../evil", "Store"])
def test_an_unknown_or_empty_name_is_refused(admin_client, admin_user, value):
    _store(admin_user, "home")
    assert _save(admin_client, value) == {"ok": False, "message": "That page is not available"}
    assert _stored(admin_user) == "home"


def test_scan_from_a_viewer_is_refused(viewer_client, viewer_user):
    assert _save(viewer_client, "scan")["ok"] is False
    assert _stored(viewer_user) == ""


def test_store_with_the_feature_off_is_refused(admin_client, admin_user):
    off("store")
    assert _save(admin_client, "store")["ok"] is False
    assert _stored(admin_user) == ""


def test_the_control_stays_with_i18n_off(admin_client, monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "off")  # G166
    html = admin_client.get("/account").text
    assert 'data-testid="account-language"' not in html
    assert _options(html) == ["store", "home", "browse", "scan"]
