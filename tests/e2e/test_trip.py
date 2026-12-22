"""E2E: plan a trip, pack a book, and find it packed after a reload."""

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, insert_item

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize("width", [1280, 390])
def test_plan_and_pack(live_server, authed_page, width):
    page = authed_page
    page.set_viewport_size({"width": width, "height": 844})
    title = f"Holiday Read {width}"
    item = insert_item(live_server["data_dir"], title=title, media_type="book", isbn=f"97800005{width:05d}", owned=1)
    page.goto(f"{live_server['url']}/trip?plan=1&q={title}")
    page.get_by_test_id(f"trip-pick-{item}").check()
    page.get_by_test_id("trip-add").click()

    row = page.get_by_test_id(f"trip-row-{item}")
    expect(row).to_contain_text(title)
    box = page.get_by_test_id(f"trip-packed-{item}")
    with page.expect_response(f"**/api/trip/{item}/packed"):
        box.check()
    expect(page.get_by_test_id("trip-progress")).to_contain_text("1 of 1")
    page.reload()
    expect(box).to_be_checked()

    page.on("dialog", lambda d: d.accept())
    page.get_by_test_id("trip-clear").click()
    expect(page.get_by_test_id("trip-empty")).to_be_visible()
    assert_page_clean(page)
