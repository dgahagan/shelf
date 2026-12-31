"""Related Media updates the separate format block through real HTMX swaps."""

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, insert_item, scoped_connect
from tests.e2e.test_up_next import _login

pytestmark = pytest.mark.e2e


def test_search_offers_the_shared_creator_first_and_leaves_the_choice_to_the_editor(
    live_server, authed_page,
):
    from app.services import author_index

    data = live_server["data_dir"]
    title = "Midsummer Almanac"
    source = insert_item(data, title=title, authors="Val Janes, Mo Lane")
    earlier = insert_item(data, title="A Midsummer Map", authors="Mo Lane")
    edition = insert_item(data, title=title, authors="Mo Lane", media_type="ebook")
    # The raw seed helper bypasses the writer that normally indexes these names.
    conn = scoped_connect(data / "shelf.db")
    try:
        author_index.reindex_item(conn, source, "Val Janes, Mo Lane")
        author_index.reindex_items(conn, [earlier, edition], "Mo Lane")
        conn.commit()
    finally:
        conn.close()

    page = authed_page
    page.goto(f"{live_server['url']}/item/{source}")
    panel = page.locator("#related-media-panel")
    panel.get_by_text("Link another catalogue item", exact=True).press("Enter")
    query = panel.locator('input[name="q"]')
    # Typed, not filled: the search listens for keyup.
    query.press_sequentially("Midsummer", delay=20)
    offers = panel.locator('input[name="other_item_id"]')
    expect(offers).to_have_count(2)
    expect(offers.first).to_have_value(str(edition))
    expect(offers.last).to_have_value(str(earlier))
    expect(panel.locator('select[name="link_type"]').first).to_have_value("related")
    expect(panel.get_by_role("button", name="Unlink", exact=True)).to_have_count(0)


@pytest.mark.parametrize("origin", ["", "?from=stats"])
def test_first_format_link_and_last_unlink_need_no_reload(live_server, authed_page, origin):
    page = authed_page
    item_id = insert_item(live_server["data_dir"], title="Format refresh novel")
    audio_id = insert_item(
        live_server["data_dir"], title="Format refresh audio", media_type="audiobook",
    )
    base = f"/api/related-media/items/{item_id}"
    page.goto(f"{live_server['url']}/item/{item_id}{origin}")
    panel = page.locator("#related-media-panel")
    expect(panel).to_be_visible()
    formats = page.locator("#also-available-as")
    expect(formats).to_have_count(1)
    expect(formats).to_have_text("")

    navigations = []
    page.on("request", lambda r: navigations.append(r.url) if r.is_navigation_request() else None)
    panel.get_by_text("Link another catalogue item", exact=True).click()
    search = panel.locator('input[name="q"]')
    with page.expect_response(lambda r: f"{base}/search" in r.url and r.ok):
        search.fill("Format refresh audio")
        search.press("End")  # The search listens for keyup, not just input.

    form = panel.locator(f'form:has(input[name="other_item_id"][value="{audio_id}"])')
    form.locator('select[name="link_type"]').select_option("format")
    with page.expect_response(
        lambda r: r.request.method == "POST" and f"{base}/links" in r.url and r.ok
    ):
        form.get_by_role("button", name="Link", exact=True).click()

    expect(formats).to_contain_text("Your editions")
    expect(formats.locator("a")).to_have_count(1)
    expect(formats.locator("a")).to_have_attribute("href", f"/item/{audio_id}{origin}")
    expect(panel).to_have_count(1)
    expect(panel.locator("#also-available-as")).to_have_count(0)

    with page.expect_response(
        lambda r: r.request.method == "DELETE" and f"{base}/links/{audio_id}" in r.url and r.ok
    ):
        panel.get_by_role("button", name="Unlink", exact=True).click()

    expect(formats).to_have_count(1)
    expect(formats.locator("a")).to_have_count(0)
    expect(formats).to_have_text("")
    expect(panel.get_by_role("button", name="Unlink", exact=True)).to_have_count(0)
    assert navigations == []


@pytest.mark.parametrize("locale", ["en-US", "de-DE"])
def test_nothing_below_the_panel_moves_after_the_page_has_loaded(live_server, browser, setup_admin, locale):
    item_id = insert_item(live_server["data_dir"], title="Steady page novel")
    ctx, page = _login(browser, live_server, setup_admin,
                       {"viewport": {"width": 390, "height": 1600}, "locale": locale})
    try:
        # A panel that is still fetched would be held here, so that both heights are read.
        late = []
        page.route("**/api/related-media/**", lambda route: late.append(route))
        page.goto(f"{live_server['url']}/item/{item_id}")
        expect(page.locator("#related-media-panel")).to_have_count(0 if late else 1)
        below = page.get_by_role("heading", name="Status", exact=True)
        before = below.bounding_box()["y"]
        for route in late:
            route.continue_()
        page.wait_for_load_state("networkidle")
        expect(page.locator(".htmx-added")).to_have_count(0)
        assert late == [] and below.bounding_box()["y"] == before
        assert before > page.locator("#related-media-panel").bounding_box()["y"]
        assert_page_clean(page)
    finally:
        ctx.close()


def test_link_and_unlink_by_keyboard_straight_after_the_page_load(live_server, authed_page):
    page = authed_page
    item_id = insert_item(live_server["data_dir"], title="Keyboard novel")
    film_id = insert_item(live_server["data_dir"], title="Keyboard Zeppelin", media_type="dvd")
    page.goto(f"{live_server['url']}/item/{item_id}")
    panel = page.locator("#related-media-panel")
    outside = page.locator("#item-tags input[name=name]")

    def into_the_panel(first):
        """Tab from the tag field, which stands before the panel, to `first`."""
        outside.focus()
        for _ in range(12):
            page.keyboard.press("Tab")
            if page.evaluate("document.activeElement.closest('#related-media-panel') !== null"):
                break
        expect(first).to_be_focused()

    summary = panel.locator("summary")
    into_the_panel(summary)
    page.keyboard.press("Enter")
    page.keyboard.press("Tab")
    expect(panel.locator('input[name="q"]')).to_be_focused()
    page.keyboard.type("Zeppelin", delay=20)
    form = panel.locator(f'form:has(input[name="other_item_id"][value="{film_id}"])')
    expect(form).to_be_visible()
    expect(page.locator(".htmx-added")).to_have_count(0)
    page.keyboard.press("Tab")
    expect(form.locator("select")).to_be_focused()
    page.keyboard.press("Tab")
    expect(form.get_by_role("button", name="Link", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    title = panel.get_by_role("link", name="Keyboard Zeppelin", exact=True)
    expect(title).to_be_visible()
    expect(page.locator(".htmx-added")).to_have_count(0)

    into_the_panel(title)
    page.keyboard.press("Tab")
    expect(panel.get_by_role("button", name="Unlink", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    expect(title).to_have_count(0)
    expect(panel.get_by_text("No related media linked yet.", exact=True)).to_be_visible()
