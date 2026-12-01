"""E2E: the per-library household select on the Audiobookshelf card.

The libraries route is stubbed with a test-held dict (it carries `household_id`
and a top-level `households` list, G78); each POST body is recorded into it so
a re-open returns what was saved. Console errors and 5xx responses are
collected here because `assert_page_clean` does not see them (G168).
"""
import json

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard

pytestmark = pytest.mark.e2e

LIBS_URL = "**/api/sync/audiobookshelf/libraries"


def _stub(page, households, targets, included=("lib-a", "lib-b"), save_reply=None,
          names=("Audio Alpha", "Audio Beta")):
    """Install the GET/POST stub; return the state dict the routes share.

    `save_reply`, when given, is what every POST answers (a refused save).
    """
    state = {"posts": [], "targets": dict(targets), "included": set(included)}

    def handler(route):
        req = route.request
        if req.method == "POST":
            body = json.loads(req.post_data)
            state["posts"].append(body)
            if save_reply is not None:
                route.fulfill(json=save_reply)
                return
            state["included"] = {"lib-a", "lib-b"} - set(body.get("excluded", []))
            for k, v in (body.get("households") or {}).items():
                state["targets"][k] = v
            route.fulfill(json={"ok": True, "excluded": body.get("excluded", []),
                                "households": state["targets"]})
            return
        route.fulfill(json={
            "ok": True,
            "libraries": [
                {"id": "lib-a", "name": names[0], "media_type": "book",
                 "included": "lib-a" in state["included"],
                 "household_id": state["targets"]["lib-a"]},
                {"id": "lib-b", "name": names[1], "media_type": "book",
                 "included": "lib-b" in state["included"],
                 "household_id": state["targets"]["lib-b"]},
            ],
            "households": households,
        })

    page.route(LIBS_URL, handler)
    return state


def _collect(page):
    errors, bad = [], []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("response", lambda r: bad.append(r.url) if r.status >= 500 else None)
    return errors, bad


@pytest.fixture
def abs_page(browser, server_factory):
    """Admin page on a server with ABS configured by env (the card renders)."""
    server = server_factory({"ABS_URL": "http://abs-env.invalid:13378", "ABS_TOKEN": "env-token"})
    creds = _run_setup_wizard(browser, server["url"])
    ctx = browser.new_context()
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{server['url']}/login")
    page.fill("input[name=username]", creds["username"])
    page.fill("input[name=password]", creds["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{server['url']}/", timeout=10_000)
    page.base = server["url"]
    yield page
    ctx.close()


def _open_libs(page, first_name="Audio Alpha"):
    page.goto(f"{page.base}/settings")
    page.wait_for_load_state("networkidle")
    page.get_by_test_id("tab-integrations").click()
    page.locator('div[x-data="absLibraries"]').get_by_role("button", name="Manage Libraries").click()
    expect(page.get_by_text(first_name)).to_be_visible()


def _stub_cleanup(page, reply):
    """Record every cleanup POST and answer it with `reply`."""
    calls = []

    def handler(route):
        calls.append(route.request.method)
        route.fulfill(json=reply)

    page.route("**/api/sync/audiobookshelf/libraries/cleanup", handler)
    return calls


def _target(page, lib_id):
    return page.locator(f'select[data-testid="abs-lib-target"][data-lib-id="{lib_id}"]')


def test_one_household_shows_no_select(abs_page):
    page = abs_page
    errors, bad = _collect(page)
    state = _stub(page, [{"id": 1, "name": "Home"}], {"lib-a": 1, "lib-b": 1})
    _open_libs(page)

    assert page.locator('select[data-testid="abs-lib-target"]:visible').count() == 0
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/audiobookshelf/libraries")):
        page.get_by_role("button", name="Save Selection").click()
    assert state["posts"] and "households" not in state["posts"][-1]
    assert errors == [] and bad == []
    assert_page_clean(page)


def test_two_households_choose_save_and_reopen(abs_page):
    page = abs_page
    errors, bad = _collect(page)
    households = [{"id": 1, "name": "Home"}, {"id": 2, "name": "Cabin"}]
    state = _stub(page, households, {"lib-a": 1, "lib-b": 1}, included=("lib-a",))
    _open_libs(page)

    expect(_target(page, "lib-a")).to_be_visible()
    expect(_target(page, "lib-a")).to_have_value("1")
    expect(_target(page, "lib-b")).to_be_hidden()

    _target(page, "lib-a").select_option("2")
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/audiobookshelf/libraries")):
        page.get_by_role("button", name="Save Selection").click()
    assert state["posts"][-1]["households"]["lib-a"] == 2
    expect(page.get_by_text("Library selection saved")).to_be_visible()

    page.reload()
    page.wait_for_load_state("networkidle")
    page.get_by_test_id("tab-integrations").click()
    page.locator('div[x-data="absLibraries"]').get_by_role("button", name="Manage Libraries").click()
    expect(_target(page, "lib-a")).to_have_value("2")
    assert errors == [] and bad == []
    assert_page_clean(page)


def test_two_households_cleanup_enabled_with_nothing_unchecked(abs_page):
    page = abs_page
    errors, bad = _collect(page)
    _stub(page, [{"id": 1, "name": "Home"}, {"id": 2, "name": "Cabin"}],
          {"lib-a": 1, "lib-b": 2})
    _open_libs(page)

    expect(page.get_by_test_id("abs-cleanup")).to_be_enabled()
    assert errors == [] and bad == []
    assert_page_clean(page)


def test_stale_targets_send_no_households_map(abs_page):
    # gemini-B1: the server reads {} as "clear the map", so a body with no
    # chosen target must leave the key out and keep the stored entries.
    page = abs_page
    errors, bad = _collect(page)
    state = _stub(page, [{"id": 1, "name": "Home"}, {"id": 2, "name": "Cabin"}],
                  {"lib-a": None, "lib-b": None})
    _open_libs(page)

    expect(_target(page, "lib-a")).to_have_value("")
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/audiobookshelf/libraries")):
        page.get_by_role("button", name="Save Selection").click()
    assert state["posts"][-1] == {"excluded": []}
    assert errors == [] and bad == []
    assert_page_clean(page)


def test_refused_save_does_not_run_cleanup(abs_page):
    # gemini-B2: cleanup must not act on the old stored selection.
    page = abs_page
    errors, bad = _collect(page)
    _stub(page, [{"id": 1, "name": "Home"}, {"id": 2, "name": "Cabin"}],
          {"lib-a": 1, "lib-b": 2},
          save_reply={"ok": False, "message": "Invalid request body"})
    calls = _stub_cleanup(page, {"ok": True, "deleted": 5})
    page.on("dialog", lambda d: d.accept())
    _open_libs(page)

    page.get_by_test_id("abs-cleanup").click()
    expect(page.get_by_text("Invalid request body")).to_be_visible()
    expect(page.get_by_test_id("abs-cleanup")).to_be_enabled()
    assert calls == []
    assert errors == [] and bad == []
    assert_page_clean(page)


def test_refused_cleanup_shows_its_message(abs_page):
    # gemini-B2: an ok:false from cleanup was silent before.
    page = abs_page
    errors, bad = _collect(page)
    _stub(page, [{"id": 1, "name": "Home"}, {"id": 2, "name": "Cabin"}],
          {"lib-a": 1, "lib-b": 2})
    calls = _stub_cleanup(page, {"ok": False, "message": "Cannot connect to abs"})
    page.on("dialog", lambda d: d.accept())
    _open_libs(page)

    page.get_by_test_id("abs-cleanup").click()
    expect(page.get_by_text("Cannot connect to abs")).to_be_visible()
    assert calls == ["POST"]
    assert errors == [] and bad == []
    assert_page_clean(page)


def test_long_library_row_fits_a_phone(abs_page):
    # gemini-B3: the row wraps and the select is capped at 390x844.
    page = abs_page
    page.set_viewport_size({"width": 390, "height": 844})
    long_a = "Audiobooks — Fiction & Sci-Fi Classics"
    _stub(page, [{"id": 1, "name": "Home"}, {"id": 2, "name": "Summer Cabin Audiobook Collection"}],
          {"lib-a": 2, "lib-b": 1}, names=(long_a, "Family Podcasts & Drama"))
    _open_libs(page, first_name=long_a)

    expect(_target(page, "lib-a")).to_be_visible()
    overflow = page.evaluate(
        "() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 0
    box = _target(page, "lib-a").bounding_box()
    assert box["x"] + box["width"] <= 390
    assert_page_clean(page)
