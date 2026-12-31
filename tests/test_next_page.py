"""The message a save leaves for the page that opens next (app/next_page.py)."""
from urllib.parse import unquote

import pytest

import app.config
from app import next_page
from tests.conftest import _insert_borrower, _insert_item

HTMX = {"HX-Request": "true"}
FORM = {"Accept": "text/html,*/*;q=0.8"}  # as a browser sends a plain form


def _said(resp):
    value = resp.cookies.get(next_page.COOKIE)
    return value and unquote(value)


@pytest.fixture
def post(admin_client):
    def post_(path, data=None, headers=None):
        return admin_client.post(path, data=data or {}, headers=headers or FORM, follow_redirects=False)
    return post_


@pytest.mark.parametrize("headers", [FORM, HTMX], ids=["plain", "htmx"])
def test_a_saved_setting_and_a_saved_item_say_so(post, db, headers):
    item = _insert_item(db, title="Said Book")
    db.commit()
    assert _said(post("/api/settings/trash", {"trash_retention_days": "90"}, headers)) == "Saved"
    assert _said(post(f"/api/items/{item}", {"title": "Said Book", "media_type": "book"}, headers)) == "Saved"


@pytest.mark.parametrize("headers", [FORM, HTMX], ids=["plain", "htmx"])
def test_a_refusal_says_nothing_for_the_next_page(post, db, headers):
    item = _insert_item(db, title="Said Book")
    db.commit()
    assert _said(post("/api/settings/trash", {"trash_retention_days": "x"}, headers)) is None
    assert _said(post(f"/api/items/{item}", {"title": "B", "media_type": "book", "isbn": "123"}, headers)) is None
    assert _said(post("/api/locations", {"name": " "}, headers)) is None


def test_a_location_says_what_happened_to_it(post, db):
    assert _said(post("/api/locations", {"name": "Attic"})) == "Location added"
    loc = db.execute("SELECT id FROM locations WHERE name = 'Attic'").fetchone()["id"]
    assert _said(post(f"/api/locations/{loc}/update", {"name": "Loft"})) == "Saved"
    assert _said(post(f"/api/locations/{loc}/delete")) == "Location deleted"


def test_lending_and_returning_say_so(post, db):
    item, borrower = _insert_item(db, title="Said Book"), _insert_borrower(db, name="Zoë")
    db.commit()
    path = f"/api/items/{item}/checkout"
    assert _said(post(path, {"borrower_id": borrower})) == "Lent to Zoë"
    assert _said(post(path, {"borrower_id": borrower})) is None  # lent already
    loan = db.execute("SELECT id FROM checkouts WHERE item_id = ?", (item,)).fetchone()["id"]
    assert _said(post(f"/api/checkouts/{loan}/checkin")) == "Returned from Zoë"
    assert _said(post(f"/api/checkouts/{loan}/checkin")) is None


def test_delete_leaves_a_message_for_a_page_and_a_toast_for_a_script(admin_client, db):
    """Browse deletes with fetch and stays; the item page leaves, and its toast with it."""
    a, b = _insert_item(db, title="Zoë; a=b"), _insert_item(db, title="Said Book", isbn="9781780041124")
    db.commit()
    left = admin_client.delete(f"/api/items/{a}", headers=HTMX)
    assert _said(left) == "Moved to Trash: Zoë; a=b" and "HX-Trigger" not in left.headers
    # A second tab was too late: nothing was moved, so nothing is said.
    late = admin_client.delete(f"/api/items/{a}", headers=HTMX)
    assert late.status_code == 200 and _said(late) is None and "HX-Trigger" not in late.headers
    stays = admin_client.delete(f"/api/items/{b}")
    assert _said(stays) is None and "Moved to Trash" in stays.headers["HX-Trigger"]


def test_the_cookie_is_short_lived_and_stays_under_the_base_path(post, monkeypatch):
    monkeypatch.setattr(app.config, "BASE_PATH", "/shelf")
    header = next(h for h in post("/api/settings/trash", {"trash_retention_days": "90"}).headers.get_list("set-cookie")
                  if h.startswith(next_page.COOKIE))
    assert "Path=/shelf;" in header and "Max-Age=20;" in header and "samesite=strict" in header.lower()


def test_a_script_that_stays_on_its_page_gets_no_message(post):
    assert _said(post("/api/settings/trash", {"trash_retention_days": "90"}, {"Accept": "*/*"})) is None


def _one(db, sql):
    return db.execute(sql).fetchone()[0]


def test_the_other_settings_forms_say_what_happened(admin_client, post, db):
    """Once each: as the message for the next page, and never as a toast too."""
    item = _insert_item(db, title="Said Book")
    db.commit()
    assert admin_client.post(f"/api/items/{item}/tags", data={"name": "said-tag"}).status_code == 200
    tag = _one(db, "SELECT id FROM tags WHERE name = 'said-tag'")
    steps = [
        (f"/api/tags/{tag}/update", {"name": "said-new", "media_type": ""}, "Saved"),
        (f"/api/tags/{tag}/delete", {}, "Tag deleted"),
        ("/api/borrowers", {"name": "Said Friend"}, "Borrower added"),
        ("/api/borrowers", {"name": "Said Friend"}, "That borrower is already in the list.&error"),
        ("/api/borrowers", {"name": " "}, "Enter a name.&error"),
        ("/api/platforms", {"name": "Said Console"}, "Platform added"),
        ("/api/platforms", {"name": "said console"}, "That platform is already in the list.&error"),
        ("/api/platforms", {"name": "!"},
         "A platform name needs at least one letter from A to Z or a digit.&error"),
        ("/api/share", {"scope": "wishlist", "expires_in": ""}, "Share link created"),
        ("/api/sync/audiobookshelf/schedule", {"interval": "off"}, "Saved"),
        ("/api/hardcover/schedule", {"interval": "off"}, "Saved"),
        ("/settings/version/updates", {"updates": ""}, "Saved"),
    ]
    borrower, platform, link = ("SELECT id FROM borrowers WHERE name = 'Said Friend'",
                                "SELECT id FROM game_platforms WHERE name = 'Said Console'",
                                "SELECT id FROM share_links")
    for path, data, said in steps:
        resp = post(path, data)
        assert (resp.status_code, _said(resp)) == (303, said), path
        assert "HX-Trigger" not in resp.headers
    for path, said in ((f"/api/borrowers/{_one(db, borrower)}/delete", "Borrower removed"),
                       (f"/api/platforms/{_one(db, platform)}/delete", "Platform removed"),
                       (f"/api/share/{_one(db, link)}/delete", "Share link revoked"),
                       (f"/api/tags/{tag}/delete", None)):
        assert _said(post(path)) == said, path
    assert _one(db, "SELECT COUNT(*) FROM borrowers") == 0


@pytest.mark.parametrize("path,data", [
    ("/logout", {}), ("/login", {"username": "admin", "password": "password123"}),
    ("/api/libraries/1/switch", {}), ("/reading-as", {"reader_id": ""}),
], ids=["sign-out", "sign-in", "library", "reader"])
def test_a_message_does_not_outlive_its_person(admin_client, path, data):
    def kept(resp):
        assert resp.status_code == 303, resp.text
        return [h for h in resp.headers.get_list("set-cookie") if h.startswith(next_page.COOKIE)]
    assert kept(admin_client.post(path, data=data, follow_redirects=False)) == []
    admin_client.cookies.set(next_page.COOKIE, "Moved%20to%20Trash%3A%20Diary")
    [gone] = kept(admin_client.post(path, data=data, follow_redirects=False))
    assert "Max-Age=0" in gone and "Path=/;" in gone


ROLE = "Your role in this library no longer allows this. Nothing was changed.&error"
ACCOUNT = "Your account no longer allows this. Nothing was changed.&error"


def _refused(client, path, headers, method="POST"):
    resp = client.request(method, path, headers=headers, follow_redirects=False)
    return resp.status_code, resp.headers.get("location"), _said(resp)


def test_a_refused_role_is_said_on_the_page_that_opens(viewer_client):
    for path, why in (("/api/locations", ROLE), ("/api/items/1/fetch-synopsis", ROLE), ("/api/platforms", ACCOUNT)):
        assert _refused(viewer_client, path, HTMX) == (403, None, why)
        # The browser shows the answer to a plain form as a page. The address is fixed.
        for more in ({}, {"Sec-Fetch-Mode": "navigate"}, {"Referer": "https://evil.example/"}):
            assert _refused(viewer_client, path, {**FORM, **more}) == (303, "/login", why)
    assert _refused(viewer_client, "/api/export/archive", FORM, "GET") == (303, "/login", ROLE)  # a link
    assert _refused(viewer_client, "/settings/version/updates", FORM) == (303, "/browse", ACCOUNT)


@pytest.mark.parametrize("headers", [
    {}, {"Accept": "*/*"}, {"Accept": "application/json"},
    {**FORM, "Sec-Fetch-Mode": "cors"}, {**FORM, "Sec-Fetch-Mode": "same-origin"},
])
def test_a_script_gets_the_bare_refusal(viewer_client, headers):
    resp = viewer_client.post("/api/locations", headers=headers, follow_redirects=False)
    assert (resp.status_code, resp.text, _said(resp)) == (403, "Forbidden", None)


def test_opening_a_page_without_the_role_says_nothing(viewer_client):
    """Nobody pressed anything that could have changed something."""
    assert _refused(viewer_client, "/settings", FORM, "GET") == (303, "/browse", None)
