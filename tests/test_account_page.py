"""The Account page (Households personal state, T10, decision D15)."""

import pytest

from tests.conftest import signed_in


@pytest.mark.parametrize("fixture, role_label", [
    ("viewer_client", "Viewer"),
    ("editor_client", "Member"),
    ("admin_client", "Owner"),
])
def test_the_page_renders_for_every_role(request, fixture, role_label):
    resp = request.getfixturevalue(fixture).get("/account", follow_redirects=False)
    assert resp.status_code == 200
    html = resp.text
    for testid in ("account-section-profile", "account-section-password", "account-section-tokens"):
        assert f'data-testid="{testid}"' in html
    assert 'x-data="accountModal"' in html
    assert "Display Name" in html and "Change Password" in html
    assert f'value="{role_label}"' in html


def test_an_anonymous_request_goes_to_login(client, admin_user):
    resp = client.get("/account", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].startswith("/login")


def test_a_session_with_no_library_gets_the_no_library_page(client, admin_user, editor_user):
    signed_in(client, editor_user)
    assert client.post("/api/libraries/1/leave", follow_redirects=False).status_code == 303
    resp = client.get("/account", follow_redirects=False)
    assert resp.status_code == 403
    assert 'data-testid="no-library"' in resp.text


def test_the_page_carries_the_values_the_component_reads(admin_client):
    html = admin_client.get("/account").text
    assert "data-display-name=" in html
    assert "data-language=" in html


def test_the_menu_links_the_page(admin_client):
    html = admin_client.get("/browse").text
    assert '<a href="/account" data-testid="account-menu-profile"' in html
    assert "openAccount" not in html


def test_the_menu_marks_the_page_when_on_it(admin_client):
    html = admin_client.get("/account").text
    link = html.split('data-testid="account-menu-profile"', 1)[1].split(">", 1)[0]
    assert "bg-shelf-hover text-shelf-strong" in link


def test_the_status_messages_carry_test_ids(admin_client):
    html = admin_client.get("/account").text
    assert 'data-testid="account-name-result"' in html
    assert 'data-testid="account-password-result"' in html
    assert "api-token-result" in html


def test_the_page_has_no_inline_script(admin_client):
    html = admin_client.get("/account").text
    assert "<script>" not in html


def test_the_page_route_is_gated_on_viewer_and_registered_once():
    from app.main import app
    from app.routers import account
    routes = [r for r in app.routes if getattr(r, "path", None) == "/account"]
    assert [sorted(r.methods) for r in routes] == [["GET"]]
    assert account.page_router.routes[0].endpoint is routes[0].endpoint
