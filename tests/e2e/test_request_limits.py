"""E2E: the request-edge refusals as a user meets them (plan
request-edge-limits, T4).

Four refusals, each driven through the real page in a real browser:

1. an HTMX 429 from the rate limiter raises an Italian toast naming the wait,
   while the cover review page keeps its own throttled notice;
1b. the same toast when the control that sent the request is gone by the time
   the 429 arrives (the payload carries `"target": "body"`);
2. a burst of refusals raises one toast per refusal, not one per request;
3. a 17 MB upload answers the 413 and the page words it as `10 MB`;
4. a rate-limited sign-in gets its form back with the wait, in the browser's
   language.

Every E2E server boots with the limiter off, so the rate tests opt back in with
`server_factory({"SHELF_DISABLE_RATE_LIMIT": ""})`: `env_extra` is applied last
and an empty string is falsy. The saved language is written to the database
before the page loads while the browser stays `en-US`, so the toast also proves
the saved choice beats `Accept-Language`. Filling a bucket with in-page
`fetch` calls is setup (G164); the subject is always the control's own request.
"""
import re
import sqlite3

import httpx
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    _wait_held,
    assert_page_clean,
    attach_page_guard,
    insert_item,
)

pytestmark = pytest.mark.e2e

_LIMITER_ON = {"SHELF_DISABLE_RATE_LIMIT": ""}
_RATE_TOAST = re.compile(r"Troppe richieste: riprova tra \d+ s")
_BODY_TOAST = "Supera il limite di 10 MB"

_FILL_BUCKET = """async () => {
    for (let i = 0; i < 70; i++) {
        const r = await fetch('/api/v1/stats');
        if (r.status === 429) { return i + 1; }
    }
    return 0;
}"""


# Records each toast's text as it is added to the container. A renewed text
# changes a child of the toast, so it does not count.
_WATCH_TOASTS = """
window.__toastAppends = [];
new MutationObserver(function (records) {
    records.forEach(function (r) {
        if (r.target.id !== 'toast-container') return;
        r.addedNodes.forEach(function (n) { window.__toastAppends.push(n.textContent); });
    });
}).observe(document, { childList: true, subtree: true });
"""


def _use_italian(data_dir):
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        conn.execute("UPDATE users SET language = 'it'")
        conn.commit()
    finally:
        conn.close()


def _seed_cover_less(data_dir):
    for n, stamp in enumerate(("2020-01-01", "2020-01-02", "2020-01-03"), start=1):
        insert_item(
            data_dir, title=f"Limit Item {n}", media_type="book",
            isbn=None, cover_path=None, updated_at=f"{stamp} 00:00:00",
        )


def _sign_in(page, base, credentials):
    page.goto(f"{base}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/", timeout=10_000)


def _open_review(browser, server):
    """Wizard, seed, Italian, sign in, open /cover-review. Returns (ctx, page)."""
    base = server["url"]
    credentials = _run_setup_wizard(browser, base)
    _seed_cover_less(server["data_dir"])
    _use_italian(server["data_dir"])
    ctx = browser.new_context()
    page = attach_page_guard(ctx.new_page())
    _sign_in(page, base, credentials)
    page.goto(f"{base}/cover-review")
    page.wait_for_load_state("networkidle")
    return ctx, page


def _toasts(page, pattern):
    return page.locator("#toast-container > div").filter(has_text=pattern)


def test_a_throttled_dismiss_raises_the_translated_toast(server_factory, browser):
    server = server_factory(_LIMITER_ON)
    ctx, page = _open_review(browser, server)
    try:
        title = page.get_by_test_id("cover-review-title")
        expect(title).to_have_text("Limit Item 3")

        assert page.evaluate(_FILL_BUCKET) > 0, "the general bucket never filled"

        # Skip draws on its own bucket, so it still works.
        page.get_by_test_id("cover-review-skip").click()
        expect(title).to_have_text("Limit Item 2")
        expect(page.locator(".htmx-added")).to_have_count(0)

        # The general bucket is full: Dismiss is refused, the title stays.
        page.get_by_test_id("cover-review-dismiss").click()
        expect(_toasts(page, _RATE_TOAST)).to_have_count(1)
        expect(page.get_by_test_id("cover-review-throttled")).to_be_visible()
        expect(title).to_have_text("Limit Item 2")
        assert_page_clean(page)
    finally:
        ctx.close()


def test_a_refusal_toast_survives_the_removal_of_its_control(server_factory, browser):
    server = server_factory(_LIMITER_ON)
    ctx, page = _open_review(browser, server)
    try:
        held = []
        page.route("**/api/covers/review/*/dismiss", lambda route: held.append(route))
        page.get_by_test_id("cover-review-dismiss").click()
        _wait_held(page, held)
        assert len(held) == 1, "the Dismiss request was not held"

        assert page.evaluate(_FILL_BUCKET) > 0, "the general bucket never filled"
        page.evaluate(
            "document.querySelector('[data-testid=cover-review-dismiss]').remove()")
        expect(page.get_by_test_id("cover-review-dismiss")).to_have_count(0)

        held[0].continue_()
        expect(_toasts(page, _RATE_TOAST)).to_have_count(1)
        assert_page_clean(page)
    finally:
        ctx.close()


def test_a_successful_skip_keeps_the_throttled_notice(server_factory, browser):
    """Skip has its own bucket, so its 200 says nothing about Dismiss's."""
    server = server_factory(_LIMITER_ON)
    ctx, page = _open_review(browser, server)
    try:
        title = page.get_by_test_id("cover-review-title")
        notice = page.get_by_test_id("cover-review-throttled")
        expect(title).to_have_text("Limit Item 3")

        assert page.evaluate(_FILL_BUCKET) > 0, "the general bucket never filled"
        with page.expect_response(lambda r: r.url.endswith("/dismiss")) as refused:
            page.get_by_test_id("cover-review-dismiss").click()
        assert refused.value.status == 429
        expect(notice).to_be_visible()

        with page.expect_response(lambda r: "/covers/review/next" in r.url) as skipped:
            page.get_by_test_id("cover-review-skip").click()
        assert skipped.value.status == 200
        expect(title).to_have_text("Limit Item 2")
        expect(page.locator(".htmx-added")).to_have_count(0)
        # Read directly, not through expect(): the old handler hid it on the
        # 200, before the swap, so the notice is already gone by now (G31).
        assert notice.is_visible()
        assert_page_clean(page)
    finally:
        ctx.close()


def test_a_late_refusal_after_a_skip_swap_raises_the_notice(server_factory, browser):
    """The 429 arrives after Skip swapped out the Dismiss button that sent it."""
    server = server_factory(_LIMITER_ON)
    ctx, page = _open_review(browser, server)
    try:
        title = page.get_by_test_id("cover-review-title")
        notice = page.get_by_test_id("cover-review-throttled")
        expect(title).to_have_text("Limit Item 3")

        held = []
        page.route("**/api/covers/review/*/dismiss", lambda route: held.append(route))
        page.get_by_test_id("cover-review-dismiss").click()
        _wait_held(page, held)
        assert len(held) == 1, "the Dismiss request was not held"

        assert page.evaluate(_FILL_BUCKET) > 0, "the general bucket never filled"
        with page.expect_response(lambda r: "/covers/review/next" in r.url) as skipped:
            page.get_by_test_id("cover-review-skip").click()
        assert skipped.value.status == 200
        expect(title).to_have_text("Limit Item 2")
        expect(page.locator(".htmx-added")).to_have_count(0)

        with page.expect_response(lambda r: r.url.endswith("/dismiss")) as refused:
            held[0].continue_()
        assert refused.value.status == 429
        expect(_toasts(page, _RATE_TOAST)).to_have_count(1)
        expect(notice).to_be_visible()
        assert_page_clean(page)
    finally:
        ctx.close()


def test_a_burst_of_refusals_raises_one_toast_per_refusal(server_factory, browser):
    """A repeat of a refusal whose toast is up adds nothing; another adds its own.

    The same refusal is the same deadline (within 2 s) for `rate` and the same
    `limit_bytes` for `body`. A repeat renews its toast, so the window is 8 s
    from the last repeat. `page.clock` moves the toast's timers and `Date.now`
    together, so the edges are exact. Appends are counted, not the DOM (G82).
    """
    server = server_factory()
    ctx, page = _open_review(browser, server)
    try:
        page.add_init_script(_WATCH_TOASTS)
        page.clock.install()
        page.goto(f"{server['url']}/cover-review")
        page.wait_for_load_state("networkidle")
        # A number is seconds.
        page.clock.pause_at(page.evaluate("Date.now()") / 1000 + 5)

        def fire(after_ms, **detail):
            if after_ms:
                page.clock.run_for(after_ms)
            page.evaluate("""(detail) => document.body.dispatchEvent(
                new CustomEvent('shelfRefused', {detail}))""", detail)

        def raised(text):
            return page.evaluate(
                "text => window.__toastAppends.filter(t => t.includes(text)).length", text)

        rate = "Troppe richieste"
        fire(0, kind="rate", retry_after=17)      # deadline 17,000
        assert raised(rate) == 1
        fire(7999, kind="rate", retry_after=9)    # 16,999: the same, inside
        assert raised(rate) == 1
        fire(7999, kind="rate", retry_after=1)    # 16,998: inside the renewed life
        assert raised(rate) == 1
        fire(100, kind="rate", retry_after=30)    # another bucket
        assert raised(rate) == 2
        fire(100, kind="rate", retry_after=1)     # the first again (A, B, A)
        assert raised(rate) == 2
        fire(100, kind="body", limit_bytes=10485760)
        fire(100, kind="body", limit_bytes=10485760)
        assert raised("Supera il limite di 10 MB") == 1
        fire(100, kind="body", limit_bytes=20971520)
        assert raised("Supera il limite di 20 MB") == 1
        assert raised(rate) == 2
        # Every toast has gone. The same limit is refused again: a new toast.
        fire(8000, kind="body", limit_bytes=10485760)
        assert raised("Supera il limite di 10 MB") == 2
        assert_page_clean(page)
    finally:
        ctx.close()


def test_an_oversize_upload_raises_the_translated_413_toast(server_factory, browser):
    server = server_factory()
    ctx, page = _open_review(browser, server)
    try:
        title = page.get_by_test_id("cover-review-title")
        expect(title).to_have_text("Limit Item 3")

        upload = page.get_by_test_id("cover-upload")
        upload.locator('input[type="file"]').set_input_files({
            "name": "huge.jpg", "mimeType": "image/jpeg",
            "buffer": b"\xff\xd8\xff" + b"\x00" * (17 * 1024 * 1024),
        })
        with page.expect_response(
            lambda r: r.url.endswith("/cover-upload") and r.request.method == "POST"
        ) as info:
            upload.locator("button[type=submit]").click()
        assert info.value.status == 413

        expect(_toasts(page, _BODY_TOAST)).to_have_count(1)
        expect(title).to_have_text("Limit Item 3")
        assert_page_clean(page)
    finally:
        ctx.close()


def test_a_rate_limited_sign_in_keeps_its_form_and_says_how_long(server_factory, browser):
    server = server_factory(_LIMITER_ON)
    base = server["url"]
    credentials = _run_setup_wizard(browser, base)

    refused = None
    with httpx.Client(base_url=base, verify=False, follow_redirects=False) as client:
        for _ in range(30):
            r = client.post("/login", data={
                "username": credentials["username"], "password": "wrong-password"})
            if r.status_code == 429:
                refused = r
                break
    assert refused is not None, "the sign-in bucket never filled"

    ctx = browser.new_context(locale="it-IT")
    try:
        page = attach_page_guard(ctx.new_page())
        page.goto(f"{base}/login")
        page.fill("input[name=username]", credentials["username"])
        page.fill("input[name=password]", credentials["password"])
        with page.expect_response(
            lambda r: r.url.endswith("/login") and r.request.method == "POST"
        ) as info:
            page.click("button[type=submit]")
        assert info.value.status == 429
        assert int(info.value.headers["retry-after"]) >= 1

        expect(page.get_by_text(re.compile(r"Troppi tentativi: riprova tra \d+ s"))).to_be_visible()
        expect(page.locator("input[name=password]")).to_be_visible()
        assert page.url == f"{base}/login"
        assert_page_clean(page)
    finally:
        ctx.close()
