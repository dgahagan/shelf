"""E2E: what the library borrowed (#368) in Browse: the filter and the bulk edit."""

import sqlite3
from datetime import date, timedelta

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, assert_page_quiet, insert_item, open_bulk_actions
from tests.e2e.test_browse_stale_filters import _open_filter_row
from tests.e2e.test_digitization import _pick_rows
from tests.e2e.test_disc_formats import _grid_swap

pytestmark = pytest.mark.e2e

SOON = (date.today() + timedelta(days=9)).isoformat()
SIZES = [pytest.param(390, 844, id="phone"), pytest.param(1280, 800, id="desktop")]


@pytest.fixture
def db(live_server):
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    conn.execute("PRAGMA foreign_keys=ON")  # the cascade (G149)
    yield conn
    conn.execute("DELETE FROM items WHERE title LIKE 'E2E Bulkloan%'")
    conn.commit()
    conn.close()


def _open(page, base, width, height, query):
    page.set_viewport_size({"width": width, "height": height})
    page.goto(f"{base}/browse?{query}")
    page.wait_for_load_state("networkidle")


def _loans(db):
    return db.execute(
        "SELECT i.title, i.owned, b.lender, b.due_date FROM borrowings b JOIN items i ON i.id = b.item_id "
        "WHERE i.title LIKE 'E2E Bulkloan%' ORDER BY i.title").fetchall()


@pytest.mark.parametrize("width, height", SIZES)
def test_the_filter_narrows_the_list_and_can_be_cleared(live_server, authed_page, db, width, height):
    page, data = authed_page, live_server["data_dir"]
    here = insert_item(data, title="E2E Bulkloan Here", owned=0)
    plain = insert_item(data, title="E2E Bulkloan Plain", owned=0)
    db.execute("INSERT INTO borrowings (item_id, lender, borrowed_on) VALUES (?, 'Anna', date('now'))", (here,))
    db.commit()
    _open(page, live_server["url"], width, height, "q=E2E+Bulkloan")
    _open_filter_row(page)
    select = page.get_by_role("combobox", name="Borrowed", exact=True)
    expect(select.locator("option")).to_have_text(["All Items", "Borrowed (1)"])
    with _grid_swap(page):
        select.select_option("1")
    expect(page.locator(f"#item-grid a[data-item-id='{here}']")).to_be_visible()
    expect(page.locator(f"#item-grid a[data-item-id='{plain}']")).to_have_count(0)
    expect(select).to_have_value("1")
    assert "borrowed=1" in page.url
    with _grid_swap(page):
        select.select_option("")
    expect(page.locator(f"#item-grid a[data-item-id='{plain}']")).to_be_visible()
    assert_page_quiet(page)
    assert_page_clean(page)


@pytest.mark.parametrize("width, height", SIZES)
def test_a_selection_is_marked_as_borrowed(live_server, authed_page, db, width, height):
    """What is ours is left alone, named, and stays selected. Then a person says it is not ours."""
    page, data = authed_page, live_server["data_dir"]
    other = insert_item(data, title="E2E Bulkloan Other", owned=0)
    ours = insert_item(data, title="E2E Bulkloan Ours", owned=1)
    _open(page, live_server["url"], width, height, "q=E2E+Bulkloan")
    _pick_rows(page, other, ours)
    group = page.get_by_test_id("bulk-borrowed")
    group.scroll_into_view_if_needed()
    apply = page.get_by_test_id("bulk-borrowed-apply")
    expect(apply).to_be_disabled()
    page.get_by_label("Borrowed from").fill("City library")
    page.get_by_label("Due back").fill(SOON)
    expect(apply).to_be_enabled()
    rights = group.evaluate("g => [...g.querySelectorAll('input,label,button')].map(e => e.getBoundingClientRect().right)")
    assert max(rights) <= width
    apply.click()

    toast = page.locator("#toast-container")
    expect(toast).to_contain_text(
        'Updated 1 item. Left alone, because you own it: "E2E Bulkloan Ours".', timeout=10_000)
    assert _loans(db) == [("E2E Bulkloan Other", 0, "City library", SOON)]
    # The page has reloaded, and only what was left alone is still selected.
    bar = page.get_by_test_id("bulk-bar")
    expect(bar).to_contain_text("1 selected")
    open_bulk_actions(page)
    # What was typed is still there, the box is not ticked, and what it does can be read.
    box = page.get_by_role("checkbox", name="I do not own them")
    expect(page.get_by_label("Borrowed from")).to_have_value("City library")
    expect(page.get_by_label("Due back")).to_have_value(SOON)
    expect(box).not_to_be_checked()
    explained = page.locator("#bulk-not-owned-help")
    explained.scroll_into_view_if_needed()
    expect(explained).to_be_in_viewport()
    # The reasons stay, inside the window and clear of the bar, until they are closed.
    page.wait_for_timeout(8_500)
    place, bar_place = toast.bounding_box(), bar.bounding_box()
    assert place["y"] >= 0 and place["y"] + place["height"] <= bar_place["y"]
    assert place["x"] >= 0 and place["x"] + place["width"] <= width
    toast.get_by_role("button", name="Close").click()
    expect(toast.locator("> div")).to_have_count(0)
    box.check()
    apply.click()
    expect(toast).to_contain_text("Updated 1 item. 1 item no longer counts as yours.", timeout=10_000)
    expect(page.get_by_test_id("borrowed-badge")).to_have_count(2)
    assert _loans(db) == [("E2E Bulkloan Other", 0, "City library", SOON),
                          ("E2E Bulkloan Ours", 0, "City library", SOON)]
    # All of it was taken, so the fields are empty again.
    open_bulk_actions(page)
    expect(page.get_by_label("Borrowed from")).to_have_value("")
    expect(page.get_by_label("Due back")).to_have_value("")
    expect(box).not_to_be_checked()
    assert_page_quiet(page)
    assert_page_clean(page)


def test_reasons_of_a_refused_press_stay_and_a_new_press_replaces_them(live_server, authed_page, db):
    """Nothing was changed, so the page does not reload. A short message still goes by itself."""
    page, data = authed_page, live_server["data_dir"]
    ours = insert_item(data, title="E2E Bulkloan Ours", owned=1)
    _open(page, live_server["url"], 390, 640, "q=E2E+Bulkloan")
    _pick_rows(page, ours)
    page.get_by_label("Borrowed from").fill("Anna")
    toasts, apply = page.locator("#toast-container > div"), page.get_by_test_id("bulk-borrowed-apply")
    apply.click()
    expect(toasts).to_contain_text(["Nothing was changed. Left alone, because you own it"])
    expect(page.get_by_label("Borrowed from")).to_have_value("Anna")
    with page.expect_response(lambda r: r.url.endswith("/api/borrowings/bulk")):
        apply.click()
    expect(toasts).to_have_count(1)
    page.get_by_role("checkbox", name="I do not own them").check()
    apply.click()
    expect(toasts).to_contain_text(["1 item no longer counts as yours."], timeout=10_000)
    expect(toasts.get_by_role("button")).to_have_count(0)
    expect(toasts).to_have_count(0, timeout=10_000)
    assert_page_quiet(page)
    assert_page_clean(page)
