"""E2E self-tests: the page guard's environment-fault retry.

Chromium aborts a page's own `/static/` files with `net::ERR_NETWORK_CHANGED`
when a host interface changes mid-run, and the page then loads without its
Alpine components. `attach_page_guard` wraps `goto` so that exactly that case
— a same-origin `/static/` file failing with an environment marker during the
navigation — is re-navigated once, and reported. Nothing else is retried.

`route.abort()` cannot produce ERR_NETWORK_CHANGED, so these tests widen the
marker tuple to `net::ERR_INTERNET_DISCONNECTED` with monkeypatch and abort
with `"internetdisconnected"`.

Like `test_component_load_guard.py`, this file follows the sanctioned
suppression sequence: assert the signature, clear the recorder lists, then
`assert_page_clean`. Each test that provokes a retry clears its page's retry
record after asserting it, so a quiet suite still prints no
`E2E environment retries` section.
"""
import sqlite3

import pytest

import tests.e2e.conftest as conftest_mod
from tests.e2e.conftest import (
    APP_DIR,
    _API_WRITES_ATTR,
    _ENV_RETRIES_ATTR,
    _RECORDER_ATTRS,
    _REQUEST_FAILURES_ATTR,
    _env_fault_label,
    _env_retry_line,
    _page_record_sections,
    assert_page_clean,
    attach_page_guard,
    insert_item,
)

pytestmark = pytest.mark.e2e

_WIDENED = ("net::ERR_INTERNET_DISCONNECTED",)
_COMPONENTS = "**/static/js/components.js"


def _login(browser, base_url, credentials):
    """New context, logged in through the real UI, with a counter of every
    navigation request's URL installed before the first navigation."""
    ctx = browser.new_context()
    pg = attach_page_guard(ctx.new_page())
    navigations: list[str] = []
    pg.on(
        "request",
        lambda r: navigations.append(r.url) if r.is_navigation_request() else None,
    )
    pg.goto(f"{base_url}/login")
    pg.fill("input[name=username]", credentials["username"])
    pg.fill("input[name=password]", credentials["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{base_url}/", timeout=10_000)
    return ctx, pg, navigations


def _clear(pg):
    """Clear every recorder list and the retry record, in place."""
    for attr in _RECORDER_ATTRS:
        getattr(pg, attr).clear()
    getattr(pg, _ENV_RETRIES_ATTR).clear()


def _seed_item_with_cover(data_dir) -> int:
    """An item whose cover is a real file on disk, so every other page that
    lists it (Browse, in later tests on this session server) loads it with a
    200 and stays quiet. The app's own PNG icon: the browser sniffs bytes."""
    item_id = insert_item(data_dir, title="Env Fault Cover", media_type="book", isbn=None)
    image = (APP_DIR / "static" / "icons" / "icon-192.png").read_bytes()
    (data_dir / "covers").mkdir(exist_ok=True)
    (data_dir / "covers" / f"{item_id}.jpg").write_bytes(image)
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        conn.execute(
            "UPDATE items SET cover_path = ? WHERE id = ?",
            (f"covers/{item_id}.jpg", item_id),
        )
        conn.commit()
    finally:
        conn.close()
    return item_id


def _failures(pg, needle):
    return [d for u, d in getattr(pg, _REQUEST_FAILURES_ATTR) if needle in u]


def test_static_env_fault_is_retried_once(live_server, browser, setup_admin, monkeypatch):
    monkeypatch.setattr(conftest_mod, "_ENV_FAULT_MARKERS", _WIDENED)
    base = live_server["url"]
    ctx, pg, navigations = _login(browser, base, setup_admin)

    pg.route(_COMPONENTS, lambda r: r.abort("internetdisconnected"), times=1)
    pg.goto(f"{base}/browse")

    assert navigations.count(f"{base}/browse") == 2
    retries = getattr(pg, _ENV_RETRIES_ATTR)
    assert len(retries) == 1
    assert retries[0]["failed_url"].endswith("/static/js/components.js")
    assert retries[0]["marker"] == "net::ERR_INTERNET_DISCONNECTED"
    assert retries[0]["hit_again"] is False
    # The broken load's record is gone; the redone load is recorded in full.
    assert _failures(pg, "components.js") == []
    assert_page_clean(pg)

    getattr(pg, _ENV_RETRIES_ATTR).clear()  # R10: keep the run's summary quiet
    ctx.close()


def test_static_env_fault_on_both_attempts_is_not_retried_twice(
    live_server, browser, setup_admin, monkeypatch
):
    monkeypatch.setattr(conftest_mod, "_ENV_FAULT_MARKERS", _WIDENED)
    base = live_server["url"]
    ctx, pg, navigations = _login(browser, base, setup_admin)

    pg.route(_COMPONENTS, lambda r: r.abort("internetdisconnected"))
    pg.goto(f"{base}/browse")
    pg.wait_for_timeout(250)

    assert navigations.count(f"{base}/browse") == 2
    retries = getattr(pg, _ENV_RETRIES_ATTR)
    assert len(retries) == 1
    assert retries[0]["hit_again"] is True
    assert len(_failures(pg, "components.js")) == 1

    _clear(pg)
    assert_page_clean(pg)
    ctx.close()


def test_other_failure_code_on_static_is_not_retried(
    live_server, browser, setup_admin, monkeypatch
):
    monkeypatch.setattr(conftest_mod, "_ENV_FAULT_MARKERS", _WIDENED)
    base = live_server["url"]
    ctx, pg, navigations = _login(browser, base, setup_admin)

    pg.route(_COMPONENTS, lambda r: r.abort("connectionrefused"), times=1)
    pg.goto(f"{base}/browse")
    pg.wait_for_timeout(250)

    assert navigations.count(f"{base}/browse") == 1
    assert getattr(pg, _ENV_RETRIES_ATTR) == []
    failed = _failures(pg, "components.js")
    assert len(failed) == 1 and "ERR_CONNECTION_REFUSED" in failed[0]

    _clear(pg)
    assert_page_clean(pg)
    ctx.close()


def test_non_static_env_fault_during_goto_is_not_retried(
    live_server, browser, setup_admin, monkeypatch
):
    """A same-origin subresource outside `/static/` that fails *during* the
    navigation (a cover `<img>`, which blocks `load`) — the case where a
    retry could happen, so dropping the `/static/` condition turns it red."""
    monkeypatch.setattr(conftest_mod, "_ENV_FAULT_MARKERS", _WIDENED)
    base = live_server["url"]
    ctx, pg, navigations = _login(browser, base, setup_admin)
    item_id = _seed_item_with_cover(live_server["data_dir"])

    pg.route(f"**/covers/{item_id}.jpg", lambda r: r.abort("internetdisconnected"))
    pg.goto(f"{base}/item/{item_id}")

    assert navigations.count(f"{base}/item/{item_id}") == 1
    assert getattr(pg, _ENV_RETRIES_ATTR) == []
    # G108: the aborted request really was recorded, or this proves nothing.
    failed = _failures(pg, f"/covers/{item_id}.jpg")
    assert len(failed) == 1 and "ERR_INTERNET_DISCONNECTED" in failed[0]

    _clear(pg)
    assert_page_clean(pg)
    ctx.close()


def test_non_static_env_fault_after_load_is_not_retried(
    live_server, browser, setup_admin, monkeypatch
):
    """An `/api/` call fired after load, failing with the marker, is never
    retried or replayed."""
    monkeypatch.setattr(conftest_mod, "_ENV_FAULT_MARKERS", _WIDENED)
    base = live_server["url"]
    ctx, pg, navigations = _login(browser, base, setup_admin)

    pg.goto(f"{base}/browse")
    pg.route("**/api/search*", lambda r: r.abort("internetdisconnected"))
    with pg.expect_event("requestfailed", lambda r: "/api/search" in r.url):
        pg.evaluate("() => { fetch('/api/search?q=x').catch(function () {}); }")

    assert navigations.count(f"{base}/browse") == 1
    assert getattr(pg, _ENV_RETRIES_ATTR) == []
    failed = _failures(pg, "/api/search")
    assert len(failed) == 1 and "ERR_INTERNET_DISCONNECTED" in failed[0]

    _clear(pg)
    assert_page_clean(pg)
    ctx.close()


def test_shipped_marker_does_not_match_other_codes(live_server, browser, setup_admin):
    """Unpatched, the tuple names only ERR_NETWORK_CHANGED."""
    base = live_server["url"]
    ctx, pg, navigations = _login(browser, base, setup_admin)

    pg.route(_COMPONENTS, lambda r: r.abort("internetdisconnected"), times=1)
    pg.goto(f"{base}/browse")
    pg.wait_for_timeout(250)

    assert navigations.count(f"{base}/browse") == 1
    assert getattr(pg, _ENV_RETRIES_ATTR) == []
    assert len(_failures(pg, "components.js")) == 1

    _clear(pg)
    assert_page_clean(pg)
    ctx.close()


def test_retry_line_format():
    record = {"target": "https://h/browse", "marker": "net::ERR_NETWORK_CHANGED",
              "failed_url": "https://h/static/js/app.js", "hit_again": False}
    assert _env_retry_line("tests/e2e/t.py::test_x", record) == (
        "tests/e2e/t.py::test_x: goto https://h/browse retried after "
        "net::ERR_NETWORK_CHANGED on https://h/static/js/app.js"
    )
    record["hit_again"] = True
    assert _env_retry_line("n", record).endswith(" — the retry hit it again")


# ---------------------------------------------------------------------------
# T2: the per-page request record a failed test's report carries
# ---------------------------------------------------------------------------


def _settle_and_clear(pg):
    """Drop the login flow's own record (its redirect, its POST), so the
    page's record starts at the load under test (as
    test_component_load_guard's quiet-page control does)."""
    pg.wait_for_load_state("networkidle")
    pg.wait_for_timeout(300)
    _clear(pg)


def test_page_record_labels_an_env_fault(live_server, browser, setup_admin, monkeypatch):
    monkeypatch.setattr(conftest_mod, "_ENV_FAULT_MARKERS", _WIDENED)
    base = live_server["url"]
    ctx, pg, _ = _login(browser, base, setup_admin)
    _settle_and_clear(pg)

    pg.route(_COMPONENTS, lambda r: r.abort("internetdisconnected"))
    pg.goto(f"{base}/browse")
    pg.wait_for_timeout(250)

    sections = _page_record_sections([pg])
    assert len(sections) == 1
    title, body = sections[0]
    assert title == f"e2e page record: {base}/browse"
    lines = body.splitlines()
    assert lines[0].startswith("ENVIRONMENT FAULT: net::ERR_INTERNET_DISCONNECTED on ")
    assert "components.js" in lines[0]
    failed_at = lines.index("Failed requests:")
    assert "components.js" in lines[failed_at + 1]

    _clear(pg)
    assert_page_clean(pg)
    ctx.close()


def test_page_record_of_a_quiet_page_says_so(live_server, browser, setup_admin):
    base = live_server["url"]
    ctx, pg, _ = _login(browser, base, setup_admin)
    _settle_and_clear(pg)

    pg.goto(f"{base}/browse")
    pg.wait_for_timeout(250)

    assert _page_record_sections([pg]) == [
        (f"e2e page record: {base}/browse",
         "no failed request, no non-2xx response, no console error"),
    ]
    assert_page_clean(pg)
    ctx.close()


def test_page_record_of_a_plain_failure_has_no_env_label(
    live_server, browser, setup_admin
):
    base = live_server["url"]
    ctx, pg, _ = _login(browser, base, setup_admin)
    _settle_and_clear(pg)

    pg.route(_COMPONENTS, lambda r: r.abort())
    pg.goto(f"{base}/browse")
    pg.wait_for_timeout(250)

    (_, body), = _page_record_sections([pg])
    lines = body.splitlines()
    assert lines[0] == "Failed requests:"
    assert "components.js" in lines[1] and "ERR_FAILED" in lines[1]
    assert "ENVIRONMENT FAULT" not in body

    _clear(pg)
    assert_page_clean(pg)
    ctx.close()


def test_page_record_lists_api_writes(live_server, browser, setup_admin):
    """A mutating request is recorded with its status — the evidence a
    failed click needs: whether its write fired and what it got back."""
    base = live_server["url"]
    ctx, pg, _ = _login(browser, base, setup_admin)
    pg.goto(f"{base}/browse")
    _settle_and_clear(pg)

    # No X-CSRF-Token on purpose: the refusal is the answer under test.
    with pg.expect_response(lambda r: r.request.method == "POST"):
        pg.evaluate(
            "() => { fetch('/api/items', {method: 'POST'}).catch(function () {}); }"
        )
    pg.wait_for_timeout(100)

    writes = getattr(pg, _API_WRITES_ATTR)
    assert len(writes) == 1
    url, display = writes[0]
    assert url == f"{base}/api/items"
    assert display.startswith(f"POST {base}/api/items → 4")
    (_, body), = _page_record_sections([pg])
    assert "API writes:" in body and f"  - {display}" in body

    _clear(pg)
    assert_page_clean(pg)
    ctx.close()


def test_assert_page_clean_leads_with_the_env_label(
    live_server, browser, setup_admin, monkeypatch
):
    monkeypatch.setattr(conftest_mod, "_ENV_FAULT_MARKERS", _WIDENED)
    base = live_server["url"]
    ctx, pg, _ = _login(browser, base, setup_admin)
    _settle_and_clear(pg)

    pg.route(_COMPONENTS, lambda r: r.abort("internetdisconnected"))
    pg.goto(f"{base}/browse")

    with pytest.raises(AssertionError) as exc_info:
        assert_page_clean(pg)
    first, _, rest = str(exc_info.value).partition("\n")
    assert first.startswith("ENVIRONMENT FAULT: net::ERR_INTERNET_DISCONNECTED on ")
    assert "components.js" in first
    assert "uncaught page error(s) on" in rest

    _clear(pg)  # R10: also drops the retry record
    assert_page_clean(pg)
    ctx.close()


def test_assert_page_clean_without_env_fault_is_unlabelled(
    live_server, browser, setup_admin
):
    """Without an environment fault the message is today's, byte for byte:
    it opens with the error count, not an empty label line.
    test_component_load_guard's byte-identical pin checks only for absent
    diagnostics, so an unconditional `label + "\\n"` passes it."""
    base = live_server["url"]
    ctx, pg, _ = _login(browser, base, setup_admin)
    _settle_and_clear(pg)

    pg.evaluate("() => { setTimeout(function () { throw new Error('plain boom'); }, 0); }")
    pg.wait_for_timeout(500)
    assert getattr(pg, _RECORDER_ATTRS[0]), "the scheduled throw never landed"

    with pytest.raises(AssertionError) as exc_info:
        assert_page_clean(pg)
    assert str(exc_info.value).startswith("1 uncaught page error(s) on ")

    _clear(pg)
    assert_page_clean(pg)
    ctx.close()


# ---------------------------------------------------------------------------
# Diff-review pins: a write vetoes the retry (codex-B1), the marker is matched
# against the failure text only (codex-B2), and out-of-order answers to
# same-URL writes each reach their own record (codex-M1). The pages are
# fulfilled by Playwright routes on an origin nothing listens on, so no
# request reaches the app.
# ---------------------------------------------------------------------------

_FIXTURE_ORIGIN = "http://127.0.0.1:51234"


def _routed_page(browser, html):
    """A guarded page whose `/page` document is `html`, with a counter of
    every navigation request's URL installed before the first navigation."""
    ctx = browser.new_context()
    pg = attach_page_guard(ctx.new_page())
    navigations: list[str] = []
    pg.on(
        "request",
        lambda r: navigations.append(r.url) if r.is_navigation_request() else None,
    )
    pg.route(f"{_FIXTURE_ORIGIN}/page",
             lambda r: r.fulfill(content_type="text/html", body=html))
    return ctx, pg, navigations


def test_load_that_wrote_is_not_redone(browser, monkeypatch):
    """A page that POSTs on load and then loses a static file keeps its first
    load: the write is sent once, and both it and the failure stay recorded."""
    monkeypatch.setattr(conftest_mod, "_ENV_FAULT_MARKERS", _WIDENED)
    ctx, pg, navigations = _routed_page(
        browser,
        "<script>fetch('/write', {method: 'POST', body: 'x'})"
        ".catch(function () {});</script>"
        '<script src="/static/x.js"></script>',
    )
    posts: list[str] = []
    pg.route("**/write",
             lambda r: (posts.append(r.request.method), r.fulfill(status=200, body="ok")))
    pg.route("**/static/x.js",
             lambda r: r.fulfill(content_type="application/javascript", body=""))
    pg.route("**/static/x.js", lambda r: r.abort("internetdisconnected"), times=1)

    pg.goto(f"{_FIXTURE_ORIGIN}/page")
    pg.wait_for_timeout(250)

    assert posts == ["POST"]
    assert navigations == [f"{_FIXTURE_ORIGIN}/page"]
    assert getattr(pg, _ENV_RETRIES_ATTR) == []
    writes = getattr(pg, _API_WRITES_ATTR)
    assert [d for _, d in writes] == [f"POST {_FIXTURE_ORIGIN}/write → 200"]
    failed = _failures(pg, "/static/x.js")
    assert len(failed) == 1 and failed[0].endswith("net::ERR_INTERNET_DISCONNECTED")
    assert _env_fault_label(pg).startswith(
        "ENVIRONMENT FAULT: net::ERR_INTERNET_DISCONNECTED on ")

    _clear(pg)
    assert_page_clean(pg)
    ctx.close()


def test_marker_in_the_url_is_not_a_fault(browser):
    """The shipped marker inside a static file's query string, on a file that
    failed with another code: no retry and no environment label."""
    url = "/static/x.js?tag=net::ERR_NETWORK_CHANGED"
    ctx, pg, navigations = _routed_page(browser, f'<script src="{url}"></script>')
    pg.route("**/static/x.js*",
             lambda r: r.fulfill(content_type="application/javascript", body=""))
    pg.route("**/static/x.js*", lambda r: r.abort("connectionrefused"), times=1)

    pg.goto(f"{_FIXTURE_ORIGIN}/page")
    pg.wait_for_timeout(250)

    assert navigations == [f"{_FIXTURE_ORIGIN}/page"]
    assert getattr(pg, _ENV_RETRIES_ATTR) == []
    failed = _failures(pg, "/static/x.js")
    assert len(failed) == 1 and "net::ERR_NETWORK_CHANGED" in failed[0]
    assert failed[0].endswith("net::ERR_CONNECTION_REFUSED")
    assert _env_fault_label(pg) == ""

    _clear(pg)
    assert_page_clean(pg)
    ctx.close()


def test_same_url_writes_answered_out_of_order(browser):
    """Two POSTs to one URL, the second answered first: each record carries
    its own request's status, not the other's."""
    ctx, pg, _ = _routed_page(browser, "<!doctype html><title>writes</title>")
    held: list = []
    pg.route("**/write", lambda r: held.append(r))
    pg.goto(f"{_FIXTURE_ORIGIN}/page")

    pg.evaluate("""() => {
        fetch('/write', {method: 'POST', body: 'first'}).catch(function () {});
        fetch('/write', {method: 'POST', body: 'second'}).catch(function () {});
    }""")
    deadline = 50
    while len(held) < 2 and deadline:
        pg.wait_for_timeout(50)
        deadline -= 1
    assert [r.request.post_data for r in held] == ["first", "second"]
    with pg.expect_response(lambda r: r.request.post_data == "second"):
        held[1].fulfill(status=409, body="second")
    with pg.expect_response(lambda r: r.request.post_data == "first"):
        held[0].fulfill(status=200, body="first")

    writes = [d for _, d in getattr(pg, _API_WRITES_ATTR)]
    assert writes == [
        f"POST {_FIXTURE_ORIGIN}/write → 200",
        f"POST {_FIXTURE_ORIGIN}/write → 409",
    ]

    _clear(pg)
    assert_page_clean(pg)
    ctx.close()
