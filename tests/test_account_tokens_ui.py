"""The API tokens section of the account page: rendered for every role with
`api` on, absent with it off, and the dropdown panel unchanged."""

import pytest

from tests.test_account_menu_refresh import _panel
from tests.test_features_gate import off

CLIENTS = ["viewer_client", "editor_client", "admin_client"]


@pytest.mark.parametrize("fixture", CLIENTS)
def test_every_role_gets_the_tokens_section(request, fixture):
    html = request.getfixturevalue(fixture).get("/account").text
    assert 'data-testid="account-section-tokens"' in html
    assert 'x-data="apiTokensPanel"' in html
    assert 'data-testid="api-tokens-pane"' in html
    assert "This is the only time the token is shown." in html
    assert "No tokens yet." in html


@pytest.mark.parametrize("fixture", CLIENTS)
def test_the_section_is_absent_with_api_off(request, fixture):
    client = request.getfixturevalue(fixture)
    off("api")
    resp = client.get("/account")
    assert resp.status_code == 200
    html = resp.text
    assert 'data-testid="account-section-profile"' in html  # the page itself still renders
    assert 'data-testid="account-section-tokens"' not in html
    assert 'data-testid="api-tokens-pane"' not in html
    assert "apiTokensPanel" not in html


@pytest.mark.parametrize("fixture", CLIENTS)
def test_the_dropdown_panel_is_unchanged(request, fixture):
    client = request.getfixturevalue(fixture)
    on_panel = _panel(client.get("/browse").text)
    off("api")
    assert _panel(client.get("/browse").text) == on_panel
    assert "token" not in on_panel.lower()


def test_the_sections_run_profile_password_tokens(admin_client):
    html = admin_client.get("/account").text
    assert html.index('data-testid="account-section-profile"') \
        < html.index('data-testid="account-section-password"') \
        < html.index('data-testid="account-section-tokens"')


def test_the_tokens_list_loads_from_init_not_a_tab_watch():
    from pathlib import Path
    js = Path("static/js/components-settings.js").read_text()
    body = js.split("Alpine.data('apiTokensPanel'", 1)[1].split("async load()", 1)[0]
    assert "init() { this.load(); }" in body
    assert "$watch" not in body


def test_the_component_is_registered_in_the_load_guard():
    from pathlib import Path
    guard = Path("static/js/component-load-guard.js").read_text()
    assert "apiTokensPanel: 'components-settings.js'" in guard
    assert "Alpine.data('apiTokensPanel'" in Path("static/js/components-settings.js").read_text()
