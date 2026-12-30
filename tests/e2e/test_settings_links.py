"""E2E: a link can open a Settings tab and bring one field on it into focus."""
import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_quiet

pytestmark = pytest.mark.e2e

VIEWPORTS = pytest.mark.parametrize(
    "viewport",
    [{"width": 1280, "height": 800}, {"width": 390, "height": 844}],
    ids=["desktop", "mobile"],
)

TAB_KEY = "shelf_settings_tab"


def _tab_is_open(pg, name):
    # The open tab's button carries the accent border; the others only on hover.
    expect(pg.locator(f'[data-testid="tab-{name}"]')).to_have_class(re.compile(r"(^| )border-shelf-accent/40"))


@VIEWPORTS
@pytest.mark.parametrize(
    "tab,field",
    [
        ("integrations", "tmdb_api_key"),
        ("library", "buy_links_bookshop_id"),
        ("data", "import-export"),
    ],
)
def test_link_opens_the_tab_and_focuses_the_field(live_server, authed_page, viewport, tab, field):
    authed_page.set_viewport_size(viewport)
    authed_page.goto(f"{live_server['url']}/settings?tab={tab}#{field}")
    target = authed_page.locator(f"#{field}")
    expect(target).to_be_focused()
    expect(target).to_be_in_viewport()
    assert_page_quiet(authed_page)


def test_plain_settings_opens_the_last_tab_a_link_left(live_server, authed_page):
    base = f"{live_server['url']}/settings"
    authed_page.goto(f"{base}?tab=integrations#tmdb_api_key")
    expect(authed_page.locator("#tmdb_api_key")).to_be_focused()
    authed_page.goto(base)
    _tab_is_open(authed_page, "integrations")
    assert_page_quiet(authed_page)


@pytest.mark.parametrize("suffix", ["?tab=nope", "?tab=nope#tmdb_api_key"])
def test_unknown_tab_keeps_the_remembered_tab_and_moves_no_focus(live_server, authed_page, suffix):
    base = f"{live_server['url']}/settings"
    authed_page.goto(f"{base}?tab=library#buy_links_bookshop_id")
    expect(authed_page.locator("#buy_links_bookshop_id")).to_be_focused()
    authed_page.goto(f"{base}{suffix}")
    _tab_is_open(authed_page, "library")
    authed_page.wait_for_timeout(300)
    assert authed_page.evaluate("document.activeElement === document.body")
    assert_page_quiet(authed_page)


def test_link_still_opens_the_tab_when_storage_throws(live_server, authed_page):
    authed_page.add_init_script(
        "Storage.prototype.setItem = function () { throw new Error('blocked'); };"
    )
    authed_page.goto(f"{live_server['url']}/settings?tab=integrations#tmdb_api_key")
    _tab_is_open(authed_page, "integrations")
    expect(authed_page.locator("#tmdb_api_key")).to_be_focused()
    assert_page_quiet(authed_page)


def _assert_shown_below_the_bar(pg, tab, field):
    """The tab is open and the field has focus, clear of the sticky bar.

    `to_be_in_viewport` accepts a field the bar covers, so compare the edges.
    """
    _tab_is_open(pg, tab)
    target = pg.locator(f"#{field}")
    expect(target).to_be_focused()
    edges = {}
    for _ in range(40):
        edges = pg.evaluate(
            """(id) => {
                const f = document.getElementById(id).getBoundingClientRect();
                const bar = document.querySelector('nav.sticky').getBoundingClientRect();
                return {top: f.top, bottom: f.bottom, bar: bar.bottom, height: innerHeight};
            }""", field)
        if edges["bar"] <= edges["top"] and edges["bottom"] <= edges["height"]:
            return
        pg.wait_for_timeout(50)
    raise AssertionError(f"{field} is covered or off screen: {edges}")


@VIEWPORTS
def test_a_second_link_on_the_open_page_opens_its_own_field(live_server, authed_page, viewport):
    """At most the #id changes, so the page does not load again."""
    authed_page.set_viewport_size(viewport)
    base = f"{live_server['url']}/settings?tab=integrations"
    authed_page.goto(f"{base}#tmdb_api_key")
    _assert_shown_below_the_bar(authed_page, "integrations", "tmdb_api_key")
    authed_page.evaluate("window.sameDocument = true")

    authed_page.goto(f"{base}#isbndb_api_key")
    _assert_shown_below_the_bar(authed_page, "integrations", "isbndb_api_key")

    authed_page.locator('[data-testid="tab-library"]').click()
    _tab_is_open(authed_page, "library")
    authed_page.goto(f"{base}#tmdb_api_key")
    _assert_shown_below_the_bar(authed_page, "integrations", "tmdb_api_key")

    # The very same address again, after leaving its tab.
    authed_page.locator('[data-testid="tab-library"]').click()
    _tab_is_open(authed_page, "library")
    authed_page.goto(f"{base}#tmdb_api_key")
    _assert_shown_below_the_bar(authed_page, "integrations", "tmdb_api_key")

    assert authed_page.evaluate("window.sameDocument") is True
    assert_page_quiet(authed_page)


def test_a_page_that_moves_after_the_jump_still_shows_the_field(live_server, authed_page):
    """On a slow device the tab that closes goes after the scroll. A tall block over the
    page stands for it here: it is taken out three frames after the field has focus."""
    base = f"{live_server['url']}/settings?tab=integrations"
    authed_page.goto(f"{base}#tmdb_api_key")
    _assert_shown_below_the_bar(authed_page, "integrations", "tmdb_api_key")
    authed_page.evaluate("""() => {
        document.documentElement.style.overflowAnchor = 'none';
        const tall = document.createElement('div');
        tall.id = 'late';
        tall.style.height = '3000px';
        document.querySelector('main').prepend(tall);
        const frames = (n, then) => requestAnimationFrame(() => n ? frames(n - 1, then) : then());
        document.addEventListener('focusin', (e) => {
            if (e.target.id === 'isbndb_api_key') frames(2, () => tall.remove());
        });
    }""")
    authed_page.goto(f"{base}#isbndb_api_key")
    expect(authed_page.locator("#late")).to_have_count(0)
    _assert_shown_below_the_bar(authed_page, "integrations", "isbndb_api_key")
    assert_page_quiet(authed_page)
