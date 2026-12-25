"""E2E: a reader rates a book in half-stars, everywhere the rating shows up.

One flow, run at a desktop and at a phone viewport (touch). The item page's
star control (pointer, keyboard, clear, reload), Quick Rate on the scan page,
the edit form's select, and Browse's filter, sort and Rating column.

Focus: each star button carries a stable id, so htmx puts focus back on the
button after the control swaps itself (triage codex-R6). The keyboard step
presses Tab *after* the swap and asserts focus moved on from where the rating
was made, not from the top of the document.

Every page in the run is watched for `console.error` and 5xx responses
(G168); `assert_page_clean` alone covers neither.
"""
import re
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    assert_page_clean,
    attach_page_guard,
    insert_item,
    personal_state,
)

pytestmark = pytest.mark.e2e

_CONTEXTS = [
    pytest.param({"viewport": {"width": 1280, "height": 800}}, "desktop", id="desktop"),
    pytest.param(
        {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True},
        "mobile",
        id="mobile",
    ),
]


def _isbn13(stem12: str) -> str:
    total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(stem12))
    return stem12 + str((10 - total % 10) % 10)


def _watch(page, console_errors, server_errors):
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    page.on("response", lambda r: server_errors.append((r.url, r.status)) if r.status >= 500 else None)


def _login(live_server, ctx, setup_admin):
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{live_server['url']}/login")
    pg.fill("input[name=username]", setup_admin["username"])
    pg.fill("input[name=password]", setup_admin["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    return pg


def _press(locator, label):
    """A tap on a touch context, a click otherwise. Both wait on the response."""
    locator.tap() if label == "mobile" else locator.click()


def _rate(page, locator, label):
    with page.expect_response(lambda r: "/rating" in r.url and r.request.method == "POST") as resp:
        _press(locator, label)
    assert resp.value.status == 200


def _bound(page):
    """Wait until htmx has bound what it just swapped in.

    htmx inserts new content at once but processes its `hx-post` only in the
    settle step, a `settleDelay` (20ms) timer later. Until then the inserted
    node carries `htmx-added`, and a click or Enter on a button inside it
    sends nothing, so the next `expect_response` times out. Call this after
    an assertion that proves the swap landed, never straight after the
    response: before the swap there is no `htmx-added` either.
    """
    expect(page.locator(".htmx-added")).to_have_count(0)


def _focused_id(page):
    return page.evaluate("() => document.activeElement && document.activeElement.id")


def _db_rating(data_dir, item_id):
    return personal_state(data_dir, item_id)["rating"]


@pytest.mark.parametrize("context_kwargs,label", _CONTEXTS)
def test_rating_end_to_end(browser, live_server, setup_admin, context_kwargs, label):
    data_dir = live_server["data_dir"]
    db_path = str(data_dir / "shelf.db")
    base = live_server["url"]
    prefix = f"E2E Rating {label}"
    # G34 (fourth face): unique fields keyed on the variant.
    stem = {"desktop": "978000020001", "mobile": "978000020002"}[label]
    isbn = _isbn13(stem)

    ctx = browser.new_context(**context_kwargs)
    ids: list[int] = []
    console_errors: list = []
    server_errors: list = []
    try:
        page = _login(live_server, ctx, setup_admin)
        _watch(page, console_errors, server_errors)

        item = insert_item(data_dir, title=f"{prefix} Item", isbn=isbn)
        five = insert_item(data_dir, title=f"{prefix} Five", rating=10)
        four = insert_item(data_dir, title=f"{prefix} Four", rating=8)
        two = insert_item(data_dir, title=f"{prefix} Two", rating=4)
        unrated = insert_item(data_dir, title=f"{prefix} Unrated")
        ids = [item, five, four, two, unrated]

        # 1. Item page: the right half of the 4th star is value 8.
        page.goto(f"{base}/item/{item}")
        control = page.locator('[data-testid="rating-control"]')
        expect(control).to_be_visible()
        expect(page.locator('[data-testid="rating-value"]')).to_have_count(0)
        # Related media loads after the page and is taller than its placeholder, so
        # it moves the stars down. A tap begun before that ends beside its star.
        expect(page.locator("#related-media-panel")).to_be_visible()
        _bound(page)
        _rate(page, page.locator(f"#rating-{item}-8"), label)
        expect(page.locator('[data-testid="rating-value"]')).to_have_text("4")
        _bound(page)
        expect(page.locator(f"#rating-{item}-8")).to_have_attribute("aria-pressed", "true")
        expect(page.locator(f"#rating-{item}-7")).to_have_attribute("aria-pressed", "false")
        assert _db_rating(data_dir, item) == 8

        # 2. Keyboard: Tab from the 1st star's right half to the 2nd star's left
        #    half, Enter -> 1½. Rating must not mark the item read.
        page.locator(f"#rating-{item}-2").focus()
        page.keyboard.press("Tab")
        assert _focused_id(page) == f"rating-{item}-3"
        with page.expect_response(lambda r: "/rating" in r.url and r.request.method == "POST"):
            page.keyboard.press("Enter")
        expect(page.locator('[data-testid="rating-value"]')).to_have_text("1½")
        _bound(page)
        assert _db_rating(data_dir, item) == 3
        # codex-R6: the control was swapped; focus is still on the button...
        expect(page.locator(f"#rating-{item}-3")).to_be_focused()
        # ...so the next Tab moves on to the 2nd star's right half, not the page top.
        page.keyboard.press("Tab")
        assert _focused_id(page) == f"rating-{item}-4"
        assert personal_state(data_dir, item)["reading_status"] is None

        # 3. Clear -> unrated; reload keeps it so.
        with page.expect_response(lambda r: "/rating" in r.url and r.request.method == "POST"):
            _press(page.locator(f"#rating-{item}-clear"), label)
        expect(page.locator('[data-testid="rating-value"]')).to_have_count(0)
        _bound(page)
        assert _db_rating(data_dir, item) is None
        # Rate once more and reload: it persists.
        _rate(page, page.locator(f"#rating-{item}-7"), label)
        page.reload()
        expect(page.locator('[data-testid="rating-value"]')).to_have_text("3½")
        expect(page.locator(f"#rating-{item}-7")).to_have_attribute("aria-pressed", "true")

        # 4. Quick Rate: scan the seeded ISBN twice (two cards, one item).
        page.goto(f"{base}/scan")
        switcher = page.locator("div.flex.flex-wrap.gap-2.mb-4")
        switcher.get_by_role("button", name="Quick Rate", exact=True).click()
        for n in (1, 2):
            page.locator("#isbn-input").fill(isbn)
            with page.expect_response(lambda r: r.url.endswith("/api/scan") and r.request.method == "POST"):
                page.locator("#isbn-input").press("Enter")
            expect(page.locator('[data-testid="rating-control"]')).to_have_count(n)
            _bound(page)  # the card's star buttons, before the next scan or tap
        card_ids = page.evaluate(
            "() => [...document.querySelectorAll('[data-testid=rating-control] button[id]')].map(b => b.id)"
        )
        assert len(card_ids) == len(set(card_ids)), card_ids  # unique across both cards
        cards = page.locator('[data-testid="rating-control"]')
        target = cards.nth(0).locator("button[id$='-10']")
        target_id = target.get_attribute("id")
        assert re.fullmatch(rf"scan-\d+-{item}-10", target_id), target_id
        _rate(page, target, label)
        expect(page.locator(f"#{target_id}")).to_have_attribute("aria-pressed", "true")
        _bound(page)
        assert _db_rating(data_dir, item) == 10
        assert personal_state(data_dir, item)["reading_status"] == "read"
        # Focus survives the swap on the card that was rated, and Tab moves on
        # inside it (to its Clear button) rather than restarting at the page top.
        page.locator(f"#{target_id}").focus()  # a tap does not focus on touch
        with page.expect_response(lambda r: "/rating" in r.url and r.request.method == "POST"):
            page.keyboard.press("Enter")  # re-rate 5: a swap with focus on the button
        expect(page.locator(f"#{target_id}")).to_be_focused()
        page.keyboard.press("Tab")
        assert _focused_id(page) == target_id.removesuffix("-10") + "-clear"
        page.goto(f"{base}/item/{item}")
        expect(page.locator('[data-testid="rating-value"]')).to_have_text("5")

        # 5. Edit form: change the select, save, the item page shows it.
        page.goto(f"{base}/item/{item}/edit")
        page.locator('[data-testid="edit-rating"]').select_option("9")
        with page.expect_navigation():
            page.locator('[data-testid="save-btn"]').click()
        page.goto(f"{base}/item/{item}")
        expect(page.locator('[data-testid="rating-value"]')).to_have_text("4½")
        assert _db_rating(data_dir, item) == 9

        # 6. Browse: filter 4★+ and sort by Your Rating; the Rating column.
        page.goto(f"{base}/browse?q={prefix}")
        page.locator('[data-testid="view-list"]').click()  # G127: stays visible at 390px
        rows = page.locator("tr[data-item-id]")
        expect(rows).to_have_count(5)
        if label == "desktop":
            page.locator('[data-testid="column-picker"]').click()
            page.locator('input[data-col="rating"]').check()
            with page.expect_response(lambda r: "/api/search" in r.url):
                page.locator("#rating-filter").select_option("4")
            expect(rows).to_have_count(3)  # 5★, 4★ and the item at 4½
            with page.expect_response(lambda r: "/api/search" in r.url):
                page.locator('select[name="sort"]').select_option("rating")
            titles = page.locator("tr[data-item-id] td[data-col='title']").all_inner_texts()
            order = [t.strip().splitlines()[0].rsplit(" ", 1)[-1] for t in titles]
            assert order == ["Five", "Item", "Four"], titles
            cell = page.locator(f'tr[data-item-id="{five}"] td[data-col="rating"]')
            expect(cell).to_be_visible()
            expect(cell).to_contain_text("★ 5")
            expect(page.locator(f'tr[data-item-id="{item}"] td[data-col="rating"]')).to_contain_text("★ 4½")
        else:
            page.goto(f"{base}/browse?q={prefix}&rating=4&sort=rating")
            page.locator('[data-testid="view-list"]').click()
            expect(rows).to_have_count(3)
            expect(page.locator(f'tr[data-item-id="{two}"]')).to_have_count(0)
            expect(page.locator(f'tr[data-item-id="{unrated}"]')).to_have_count(0)

        assert_page_clean(page)
        assert console_errors == []
        assert server_errors == []
    finally:
        ctx.close()
        conn = sqlite3.connect(db_path)
        try:
            if ids:
                marks = ",".join("?" for _ in ids)
                conn.execute(f"DELETE FROM user_item_state WHERE item_id IN ({marks})", ids)
                conn.execute(f"DELETE FROM item_copies WHERE item_id IN ({marks})", ids)
                conn.execute(f"DELETE FROM items WHERE id IN ({marks})", ids)
            conn.execute("DELETE FROM scan_log WHERE isbn = ?", (isbn,))
            conn.commit()
        except sqlite3.OperationalError:
            conn.rollback()
            raise
        finally:
            conn.close()
