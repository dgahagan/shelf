"""Browse only offers the Add shortcut to roles that can open Add Items."""

import re

import pytest


@pytest.mark.parametrize("role, can_add", [("admin", True), ("editor", True), ("viewer", False)])
def test_browse_add_link_follows_library_role(request, role, can_add):
    client = request.getfixturevalue(f"{role}_client")
    response = client.get("/browse")

    assert response.status_code == 200
    assert ('data-testid="browse-add"' in response.text) == can_add


def _toast_container_classes(html):
    return re.search(r'<div id="toast-container"[^>]*\bclass="([^"]*)"', html).group(1).split()


@pytest.mark.parametrize("role, raised", [("admin", True), ("editor", True), ("viewer", False)])
def test_browse_toasts_sit_above_add_only_for_roles_that_see_it(request, role, raised):
    """Read the container's own class list: Add itself carries bottom-4 (G142)."""
    client = request.getfixturevalue(f"{role}_client")
    classes = _toast_container_classes(client.get("/browse").text)

    assert ("bottom-20" in classes) == raised
    assert ("bottom-4" in classes) == (not raised)


def test_other_pages_keep_the_default_toast_offset(admin_client):
    classes = _toast_container_classes(admin_client.get("/").text)

    assert "bottom-4" in classes
    assert "bottom-20" not in classes
