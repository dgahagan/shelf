"""The shortcut-help controls are bound by id from app.js, not by inline onclick.

Inline handlers are refused by the script-src 'self' CSP, and the trigger's
translated title is not a stable selector.
"""
import pytest


@pytest.mark.parametrize("path", ["/browse", "/"])
def test_no_inline_onclick_anywhere(admin_client, path):
    r = admin_client.get(path)
    assert r.status_code == 200
    assert ' onclick="' not in r.text


def test_shortcut_controls_carry_ids(admin_client):
    html = admin_client.get("/browse").text
    assert 'id="shortcut-help-trigger"' in html
    assert 'id="shortcut-modal-close"' in html
    assert 'id="shortcut-modal"' in html


def test_trigger_keeps_english_title(admin_client):
    html = admin_client.get("/browse").text
    assert 'title="Keyboard shortcuts (?)"' in html


@pytest.mark.parametrize("client_name", ["admin_client", "editor_client", "viewer_client"])
def test_account_menu_offers_the_existing_help_to_every_role(request, client_name):
    html = request.getfixturevalue(client_name).get("/browse").text
    assert html.count(' id="account-menu-shortcuts"') == 1
    action = html.split('id="account-menu-shortcuts"', 1)[1].split("</button>", 1)[0]
    assert '@click="close()"' in action
    assert 'role="menuitem"' in action
    assert 'aria-controls="shortcut-modal"' in action
    assert "Keyboard Shortcuts" in action
    assert html.count('id="shortcut-modal"') == 1
    assert 'id="shortcut-help-trigger"' in html


def test_help_action_is_absent_when_signed_out(client):
    html = client.get("/login").text
    assert 'id="account-menu-shortcuts"' not in html


def test_page_launcher_uses_the_shared_focus_trap():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "static" / "js"
    assert "window.shelfTrapTab = " in (root / "app.js").read_text()
    assert "shelfTrapTab(" in (root / "page-launcher.js").read_text()
