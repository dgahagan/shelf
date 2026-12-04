"""The visibility control on the edit form and the Private badge on the item page.

The round-trip pins post what the form rendered, scraped from the HTML (G36).
One `TestClient` (G173): users are created first and each test switches
identity with `signed_in`.
"""

import re

import pytest

from app.database import get_db
from tests.conftest import _create_user, _insert_item, signed_in
from tests.test_items import _rendered_form

BULK = "/api/items/bulk-visibility"


@pytest.fixture
def people(client):
    return {
        "owner": _create_user("owner", "password123", "Owner", "admin"),
        "member": _create_user("member", "password123", "Member", "editor"),
        "viewer": _create_user("viewer", "password123", "Viewer", "viewer"),
    }


def _row(item_id, *cols):
    with get_db() as conn:
        return conn.execute(f"SELECT {', '.join(cols)} FROM items WHERE id = ?", (item_id,)).fetchone()


def _select(html):
    m = re.search(r'<select id="visibility" name="visibility"[^>]*>(.*?)</select>', html, re.S)
    assert m, "the edit form must render the visibility select"
    return m.group(1)


@pytest.mark.parametrize("who", ["owner", "member"])
@pytest.mark.parametrize("stored,label", [("household", "Everyone in this library"),
                                          ("private", "Owners and members only")])
def test_the_form_renders_the_stored_value_selected(client, people, db, who, stored, label):
    item_id = _insert_item(db, title="Ctl", isbn="9780000000026", visibility=stored)
    db.commit()
    signed_in(client, people[who])
    html = client.get(f"/item/{item_id}/edit").text
    options = _select(html)
    assert options.count("<option") == 2  # no third option
    chosen = re.search(r'<option value="([^"]*)"[^>]*\bselected\b[^>]*>([^<]*)<', options)
    assert (chosen.group(1), chosen.group(2)) == (stored, label)
    # Visible helper text, not only a title (G129).
    assert "Viewers, share links and API tokens do not see an item marked" in html
    assert f'name="original_visibility" value="{stored}"' in html


def test_a_stored_public_value_renders_as_everyone(client, people, db):
    item_id = _insert_item(db, title="Pub", isbn="9780000000026")
    db.execute("UPDATE items SET visibility = 'public' WHERE id = ?", (item_id,))
    db.commit()
    signed_in(client, people["owner"])
    options = _select(client.get(f"/item/{item_id}/edit").text)
    assert options.count("<option") == 2
    assert re.search(r'<option value="household"[^>]*\bselected\b', options)


def test_the_scraped_form_keeps_private_when_posted_unchanged(client, people, db):
    item_id = _insert_item(db, title="Keep", isbn="9780000000026", visibility="private")
    db.commit()
    signed_in(client, people["owner"])
    fields, _ = _rendered_form(client, item_id)
    assert fields["visibility"] == "private"
    resp = client.post(f"/api/items/{item_id}", data=fields, follow_redirects=False)
    assert resp.status_code == 303
    assert _row(item_id, "visibility")[0] == "private"


def test_the_scraped_form_marks_an_item_private_when_the_select_changes(client, people, db):
    item_id = _insert_item(db, title="Flip", isbn="9780000000026")
    db.commit()
    signed_in(client, people["owner"])
    fields, _ = _rendered_form(client, item_id)
    fields["visibility"] = "private"
    assert client.post(f"/api/items/{item_id}", data=fields, follow_redirects=False).status_code == 303
    assert _row(item_id, "visibility")[0] == "private"


def test_a_stale_scraped_form_saves_the_title_and_leaves_the_item_private(client, people, db):
    item_id = _insert_item(db, title="Stale", isbn="9780000000026")
    db.commit()
    signed_in(client, people["owner"])
    fields, _ = _rendered_form(client, item_id)  # rendered while visible
    assert fields["visibility"] == "household"
    resp = client.post(BULK, json={"item_ids": [item_id], "visibility": "private"})
    assert resp.status_code == 200
    fields["title"] = "Stale, retitled"
    resp = client.post(f"/api/items/{item_id}", data=fields, follow_redirects=False)
    assert resp.status_code == 303
    assert tuple(_row(item_id, "title", "visibility")) == ("Stale, retitled", "private")


def test_a_stale_private_scraped_form_makes_a_revealed_item_private_again(client, people, db):
    """Diff review claude-DR2: the form the user saved read "Owners and members
    only", so a reveal made while it was open does not survive the save."""
    item_id = _insert_item(db, title="Hid", isbn="9780000000026", visibility="private")
    db.commit()
    signed_in(client, people["owner"])
    fields, _ = _rendered_form(client, item_id)  # rendered while private
    assert fields["visibility"] == "private"
    resp = client.post(BULK, json={"item_ids": [item_id], "visibility": "household"})
    assert resp.status_code == 200
    fields["title"] = "Hid, retitled"
    resp = client.post(f"/api/items/{item_id}", data=fields, follow_redirects=False)
    assert resp.status_code == 303
    assert tuple(_row(item_id, "title", "visibility")) == ("Hid, retitled", "private")


def test_the_banner_renders_for_invalid_visibility_and_not_without_it(client, people, db):
    item_id = _insert_item(db, title="Ban", isbn="9780000000026")
    db.commit()
    signed_in(client, people["owner"])
    with_error = client.get(f"/item/{item_id}/edit?error=invalid_visibility").text
    assert 'data-testid="edit-error"' in with_error
    assert "isn't a visibility Shelf recognises" in with_error.replace("&#39;", "'")
    assert 'data-testid="edit-error"' not in client.get(f"/item/{item_id}/edit").text


@pytest.mark.parametrize("who", ["owner", "member"])
def test_the_item_page_badges_a_private_item_only(client, people, db, who):
    private = _insert_item(db, title="Hush", isbn="9780000000026", visibility="private")
    shown = _insert_item(db, title="Open", isbn="9780000000033")
    db.commit()
    signed_in(client, people[who])
    assert 'data-testid="private-badge"' in client.get(f"/item/{private}").text
    assert 'data-testid="private-badge"' not in client.get(f"/item/{shown}").text


# --- Browse: the badge on cards and rows, and the bulk visibility group (T10) ---

@pytest.mark.parametrize("who", ["owner", "member"])
def test_browse_grid_and_rows_badge_only_the_private_item(client, people, db, who):
    _insert_item(db, title="Hidden One", isbn="9780000000026", visibility="private")
    _insert_item(db, title="Plain One", isbn="9780000000033")
    db.commit()
    signed_in(client, people[who])
    html = client.get("/browse").text
    # One card badge and one row badge, for the one private item.
    assert html.count('data-testid="private-badge"') == 2
    assert "Hidden One" in html and "Plain One" in html


@pytest.mark.parametrize("who,present", [("owner", True), ("member", True), ("viewer", False)])
def test_bulk_visibility_group_renders_by_role(client, people, who, present):
    signed_in(client, people[who])
    html = client.get("/browse").text
    assert ('data-testid="bulk-visibility-apply"' in html) is present
