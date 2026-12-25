from pathlib import Path
import re

import pytest

from app import nav
from app.database import set_setting
from tests.test_features_gate import off


@pytest.mark.parametrize('fixture', ['viewer_client', 'editor_client', 'admin_client'])
def test_launcher_uses_existing_role_filtered_navigation(request, fixture):
    client = request.getfixturevalue(fixture)
    html = client.get('/').text
    assert html.count('id="page-launcher"') == 1
    assert html.count('id="page-launcher-trigger"') == 1
    assert 'id="page-launcher-trigger" type="button" hidden' in html
    assert 'aria-labelledby="page-launcher-title"' in html
    if fixture == 'viewer_client':
        for key in ['scan', 'intake', 'settings', 'logs', 'trash', 'labels']:
            assert f'data-nav-tab="{key}"' not in html
            assert f'data-nav-menu-tab="{key}"' not in html


def test_the_launcher_button_keeps_its_words_as_an_icon(admin_client):
    """Below 1280 px the words are for screen readers only, never gone."""
    html = admin_client.get('/').text
    button = re.search(r'<button id="page-launcher-trigger".*?</button>', html, re.S)[0]
    assert 'title="Go to page (Ctrl/Cmd+K)"' in button
    assert re.search(r'<svg [^>]*xl:hidden"[^>]* aria-hidden="true"', button)
    assert re.sub(r'<[^>]*>', '', button).strip() == 'Go to page'
    assert '<span class="sr-only xl:not-sr-only">' in button


def test_hidden_disabled_and_unconfigured_nav_stays_absent(db, admin_client):
    set_setting(db, 'nav_hidden_tabs', '["stats"]')
    db.commit()
    nav.invalidate_cache()
    off('music')
    html = admin_client.get('/').text
    for key in ['stats', 'music', 'intake', 'discover']:
        assert f'data-nav-tab="{key}"' not in html
        assert f'data-nav-menu-tab="{key}"' not in html
    assert 'data-nav-tab="browse"' in html


def test_launcher_is_request_storage_and_interpreter_free():
    path = Path(__file__).resolve().parents[1] / 'static/js/page-launcher.js'
    script = path.read_text()
    assert not re.search(r'\b(fetch|XMLHttpRequest|localStorage|sessionStorage|eval|innerHTML)\b', script)
    assert 'link.textContent = page.label' in script
    assert 'url.href !== expected.href' in script
    for tab in nav.NAV_TABS:
        assert f"shelfUrl('{tab['path']}')" in script


def test_launcher_assets_and_nav_keep_mount(admin_client, with_base_path):
    html = admin_client.get('/').text
    assert f'src="{with_base_path}/static/js/page-launcher.js"' in html
    assert f'href="{with_base_path}/browse"' in html
