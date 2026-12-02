"""Upcoming stays usable when Series is off; no dead Series controls render."""

import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard, insert_item

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize("size", [(1280, 800), (390, 844)], ids=["desktop", "phone"])
@pytest.mark.parametrize("series_on", [False, True], ids=["series-off", "series-on"])
def test_upcoming_feature_controls_and_dismiss(server_factory, browser, size, series_on):
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    context = browser.new_context(viewport={"width": size[0], "height": size[1]})
    try:
        page = attach_page_guard(context.new_page())
        page.goto(server["url"] + "/login")
        page.fill("input[name=username]", credentials["username"])
        page.fill("input[name=password]", credentials["password"])
        page.click("button[type=submit]")
        page.wait_for_url(server["url"] + "/", timeout=10_000)
        csrf = next(cookie["value"] for cookie in context.cookies() if cookie["name"] == "csrf_token")
        response = context.request.post(server["url"] + "/api/settings/features/series",
                                        form={"enabled": "1" if series_on else "0"},
                                        headers={"X-CSRF-Token": csrf})
        assert response.ok
        insert_item(server["data_dir"], title="Watched volume", isbn=None, series_name="Visible & Series")
        with sqlite3.connect(server["data_dir"] / "shelf.db") as db:
            watch = db.execute("INSERT INTO release_watches (series_name) VALUES (?)",
                               ("Visible & Series",)).lastrowid
            release = db.execute(
                "INSERT INTO upcoming_releases (watch_id, hc_book_id, title, series_position) VALUES (?, ?, ?, ?)",
                (watch, 881122, "Next announced volume", "2.5")).lastrowid
        page.goto(server["url"] + "/upcoming")
        expect(page.get_by_test_id("upcoming-row-title")).to_have_text("Next announced volume")
        expect(page.get_by_text("Visible & Series #2.5", exact=True)).to_be_visible()
        expect(page.get_by_test_id("upcoming-row-wishlist")).to_be_visible()
        expect(page.get_by_test_id("upcoming-row-dismiss")).to_be_visible()
        expect(page.get_by_test_id("upcoming-series-link")).to_have_count(1 if series_on else 0)
        expect(page.get_by_test_id("upcoming-row-stop")).to_have_count(1 if series_on else 0)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        with page.expect_response(lambda response: response.url.endswith(f"/api/upcoming/{release}/dismiss")):
            page.get_by_test_id("upcoming-row-dismiss").click()
        expect(page.get_by_test_id("upcoming-row-title")).to_have_count(0)
        with sqlite3.connect(server["data_dir"] / "shelf.db") as db:
            assert db.execute("SELECT dismissed FROM upcoming_releases WHERE id = ?", (release,)).fetchone()[0] == 1
            assert db.execute("SELECT COUNT(*) FROM release_watches").fetchone()[0] == 1
        assert_page_clean(page)
    finally:
        context.close()
