"""E2E tests: item detail, edit, and delete."""
import sqlite3

import pytest
from playwright.sync_api import expect

from app import household
from app.database import get_db
from tests.e2e.conftest import _wait_held, insert_item, insert_read

pytestmark = pytest.mark.e2e

# Minimal valid JPEG-signature bytes, well above covers.MIN_COVER_SIZE (100
# bytes) — same convention as tests/e2e/test_archive.py's _seed_item_with_cover.
_JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200

# 1x1 transparent GIF as a data: URI — used for stubbed candidate thumbnails
# so the browser never issues a real image request either.
_STUB_THUMB = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBTAA7"


def _seed_item_with_cover(live_server, **kwargs) -> int:
    """Insert an item and plant a matching cover file directly on disk (no
    network fetch), then point cover_path at it — mirrors what
    save_uploaded_cover/download_cover normally do. Same shape as
    tests/e2e/test_archive.py's helper of the same name (not imported across
    e2e modules by house convention)."""
    item_id = insert_item(live_server["data_dir"], **kwargs)

    covers_dir = live_server["data_dir"] / "covers"
    covers_dir.mkdir(exist_ok=True)
    (covers_dir / f"{item_id}.jpg").write_bytes(_JPEG)

    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        conn.execute(
            "UPDATE items SET cover_path = ? WHERE id = ?",
            (f"covers/{item_id}.jpg", item_id),
        )
        conn.commit()
    finally:
        conn.close()
    return item_id


def _cover_search_fragment(item_id: int, *, with_current: bool = True) -> str:
    """Render **the real** `fragments/cover_search.html` with a deterministic,
    offline context.

    Deliberately not a hand-written stand-in. A hand-written copy would make
    the picker assertions below tautological — the test would be checking
    markup the test itself wrote, so losing `data-testid="current-cover"` (or
    a tile's `hx-target`) from the real template would not fail anything here.
    Rendering the template keeps the stub honest: only the *candidate data* is
    faked, never the markup.
    """
    from tests.e2e.conftest import template_env

    return template_env().get_template("fragments/cover_search.html").render(
        item_id=item_id,
        candidates=[
            {
                "url": f"https://example.invalid/stub{i}.jpg",
                "thumbnail": _STUB_THUMB,
                "source": "stub-source",
            }
            for i in range(2)
        ],
        cover_path=f"covers/{item_id}.jpg" if with_current else None,
        media_type="book",
        query="stub query",
        failed_url=None,
    )


def _stub_cover_search(authed_page, item_id: int, *, with_current: bool = True):
    """Intercept the picker's GET so the test never reaches
    covers.search_book_covers, which calls googleapis.com and
    openlibrary.org for real with 10s timeouts. `make test-e2e` is a
    release gate; a leg whose outcome depends on the network is a defect.

    Returns (handled, offenders): `handled["count"]` proves our route — not
    the server — served the request (Playwright's route.fulfill answers the
    request locally and never puts it on the wire, so the real
    /api/items/{id}/cover-search handler is provably never entered);
    `offenders` proves no outbound call to either metadata host escaped to
    the browser layer either.
    """
    handled = {"count": 0}
    offenders = []

    def fulfill_cover_search(route):
        handled["count"] += 1
        route.fulfill(
            status=200,
            content_type="text/html",
            headers={"X-Test-Stub": "cover-search"},
            body=_cover_search_fragment(item_id, with_current=with_current),
        )

    def abort_and_record(route):
        offenders.append(route.request.url)
        route.abort()

    authed_page.route("**/api/items/*/cover-search*", fulfill_cover_search)
    authed_page.route("**://*.googleapis.com/**", abort_and_record)
    authed_page.route("**://*openlibrary.org/**", abort_and_record)
    return handled, offenders


def test_item_detail_page_loads(live_server, authed_page):
    """Navigating to /item/{id} renders the item detail page."""
    item_id = insert_item(
        live_server["data_dir"],
        title="The Hobbit",
        media_type="book",
        isbn="9780547928227",
        authors="J.R.R. Tolkien",
    )
    authed_page.goto(f"{live_server['url']}/item/{item_id}")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text("The Hobbit")
    expect(authed_page.locator("body")).to_contain_text("Tolkien")


def test_two_copies_in_two_locations_show_both_in_the_copies_block(
    live_server, authed_page
):
    """#116 T10: an item with two copies in two locations renders the
    `Copies` block (not the single-copy `Location:` line) and names both
    locations — the design plan's own multi-copy contract for
    fragments/item_copies.html."""
    from app.services.item_copies import insert_copy

    data_dir = live_server["data_dir"]
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        office = conn.execute(
            "INSERT INTO locations (name) VALUES ('Copies Block Office')"
        ).lastrowid
        loft = conn.execute(
            "INSERT INTO locations (name) VALUES ('Copies Block Loft')"
        ).lastrowid
        conn.commit()
    finally:
        conn.close()

    item_id = insert_item(
        data_dir, title="Two Copy Book", media_type="book",
        isbn="9780000116000", location_id=office,
    )

    with household.household_scope(1), get_db(data_dir / "shelf.db") as conn:
        insert_copy(conn, {"item_id": item_id, "copy_number": 1,
                            "location_id": office, "is_primary": 1})
        insert_copy(conn, {"item_id": item_id, "copy_number": 2,
                            "location_id": loft, "is_primary": 0})

    authed_page.goto(f"{live_server['url']}/item/{item_id}")
    authed_page.wait_for_load_state("networkidle")

    copies_block = authed_page.locator("#item-copies")
    expect(copies_block).to_contain_text("Copies")
    expect(copies_block).to_contain_text("Copies Block Office")
    expect(copies_block).to_contain_text("Copies Block Loft")
    # The single-copy `Location:` line is a different rendering arm — its
    # presence here would mean the block collapsed to one row instead of
    # listing both.
    expect(copies_block).not_to_contain_text("Location:")


def test_item_edit_page_loads(live_server, authed_page):
    """The edit page renders with a form pre-populated with item data."""
    item_id = insert_item(
        live_server["data_dir"],
        title="1984",
        media_type="book",
        isbn="9780451524935",
        authors="George Orwell",
    )
    authed_page.goto(f"{live_server['url']}/item/{item_id}/edit")
    authed_page.wait_for_load_state("networkidle")
    title_input = authed_page.locator("input[name=title]")
    expect(title_input).to_have_value("1984")


@pytest.mark.firefox
def test_item_edit_save(live_server, authed_page):
    """Editing title and saving redirects back to detail with updated data."""
    item_id = insert_item(
        live_server["data_dir"],
        title="Old Title",
        media_type="book",
        isbn="9780000012340",
    )
    authed_page.goto(f"{live_server['url']}/item/{item_id}/edit")
    authed_page.wait_for_load_state("networkidle")

    title_input = authed_page.locator("input[name=title]")
    title_input.fill("Updated Title")

    authed_page.locator("button[type=submit]:has-text('Save')").click()
    authed_page.wait_for_url(f"{live_server['url']}/item/{item_id}", timeout=10_000)
    expect(authed_page.locator("body")).to_contain_text("Updated Title")


@pytest.mark.firefox
def test_edit_page_tag_island_adds_and_removes_without_reload(live_server, authed_page):
    """The edit-page tag island (#item-tags) adds and removes a tag purely
    via HTMX — no navigation — and adds no field of its own to the Save
    form, so the rest of the edit still saves normally afterward."""
    item_id = insert_item(
        live_server["data_dir"],
        title="Tag Island Probe",
        media_type="book",
        isbn="9780000091253",
    )
    tag_name = "E2E Island Tag 9f2"

    authed_page.goto(f"{live_server['url']}/item/{item_id}/edit")
    authed_page.wait_for_load_state("networkidle")

    # A marker that only a full navigation would clear.
    authed_page.evaluate("window.__e2eTagIslandMarker = 'still-here'")

    name_input = authed_page.locator("#item-tags input[name=name]")
    name_input.fill(tag_name)
    with authed_page.expect_response(
        lambda r: r.url.split("?")[0].endswith(f"/api/items/{item_id}/tags")
        and r.request.method == "POST"
    ):
        name_input.press("Enter")

    chip = authed_page.locator("#item-tags").get_by_text(tag_name, exact=True)
    expect(chip).to_be_visible()
    assert authed_page.evaluate("window.__e2eTagIslandMarker") == "still-here"
    # The section heading names the island, so the fragment's own label is
    # hidden — and stays hidden after the add swapped the fragment out.
    label = authed_page.locator("#edit-tags [data-tags-label]")
    expect(label).to_have_count(1)
    expect(label).to_be_hidden()
    remove_box = authed_page.locator("#item-tags button[id^='item-tag-remove-']").bounding_box()
    assert remove_box["width"] >= 24 and remove_box["height"] >= 24, remove_box

    with authed_page.expect_response(
        lambda r: f"/api/items/{item_id}/tags/" in r.url.split("?")[0]
        and r.request.method == "DELETE"
    ):
        authed_page.locator("#item-tags button[id^='item-tag-remove-']").click()

    expect(
        authed_page.locator("#item-tags").get_by_text(tag_name, exact=True)
    ).to_have_count(0)
    assert authed_page.evaluate("window.__e2eTagIslandMarker") == "still-here"

    # The island added no field to the save form — the rest of the edit
    # still saves normally.
    authed_page.locator("input[name=title]").fill("Tag Island Probe Updated")
    authed_page.locator("[data-testid=save-btn]").click()
    authed_page.wait_for_url(f"{live_server['url']}/item/{item_id}", timeout=10_000)
    expect(authed_page.locator("body")).to_contain_text("Tag Island Probe Updated")


def test_owned_box_disables_and_clears_the_wishlist_box(live_server, authed_page):
    """#125: the two ownership boxes are independent, except that an owned
    item cannot be wishlisted — checking "I own this" clears and disables the
    wishlist box, and the saved row is owned and off the wishlist."""
    item_id = insert_item(
        live_server["data_dir"],
        title="Ownership Boxes Probe",
        media_type="book",
        isbn="9780000125002",
        owned=0,
        wishlisted=True,
    )
    authed_page.goto(f"{live_server['url']}/item/{item_id}/edit")
    owned = authed_page.get_by_test_id("edit-owned")
    wish = authed_page.get_by_test_id("edit-wishlisted")
    expect(wish).to_be_checked()
    expect(wish).to_be_enabled()
    expect(owned).not_to_be_checked()

    owned.check()
    expect(wish).not_to_be_checked()
    expect(wish).to_be_disabled()

    owned.uncheck()
    expect(wish).to_be_enabled()
    owned.check()

    authed_page.locator("button[type=submit]:has-text('Save')").click()
    authed_page.wait_for_url(f"{live_server['url']}/item/{item_id}", timeout=10_000)
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        owned_val = conn.execute("SELECT owned FROM items WHERE id = ?", (item_id,)).fetchone()[0]
        member = conn.execute(
            "SELECT COUNT(*) FROM list_items li JOIN lists l ON l.id = li.list_id "
            "WHERE l.slug = 'wishlist' AND li.item_id = ?", (item_id,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert (owned_val, member) == (1, 0)


def test_manual_value_overrides_estimate_then_falls_back(live_server, authed_page):
    """#18: a manual value overrides the ISBNdb estimate in the Stats total
    and the valuation report (with a "manual" badge); clearing it falls
    back to the estimate everywhere."""
    item_id = insert_item(
        live_server["data_dir"],
        title="Priced Book",
        media_type="book",
        isbn="9780000056788",
        estimated_value=20.00,
    )

    # Set a manual value via the edit form.
    authed_page.goto(f"{live_server['url']}/item/{item_id}/edit")
    authed_page.wait_for_load_state("networkidle")
    authed_page.locator("input[name=manual_value]").fill("500")
    authed_page.locator("button[type=submit]:has-text('Save')").click()
    authed_page.wait_for_url(f"{live_server['url']}/item/{item_id}", timeout=10_000)

    # Stats tile total reflects the manual value, not the ISBNdb estimate.
    authed_page.goto(f"{live_server['url']}/stats")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text("$500")

    # Valuation report shows the effective value with a "manual" badge on
    # the overridden row.
    authed_page.goto(f"{live_server['url']}/api/valuation/report")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text("Priced Book")
    expect(authed_page.locator("body")).to_contain_text("$500.00")
    expect(authed_page.locator('[title="Owner-declared value"]')).to_have_count(1)

    # Clear the manual value — falls back to the ISBNdb estimate everywhere.
    authed_page.goto(f"{live_server['url']}/item/{item_id}/edit")
    authed_page.wait_for_load_state("networkidle")
    authed_page.locator("input[name=manual_value]").fill("")
    authed_page.locator("button[type=submit]:has-text('Save')").click()
    authed_page.wait_for_url(f"{live_server['url']}/item/{item_id}", timeout=10_000)

    authed_page.goto(f"{live_server['url']}/stats")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text("$20")

    authed_page.goto(f"{live_server['url']}/api/valuation/report")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text("$20.00")
    expect(authed_page.locator('[title="Owner-declared value"]')).to_have_count(0)


def test_reading_history_survives_status_toggle(live_server, authed_page):
    """Browser-level counterpart to the fragment pin: the swapped-in
    reading-status fragment must still carry its history."""
    item_id = insert_item(
        live_server["data_dir"],
        title="Reread Across A Toggle",
        media_type="book",
        isbn="9780000091239",
    )
    insert_read(live_server["data_dir"], item_id, count=2)

    authed_page.goto(f"{live_server['url']}/item/{item_id}")
    authed_page.wait_for_load_state("networkidle")

    history = authed_page.locator("[data-testid=reading-history]")
    expect(history).to_be_visible()
    expect(history).to_contain_text("Read 2 times")

    # By what it posts, not by its words: the in-progress button reads
    # "Read again" on a finished item, so labels move under the test.
    section = authed_page.locator("#reading-status-section")
    section.locator("""button[hx-vals='{"status":"read"}']""").click()

    # Locator auto-wait, not wait_for_function: the app's CSP refuses eval (G21).
    expect(authed_page.locator("[data-testid=reading-history]")).to_contain_text(
        "Read 3 times"
    )
    expect(section.locator("""button[hx-vals='{"status":"reading"}']""")).to_have_text(
        "Read again"
    )


def test_fractional_series_position_round_trips_in_browser(live_server, authed_page):
    """A typed series number round-trips as typed (#206): 3.10 stays 3.10, 44a stays 44a.

    The input is type="text" with no step: a number input would reject `44a`
    in the browser and block the whole form with no server-side signal."""
    item_id = insert_item(
        live_server["data_dir"],
        title="Novella At Two And A Quarter",
        media_type="book",
        isbn="9780000091246",
        series_name="Quarter Saga",
        series_position=2.25,
    )

    edit_url = f"{live_server['url']}/item/{item_id}/edit"
    authed_page.goto(edit_url)
    authed_page.wait_for_load_state("networkidle")

    position = authed_page.locator("#series_position")
    expect(position).to_have_value("2.25")
    for typed in ("3.10", "44a"):
        position.fill(typed)
        authed_page.locator("[data-testid=save-btn]").click()
        expect(authed_page.locator("[data-testid=save-btn]")).to_be_hidden()
        authed_page.goto(edit_url)
        authed_page.wait_for_load_state("networkidle")
        position = authed_page.locator("#series_position")
        expect(position).to_have_value(typed)


def test_cover_picker_opens_on_item_that_already_has_a_cover(live_server, authed_page):
    """#T6 regression: the picker must open — grid *and* Current tile — on an
    item that already has a cover, not just on cover-less items.

    The picker's GET is stubbed via page.route rather than hit for real:
    covers.search_book_covers calls out to googleapis.com and
    openlibrary.org on 10s timeouts, which could make the UI test flaky.
    See _stub_cover_search's
    docstring for how "the server was never reached" is verified rather than
    assumed.
    """
    item_id = _seed_item_with_cover(
        live_server,
        title="Already Has A Cover",
        media_type="book",
        isbn="9780000092007",
    )
    handled, offenders = _stub_cover_search(authed_page, item_id, with_current=True)

    stub_responses = []
    authed_page.on(
        "response",
        lambda resp: stub_responses.append(resp) if "/cover-search" in resp.url else None,
    )

    authed_page.goto(f"{live_server['url']}/item/{item_id}")
    authed_page.wait_for_load_state("networkidle")

    # Before the fix this regresses: cover-controls (and Find cover with it)
    # must render even though the item already has a cover.
    find_cover = authed_page.locator(
        '[data-testid="cover-controls"] button:has-text("Find cover")'
    )
    expect(find_cover).to_be_visible()
    find_cover.click()

    expect(authed_page.locator("#cover-candidates [data-testid='current-cover']")).to_be_visible()
    expect(authed_page.locator("#cover-candidates img[alt='Cover candidate']")).to_have_count(2)

    # Prove the network claim: our route handler served the response (the
    # real handler is provably never entered, since route.fulfill answers
    # locally and never puts the request on the wire), and the browser-side
    # response actually carries the marker only our stub sets.
    assert handled["count"] >= 1
    assert stub_responses, "expected the browser to receive a /cover-search response"
    assert stub_responses[-1].header_value("x-test-stub") == "cover-search"
    assert offenders == []


def test_cover_picker_remove_cover(live_server, authed_page):
    """Remove cover, end to end: the picker still has to open without
    hitting the network (same stub as the open-picker regression above, see
    _stub_cover_search's docstring), but Remove itself — its hx-confirm and
    the resulting redirect — runs for real against the live server (G28:
    record the confirm() message rather than accept-and-assume, so a dead
    or missing handler would fail this test instead of passing over it)."""
    item_id = _seed_item_with_cover(
        live_server,
        title="Cover To Remove",
        media_type="book",
        isbn="9780000092014",
    )
    _stub_cover_search(authed_page, item_id, with_current=True)

    authed_page.goto(f"{live_server['url']}/item/{item_id}")
    authed_page.wait_for_load_state("networkidle")

    authed_page.locator(
        '[data-testid="cover-controls"] button:has-text("Find cover")'
    ).click()
    remove_btn = authed_page.locator("[data-testid='cover-remove']")
    expect(remove_btn).to_be_visible()

    messages = []

    def accept(dialog):
        messages.append(dialog.message)
        dialog.accept()

    authed_page.once("dialog", accept)
    remove_btn.click()

    assert messages == ["Remove this cover?"]

    # HX-Redirect sends the browser back to /item/{id} for a real reload —
    # the cover is gone, so the placeholder shows instead.
    expect(authed_page.locator("body")).to_contain_text("No Cover")
    expect(authed_page.locator('[data-testid="current-cover"]')).to_have_count(0)

    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        row = conn.execute(
            "SELECT cover_path FROM items WHERE id = ?", (item_id,)
        ).fetchone()
    finally:
        conn.close()
    assert row[0] is None


def test_the_closest_answer_is_named_and_goes_before_the_next_try(live_server, authed_page):
    """The refused title is shown as text and in full. The old line goes when the
    next try starts, not when it ends (G300)."""
    page = authed_page
    item_id = insert_item(live_server["data_dir"], title="Closest Answer Book", authors="A. Kumar")
    title = "<b>x</b>" + "W" * 200
    sentence = f"The closest answer was “{title}”. Its title is different, so its synopsis was not used."
    held = []

    def answer(route):
        if held:
            held.append(route)  # answered below
        else:
            held.append(None)
            route.fulfill(json={"ok": False, "message": "No synopsis found", "closest": sentence})

    page.route("**/fetch-synopsis", answer)
    button, closest = page.get_by_test_id("fetch-synopsis"), page.get_by_test_id("synopsis-closest")
    missed = page.get_by_test_id("synopsis-failure")
    page.goto(f"{live_server['url']}/item/{item_id}")
    expect(closest).to_be_hidden()
    button.click()
    for width in (390, 1280):
        page.set_viewport_size({"width": width, "height": 900})
        expect(closest).to_be_visible()
        expect(closest).to_have_text(sentence)
        assert missed.inner_text() == "No synopsis found"
        assert closest.locator("b").count() == 0
        assert page.evaluate(
            "document.documentElement.scrollWidth <= document.documentElement.clientWidth"), width

    # The two labels are both in the page, so ask for the visible one (G51).
    label = button.locator("span:visible")
    button.click()
    expect(button).to_be_disabled()
    expect(label).to_have_text("Searching…")
    expect(closest).to_be_hidden()
    expect(missed).to_be_hidden()
    _wait_held(page, held, 2)
    held[1].fulfill(json={"ok": False, "message": "No synopsis found"})
    expect(missed).to_be_visible()
    expect(button).to_be_enabled()
    expect(label).to_have_text("Fetch synopsis")
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    expect(closest).to_be_hidden()


def test_the_keyboard_keeps_its_place_after_fetch_synopsis(live_server, authed_page):
    """On the button after a miss, and on the synopsis after a find."""
    page = authed_page
    item_id = insert_item(live_server["data_dir"], title="Place Book", authors="A. Kumar")
    page.goto(f"{live_server['url']}/item/{item_id}")
    button = page.get_by_test_id("fetch-synopsis")
    button.focus()
    page.route("**/fetch-synopsis", lambda route: route.fulfill(json={"ok": False, "message": "No synopsis found"}))
    page.keyboard.press("Enter")
    expect(page.get_by_test_id("synopsis-failure")).to_be_visible()
    expect(button).to_be_focused()

    def found(route):
        conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
        conn.execute("UPDATE items SET description = 'A story.' WHERE id = ?", (item_id,))
        conn.commit()
        conn.close()
        route.fulfill(json={"ok": True})

    page.route("**/fetch-synopsis", found)
    with page.expect_navigation():
        page.keyboard.press("Enter")
    expect(page.get_by_text("A story.")).to_be_visible()
    expect(page.locator("#toast-container")).to_have_text("Synopsis saved")
    expect(page.locator("#item-synopsis")).to_be_focused()


def test_a_synopsis_that_did_not_come_says_why(live_server, authed_page):
    """Each reason in its own words, and the old one goes when the next try starts."""
    page = authed_page
    item_id = insert_item(live_server["data_dir"], title="Reason Book", authors="A. Kumar")
    held = []
    page.route("**/fetch-synopsis", lambda route: held.append(route))
    page.goto(f"{live_server['url']}/item/{item_id}")
    button, why = page.get_by_test_id("fetch-synopsis"), page.get_by_test_id("synopsis-failure")
    expect(why).to_be_hidden()
    general = "That did not work. Reload the page to see what is saved, then try again."
    markup = "<b>Not</b> " + "W" * 200
    tries = [
        (lambda route: route.fulfill(status=500, body="Internal Server Error"), general),
        (lambda route: route.fulfill(status=429, body="Rate limit exceeded"), general),
        (lambda route: route.fulfill(status=429, body="Rate limit exceeded", headers={"Retry-After": "13"}),
         "Too many requests — try again in 13 s"),
        (lambda route: route.abort("failed"),
         "No reply from Shelf. If you made a change, reload to check whether it was saved."),
        (lambda route: route.fulfill(json={"ok": False, "message": "Item not found"}), "Item not found"),
        (lambda route: route.fulfill(json={"ok": False, "message": "No synopsis found"}), "No synopsis found"),
        (lambda route: route.fulfill(content_type="application/json", body="null"), general),
        (lambda route: route.fulfill(json={"ok": False}), general),
        (lambda route: route.fulfill(json={"ok": False, "message": markup}), markup),
    ]
    page.set_viewport_size({"width": 390, "height": 900})
    for number, (answer, said) in enumerate(tries, start=1):
        button.click()
        _wait_held(page, held, number)
        expect(button).to_be_disabled()
        expect(why).to_be_hidden()
        answer(held[-1])
        expect(why).to_be_visible()
        assert why.inner_text() == said
        expect(button).to_be_enabled()
    assert why.locator("b").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
