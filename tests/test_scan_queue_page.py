"""What Scan and Shelf Fill hand to static/js/scan-queue.js.

The queue stores unanswered scans under the form's `data-scan-owner`: library,
person and reader. The behaviour itself is in tests/e2e/test_scan_queue.py.
"""
import re

import pytest

from app import household
from app.database import get_db
from tests.conftest import _create_reader

PAGES = {"/scan": "/api/scan", "/shelf-fill": "/api/shelf-fill/scan"}


def _form(client, page):
    html = client.get(page).text
    match = re.search(rf'<form[^>]*hx-post="{PAGES[page]}"[^>]*>(.*?)</form>', html, re.S)
    assert match, page
    return html, match.group(0)


def _owner(form):
    return re.search(r'data-scan-owner="([^"]*)"', form).group(1)


@pytest.mark.parametrize("page", PAGES)
def test_the_scan_form_carries_what_the_queue_needs(admin_client, admin_user, page):
    html, form = _form(admin_client, page)
    assert _owner(form) == f"1:{admin_user['id']}:"
    buttons = re.findall(r'<button type="submit"[^>]*>', form)
    assert len(buttons) == 2 and all("data-busy-keep-enabled" in b for b in buttons), buttons
    assert 'src="/static/js/scan-queue.js"' in html


@pytest.mark.parametrize("page", PAGES)
def test_the_owner_names_the_reader_being_read_as(admin_client, admin_user, page):
    with get_db() as db:
        library = household.scope_id(db)
    reader = _create_reader("Mia", guardians=(admin_user["id"],))
    admin_client.cookies.set(household.READING_AS_COOKIE, str(reader))
    _, form = _form(admin_client, page)
    assert _owner(form) == f"{library}:{admin_user['id']}:{reader}"
