"""A blank legacy cover path can be reviewed without automatic repair or rewrites."""

import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard, insert_item

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize("size", [(1280, 800), (390, 844)], ids=["desktop", "phone"])
def test_blank_cover_queue_skip_dismiss_and_reload(server_factory, browser, size):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    empty = insert_item(server["data_dir"], title="Empty cover", media_type="dvd", isbn=None,
                        cover_path="", updated_at="2020-01-02 00:00:00")
    spaces = insert_item(server["data_dir"], title="Space-only cover", media_type="cd", isbn=None,
                         cover_path="   ", updated_at="2020-01-01 00:00:00")
    context = browser.new_context(viewport={"width": size[0], "height": size[1]})
    try:
        page = attach_page_guard(context.new_page())
        page.goto(server["url"] + "/login")
        page.fill("input[name=username]", credentials["username"])
        page.fill("input[name=password]", credentials["password"])
        page.click("button[type=submit]")
        page.wait_for_url(server["url"] + "/", timeout=10_000)
        page.goto(server["url"] + "/cover-review")
        title = page.get_by_test_id("cover-review-title")
        expect(title).to_have_text("Empty cover")
        expect(page.get_by_test_id("cover-review-counter")).to_have_text("1 of 2")
        page.get_by_test_id("cover-review-skip").click()
        expect(title).to_have_text("Space-only cover")
        expect(page.get_by_test_id("cover-review-counter")).to_have_text("2 of 2")
        page.get_by_test_id("cover-review-dismiss").click()
        expect(page.get_by_test_id("cover-review-exhausted")).to_be_visible()
        page.goto(server["url"] + "/cover-review")
        expect(title).to_have_text("Empty cover")
        expect(page.get_by_test_id("cover-review-counter")).to_have_text("1 of 1")
        with sqlite3.connect(server["data_dir"] / "shelf.db") as db:
            assert db.execute("SELECT cover_path, cover_review_dismissed FROM items WHERE id = ?", (empty,)).fetchone() == ("", 0)
            assert db.execute("SELECT cover_path, cover_review_dismissed FROM items WHERE id = ?", (spaces,)).fetchone() == ("   ", 1)
        assert_page_clean(page)
    finally:
        context.close()
