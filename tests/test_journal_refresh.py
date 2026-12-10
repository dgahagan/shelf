"""The item page's journal refreshes when the status or a read changes (R10).

Four routes add a `reads-changed` key to the `HX-Trigger` JSON they already send;
the list (never the form) listens for it. T10 proves in a browser that an unsent
note survives a status change; this is the unit half.
"""
import json
import re
from html.parser import HTMLParser

import pytest

from app.database import get_db
from tests.conftest import _create_user, _insert_item, signed_in


@pytest.fixture
def setup(client, db):
    viewer = _create_user("viewer", "password123", "Viewer", "viewer")
    book = _insert_item(db, title="Refresh Volume", isbn="9780000000404", owned=1)
    db.commit()  # G48
    signed_in(client, viewer)
    return viewer, book


def _trigger(resp):
    assert resp.status_code == 200
    return json.loads(resp.headers["HX-Trigger"])


def _assert_signals(resp):
    trig = _trigger(resp)
    assert trig["showToast"]["message"]  # one toast, still (G82)
    assert trig["reads-changed"] is True
    assert list(trig).count("showToast") == 1


def _read_id(viewer, book):
    with get_db() as db:
        return db.execute("SELECT id FROM user_reads WHERE user_id = ? AND item_id = ?",
                          (viewer["id"], book)).fetchone()[0]


def test_the_status_toggle_signals_the_timeline(client, setup):
    _, book = setup
    _assert_signals(client.post(f"/api/items/{book}/reading-status", data={"status": "reading"}))


def test_each_read_route_signals_the_timeline(client, setup):
    viewer, book = setup
    _assert_signals(client.post(f"/api/items/{book}/reads",
                                data={"started": "2026-10-01", "ended": "2026-10-09"}))
    rid = _read_id(viewer, book)
    _assert_signals(client.post(f"/api/items/{book}/reads/{rid}",
                                data={"started": "2026-10-02", "ended": "2026-10-09"}))
    _assert_signals(client.post(f"/api/items/{book}/reads/{rid}/delete"))


def test_a_refused_read_change_signals_nothing(client, setup):
    _, book = setup
    resp = client.post(f"/api/items/{book}/reads", data={"started": "2026-10-09", "ended": "2026-10-01"})
    assert "reads-changed" not in resp.headers.get("HX-Trigger", "")


class _Ancestry(HTMLParser):
    """Records, for each element, the ids of its ancestors."""

    def __init__(self):
        super().__init__()
        self.stack, self.found = [], {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag not in ("input", "br", "meta", "link", "img", "hr"):
            self.stack.append(a.get("id"))
        if a.get("data-testid"):
            self.found.setdefault(a["data-testid"], []).append(tuple(self.stack[:-1]))

    def handle_endtag(self, tag):
        if tag not in ("input", "br", "meta", "link", "img", "hr") and self.stack:
            self.stack.pop()


def test_the_form_sits_outside_the_list_that_refreshes(client, setup):
    viewer, book = setup
    client.post(f"/api/items/{book}/reading-status", data={"status": "reading"})
    page = client.get(f"/item/{book}").text
    timeline = re.search(r'<div id="journal-timeline"[^>]*>', page).group(0)
    assert 'hx-trigger="reads-changed from:body"' in timeline
    parsed = _Ancestry()
    parsed.feed(page)
    assert parsed.found["journal-form"], "the form renders for an item with a read"
    for ancestors in parsed.found["journal-form"]:
        assert "journal-timeline" not in ancestors


def test_with_no_read_the_section_refreshes_whole_and_the_toggle_brings_the_form(client, setup):
    _, book = setup
    page = client.get(f"/item/{book}").text
    section = re.search(r'<section id="journal-section"[^>]*>', page).group(0)
    assert f'hx-get="/api/items/{book}/journal?part=section"' in section
    assert 'hx-trigger="reads-changed from:body"' in section
    assert 'id="journal-timeline"' not in page
    client.post(f"/api/items/{book}/reading-status", data={"status": "reading"})
    fragment = client.get(f"/api/items/{book}/journal?part=section").text
    assert 'data-testid="journal-form"' in fragment
