"""Choose the back of a record by keyboard, using only local fixtures."""

from contextlib import closing
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _COVER_BACK, _COVER_RELEASE, insert_item

pytestmark = pytest.mark.e2e


def test_pick_back_by_keyboard(live_server, authed_page):
    data = live_server["data_dir"]
    item = insert_item(data, title="Zq Archive sleeve", media_type="vinyl")
    with closing(sqlite3.connect(data / "shelf.db")) as db:
        db.execute("INSERT INTO music_releases(item_id, musicbrainz_release_id) VALUES (?, ?)", (item, _COVER_RELEASE))
        db.commit()

    page = authed_page
    page.set_viewport_size({"width": 375, "height": 800})
    page.goto(f"{live_server['url']}/item/{item}")
    page.get_by_role("button", name="Find cover", exact=True).press("Enter")
    picker = page.locator(f"#cover-picker-{item}")
    expect(picker.get_by_test_id("cover-url")).to_be_visible()
    expect(picker.get_by_test_id("cover-upload")).to_be_visible()
    front = picker.get_by_role("button", name="Front", exact=True)
    back = picker.get_by_role("button", name="Back", exact=True)
    expect(back).to_be_visible()
    back.locator("img").evaluate("img => img.decode()")
    box = back.locator("img").bounding_box()
    assert box["width"] > 0 and abs(box["width"] - box["height"]) <= 1
    front.focus()
    page.keyboard.press("Tab")
    expect(back).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator(f'img[src="/covers/{item}.jpg"]').first).to_be_visible()
    assert (data / "covers" / f"{item}.jpg").read_bytes() == _COVER_BACK
