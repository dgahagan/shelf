
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, insert_item

pytestmark = pytest.mark.e2e


def _seed(server, suffix):
    from app.services import author_index

    raw = 'Creator <safe> & Name, Other Person - translator'
    item = insert_item(server['data_dir'], title='Caption ' + suffix, authors=raw)
    from tests.e2e.conftest import scoped_connect

    conn = scoped_connect(server['data_dir'] / 'shelf.db')
    try:
        author_index.reindex_item(conn, item, raw)
        conn.commit()
    finally:
        conn.close()
    return item


@pytest.mark.parametrize('width', [390, 1280])
def test_creator_caption_keyboard_modifier_selection_and_fragment(live_server, authed_page, width):
    item = _seed(live_server, str(width))
    page = authed_page
    page.set_viewport_size({'width': width, 'height': 844})
    page.goto(f"{live_server['url']}/browse?q=Caption")
    credit = page.locator(f'a[data-item-id="{item}"]').locator('..').locator('[data-creator-link]')
    expect(credit).to_have_text('Creator <safe> & Name')
    assert credit.evaluate('(el) => !el.parentElement.closest("a")')
    assert page.locator('[data-card-credit]').first.get_attribute('title').endswith('translator')
    credit.focus()
    expect(credit).to_be_focused()
    with page.context.expect_page() as opened:
        credit.click(modifiers=['Control'])
    other = attach_page_guard(opened.value)
    other.wait_for_url('**/browse?author_filter=*')
    assert_page_clean(other)
    other.close()
    page.locator('body').click(position={'x': 1, 'y': 1})
    page.keyboard.press('e')
    page.locator(f'a[data-item-id="{item}"]').click()
    assert page.url.endswith('/browse?q=Caption')
    expect(page.locator(f'a[data-item-id="{item}"] .ring-2')).to_have_count(1)
    # In select mode the caption is plain text, so a tap cannot drop the selection.
    expect(credit).to_be_hidden()
    expect(page.locator(f'a[data-item-id="{item}"]').locator('..').locator('[data-creator-text]')).to_be_visible()
    page.keyboard.press('Escape')
    expect(credit).to_be_visible()
    credit.click()
    page.wait_for_url('**/browse?author_filter=*')
    search = page.locator('[name="q"]:visible').first
    search.fill('Caption')
    search.press('z')
    with page.expect_response(lambda response: '/api/search?' in response.url):
        search.press('Backspace')
    expect(page.locator('[data-creator-link]').first).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= document.documentElement.clientWidth')
    assert_page_clean(page)


def test_creator_link_without_javascript(live_server, authed_page, browser):
    item = _seed(live_server, 'no-js')
    context = browser.new_context(java_script_enabled=False, storage_state=authed_page.context.storage_state())
    page = attach_page_guard(context.new_page())
    try:
        page.goto(f"{live_server['url']}/browse?q=Caption")
        card = page.locator(f'[data-nojs-item-id="{item}"]')
        card.locator('[data-creator-link]').click()
        page.wait_for_url('**/browse?author_filter=*')
        expect(page.locator(f'[data-nojs-item-id="{item}"]')).to_be_visible()
        assert_page_clean(page)
    finally:
        context.close()
