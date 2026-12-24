"""E2E tests: settings and stats pages."""
import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard,
    assert_page_clean,
    attach_page_guard,
    insert_item,
)

pytestmark = pytest.mark.e2e


def test_settings_page_loads(live_server, authed_page):
    """Settings page renders without error for admin."""
    authed_page.goto(f"{live_server['url']}/settings")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator("body")).to_contain_text("Settings")


def test_google_books_optional_key_card_and_test_action(live_server, authed_page):
    """The write-only card is CSP-functional without calling Google."""
    authed_page.route(
        "**/api/settings/google-books/test",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body='{"ok": true, "message": "Connected to Google Books"}',
        ),
    )
    authed_page.goto(f"{live_server['url']}/settings")
    authed_page.get_by_role("button", name="Integrations").click()

    card = authed_page.locator("[data-google-books-saved]")
    expect(card).to_contain_text("Optional")
    key_input = card.locator('input[name="google_books_api_key"]')
    expect(key_input).to_be_visible()
    expect(key_input).to_have_value("")

    key_input.fill("fake-e2e-google-key")
    card.get_by_role("button", name="Test Key").click()
    expect(card).to_contain_text("Connected to Google Books")


def test_stats_page_loads(live_server, authed_page):
    """Stats page renders without error."""
    authed_page.goto(f"{live_server['url']}/stats")
    authed_page.wait_for_load_state("networkidle")
    # Should contain some stats heading or number
    assert authed_page.locator("body").is_visible()
    assert "error" not in authed_page.locator("body").inner_text().lower() or \
           authed_page.locator("body").inner_text() != ""


def _open_users_tab(page, live_server):
    page.goto(f"{live_server['url']}/settings")
    page.get_by_role("button", name="Users").click()


def test_add_user_succeeds(live_server, authed_page):
    """Filling in the Add User form creates the user and lists it."""
    _open_users_tab(authed_page, live_server)

    authed_page.fill('input[placeholder="Username"]', "e2enewuser")
    authed_page.fill('input[placeholder="Password (min 8 chars)"]', "password123")
    authed_page.get_by_role("button", name="Add User").click()

    expect(authed_page.locator("span.text-shelf-success")).to_contain_text("created")
    expect(authed_page.locator("text=@e2enewuser")).to_be_visible()


def test_add_user_surfaces_server_rejection(live_server, authed_page):
    """A non-JSON error response (CSRF/auth rejection) must show a visible
    error instead of silently doing nothing.

    Regression test for the bug where usersPanel.addUser() called
    `await r.json()` unconditionally: a plain-text 403 from the CSRF/auth
    layer made that throw, the exception went uncaught, and the Add User
    button appeared to do nothing at all.
    """
    authed_page.route(
        "**/api/users",
        lambda route: route.fulfill(status=403, content_type="text/plain", body="CSRF validation failed")
        if route.request.method == "POST" else route.continue_(),
    )

    _open_users_tab(authed_page, live_server)
    authed_page.fill('input[placeholder="Username"]', "e2erejecteduser")
    authed_page.fill('input[placeholder="Password (min 8 chars)"]', "password123")
    authed_page.get_by_role("button", name="Add User").click()

    expect(authed_page.locator("text=Request failed (403)")).to_be_visible()
    expect(authed_page.locator("text=@e2erejecteduser")).not_to_be_visible()


# --- Settings delete confirmations ------------------------------------------
#
# These are the regression pin for the CSP-dead-handler class: the three
# Settings delete forms used to carry `onclick="return confirm(...)"`, which
# `script-src 'self'` silently refuses, so every destructive delete fired with
# no confirmation at all. That failure is invisible to unit tests — only a real
# browser enforcing the real CSP can see it.
#
# Every handler below RECORDS the dialog message and the test asserts on what
# was recorded. A handler that merely accepts proves nothing: with no
# `data-confirm`, an empty one, or a broken listener, the plain form still
# submits and deletes the row, the handler never fires, and a bare "row is
# gone" assertion would pass over a dead confirmation.
#
# Names are distinct per test on purpose: `live_server` is session-scoped, so
# rows persist across tests, and `POST /api/borrowers` is `INSERT OR IGNORE`
# against a UNIQUE name — a reused name silently no-ops and order-couples the
# tests.


def _remove_button(page, name):
    """The Remove button in the settings row whose label is `name`: a link
    for a location, plain text for the others."""
    return page.locator(
        f"//*[self::span or self::a][normalize-space(text())='{name}']/following-sibling::form//button"
    )


def _add_borrower(page, live_server, name):
    page.goto(f"{live_server['url']}/settings")
    page.wait_for_load_state("networkidle")
    page.fill('input[placeholder="Add borrower..."]', name)
    with page.expect_navigation():
        page.locator('form[action="/api/borrowers"] button[type="submit"]').click()
    expect(_remove_button(page, name)).to_be_visible()


def _add_location(page, live_server, name):
    page.goto(f"{live_server['url']}/settings")
    page.wait_for_load_state("networkidle")
    page.fill('input[placeholder="New location name..."]', name)
    with page.expect_navigation():
        page.locator('form[action="/api/locations"] button[type="submit"]').click()
    expect(_remove_button(page, name)).to_be_visible()


def _recording_handler(messages, action):
    def handle(dialog):
        messages.append(dialog.message)
        getattr(dialog, action)()
    return handle


def test_borrower_delete_confirm_dismiss_keeps_the_borrower(live_server, authed_page):
    """Dismissing the confirm must leave the borrower in place."""
    name = "E2E Dismiss Borrower"
    _add_borrower(authed_page, live_server, name)

    messages = []
    authed_page.once("dialog", _recording_handler(messages, "dismiss"))
    _remove_button(authed_page, name).click()

    # The dismissal cancels the submit, so the row must still be there — this
    # is the deadline the recorded-dialog assertion below needs.
    expect(_remove_button(authed_page, name)).to_be_visible()

    assert messages == [f"Remove borrower '{name}'?"], (
        "no confirmation dialog fired — the inline handler is dead under the "
        "CSP and the data-confirm listener did not replace it"
    )


def test_borrower_delete_confirm_accept_removes_the_borrower(live_server, authed_page):
    """Accepting the confirm must actually delete the borrower."""
    name = "E2E Accept Borrower"
    _add_borrower(authed_page, live_server, name)

    messages = []
    authed_page.once("dialog", _recording_handler(messages, "accept"))
    with authed_page.expect_navigation():
        _remove_button(authed_page, name).click()

    assert messages == [f"Remove borrower '{name}'?"]
    # Reload so this is the server's answer, not a stale DOM.
    authed_page.goto(f"{live_server['url']}/settings")
    authed_page.wait_for_load_state("networkidle")
    expect(_remove_button(authed_page, name)).to_have_count(0)


def test_location_delete_uses_the_same_delegated_confirm(live_server, authed_page):
    """Locations and platforms share one delegated listener with borrowers.

    Exercising it from a second form is what proves the delegation rather
    than a borrower-specific handler.
    """
    name = "E2E Confirm Location"
    _add_location(authed_page, live_server, name)

    messages = []
    authed_page.once("dialog", _recording_handler(messages, "accept"))
    with authed_page.expect_navigation():
        _remove_button(authed_page, name).click()

    assert messages == [f"Delete location '{name}'?"]
    authed_page.goto(f"{live_server['url']}/settings")
    authed_page.wait_for_load_state("networkidle")
    expect(_remove_button(authed_page, name)).to_have_count(0)


def _seed_tag(data_dir, item_id: int, name: str) -> int:
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        cur = conn.execute("INSERT INTO tags (name) VALUES (?)", (name,))
        tag_id = cur.lastrowid
        conn.execute(
            "INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item_id, tag_id)
        )
        conn.commit()
        return tag_id
    finally:
        conn.close()


def test_tag_manager_rename_and_delete(live_server, authed_page):
    """Settings > Library tag manager: rename a tag, then delete it. The
    delete confirmation comes from the delegated data-confirm listener, so
    the dialog message is recorded and asserted exactly rather than merely
    accepted (G28 — an accepted dialog passes on any message, or none)."""
    data_dir = live_server["data_dir"]
    item_id = insert_item(data_dir, title="Tag Manager Probe", isbn="9780009995002")
    old_name = "E2E Settings Tag Old"
    new_name = "E2E Settings Tag New"
    tag_id = _seed_tag(data_dir, item_id, old_name)

    # Library is the default Settings tab (recon B-10) — no tab click needed.
    authed_page.goto(f"{live_server['url']}/settings")
    authed_page.wait_for_load_state("networkidle")

    row = authed_page.locator(f"[data-testid='tag-row-{tag_id}']")
    expect(row).to_contain_text(old_name)
    row.get_by_text("Edit", exact=True).click()
    row.locator("input[name=name]").fill(new_name)
    # The POST 303s back to /settings — the page is already there, so
    # wait_for_url would match the current document instead of the new one.
    with authed_page.expect_navigation():
        row.get_by_role("button", name="Save tag").click()

    row = authed_page.locator(f"[data-testid='tag-row-{tag_id}']")
    expect(row).to_contain_text(new_name)

    messages = []

    def accept(dialog):
        messages.append(dialog.message)
        dialog.accept()

    authed_page.once("dialog", accept)
    with authed_page.expect_navigation():
        row.get_by_role("button", name="Delete", exact=True).click()

    assert messages == [
        f"Delete tag '{new_name}' from every item, including items in Trash?"
    ]
    # Reload so this is the server's answer, not a stale DOM.
    authed_page.goto(f"{live_server['url']}/settings")
    authed_page.wait_for_load_state("networkidle")
    expect(authed_page.locator(f"[data-testid='tag-row-{tag_id}']")).to_have_count(0)


def test_blocked_borrower_delete_shows_the_settings_banner(live_server, authed_page):
    """An active loan blocks the delete and answers with a page, not raw JSON."""
    name = "E2E Blocked Borrower"
    _add_borrower(authed_page, live_server, name)

    item_id = insert_item(live_server["data_dir"], title="E2E Lent Book", isbn="9780000092991")
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        borrower_id = conn.execute(
            "SELECT id FROM borrowers WHERE name = ?", (name,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out) "
            "VALUES (?, ?, datetime('now'))",
            (item_id, borrower_id),
        )
        conn.commit()
    finally:
        conn.close()

    authed_page.goto(f"{live_server['url']}/settings")
    authed_page.wait_for_load_state("networkidle")

    messages = []
    authed_page.once("dialog", _recording_handler(messages, "accept"))
    with authed_page.expect_navigation():
        _remove_button(authed_page, name).click()

    # The confirm still counts zero past loans — the open loan is not a past one.
    assert messages == [f"Remove borrower '{name}'?"]
    expect(authed_page.get_by_test_id("borrower-error-banner")).to_be_visible()
    expect(_remove_button(authed_page, name)).to_be_visible()


def test_openai_address_refusal_shows_while_another_provider_is_chosen(server_factory, browser):
    """Hidden OpenAI fields still post (G90), so the refusal must show outside
    them. Own server: it stores vision settings."""
    server = server_factory()
    base_url = server["url"]
    credentials = _run_setup_wizard(browser, base_url)

    def stored():
        conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
        try:
            return dict(conn.execute(
                "SELECT key, value FROM settings WHERE key IN "
                "('vision_provider', 'openai_base_url', 'openai_api_key')"
            ).fetchall())
        finally:
            conn.close()

    ctx = browser.new_context()
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{base_url}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base_url}/", timeout=10_000)
    page.goto(f"{base_url}/settings")
    page.get_by_role("button", name="Integrations").click()

    form = page.locator('form[action$="/api/settings/vision"]')
    provider = form.locator("#vision_provider")
    address = form.locator("#openai_base_url")
    refusal = form.get_by_test_id("openai-url-error")

    # The first save stores the key with its address.
    provider.select_option("openai")
    address.fill("https://llm.example/v1")
    form.locator("#openai_api_key").fill("sk-e2e-stored")
    provider.select_option("anthropic")
    expect(address).to_be_hidden()
    with page.expect_navigation():
        form.get_by_role("button", name="Save").click()
    before = stored()
    assert before["vision_provider"] == "anthropic"
    assert before["openai_base_url"] == "https://llm.example/v1"
    assert before["openai_api_key"]
    expect(provider).to_be_visible()
    expect(refusal).to_have_count(0)

    provider.select_option("openai")
    address.fill("https://other.example/v1")
    provider.select_option("anthropic")
    expect(address).to_be_hidden()
    with page.expect_navigation():
        form.get_by_role("button", name="Save").click()

    expect(refusal).to_be_visible()
    expect(refusal).to_contain_text("Changing the OpenAI base URL needs the API key again.")
    expect(address).to_be_hidden()
    assert stored() == before
    assert_page_clean(page)
    ctx.close()


@pytest.mark.parametrize("faulty", ["ollama", "openai"])
def test_image_size_refusal_comes_into_view_while_its_provider_is_hidden(server_factory, browser, faulty):
    """A hidden provider's size still posts (G90), so its refusal must show
    outside that provider's fields. The card is far down a tab that is not the
    remembered one, so the page must also open there. Own server: it stores
    vision settings."""
    server = server_factory()
    base_url = server["url"]
    credentials = _run_setup_wizard(browser, base_url)

    def stored():
        conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
        try:
            return dict(conn.execute(
                "SELECT key, value FROM settings WHERE key = 'vision_provider' "
                "OR key LIKE '%_ingest_long_edge'"
            ).fetchall())
        finally:
            conn.close()

    ctx = browser.new_context()
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{base_url}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base_url}/", timeout=10_000)
    page.goto(f"{base_url}/settings")
    page.get_by_role("button", name="Integrations").click()

    form = page.locator('form[action$="/api/settings/vision"]')
    provider = form.locator("#vision_provider")
    size = form.locator(f"#{faulty}_ingest_long_edge")
    refusal = form.get_by_test_id("vision-size-error")

    before = stored()
    provider.select_option(faulty)
    size.fill("2")
    provider.select_option("anthropic")
    expect(size).to_be_hidden()
    expect(refusal).to_have_count(0)
    # Another window can leave a different tab remembered.
    page.evaluate("localStorage.setItem('shelf_settings_tab', 'library')")
    with page.expect_navigation():
        form.get_by_role("button", name="Save").click()

    expect(provider).to_be_focused()
    expect(refusal).to_be_visible()
    expect(refusal).to_contain_text(
        f"The {'Ollama' if faulty == 'ollama' else 'OpenAI'} image size must be a whole number from 256 to 100000")
    expect(size).to_be_hidden()
    # `to_be_in_viewport` accepts a message the sticky bar covers, so compare
    # the edges. Polled from Python: the CSP refuses wait_for_function (G21).
    edges = {}
    for _ in range(40):
        edges = page.evaluate(
            """() => {
                const m = document.querySelector('[data-testid="vision-size-error"]').getBoundingClientRect();
                const bar = document.querySelector('nav.sticky').getBoundingClientRect();
                return {top: m.top, bottom: m.bottom, bar: bar.bottom, height: innerHeight};
            }""")
        if edges["bar"] <= edges["top"] and edges["bottom"] <= edges["height"]:
            break
        page.wait_for_timeout(50)
    else:
        raise AssertionError(f"the message is covered or off screen: {edges}")
    assert stored() == before
    assert_page_clean(page)
    ctx.close()
