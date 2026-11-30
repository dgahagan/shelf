
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, insert_item
from tests.e2e.test_base_path import _login, prefixed as prefixed, server as server

pytestmark = pytest.mark.e2e


def test_creator_caption_under_mount(server, browser):
    from app.services import author_index

    item = insert_item(server['data_dir'], title='Mounted creator item', authors='Mounted Person')
    from tests.e2e.conftest import scoped_connect

    conn = scoped_connect(server['data_dir'] / 'shelf.db')
    try:
        author_index.reindex_item(conn, item, 'Mounted Person')
        conn.commit()
    finally:
        conn.close()
    context = browser.new_context(locale='en-US')
    try:
        page = _login(context, server)
        page.goto(server['url'] + '/browse')
        page.locator('[data-creator-link]').click()
        page.wait_for_url(server['url'] + '/browse?author_filter=*')
        expect(page.locator(f'a[data-item-id="{item}"]')).to_be_visible()
        assert_page_clean(page)
    finally:
        context.close()
