import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean
from tests.e2e.test_base_path import _login, prefixed as prefixed, server as server

pytestmark = pytest.mark.e2e


def test_launcher_under_mount(server, browser):
    context = browser.new_context(locale='en-US')
    try:
        page = _login(context, server)
        page.get_by_role('button', name='Go to page', exact=True).click()
        links = page.locator('#page-launcher-results a')
        assert all(href.startswith(server['url'] + '/') for href in links.evaluate_all('(a) => a.map(el => el.href)'))
        page.get_by_role('searchbox', name='Filter page names').fill('Browse')
        expect(links).to_have_count(1)
        links.click()
        page.wait_for_url(server['url'] + '/browse')
        assert_page_clean(page)
    finally:
        context.close()
