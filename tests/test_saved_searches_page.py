"""The Saved searches panel on the Browse page, and its list without JavaScript.

Every seed is committed before the request (G48).
"""

import re

from app import household
from app.database import get_db
from tests.conftest import _add_member, _insert_item, signed_in


def _seed(user, name, query="q=moon&sort=newest", household_id=1):
    with household.household_scope(None), household.user_scope(None), get_db() as db:
        return db.execute(
            "INSERT INTO saved_searches (household_id, user_id, name, query) "
            "VALUES (?, ?, ?, ?) RETURNING id", (household_id, user["id"], name, query)).fetchone()[0]


def _split(html):
    """The scripted page and the `<noscript>` fallback."""
    match = re.search(r"<noscript>\s*<link[^>]*browse-nojs.*?</noscript>", html, re.S)
    assert match
    return html.replace(match.group(0), ""), match.group(0)


def _panel(html):
    """The contents of `#saved-searches`, which end at the save form."""
    match = re.search(r'<div id="saved-searches">(.*?data-testid="saved-searches-form".*?</form>)', html, re.S)
    assert match
    return match.group(1)


def test_the_page_holds_one_panel_with_its_button(viewer_client):
    html = viewer_client.get("/browse").text
    assert html.count(' id="saved-searches"') == 1
    button = re.search(r'<button[^>]*data-testid="saved-searches-button"[^>]*>', html).group(0)
    assert 'type="button"' in button and ":aria-expanded=" in button
    target = re.search(r'aria-controls="([^"]+)"', button).group(1)
    assert html.count(f' id="{target}"') == 1
    panel = _panel(html)
    assert "No saved searches yet." in panel
    assert 'name="household_id" value="1"' in panel


def test_the_page_lists_only_the_readers_own_searches_in_this_library(client, admin_user, viewer_user):
    with get_db() as db:
        other = db.execute("INSERT INTO households (name) VALUES ('Other') RETURNING id").fetchone()[0]
        _add_member(db, viewer_user["id"], other, "viewer")
    mine = _seed(viewer_user, "Mine")
    _seed(admin_user, "Someone else's")
    _seed(viewer_user, "Other library", household_id=other)
    signed_in(client, viewer_user)

    scripted, nojs = _split(client.get("/browse").text)
    assert re.findall(r'data-testid="saved-search-row-(\d+)"', _panel(scripted)) == [str(mine)]
    assert re.findall(r'href="/browse\?[^"]*">([^<]+)</a>', nojs) == ["Mine"]
    assert "Other library" not in scripted + nojs


def test_both_lists_link_under_the_base_path(viewer_client, viewer_user, with_base_path):
    _seed(viewer_user, "Moon", "q=moon&owned=1&sort=newest")
    href = f'href="{with_base_path}/browse?q=moon&amp;owned=1&amp;sort=newest"'
    scripted, nojs = _split(viewer_client.get("/browse").text)
    assert _panel(scripted).count(href) == 1
    assert nojs.count(href) == 1


def test_the_list_without_javascript_is_there_only_with_rows(viewer_client, viewer_user):
    assert 'data-testid="nojs-saved-searches"' not in viewer_client.get("/browse").text
    _seed(viewer_user, "Cats & <b>dogs</b>")
    _, nojs = _split(viewer_client.get("/browse").text)
    assert nojs.count('data-testid="nojs-saved-searches"') == 1
    assert "Cats &amp; &lt;b&gt;dogs&lt;/b&gt;" in nojs
    # Saving needs JavaScript, so the fallback offers links and no save form.
    assert "/api/saved-searches" not in nojs


def test_a_page_load_never_takes_focus(viewer_client, viewer_user):
    _seed(viewer_user, "Moon")
    panel = _panel(viewer_client.get("/browse").text)
    assert "saved-search-row-" in panel
    assert "autofocus" not in panel


def test_the_search_fragment_holds_no_panel(viewer_client, viewer_user, db):
    _insert_item(db, title="Moon Book")
    db.commit()
    _seed(viewer_user, "Findable name")
    html = viewer_client.get("/api/search").text
    assert "Moon Book" in html
    assert "saved-search" not in html and "Findable name" not in html
