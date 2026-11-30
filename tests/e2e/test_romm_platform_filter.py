import sqlite3

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, insert_item

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize('width', [390, 1280])
def test_platform_filter_oob_combinations_clear_and_history(live_server, authed_page, width):
    first = insert_item(live_server['data_dir'], title='Facet game one', media_type='video_game', source='romm')
    second = insert_item(live_server['data_dir'], title='Facet game two', media_type='video_game', source='romm')
    prefix = str(first)
    conn = sqlite3.connect(str(live_server['data_dir'] / 'shelf.db'))
    try:
        for rom, item, platform in [('a', first, prefix + '11'), ('b', first, prefix + '11'), ('c', second, prefix + '22')]:
            conn.execute('INSERT INTO romm_records (romm_id, item_id, platform_id) VALUES (?, ?, ?)', (prefix + rom, item, platform))
        conn.commit()
    finally:
        conn.close()
    page = authed_page
    page.set_viewport_size({'width': width, 'height': 844})
    page.goto(f"{live_server['url']}/browse?q=Facet")
    if width < 640:
        page.get_by_text('Filters', exact=True).click()
    facet = page.get_by_role('combobox', name='RomM platform', exact=True)
    with page.expect_response(lambda r: '/api/search?' in r.url):
        facet.select_option(prefix + '11')
    expect(page.locator(f'a[data-item-id="{first}"]')).to_have_count(1)
    expect(page.locator(f'a[data-item-id="{second}"]')).to_have_count(0)
    expect(facet).to_have_value(prefix + '11')
    # The OOB replacement must include this value in the next sibling change.
    with page.expect_response(lambda r: '/api/search?' in r.url and 'romm_platform=' in r.url):
        page.locator('#type-filter').select_option('video_game')
    expect(page.locator(f'a[data-item-id="{second}"]')).to_have_count(0)
    with page.expect_response(lambda r: '/api/search?' in r.url):
        facet.select_option(prefix + '22')
    expect(page.locator(f'a[data-item-id="{second}"]')).to_have_count(1)
    assert 'romm_platform=' in page.url
    page.reload()
    if width < 640:
        page.get_by_text('Filters', exact=True).click()
    expect(facet).to_have_value(prefix + '22')
    page.goto(f"{live_server['url']}/browse?romm_platform=stale-{prefix}")
    if width < 640:
        page.get_by_text('Filters', exact=True).click()
    expect(facet).to_have_value('stale-' + prefix)
    expect(facet.locator('option:checked')).to_contain_text('(0)')
    with page.expect_response(lambda r: '/api/search?' in r.url):
        facet.select_option('')
    expect(page.locator(f'a[data-item-id="{first}"]')).to_be_visible()
    assert page.locator('#romm-platform-control').count() == 1
    assert page.evaluate('document.documentElement.scrollWidth <= document.documentElement.clientWidth')
    assert_page_clean(page)
