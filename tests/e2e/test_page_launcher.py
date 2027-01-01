import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize('width', [390, pytest.param(1280, marks=pytest.mark.firefox)])
def test_launcher_keyboard_empty_focus_and_local_only(live_server, authed_page, width):
    page = authed_page
    page.set_viewport_size({'width': width, 'height': 844})
    page.goto(live_server['url'] + '/')
    page.wait_for_load_state('networkidle')
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    button = page.get_by_role('button', name='Go to page', exact=True)
    button.focus()
    page.keyboard.press('Control+k')
    dialog = page.get_by_role('dialog', name='Go to page')
    query = page.get_by_role('searchbox', name='Filter page names')
    expect(dialog).to_be_visible()
    expect(query).to_be_focused()
    links = dialog.get_by_role('link')
    hrefs = links.evaluate_all('(links) => links.map(a => a.href)')
    assert len(hrefs) == len(set(hrefs))
    assert not any('/api/' in href or '/logout' in href for href in hrefs)
    for _ in range(len(hrefs) + 3):
        page.keyboard.press('Tab')
        assert dialog.evaluate('(el) => el.contains(document.activeElement)')
    query.fill('not-a-native-page https://example.invalid')
    expect(page.get_by_text('No matching pages', exact=True)).to_be_visible()
    query.press('Enter')
    expect(dialog).to_be_visible()
    assert page.url == live_server['url'] + '/'
    query.fill('bRoWsE')
    expect(links).to_have_count(1)
    query.press('ArrowDown')
    expect(links).to_be_focused()
    page.keyboard.press('s')
    assert page.url == live_server['url'] + '/'
    page.keyboard.press('Escape')
    expect(dialog).not_to_be_visible()
    expect(button).to_be_focused()
    assert requests == []
    button.click()
    query.fill('Browse')
    query.press('Enter')
    page.wait_for_url('**/browse')
    assert page.evaluate('document.documentElement.scrollWidth <= document.documentElement.clientWidth')
    assert_page_clean(page)


def test_shortcut_preserves_editing_composition_and_handled_events(live_server, authed_page):
    page = authed_page
    page.goto(live_server['url'] + '/browse')
    search = page.locator('[name="q"]:visible').first
    search.focus()
    page.keyboard.press('Control+k')
    expect(page.locator('#page-launcher')).not_to_be_visible()
    search.blur()
    for props in [{'isComposing': True}, {'keyCode': 229}, {'altKey': True}, {'shiftKey': True}, {'repeat': True}]:
        prevented = page.evaluate('''(extra) => {
            const e = new KeyboardEvent('keydown', {key: 'k', ctrlKey: true, bubbles: true, cancelable: true, ...extra});
            document.body.dispatchEvent(e); return e.defaultPrevented;
        }''', props)
        assert prevented is False
        expect(page.locator('#page-launcher')).not_to_be_visible()
    page.evaluate('''() => {
        function handled(e) {
            if (e.key === 'k') {
                e.preventDefault(); document.removeEventListener('keydown', handled, true);
            }
        }
        document.addEventListener('keydown', handled, true);
    }''')
    page.keyboard.press('Control+k')
    expect(page.locator('#page-launcher')).not_to_be_visible()
    page.evaluate('''() => {
        const editor = document.createElement('div'); editor.contentEditable = 'true';
        editor.id = 'launcher-editor'; document.body.appendChild(editor); editor.focus();
    }''')
    page.keyboard.press('Control+k')
    expect(page.locator('#page-launcher')).not_to_be_visible()
    assert_page_clean(page)


def test_inventory_refuses_actions_external_disabled_and_unrendered_links(live_server, authed_page):
    page = authed_page
    page.goto(live_server['url'] + '/')
    page.evaluate('''() => {
        document.querySelectorAll('nav a[data-nav-tab], nav a[data-nav-menu-tab]').forEach(a => a.remove());
        const nav = document.querySelector('nav');
        const entries = [
            ['browse', '/browse', 'Browse <img src=x>'],
            ['scan', '/api/sync', 'Mutation'], ['music', 'https://example.invalid/music', 'External'],
            ['logout', '/logout', 'Logout'], ['settings', '/settings?tab=tokens', 'Tokens'],
            ['logs', '/logs#secret', 'Hash'], ['series', '/series', 'Disabled']
        ];
        entries.forEach(([key, href, text]) => {
            const a = document.createElement('a'); a.dataset.navTab = key;
            a.href = href; a.textContent = text;
            if (key === 'series') a.setAttribute('aria-disabled', 'true');
            nav.appendChild(a);
        });
    }''')
    page.get_by_role('button', name='Go to page', exact=True).click()
    links = page.locator('#page-launcher-results a')
    expect(links).to_have_count(1)
    expect(links).to_have_text('Browse <img src=x>')
    expect(page.locator('#page-launcher-results img')).to_have_count(0)
    page.get_by_role('button', name='Close', exact=True).click()
    expect(page.get_by_role('button', name='Go to page', exact=True)).to_be_focused()
    assert_page_clean(page)


def test_no_javascript_keeps_ordinary_navigation(live_server, authed_page, browser):
    context = browser.new_context(java_script_enabled=False, storage_state=authed_page.context.storage_state())
    page = attach_page_guard(context.new_page())
    try:
        page.goto(live_server['url'] + '/')
        expect(page.locator('#page-launcher-trigger')).to_be_hidden()
        page.locator('[data-nav-tab="browse"]').click()
        page.wait_for_url('**/browse')
        assert_page_clean(page)
    finally:
        context.close()
