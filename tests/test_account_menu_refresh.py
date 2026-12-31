"""Regression coverage for the refreshed top-right account menu."""


def _panel(html: str) -> str:
    return html.split('data-testid="account-menu-panel"', 1)[1].split("<!-- /account-menu-panel -->", 1)[0]


def test_admin_account_menu_groups_profile_administration_and_sign_out(admin_client):
    html = admin_client.get("/browse").text
    panel = _panel(html)

    assert 'aria-label="Account menu"' in html
    # Plain links and buttons behind a disclosure: the menu role promises arrow keys.
    assert 'aria-haspopup="menu"' not in html
    assert 'role="menu' not in html
    assert 'data-testid="account-menu-profile"' in panel
    assert 'data-testid="account-menu-settings"' in panel
    assert 'data-testid="account-menu-logout"' in panel
    assert "Profile and password" in panel
    assert "Administration" in panel
    assert "Sign out" in panel


def test_viewer_account_menu_keeps_profile_but_omits_administration(viewer_client):
    panel = _panel(viewer_client.get("/browse").text)

    assert 'data-testid="account-menu-profile"' in panel
    assert 'data-testid="account-menu-logout"' in panel
    assert 'data-testid="account-menu-settings"' not in panel
    assert "Administration" not in panel


def test_panel_slice_ends_at_its_own_boundary(admin_client):
    """`_panel` must stop at the end marker: a missing marker makes the split
    return the rest of the page, and every `not in panel` assertion then
    reads page text (the shape the old modal marker left behind)."""
    html = admin_client.get("/browse").text
    assert html.count("<!-- /account-menu-panel -->") == 1
    panel = _panel(html)
    assert len(panel) < len(html) - html.index('data-testid="account-menu-panel"')
    assert "</html>" not in panel
    assert 'data-testid="account-menu-logout"' in panel


def test_account_menu_links_the_page_and_carries_no_modal(admin_client):
    html = admin_client.get("/browse").text
    panel = _panel(html)

    assert '<a href="/account" data-testid="account-menu-profile"' in panel
    assert "Manage your profile and sign-in details" not in html
    assert 'aria-label="Close account dialog"' not in html
    assert "Account Modal" not in html
    assert "accountModal" not in html
