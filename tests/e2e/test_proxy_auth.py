"""E2E: proxy sign-in end to end through a header-injecting hop (T10, G9).

The hop (`tests/e2e/header_proxy.py`) reaches Shelf from `127.0.0.2`, the one
address `SHELF_TRUST_PROXY` names, while the setup wizard, the member's
creation and the spoof attempts reach it directly from `127.0.0.1`. The direct
setup runs in its own BrowserContext and over `httpx`, so no `access_token`
cookie from it can ride into the hop's context — cookies ignore the port, and
both listen on 127.0.0.1 (R7).

Every page is guarded (G44). The pass also collects console errors (where a
CSP violation appears) and 5xx responses itself (G168).
"""
import socket
from urllib.parse import urlsplit

import httpx
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _run_setup_wizard, assert_page_clean, assert_page_quiet, attach_page_guard, insert_item,
)
from tests.e2e.header_proxy import header_proxy
from tests.e2e.test_sign_out import (
    assert_device_cleared, cached, leave_more_on_the_device, open_store,
)

pytestmark = pytest.mark.e2e

VIEWPORTS = {
    "desktop": {"width": 1280, "height": 800},
    "mobile": {"width": 390, "height": 844},
}

MEMBER = "proxymember"
MEMBER_DISPLAY = "Proxy Member"
MEMBER_PASSWORD = "proxymember1"

PROXY_ENV = {
    "SHELF_TRUST_PROXY": "127.0.0.2",
    "SHELF_TRUSTED_PROXY_AUTH": "1",
    "SHELF_I18N": "off",
}


@pytest.fixture(scope="module", autouse=True)
def _loopback_alias():
    """The hop needs a second loopback source address; skip where it has none."""
    try:
        with socket.socket() as s:
            s.bind(("127.0.0.2", 0))
    except OSError as exc:
        pytest.skip(
            f"cannot bind 127.0.0.2 ({exc}): the hop needs a second loopback "
            "address. Linux routes all of 127.0.0.0/8 to lo; elsewhere add the "
            "alias (macOS: `sudo ifconfig lo0 alias 127.0.0.2`)."
        )


def _boot(server_factory, browser, **extra) -> dict:
    """A proxy-sign-in server with its admin and one non-admin member, set up directly."""
    server = server_factory({**PROXY_ENV, **extra})
    admin = _run_setup_wizard(browser, server["url"])
    with httpx.Client(base_url=server["url"], follow_redirects=False) as direct:
        resp = direct.post("/login", data={"username": admin["username"], "password": admin["password"]})
        assert resp.status_code == 303, resp.text
        assert "access_token" in direct.cookies
        resp = direct.post(
            "/api/users",
            data={"username": MEMBER, "display_name": MEMBER_DISPLAY,
                  "password": MEMBER_PASSWORD, "role": "member"},
            headers={"X-CSRF-Token": direct.cookies["csrf_token"]},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["ok"] is True, resp.json()
    server["admin"] = admin
    return server


def _collect(page):
    """The two channels `assert_page_clean` does not read (G168)."""
    console_errors, server_errors = [], []
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    page.on("response", lambda r: server_errors.append((r.url, r.status)) if r.status >= 500 else None)
    return console_errors, server_errors


@pytest.mark.parametrize("viewport", VIEWPORTS.values(), ids=VIEWPORTS.keys())
def test_a_member_uses_shelf_through_the_proxy(server_factory, browser, viewport):
    server = _boot(server_factory, browser)
    with header_proxy(server["port"]) as hop:
        hop["state"]["user"] = MEMBER
        ctx = browser.new_context(viewport=viewport)
        page = attach_page_guard(ctx.new_page())
        console_errors, server_errors = _collect(page)

        resp = page.goto(f"{hop['url']}/")
        assert resp.status == 200
        assert urlsplit(page.url).path == "/"
        page.get_by_test_id("account-menu-button").click()
        panel = page.get_by_test_id("account-menu-panel")
        expect(panel).to_be_visible()
        expect(panel).to_contain_text(MEMBER_DISPLAY)
        expect(panel).to_contain_text(MEMBER)

        resp = page.goto(f"{hop['url']}/browse")
        assert resp.status == 200
        assert urlsplit(page.url).path == "/browse"

        page.goto(f"{hop['url']}/account")
        page.wait_for_load_state("networkidle")
        page.locator("input[x-model='displayName']").fill("Renamed Through Proxy")
        with page.expect_response("**/api/account/display-name") as resp_info:
            page.get_by_test_id("account-section-profile").get_by_role("button", name="Save").click()
        assert resp_info.value.status == 200
        assert resp_info.value.json()["ok"] is True
        expect(page.get_by_test_id("account-name-result")).to_have_text("Display name updated")

        names = {c["name"] for c in ctx.cookies()}
        assert "csrf_token" in names, names
        assert "access_token" not in names, names

        page.get_by_test_id("account-menu-button").click()
        with page.expect_navigation():
            page.get_by_test_id("account-menu-logout").click()
        notice = page.get_by_test_id("proxy-notice")
        expect(notice).to_have_attribute("data-kind", "signed_out")

        assert console_errors == []
        assert server_errors == []
        assert_page_clean(page)
        ctx.close()


def test_sign_out_through_the_proxy_clears_the_store_list(server_factory, browser):
    """The notice page is the proxy's sign-out page, so it clears the device too."""
    server = _boot(server_factory, browser)
    insert_item(server["data_dir"], title="Proxy Store Book", isbn="9789070000066")  # G156
    with header_proxy(server["port"]) as hop:
        hop["state"]["user"] = MEMBER
        ctx = browser.new_context()
        page = attach_page_guard(ctx.new_page())
        open_store(page, hop["url"])
        kept = leave_more_on_the_device(page)
        before = cached(page)

        page.goto(f"{hop['url']}/")
        page.get_by_test_id("account-menu-button").click()
        with page.expect_navigation():
            page.get_by_test_id("account-menu-logout").click()
        expect(page.get_by_test_id("proxy-notice")).to_have_attribute("data-kind", "signed_out")
        assert_device_cleared(page, hop["url"], before, kept)
        assert page.url == f"{hop['url']}/logout"  # no flag here, so no change of address
        assert_page_clean(page)
        assert_page_quiet(page)
        ctx.close()


def test_unknown_and_admin_names_are_refused(server_factory, browser):
    server = _boot(server_factory, browser)
    with header_proxy(server["port"]) as hop:
        ctx = browser.new_context()
        page = attach_page_guard(ctx.new_page())

        hop["state"]["user"] = "nobody-here"
        resp = page.goto(f"{hop['url']}/")
        assert resp.status == 403
        expect(page.get_by_test_id("proxy-notice")).to_have_attribute("data-kind", "unknown_user")

        hop["state"]["user"] = server["admin"]["username"]
        resp = page.goto(f"{hop['url']}/")
        assert resp.status == 403
        expect(page.get_by_test_id("proxy-notice")).to_have_attribute("data-kind", "admin_not_allowed")

        assert "access_token" not in {c["name"] for c in ctx.cookies()}
        assert_page_clean(page)
        ctx.close()


def test_admins_opt_in_signs_the_admin_in(server_factory, browser):
    server = _boot(server_factory, browser, SHELF_PROXY_AUTH_ADMINS="1")
    with header_proxy(server["port"]) as hop:
        hop["state"]["user"] = server["admin"]["username"]
        ctx = browser.new_context()
        page = attach_page_guard(ctx.new_page())

        resp = page.goto(f"{hop['url']}/")
        assert resp.status == 200
        assert urlsplit(page.url).path == "/"
        page.get_by_test_id("account-menu-button").click()
        expect(page.get_by_test_id("account-menu-panel")).to_contain_text(server["admin"]["display_name"])

        assert "access_token" not in {c["name"] for c in ctx.cookies()}
        assert_page_clean(page)
        ctx.close()


def test_a_direct_request_cannot_spoof_the_header(server_factory, browser):
    """Straight to Shelf's port, the identity header is ignored — with or
    without an X-Forwarded-For naming the trusted proxy."""
    server = _boot(server_factory, browser)
    admin = server["admin"]["username"]
    for headers in (
        {"Remote-User": admin},
        {"Remote-User": admin, "X-Forwarded-For": "127.0.0.2"},
    ):
        resp = httpx.get(f"{server['url']}/", headers=headers, follow_redirects=False)
        assert resp.status_code == 303, (headers, resp.status_code)
        assert urlsplit(resp.headers["location"]).path == "/login", (headers, resp.headers["location"])
        assert "access_token" not in resp.cookies


def test_break_glass_login_is_direct_only(server_factory, browser):
    server = _boot(server_factory, browser)
    with header_proxy(server["port"]) as hop:
        # Direct: the local login form.
        direct_ctx = browser.new_context()
        page = attach_page_guard(direct_ctx.new_page())
        resp = page.goto(f"{server['url']}/login?local=1")
        assert resp.status == 200
        expect(page.locator("form[action$='/login'] input[name=username]")).to_be_visible()
        expect(page.get_by_test_id("proxy-handled")).to_have_count(0)
        assert_page_clean(page)
        direct_ctx.close()

        # Through the hop with no identity: the proxy message, no form.
        hop["state"]["user"] = None
        hop_ctx = browser.new_context()
        page = attach_page_guard(hop_ctx.new_page())
        for path in ("/login?local=1", "/login"):
            resp = page.goto(f"{hop['url']}{path}")
            assert resp.status == 200, path
            expect(page.get_by_test_id("proxy-handled")).to_be_visible()
            expect(page.locator("input[name=password]")).to_have_count(0)
        assert_page_clean(page)
        hop_ctx.close()
