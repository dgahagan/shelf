"""E2E tests: settings and stats pages."""
import json
import sqlite3
from urllib.parse import parse_qs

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


def _open_users_tab(page, live_server):
    page.goto(f"{live_server['url']}/settings")
    page.get_by_role("button", name="Users").click()


@pytest.mark.firefox
def test_add_user_succeeds(live_server, authed_page):
    """Filling in the Add User form creates the user and lists it."""
    _open_users_tab(authed_page, live_server)

    authed_page.get_by_test_id("new-user-form").get_by_label("Username", exact=True).fill("e2enewuser")
    authed_page.get_by_test_id("new-user-form").get_by_label("Password (min 8 chars)", exact=True).fill("password123")
    authed_page.get_by_role("button", name="Add User").click()

    expect(authed_page.locator("span.text-shelf-success")).to_contain_text("created")
    expect(authed_page.locator("text=@e2enewuser")).to_be_visible()


@pytest.mark.parametrize("width", (320, 1280))
def test_every_field_for_a_new_account_has_a_visible_label(live_server, authed_page, width):
    """A hint inside a field goes with the first letter, so it is no label."""
    pg = authed_page
    pg.set_viewport_size({"width": width, "height": 800})
    pg.goto(f"{live_server['url']}/settings")
    pg.get_by_test_id("tab-users").click()
    form = pg.get_by_test_id("new-user-form")
    username = f"e2elabelled{width}"

    fields = {name: form.get_by_label(name, exact=True) for name in (
        "Username", "Display Name (optional)", "Password (min 8 chars)", "Library", "Role")}
    fields["Username"].fill(username)
    fields["Display Name (optional)"].fill(f"Labelled {width}")
    fields["Password (min 8 chars)"].fill("password123")
    # The options are drawn after the libraries have been fetched.
    expect(fields["Library"].locator("option")).not_to_have_count(0)
    fields["Role"].select_option("viewer")
    for name, field in fields.items():
        label = form.locator(f'label[for="{field.get_attribute("id")}"]')
        expect(label).to_have_text(name)
        expect(label).to_be_visible()
        above, box = label.bounding_box(), field.bounding_box()
        assert above["y"] + above["height"] <= box["y"] + 1, (name, above, box)
        assert abs(above["x"] - box["x"]) < 2, (name, above, box)

    with pg.expect_response(lambda r: r.url.endswith("/api/users") and r.request.method == "POST") as made:
        pg.get_by_role("button", name="Add User").click()
    assert made.value.json()["ok"]
    expect(pg.get_by_text(f"@{username}")).to_be_visible()
    # The form is empty again, and every field still says what it is.
    expect(fields["Username"]).to_have_value("")
    expect(form.locator("label")).to_have_count(5)


def _new_account(page, name):
    form = page.get_by_test_id("new-user-form")
    fields = {label: form.get_by_label(label, exact=True) for label in (
        "Username", "Display Name (optional)", "Password (min 8 chars)")}
    fields["Username"].fill(name)
    fields["Password (min 8 chars)"].fill("password123")
    return fields


def test_a_new_account_is_a_form_that_sends_once(own_settings):
    """Enter in each field and the button add one person each; a second press while
    the first is out sends nothing. The browser asks for what is missing."""
    server, page = own_settings
    sent = []
    page.on("request", lambda r: sent.append(r.post_data) if r.method == "POST" and r.url.endswith("/api/users") else None)
    page.goto(f"{server['url']}/settings")
    page.get_by_test_id("tab-users").click()
    add = page.get_by_role("button", name="Add User")

    fields = _new_account(page, "")
    # Read at once: a request would have been counted by the press after these.
    add.click()
    fields["Username"].fill("no-password")
    fields["Password (min 8 chars)"].fill("")
    fields["Username"].press("Enter")
    assert page.evaluate("document.querySelector('#new-user-password').matches(':user-invalid')")

    for number, label in enumerate([*fields, "button"], 1):
        name = f"person{number}"
        fields = _new_account(page, name)
        held = []
        page.route("**/api/users", lambda route: held.append(route) if route.request.method == "POST" else route.continue_())
        with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/api/users")):
            add.click() if label == "button" else fields[label].press("Enter")
        add.click() if label == "button" else fields[label].press("Enter")
        page.evaluate("new Promise(done => setTimeout(done))")
        assert len(held) == 1, label
        page.unroute("**/api/users")
        held[0].continue_()
        expect(page.get_by_text(f"@{name}", exact=True)).to_be_visible()
        expect(fields["Username"]).to_have_value("")
        assert len(sent) == number and name in sent[-1], label


def test_the_new_account_fields_tell_a_password_manager_what_they_are(own_settings):
    server, page = own_settings
    page.goto(f"{server['url']}/settings")
    page.get_by_test_id("tab-users").click()
    fields = _new_account(page, "x")
    assert [(f.get_attribute("name"), f.get_attribute("autocomplete")) for f in fields.values()] == [
        ("username", "username"), ("display_name", "off"), ("password", "new-password")]


def test_a_new_account_never_reaches_the_address(own_settings):
    """Before Alpine is there, the browser itself sends the form."""
    server, signed_in = own_settings
    page = attach_page_guard(signed_in.context.new_page())  # not asserted clean: /settings refuses a POST
    try:
        urls = []
        page.on("request", lambda r: urls.append(r.url))
        page.route("**/alpinejs-csp-*", lambda route: route.abort())
        page.goto(f"{server['url']}/settings")
        with page.expect_navigation():
            page.evaluate("""() => {
                document.querySelector('#new-user-name').value = 'early-bird';
                document.querySelector('#new-user-password').value = 'password123';
                [...document.querySelectorAll('button')].find(b => b.textContent.trim() === 'Add User').click();
            }""")
        assert urls and not [u for u in urls + [page.url] if "early-bird" in u or "password123" in u]
    finally:
        page.close()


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
    authed_page.get_by_test_id("new-user-form").get_by_label("Username", exact=True).fill("e2erejecteduser")
    authed_page.get_by_test_id("new-user-form").get_by_label("Password (min 8 chars)", exact=True).fill("password123")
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
    # XPath has no escape for a quote, so the name is joined from its pieces.
    text = "concat('" + name.replace("'", "', \"'\", '") + "', '')"
    return page.locator(
        f"//*[self::span or self::a][normalize-space(text())={text}]/following-sibling::form//button"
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


@pytest.mark.firefox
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


@pytest.mark.parametrize("name", ["E2E Confirm Location", """A "B" O'Brien"""])
def test_location_delete_uses_the_same_delegated_confirm(live_server, authed_page, name):
    """Locations and platforms share one delegated listener with borrowers.

    Exercising it from a second form is what proves the delegation rather
    than a borrower-specific handler. Quotes in a name reach the question as typed.
    """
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
        row.get_by_role("button", name=f"Delete: {new_name}", exact=True).click()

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
    form.get_by_role("button", name="Save").click()

    expect(refusal).to_be_visible()
    expect(refusal).to_contain_text("Changing the OpenAI base URL needs the API key again.")
    expect(address).to_be_hidden()
    assert stored() == before
    assert_page_clean(page)
    ctx.close()


@pytest.mark.parametrize("faulty", ["ollama", "openai"])
def test_image_size_refusal_comes_into_view_while_its_provider_is_hidden(server_factory, browser, faulty):
    """The page that opens after a plain save shows the stored provider again, so
    the refusal must show outside the fields of the refused one. The card is far
    down a tab that is not the remembered one, so the page must also open there.
    Own server: it stores vision settings."""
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
    expect(refusal).to_have_count(0)
    # Another window can leave a different tab remembered.
    page.evaluate("localStorage.setItem('shelf_settings_tab', 'library')")
    # A page left open over an upgrade still sends the plain form: `submit()`
    # skips htmx, so this keeps the redirect and its landing place covered.
    with page.expect_navigation():
        form.evaluate("f => f.submit()")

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

    # The next save goes through htmx. Its refusal is the only message left.
    other = {"ollama": "openai", "openai": "ollama"}[faulty]
    provider.select_option(other)
    form.locator(f"#{other}_ingest_long_edge").fill("2")
    form.get_by_role("button", name="Save").click()
    expect(form.locator("#vision-message").get_by_role("alert")).to_contain_text(
        f"The {'Ollama' if other == 'ollama' else 'OpenAI'} image size")
    expect(form.get_by_role("alert")).to_have_count(1)
    assert stored() == before
    assert_page_clean(page)
    ctx.close()


TWO_FRAMES = "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"


def _sign_in(browser, base_url, credentials):
    """A guarded page signed in to a server of the test's own."""
    page = attach_page_guard(browser.new_context().new_page())
    page.goto(f"{base_url}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base_url}/", timeout=10_000)
    return page


# --- The vision card after a refusal ----------------------------------------

VISION_TEXT_FIELDS = (
    "anthropic_vision_model", "openai_base_url", "openai_vision_model",
    "openai_ingest_long_edge", "ollama_url", "ollama_model", "ollama_ingest_long_edge",
)


def _vision_rows(server):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        return dict(conn.execute(
            "SELECT key, value FROM settings WHERE key LIKE 'vision_%' OR key LIKE 'anthropic_%' "
            "OR key LIKE 'openai_%' OR key LIKE 'ollama_%'"
        ).fetchall())
    finally:
        conn.close()


def _vision_form(page, base_url):
    page.goto(f"{base_url}/settings")
    page.get_by_role("button", name="Integrations").click()
    return page.locator('form[action$="/api/settings/vision"]')


def _edit_vision(form, values):
    """Fill the card as a person does: each provider's fields show only while it
    is chosen. Ends on the provider the values name."""
    for provider in ("anthropic", "openai", "ollama"):
        form.locator("#vision_provider").select_option(provider)
        for name, value in values.items():
            if not name.startswith(provider + "_"):
                continue
            form.locator(f"#{name}").fill(value)
    form.locator("#vision_provider").select_option(values["vision_provider"])


def _press_save_by_keyboard(page, form, provider="ollama"):
    """Tab from the last field of the chosen provider, the control before Save."""
    last = form.locator(f"#{provider}_ingest_long_edge")
    # Its fields show a moment after the provider is chosen, and `focus` on a
    # hidden field does nothing.
    expect(last).to_be_visible()
    last.focus()
    expect(last).to_be_focused()
    page.keyboard.press("Tab")
    save = form.get_by_role("button", name="Save")
    expect(save).to_be_focused()
    page.keyboard.press("Enter")
    return save


@pytest.fixture
def vision_card(server_factory, browser):
    """A server of the test's own whose vision card has both keys stored."""
    server = server_factory()
    base_url = server["url"]
    page = _sign_in(browser, base_url, _run_setup_wizard(browser, base_url))
    form = _vision_form(page, base_url)
    _edit_vision(form, {
        "vision_provider": "openai", "anthropic_api_key": "sk-ant-stored",
        "openai_base_url": "https://llm.example/v1", "openai_api_key": "sk-oai-stored",
    })
    with page.expect_navigation():
        form.get_by_role("button", name="Save").click()
    expect(form).to_be_visible()
    yield server, page, form
    assert_page_clean(page)
    page.context.close()


@pytest.mark.parametrize("case", ["address", "ollama", "openai"])
def test_a_refused_vision_save_keeps_every_edit(vision_card, case):
    server, page, form = vision_card
    before = _vision_rows(server)
    values = {
        "vision_provider": "openai" if case == "openai" else "ollama", "anthropic_vision_model": "claude-new",
        "openai_base_url": "https://other.example/v1", "openai_vision_model": "gpt-new",
        "openai_ingest_long_edge": "1536", "ollama_url": "http://new.example:11434",
        "ollama_model": "gemma-new", "ollama_ingest_long_edge": "896",
    }
    if case == "address":
        values["anthropic_api_key"] = typed = "sk-ant-typed"
        typed_in, box = "#anthropic_api_key", None
        says = "Changing the OpenAI base URL needs the API key again."
    else:
        values["openai_api_key"] = typed = "sk-oai-typed"
        typed_in, box = "#openai_api_key", form.locator("[name=clear_anthropic_api_key]")
        good, values[f"{case}_ingest_long_edge"] = values[f"{case}_ingest_long_edge"], "7"
        says = f"The {'Ollama' if case == 'ollama' else 'OpenAI'} image size must be a whole number"
    if box:
        form.locator("#vision_provider").select_option("anthropic")
        box.check()
    _edit_vision(form, values)

    with page.expect_response("**/api/settings/vision") as answer:
        save = _press_save_by_keyboard(page, form, values["vision_provider"])
    body = answer.value.text()
    for key in ("sk-ant", "sk-oai"):
        assert key not in body

    message = form.get_by_role("alert")
    expect(message).to_have_count(1)
    expect(message).to_contain_text(says)
    expect(save).to_be_focused()
    page.evaluate(TWO_FRAMES)
    expect(save).to_be_focused()
    edges = page.evaluate(
        """() => {
            const m = document.querySelector('#vision-message [role="alert"]').getBoundingClientRect();
            const s = document.getElementById('vision-save').getBoundingClientRect();
            const bar = document.querySelector('nav.sticky').getBoundingClientRect();
            return {top: m.top, bottom: m.bottom, save: s.top, bar: bar.bottom, height: innerHeight};
        }""")
    assert edges["bar"] <= edges["top"] < edges["bottom"] <= edges["height"], edges
    assert 0 <= edges["save"] - edges["bottom"] < 30, edges

    expect(form.locator("#vision_provider")).to_have_value(values["vision_provider"])
    for name in VISION_TEXT_FIELDS:
        expect(form.locator(f"#{name}")).to_have_value(values[name])
    expect(form.locator(typed_in)).to_have_value(typed)
    if box:
        expect(box).to_be_checked()
    assert _vision_rows(server) == before

    # Correct the one value; everything else is stored as it was left.
    if case == "address":
        form.locator("#vision_provider").select_option("openai")
        form.locator("[name=clear_openai_api_key]").check()
        form.locator("#vision_provider").select_option("ollama")
    else:
        form.locator(f"#{case}_ingest_long_edge").fill(good)
        values[f"{case}_ingest_long_edge"] = good
    with page.expect_navigation():
        _press_save_by_keyboard(page, form, values["vision_provider"])
    expect(form.locator("#ollama_model")).to_have_value("gemma-new")
    after = _vision_rows(server)
    for name in ("vision_provider", *VISION_TEXT_FIELDS):
        assert after[name] == values[name], name
    kept, removed = (("anthropic_api_key", "openai_api_key") if case == "address"
                     else ("openai_api_key", "anthropic_api_key"))
    assert after[removed] == ""
    assert after[kept] and after[kept] != before[kept]
    expect(form.get_by_role("alert")).to_have_count(0)
    for name in ("anthropic_api_key", "openai_api_key"):
        expect(form.locator(f"#{name}")).to_have_value("")


def test_a_bad_image_size_of_a_provider_you_left_does_not_stop_the_save(vision_card):
    server, page, form = vision_card
    before = _vision_rows(server)
    _edit_vision(form, {"vision_provider": "ollama", "ollama_model": "gemma-new", "openai_ingest_long_edge": "2"})
    expect(form.locator("#openai_ingest_long_edge")).to_be_hidden()
    with page.expect_navigation():
        form.get_by_role("button", name="Save").click()
    expect(form.locator("#vision_provider")).to_have_value("ollama")
    expect(form.get_by_role("alert")).to_have_count(0)
    after = _vision_rows(server)
    assert (after["vision_provider"], after["ollama_model"]) == ("ollama", "gemma-new")
    assert after["openai_ingest_long_edge"] == before["openai_ingest_long_edge"]


def _refusal_at_the_edge(page, card, edge):
    """Put Save at one edge of the free part of the window, press Enter on it, and
    say where the message and Save stand after the refusal."""
    save = page.locator(f"#{card}-save")
    save.focus()
    place = page.evaluate(
        """([id, edge]) => {
            const s = document.getElementById(id);
            const bar = document.querySelector('nav.sticky').getBoundingClientRect().bottom;
            const r = s.getBoundingClientRect();
            window.scrollBy(0, edge === 'bottom' ? r.bottom - innerHeight : r.top - bar);
            const now = s.getBoundingClientRect();
            return edge === 'bottom' ? innerHeight - now.bottom : now.top - bar;
        }""", [f"{card}-save", edge])
    assert abs(place) < 2, place
    with page.expect_response(lambda r: "/api/settings" in r.url and r.request.method == "POST") as answer:
        page.keyboard.press("Enter")
    assert answer.value.status == 200
    page.wait_for_timeout(300)
    page.evaluate(TWO_FRAMES)
    expect(page.locator(f"#{card}-message").get_by_role("alert")).to_be_visible()
    expect(save).to_be_focused()
    return page.evaluate(
        """card => {
            const m = document.querySelector(`#${card}-message [role="alert"]`).getBoundingClientRect();
            const s = document.getElementById(`${card}-save`).getBoundingClientRect();
            const bar = document.querySelector('nav.sticky').getBoundingClientRect();
            return {bar: bar.bottom, top: m.top, save: s.bottom, height: innerHeight};
        }""", card)


def _hidden(seen):
    """The refusals of `seen` that do not show whole, with Save, under the bar."""
    return {name: e for name, e in seen.items()
            if not e["bar"] <= e["top"] < e["save"] <= e["height"]}


@pytest.mark.parametrize("edge", ["bottom", "top"])
@pytest.mark.parametrize("width,height", [(390, 844), (1280, 800)], ids=["phone", "desktop"])
def test_a_vision_refusal_at_the_window_edge_shows_whole_with_save(vision_card, width, height, edge):
    """The message pushes Save down, so at the edge one of the two would go out
    of view, with the keyboard focus on it. The second refusal takes the first
    one's place: Save does not move, and the message can stand under the bar."""
    _, page, form = vision_card
    page.set_viewport_size({"width": width, "height": height})
    form.locator("#vision_provider").select_option("ollama")
    form.locator("#ollama_ingest_long_edge").fill("7")
    seen = {n: _refusal_at_the_edge(page, "vision", edge) for n in ("first", "second")}
    assert not _hidden(seen), _hidden(seen)


@pytest.mark.parametrize("arrived", [False, True], ids=["on-the-way", "stored-already"])
def test_a_second_vision_save_replaces_the_one_in_flight(vision_card, arrived):
    """Each press sends the card as it is at that press. A queued save would
    read the card when its turn came, and store what was typed after it."""
    server, page, form = vision_card
    form.locator("#vision_provider").select_option("ollama")
    size = form.locator("#ollama_ingest_long_edge")
    first = "1536" if arrived else "7"
    held = []

    def hold(route):
        # `arrived`: the server has handled the first save, only its answer is out.
        if arrived and not held:
            route.fetch()
        held.append(route)

    page.route("**/api/settings/vision", hold)
    for value in (first, "896"):
        size.fill(value)
        form.locator("#vision-save").focus()
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
    if arrived:
        assert _vision_rows(server)["ollama_ingest_long_edge"] == first
    size.fill("1024")  # typed, not saved

    posted = [parse_qs(r.request.post_data)["ollama_ingest_long_edge"] for r in held]
    assert posted == [[first], ["896"]]
    # A replaced save is no lost reply, and it leaves the busy mark to the new one.
    expect(page.locator("#toast-container > *")).to_have_count(0)
    expect(form.locator("#vision-save")).to_have_attribute("aria-busy", "true")
    assert_page_clean(page)
    with page.expect_navigation():
        held[1].continue_()
    expect(size).to_have_value("896")
    assert _vision_rows(server)["ollama_ingest_long_edge"] == "896"


def test_a_vision_refusal_is_replaced_and_gone_after_a_save(vision_card):
    """The same refusal twice is one message. After a corrected save none is
    left, even while Settings loads slowly or if that load stops."""
    server, page, form = vision_card
    _edit_vision(form, {"vision_provider": "ollama", "ollama_ingest_long_edge": "7"})
    save = form.get_by_role("button", name="Save")
    for _ in range(2):
        with page.expect_response("**/api/settings/vision"):
            save.click()
        expect(form.get_by_role("alert")).to_have_count(1)
        page.evaluate(TWO_FRAMES)
        expect(form.get_by_role("alert")).to_have_count(1)

    held = []
    # Playwright cannot read a page while its next load is held, so the page
    # counts its own messages then.
    page.evaluate("""() => document.addEventListener('htmx:afterRequest', () => setTimeout(() => {
        window.__alertsWhileLoading = document.querySelectorAll('[data-vision-form] [role="alert"]').length;
    }, 200), {once: true})""")
    page.route("**/settings", lambda route: held.append(route))
    form.locator("#ollama_ingest_long_edge").fill("896")
    # Without no_wait_after the click may wait for the load that is held here.
    save.click(no_wait_after=True)
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(50)
    assert held, "the save did not load Settings again"
    assert _vision_rows(server)["ollama_ingest_long_edge"] == "896"
    page.wait_for_timeout(500)
    # A 204 stops the load and leaves the old page in place.
    held[0].fulfill(status=204)
    page.wait_for_timeout(300)
    page.unroute("**/settings")
    assert page.evaluate("window.__alertsWhileLoading") == 0
    expect(form.get_by_role("alert")).to_have_count(0)
    form.locator("#ollama_ingest_long_edge").fill("1024")
    with page.expect_navigation():
        save.click()
    expect(form.locator("#ollama_ingest_long_edge")).to_have_value("1024")
    assert _vision_rows(server)["ollama_ingest_long_edge"] == "1024"


# --- The Audiobookshelf card after a refusal ---------------------------------

ABS_SAYS = {
    "token_needed": 'Changing the address needs the token again. Enter it, or tick "Remove saved token". Nothing was saved.',
    "invalid": "Audiobookshelf URL must be a valid http:// or https:// URL. Nothing was saved.",
    "public_invalid": "Browser URL must be a valid http:// or https:// URL.",
}
_ABS_EDGES = """() => {
    const m = document.querySelector('#abs-message [role="alert"]').getBoundingClientRect();
    const s = document.getElementById('abs-save').getBoundingClientRect();
    const bar = document.querySelector('nav.sticky').getBoundingClientRect();
    return {bar: bar.bottom, top: m.top, bottom: m.bottom, save: s.top, end: s.bottom, height: innerHeight};
}"""


def _abs_rows(server):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        return dict(conn.execute("SELECT key, value FROM settings WHERE key LIKE 'abs_%'").fetchall())
    finally:
        conn.close()


def _abs_form(page):
    page.get_by_role("button", name="Integrations").click()
    form = page.locator('form:has(#abs_url)')
    expect(form).to_be_visible()
    return form


@pytest.fixture
def abs_card(server_factory, browser):
    """A server of the test's own whose Audiobookshelf card has a stored token."""
    server = server_factory()
    page = _sign_in(browser, server["url"], _run_setup_wizard(browser, server["url"]))
    page.goto(f"{server['url']}/settings")
    _abs_form(page)
    page.fill("#abs_url", "http://saved.example:13378")
    page.fill("#abs_token", "abs-stored-token")
    with page.expect_navigation(url=f"{server['url']}/settings"):
        page.click("#abs-save")
    yield server, page, _abs_form(page)
    assert_page_clean(page)
    page.context.close()


def _abs_save_by_keyboard(page):
    """Tab from Remove saved token, the control before Save."""
    page.locator("[name=clear_abs_token]").focus()
    page.keyboard.press("Tab")
    expect(page.locator("#abs-save")).to_be_focused()
    with page.expect_response("**/api/settings") as answer:
        page.keyboard.press("Enter")
    return answer.value


# A typed token or a ticked box makes a new address legal, and removal wins over
# a typed token, so each is left alone in the case that can hold it.
@pytest.mark.parametrize("case,bad,typed,remove,good", [
    ("token_needed", {"abs_url": "http://other.example:1"}, "", False, None),
    ("invalid", {"abs_url": "foo"}, "abs-typed-token", False, {"abs_url": "http://other.example:1"}),
    ("invalid", {"abs_url": "foo"}, "", True, {"abs_url": "http://other.example:1"}),
    ("public_invalid", {"abs_public_url": "foo"}, "abs-typed-token", False,
     {"abs_public_url": "https://right.example"}),
], ids=["token-needed", "address-typed-token", "address-remove-token", "browser-address"])
def test_a_refused_audiobookshelf_save_keeps_every_edit(abs_card, case, bad, typed, remove, good):
    server, page, form = abs_card
    before = _abs_rows(server)
    values = {"abs_url": "http://new.example:13378", "abs_public_url": "https://audio.example", **bad}
    for name, value in values.items():
        page.fill(f"#{name}", value)
    page.fill("#abs_token", typed)
    box = page.locator("[name=clear_abs_token]")
    if remove:
        box.check()

    answer = _abs_save_by_keyboard(page)
    body = answer.text()
    for word in ("abs-typed-token", "abs-stored-token", before["abs_token"]):
        assert word not in body
    message = form.get_by_role("alert")
    expect(message).to_have_count(1)
    expect(message).to_have_text(ABS_SAYS[case])
    page.evaluate(TWO_FRAMES)
    expect(page.locator("#abs-save")).to_be_focused()
    edges = page.evaluate(_ABS_EDGES)
    assert edges["bar"] <= edges["top"] < edges["end"] <= edges["height"], edges
    assert 0 <= edges["save"] - edges["bottom"] < 30, edges
    for name, value in values.items():
        expect(page.locator(f"#{name}")).to_have_value(value)
    expect(page.locator("#abs_token")).to_have_value(typed)
    expect(box).to_be_checked(checked=remove)
    assert _abs_rows(server) == before

    # Correct the one value; everything else is stored as it was left.
    if good:
        for name, value in good.items():
            page.fill(f"#{name}", value)
        values.update(good)
    else:
        page.fill("#abs_token", "abs-second-token")
    with page.expect_navigation(url=f"{server['url']}/settings"):
        _abs_save_by_keyboard(page)
    form = _abs_form(page)
    for name, value in values.items():
        expect(page.locator(f"#{name}")).to_have_value(value)
    expect(page.locator("#abs_token")).to_have_value("")
    expect(form.get_by_role("alert")).to_have_count(0)
    after = _abs_rows(server)
    assert {k: after[k] for k in values} == values
    assert (after["abs_token"] == "") == remove
    assert after["abs_token"] != before["abs_token"]


@pytest.mark.parametrize("edge", ["bottom", "top"])
@pytest.mark.parametrize("width,height", [(390, 844), (1280, 560)], ids=["phone", "desktop"])
def test_an_audiobookshelf_refusal_at_the_window_edge_shows_whole_with_save(abs_card, width, height, edge):
    """The card is the first on the page, so only a low window has Save at its end.
    Each refusal comes twice: the second takes the first one's place."""
    _, page, form = abs_card
    page.set_viewport_size({"width": width, "height": height})
    seen = {}
    for case, url, public in (("token_needed", "http://other.example:1", ""),
                              ("invalid", "foo", ""),
                              ("public_invalid", "http://saved.example:13378", "foo")):
        page.fill("#abs_url", url)
        page.fill("#abs_public_url", public)
        for turn in ("first", "second"):
            seen[f"{case} {turn}"] = _refusal_at_the_edge(page, "abs", edge)
            expect(form.get_by_role("alert")).to_have_text(ABS_SAYS[case])
    assert not _hidden(seen), _hidden(seen)


@pytest.mark.parametrize("card", ["abs", "vision"])
def test_enter_in_a_field_shows_the_message_and_keeps_the_focus(abs_card, card):
    """Save is below the window then, and the message with it: a phone with its
    keyboard open."""
    _, page, _ = abs_card
    page.set_viewport_size({"width": 390, "height": 360})
    if card == "abs":
        field, message = page.locator("#abs_url"), page.locator("#abs-message")
        field.fill("foo")
    else:
        page.locator("#vision_provider").select_option("openai")
        page.fill("#openai_ingest_long_edge", "7")
        field, message = page.locator("#openai_base_url"), page.locator("#vision-message")
    field.focus()
    field.evaluate("el => window.scrollBy(0, el.getBoundingClientRect().top - 80)")
    assert page.locator(f"#{card}-save").evaluate("el => el.getBoundingClientRect().top > innerHeight")
    page.keyboard.press("Enter")
    alert = message.get_by_role("alert")
    expect(alert).to_be_visible()
    page.wait_for_timeout(300)
    page.evaluate(TWO_FRAMES)
    expect(field).to_be_focused()
    edges = alert.evaluate("""el => {
        const r = el.getBoundingClientRect();
        return {bar: document.querySelector('nav.sticky').getBoundingClientRect().bottom,
                top: r.top, bottom: r.bottom, height: innerHeight};
    }""")
    assert edges["bar"] <= edges["top"] < edges["bottom"] <= edges["height"], edges


def test_a_second_audiobookshelf_save_replaces_the_one_in_flight(abs_card):
    """The store holds the card as it was at the second press."""
    server, page, _ = abs_card
    field, held = page.locator("#abs_public_url"), []
    page.route("**/api/settings", lambda route: held.append(route))
    for value in ("foo", "https://second.example"):
        field.fill(value)
        page.locator("#abs-save").focus()
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
    field.fill("https://later.example")  # typed, not saved
    posted = [parse_qs(r.request.post_data)["abs_public_url"] for r in held]
    assert posted == [["foo"], ["https://second.example"]]
    expect(page.locator("#toast-container > *")).to_have_count(0)
    with page.expect_navigation(url=f"{server['url']}/settings"):
        held[1].continue_()
    expect(field).to_have_value("https://second.example")
    assert _abs_rows(server)["abs_public_url"] == "https://second.example"


def test_an_old_audiobookshelf_message_goes_when_a_save_starts(abs_card):
    """The plain page's message stands by its field. It must be gone even while
    Settings loads slowly, and Save still works when that load is stopped."""
    server, page, _ = abs_card
    page.goto(f"{server['url']}/settings?abs_public_url_error=invalid&abs_url_error=token_needed")
    form = _abs_form(page)
    expect(form.get_by_role("alert")).to_have_text([ABS_SAYS["token_needed"], ABS_SAYS["public_invalid"]])

    held = []
    page.evaluate("""() => document.addEventListener('htmx:afterRequest', () => setTimeout(() => {
        window.__alertsWhileLoading = document.querySelectorAll('[data-keep-edits] [role="alert"]').length;
    }, 200), {once: true})""")
    page.route(f"{server['url']}/settings", lambda route: held.append(route))
    page.fill("#abs_public_url", "https://first.example")
    page.click("#abs-save")
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(50)
    assert held, "the save did not load Settings again"
    page.wait_for_timeout(500)
    held[0].fulfill(status=204)  # stops the load and leaves the old page
    page.wait_for_timeout(300)
    page.unroute(f"{server['url']}/settings")
    assert page.evaluate("window.__alertsWhileLoading") == 0
    assert _abs_rows(server)["abs_public_url"] == "https://first.example"
    page.fill("#abs_public_url", "https://second.example")
    with page.expect_navigation(url=f"{server['url']}/settings"):
        page.click("#abs-save")
    expect(page.locator("#abs_public_url")).to_have_value("https://second.example")


def _save_with_the_load_stopped(page, server):
    """Save the card. Settings loads again after it, and a 204 stops that load,
    so the old page stays on screen."""
    address, stopped = f"{server['url']}/settings", []

    def stop(route):
        route.fulfill(status=204)
        stopped.append(route)

    page.route(address, stop)
    page.click("#abs-save")
    for _ in range(100):
        if stopped:
            break
        page.wait_for_timeout(50)
    assert stopped, "the save did not load Settings again"
    page.unroute(address)


def test_sync_now_goes_on_when_the_load_after_a_save_is_stopped(own_settings):
    server, page = own_settings
    page.goto(f"{server['url']}/settings?tab=integrations")
    sync = page.get_by_test_id("abs-sync-now")
    page.fill("#abs_url", "http://saved.example:13378")
    page.fill("#abs_token", "abs-typed-token")
    expect(sync).to_contain_text("Save your settings to sync")
    expect(sync).to_be_disabled()
    _save_with_the_load_stopped(page, server)
    expect(sync).to_contain_text("Sync Now")
    expect(sync).to_be_enabled()
    expect(page.locator("#abs_token")).to_have_value("abs-typed-token")  # the old page


def test_sync_now_goes_off_after_the_token_is_removed(abs_card):
    server, page, _ = abs_card
    sync = page.get_by_test_id("abs-sync-now")
    expect(sync).to_contain_text("Sync Now")
    expect(sync).to_be_enabled()
    page.locator("[name=clear_abs_token]").check()
    _save_with_the_load_stopped(page, server)
    expect(sync).to_contain_text("Save your settings to sync")
    expect(sync).to_be_disabled()
    assert _abs_rows(server)["abs_token"] == ""


# --- Lending, Trash, Buy links, Custom links, Price alerts and Release radar ----------------

# A card: its tab, a value the browser accepts and Shelf refuses, the other
# fields as the person left them, a value that is fine, and Shelf's sentence.
SENTENCE_CARDS = {
    "lending": ("library", {"lending_overdue_days": "1e2"},
                {"notify-format-input": "webhook", "notify-url-input": "https://ntfy.example/typed"},
                {"lending_overdue_days": "30"}, "Overdue days must be a whole number from 0 to 36,500"),
    "trash": ("library", {"trash_retention_days": "5.0"}, {},
              {"trash_retention_days": "90"}, "Retention days must be a whole number"),
    "buy-links": ("library", {"buy_links_bookshop_id": "abc"},
                  {"buy_links_amazon_tag": "typed-20", "buy_links_amazon_host": "www.amazon.co.uk"},
                  {"buy_links_bookshop_id": "513"}, "Bookshop.org affiliate id is digits only, up to 12"),
    "custom-links": ("library", {"custom_link_url_1": "library.example"},
                     {"custom_link_name_1": "Library", "custom_link_name_2": "Shop", "custom_link_url_2": "/shop?q={title}"},
                     {"custom_link_url_1": "https://library.example/?q={title}"},
                     "Link 1: The address must start with http:// or https:// and a fixed host, "
                     "or be a path such as /search, with no spaces, user name or password"),
    "price-alerts": ("integrations", {"price_alert_threshold_pct": "1e1"}, {"price_alert_nightly_cap": "70"},
                     {"price_alert_threshold_pct": "20"}, "Drop threshold must be a whole number from 1 to 100"),
    "release-radar": ("integrations", {"release_radar_cap": "5.0"}, {},
                      {"release_radar_cap": "30"}, "Series per day must be a whole number from 1 to 200"),
}


def _settings_rows(server):
    conn = sqlite3.connect(str(server["data_dir"] / "shelf.db"))
    try:
        return dict(conn.execute("SELECT key, value FROM settings").fetchall())
    finally:
        conn.close()


@pytest.fixture
def own_settings(server_factory, browser):
    """A signed-in page on a server of the test's own."""
    server = server_factory()
    page = _sign_in(browser, server["url"], _run_setup_wizard(browser, server["url"]))
    yield server, page
    assert_page_clean(page)
    page.context.close()


def _fill_card(page, values):
    for name, value in values.items():
        field = page.locator(f"#{name}")
        if field.evaluate("el => el.tagName") == "SELECT":
            field.select_option(value)
        else:
            field.fill(value)


@pytest.mark.parametrize("card", [
    pytest.param(card, marks=pytest.mark.firefox if card == "lending" else ()) for card in SENTENCE_CARDS])
def test_a_refused_card_keeps_its_edits_and_shows_why_above_save(own_settings, card):
    server, page = own_settings
    tab, bad, others, good, says = SENTENCE_CARDS[card]
    before = _settings_rows(server)
    typed = {**others, **bad}
    message = page.locator(f"#{card}-message").get_by_role("alert")
    for width, height in ((390, 844), (1280, 560)):
        page.set_viewport_size({"width": width, "height": height})
        for edge in ("bottom", "top"):
            page.goto(f"{server['url']}/settings?tab={tab}")
            if edge == "top":
                # Trash is the last card of its tab: without room below it, its
                # Save cannot be scrolled up to the bar.
                page.locator("main").evaluate("el => { el.style.paddingBottom = '100vh'; }")
            _fill_card(page, typed)
            seen = {}
            for turn in ("first", "second"):
                seen[turn] = _refusal_at_the_edge(page, card, edge)
                expect(message).to_have_text(says)
                for name, value in typed.items():
                    expect(page.locator(f"#{name}")).to_have_value(value)
            assert not _hidden(seen), (width, edge, _hidden(seen))
    assert _settings_rows(server) == before

    _fill_card(page, good)
    with page.expect_navigation(url=f"{server['url']}/settings"):  # G83
        page.click(f"#{card}-save")
    expect(message).to_have_count(0)
    shown = {**others, **good}
    shown.pop("notify-url-input", None)  # a secret: its field is empty again
    for name, value in shown.items():
        expect(page.locator(f"#{name}")).to_have_value(value)
    after = _settings_rows(server)
    if card == "custom-links":  # its rows are kept in one setting
        assert good["custom_link_url_1"] in after["custom_links"]
    else:
        assert {k: after[k] for k in good} == good
    if card == "lending":
        assert after["notify_url"] and "ntfy.example" not in after["notify_url"]


@pytest.mark.parametrize("card,bad,other,says", [
    ("igdb", "igdb_client_secret", "igdb_client_id", "Twitch Client Secret: "),
    ("bgg", "bgg_api_token", "gameupc_api_key", "BGG API token: "),
    ("discogs", "discogs_token", None, "Discogs Personal access token: "),
])
def test_a_key_that_cannot_be_sent_is_refused_and_the_card_keeps_it(own_settings, card, bad, other, says):
    server, page = own_settings
    before = _settings_rows(server)
    page.goto(f"{server['url']}/settings?tab=integrations")
    typed = {bad: "typed-key\u201d"} | ({other: "good-other"} if other else {})
    _fill_card(page, typed)
    page.click(f"#{card}-save")
    message = page.locator(f"#{card}-message").get_by_role("alert")
    expect(message).to_have_text(
        f"{says}The key has a character in it that Shelf cannot send. Copy it again. Nothing was saved.")
    for name, value in typed.items():
        expect(page.locator(f"#{name}")).to_have_value(value)
    assert _settings_rows(server) == before

    _fill_card(page, {bad: " good-key "})
    with page.expect_navigation(url=f"{server['url']}/settings"):  # G83
        page.click(f"#{card}-save")
    expect(message).to_have_count(0)
    after = _settings_rows(server)
    for name in typed:
        expect(page.locator(f"#{name}")).to_have_value("")
        assert after[name] and "good" not in after[name]  # stored encrypted


def test_a_bad_key_of_a_provider_you_left_is_named_after_the_save(own_settings):
    server, page = own_settings
    page.goto(f"{server['url']}/settings?tab=integrations")
    page.select_option("#vision_provider", "openai")
    page.fill("#openai_api_key", "typed-key\u201d")
    page.select_option("#vision_provider", "anthropic")
    page.fill("#anthropic_api_key", "good-key")
    with page.expect_navigation(url=f"{server['url']}/settings"):  # G83
        page.click("#vision-save")
    expect(page.locator("#toast-container")).to_contain_text(
        "Saved, but without the OpenAI API Key. The key has a character in it that Shelf cannot send.")
    rows = _settings_rows(server)
    assert rows["anthropic_api_key"] and not rows.get("openai_api_key")


def test_remove_takes_both_igdb_credentials_away(own_settings):
    server, page = own_settings
    page.goto(f"{server['url']}/settings?tab=integrations")
    _fill_card(page, {"igdb_client_id": "good-id", "igdb_client_secret": "good-secret"})
    with page.expect_navigation(url=f"{server['url']}/settings"):  # G83
        page.click("#igdb-save")
    stored = _settings_rows(server)
    assert stored["igdb_client_id"] and stored["igdb_client_secret"]
    page.goto(f"{server['url']}/settings?tab=integrations")
    box = page.get_by_label("Remove saved credentials")
    box.check()
    with page.expect_navigation(url=f"{server['url']}/settings"):  # G83
        page.click("#igdb-save")
    expect(box).to_have_count(0)
    after = _settings_rows(server)
    assert (after["igdb_client_id"], after["igdb_client_secret"]) == ("", "")


def _paste_two_lines(page, field):
    """A real paste: the browser decides what becomes of the line break."""
    page.evaluate("text => navigator.clipboard.writeText(text)", "first-half\nsecond-half")
    field.focus()
    page.keyboard.press("ControlOrMeta+V")
    expect(field).to_have_value("first-half second-half")


SPACE_IN_KEY = ("The key has a space in it. It may have been a line break: a browser turns one into a space. "
                "Copy the key again in one piece.")


def test_a_key_pasted_across_two_lines_is_refused_in_settings_and_on_the_account_page(own_settings):
    server, page = own_settings
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    before = _settings_rows(server)
    page.goto(f"{server['url']}/settings?tab=integrations")
    field = page.locator("#isbndb_api_key")
    _paste_two_lines(page, field)
    page.click("#isbndb-save")
    expect(page.locator("#isbndb-message").get_by_role("alert")).to_have_text(
        f"ISBNdb API Key: {SPACE_IN_KEY} Nothing was saved.")
    expect(field).to_have_value("first-half second-half")
    assert _settings_rows(server) == before

    page.goto(f"{server['url']}/account")
    field = page.get_by_test_id("account-hardcover-token")
    _paste_two_lines(page, field)
    page.get_by_test_id("account-hardcover-save").click()
    expect(page.get_by_test_id("account-hardcover-result")).to_have_text(SPACE_IN_KEY)
    expect(page.get_by_test_id("account-hardcover-remove")).to_be_hidden()


@pytest.mark.parametrize("card,name", [
    ("lending", "lending_overdue_days"), ("trash", "trash_retention_days"),
    ("price-alerts", "price_alert_threshold_pct"), ("price-alerts", "price_alert_nightly_cap"),
    ("release-radar", "release_radar_cap"),
])
def test_an_unreadable_number_is_stopped_by_the_browser(own_settings, card, name):
    """Sent, it would arrive blank, and blank is saved as the default."""
    server, page = own_settings
    before = _settings_rows(server)
    page.goto(f"{server['url']}/settings?tab={SENTENCE_CARDS[card][0]}")
    sent = []
    page.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
    field = page.locator(f"#{name}")
    field.fill("")
    field.press("e")
    assert field.evaluate("el => el.validity.badInput")
    page.locator(f"#{card}-save").focus()
    page.keyboard.press("Enter")
    # The browser shows its own message at the field and puts the focus there.
    expect(field).to_be_focused()
    page.evaluate(TWO_FRAMES)
    assert not sent
    assert _settings_rows(server) == before


# --- Backup & Restore -------------------------------------------------------

def _restore_form(page, base_url):
    """The Restore form, with a file chosen. The card shows after its tab."""
    page.goto(f"{base_url}/settings?tab=data")
    form = page.locator('[x-data="backupRestore"] form').nth(1)
    form.locator("input[name=file]").set_input_files(
        {"name": "backup.db", "mimeType": "application/octet-stream", "buffer": b"not a database"})
    return form


def _answer_restore(page, answers):
    """Answer each restore from `answers`, so none runs on the shared server.
    None drops the connection. Returns the list of requests seen."""
    seen = []

    def handle(route):
        seen.append(route.request.url)
        answer = answers[len(seen) - 1]
        if answer is None:
            route.abort()
        else:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(answer))

    page.route("**/api/settings/restore", handle)
    return seen


def test_restore_stays_disabled_after_a_success(live_server, authed_page):
    """A second restore would only answer that the session has ended, and the
    name of the saved copy would be gone from the screen."""
    page = authed_page
    message = "Database restored. Your previous library was saved as shelf_before_restore_1.db."
    seen = _answer_restore(page, [{"ok": True, "message": message}] * 4)
    form = _restore_form(page, live_server["url"])
    button = form.locator("button[type=submit]")
    button.focus()
    page.keyboard.press("Enter")

    result = page.get_by_text(message)
    expect(result).to_be_visible()
    expect(button).to_be_disabled()
    form.locator("input[name=passphrase]").focus()
    page.keyboard.press("Enter")
    page.evaluate(TWO_FRAMES)
    # Past the button: a submit event must not reach the server either.
    form.dispatch_event("submit")
    page.wait_for_timeout(300)
    assert len(seen) == 1
    expect(result).to_be_visible()
    expect(button).to_be_disabled()


@pytest.mark.parametrize("answer,message", [
    ({"ok": False, "message": "This backup is damaged."}, "This backup is damaged."),
    (None, "Restore failed"),
], ids=["refused", "connection-lost"])
def test_restore_can_be_tried_again_after_a_failure(live_server, authed_page, answer, message):
    page = authed_page
    seen = _answer_restore(page, [answer, answer])
    form = _restore_form(page, live_server["url"])
    button = form.locator("button[type=submit]")
    for count in (1, 2):
        button.focus()
        with page.expect_request("**/api/settings/restore"):
            page.keyboard.press("Enter")
        expect(page.get_by_text(message)).to_be_visible()
        expect(button).to_be_enabled()
        assert len(seen) == count


def test_a_real_restore_leaves_the_saved_copys_name_on_screen(server_factory, browser):
    """The restore ends the session. Nothing on the page may react to that and
    take away the one place that names the saved copy."""
    server = server_factory()
    base_url = server["url"]
    page = _sign_in(browser, base_url, _run_setup_wizard(browser, base_url))
    page.goto(f"{base_url}/settings?tab=data")
    card = page.locator('[x-data="backupRestore"]')
    with page.expect_download() as download:
        card.get_by_role("button", name="Download Backup").click()
    form = _restore_form(page, base_url)
    form.locator("input[name=file]").set_input_files(download.value.path())
    button = form.locator("button[type=submit]")
    with page.expect_response("**/api/settings/restore"):
        button.click()

    done = card.get_by_text("Your previous library was saved as")
    expect(done).to_be_visible()
    saved = [p.name for p in server["data_dir"].glob("shelf_before_restore_*.db")]
    assert len(saved) == 1
    page.wait_for_timeout(2000)
    expect(done).to_contain_text(saved[0])
    expect(button).to_be_disabled()
    assert_page_clean(page)
    page.context.close()
