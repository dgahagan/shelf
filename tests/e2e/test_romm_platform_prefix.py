import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, insert_item, keep_filters_open
from tests.e2e.test_base_path import _login, prefixed as prefixed, server as server

pytestmark = pytest.mark.e2e


def test_romm_facet_under_mount(server, browser):
    item = insert_item(server['data_dir'], title='Mounted game', media_type='video_game', source='romm')
    conn = sqlite3.connect(str(server['data_dir'] / 'shelf.db'))
    try:
        conn.execute('INSERT INTO romm_records (romm_id, item_id, platform_id) VALUES (?, ?, ?)', ('mount-rom', item, 'mount-platform'))
        conn.commit()
    finally:
        conn.close()
    context = browser.new_context(locale='en-US')
    try:
        page = _login(context, server)
        keep_filters_open(page)
        page.goto(server['url'] + '/browse')
        with page.expect_response(lambda r: '/api/search?' in r.url and 'romm_platform=' in r.url):
            page.get_by_role('combobox', name='RomM platform', exact=True).select_option('mount-platform')
        expect(page.locator(f'a[data-item-id="{item}"]')).to_have_count(1)
        assert_page_clean(page)
    finally:
        context.close()
