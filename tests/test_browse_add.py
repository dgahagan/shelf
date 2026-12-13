"""Browse only offers the Add shortcut to roles that can open Add Items."""

import pytest


@pytest.mark.parametrize("role, can_add", [("admin", True), ("editor", True), ("viewer", False)])
def test_browse_add_link_follows_library_role(request, role, can_add):
    client = request.getfixturevalue(f"{role}_client")
    response = client.get("/browse")

    assert response.status_code == 200
    assert ('data-testid="browse-add"' in response.text) == can_add
