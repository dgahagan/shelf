import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, insert_item

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize('width', [390, 1280])
@pytest.mark.parametrize('javascript', [True, False])
def test_exact_copy_links_keyboard_back_and_no_js(live_server, authed_page, browser, width, javascript):
    item = insert_item(live_server['data_dir'], title='Locate browser <safe>')
    conn = sqlite3.connect(str(live_server['data_dir'] / 'shelf.db'))
    try:
        loc = conn.execute('INSERT INTO locations (name, label) VALUES (?, ?)', (f'Locator shelf {item}', 'Shelf')).lastrowid
        first = conn.execute('INSERT INTO item_copies (item_id, copy_number, location_id, is_primary) VALUES (?, 1, ?, 1)', (item, loc)).lastrowid
        second = conn.execute('INSERT INTO item_copies (item_id, copy_number, copy_barcode, missing_since) VALUES (?, 2, ?, ?)', (item, f'LOCATOR-BROWSER-{item}', '2026-01-02')).lastrowid
        conn.commit()
    finally:
        conn.close()
    context = browser.new_context(java_script_enabled=javascript, viewport={'width': width, 'height': 844}, storage_state=authed_page.context.storage_state())
    page = attach_page_guard(context.new_page())
    try:
        page.goto(f"{live_server['url']}/item/{item}")
        link = page.get_by_test_id(f'locate-copy-{second}')
        link.focus()
        page.keyboard.press('Enter')
        page.wait_for_url(f'**/item/{item}/copies/{second}/locate')
        expect(page.get_by_text('No recorded location', exact=True)).to_be_visible()
        expect(page.get_by_text(f'LOCATOR-BROWSER-{item}', exact=True)).to_be_visible()
        expect(page.get_by_text('missing since 2026-01-02', exact=True)).to_be_visible()
        expect(page.get_by_text(f'Locator shelf {item}', exact=True)).to_have_count(0)
        page.get_by_role('link', name='Back to item', exact=True).click()
        page.wait_for_url(f'**/item/{item}#copy-{second}')
        page.get_by_test_id(f'locate-copy-{first}').click()
        page.wait_for_url(f'**/item/{item}/copies/{first}/locate')
        expect(page.locator('[data-copy-window] [aria-current]')).to_contain_text('Locate browser <safe>')
        page.go_back()
        expect(page.get_by_test_id(f'locate-copy-{second}')).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= document.documentElement.clientWidth')
        assert_page_clean(page)
    finally:
        context.close()
