import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, insert_item
from tests.e2e.test_base_path import _login, prefixed as prefixed, server as server

pytestmark = pytest.mark.e2e


def test_locator_under_mount(server, browser):
    item = insert_item(server['data_dir'], title='Mounted copy')
    conn = sqlite3.connect(str(server['data_dir'] / 'shelf.db'))
    try:
        copy = conn.execute('INSERT INTO item_copies (item_id, copy_number, is_primary) VALUES (?, 1, 1)', (item,)).lastrowid
        conn.commit()
    finally:
        conn.close()
    context = browser.new_context(locale='en-US')
    try:
        page = _login(context, server)
        page.goto(f"{server['url']}/item/{item}")
        page.get_by_test_id(f'locate-copy-{copy}').click()
        page.wait_for_url(f"{server['url']}/item/{item}/copies/{copy}/locate")
        expect(page.get_by_text('No recorded location', exact=True)).to_be_visible()
        page.get_by_role('link', name='Back to item', exact=True).click()
        page.wait_for_url(f"{server['url']}/item/{item}#copy-{copy}")
        assert_page_clean(page)
    finally:
        context.close()
