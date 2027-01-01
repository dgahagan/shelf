"""Every reading-status <select> is built from the ordered `options()` of the
verb set for its media type, so the five values and their order live in one
place (`READING_STATUSES`).

Four sites render them: the edit form, the Browse bulk bar, the Browse filter
and its OOB twin in `fragments/filter_counts_oob.html`. The filter and its twin
have Unread before them (`filter_options()`).
"""

import re

import pytest

from app.config import status_labels
from app.database import get_db
from tests.conftest import _insert_item
from tests.test_items import _rendered_form

TYPES = ("book", "dvd", "video_game")
OPTION = re.compile(r'<option value="([^"]*)"([^>]*)>(.*?)</option>', re.S)


def _options(select_html):
    return [(v, attrs, " ".join(t.split())) for v, attrs, t in OPTION.findall(select_html)]


def _statuses(options):
    """Drop only each site's known extras (blank, __clear__); keep value + visible word.

    Anything else, including a bogus option, stays so the order check sees it."""
    return [(v, re.sub(r"\s*\(\d+\)$", "", t)) for v, _a, t in options if v not in ("", "__clear__")]


def _expected(media_type):
    return [(v, w) for v, w in status_labels(media_type).options()]


def _select(html, pattern):
    m = re.search(pattern, html, re.S)
    assert m, f"no select matching {pattern}"
    return m.group(0)


@pytest.mark.parametrize("media_type", TYPES)
def test_edit_form_options_in_order(admin_client, db, media_type):
    item_id = _insert_item(db, title="Edit", isbn=None, upc="000000000601", media_type=media_type)
    db.commit()
    html = admin_client.get(f"/item/{item_id}/edit").text
    select = _select(html, r'<select id="reading_status".*?</select>')
    assert [v for v, _a, _t in _options(select)][0] == ""
    assert _statuses(_options(select)) == _expected(media_type)


def test_bulk_select_options_in_order(admin_client):
    html = admin_client.get("/browse").text
    select = _select(html, r'x-model="bulkStatusVal".*?</select>')
    options = _options(select)
    assert options[0][0] == "" and options[-1][0] == "__clear__"
    assert _statuses(options) == _expected(None)


@pytest.mark.parametrize("media_type", TYPES)
def test_filter_and_oob_options_in_order(viewer_client, media_type):
    for url in (f"/browse?media_type_filter={media_type}", f"/api/search?media_type_filter={media_type}"):
        html = viewer_client.get(url).text
        select = _select(html, r'<select id="reading-status-filter".*?</select>')
        options = _options(select)
        assert options[0][0] == ""
        # The filter alone has Unread, which is no stored status (#367).
        assert _statuses(options) == [("unread", status_labels(media_type).unread), *_expected(media_type)], url


@pytest.mark.parametrize("status", ("paused", "dnf"))
def test_edit_round_trip_keeps_status(admin_client, db, status):
    item_id = _insert_item(db, title="Round", isbn="9780000000601", reading_status=status)
    db.commit()
    fields, html = _rendered_form(admin_client, item_id)
    assert fields["reading_status"] == status
    select = _select(html, r'<select id="reading_status".*?</select>')
    assert [v for v, a, _t in _options(select) if "selected" in a] == [status]
    resp = admin_client.post(f"/api/items/{item_id}", data=fields, follow_redirects=False)
    assert resp.status_code == 303
    with get_db() as conn:
        row = conn.execute(
            "SELECT reading_status FROM user_item_state WHERE item_id = ?", (item_id,)
        ).fetchone()
    assert row[0] == status


def test_bulk_update_sets_dnf(admin_client, db):
    ids = [
        _insert_item(db, title=f"Bulk {i}", isbn=f"97891100{i:05d}", reading_status="reading")
        for i in range(2)
    ]
    db.commit()
    resp = admin_client.post(
        "/api/items/bulk-update", json={"item_ids": ids, "updates": {"reading_status": "dnf"}}
    )
    assert resp.status_code == 200
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT reading_status FROM user_item_state WHERE item_id IN ({','.join('?' * len(ids))})",
            ids,
        ).fetchall()
    assert [r[0] for r in rows] == ["dnf", "dnf"]


def test_filter_returns_only_paused_and_counts_it(admin_client, db):
    _insert_item(db, title="Parked Book", isbn="9780000000702", reading_status="paused")
    _insert_item(db, title="Other Book", isbn="9780000000703", reading_status="read")
    db.commit()
    for url in ("/browse?reading_status=paused", "/api/search?reading_status=paused"):
        html = admin_client.get(url).text
        assert "Parked Book" in html, url
        assert "Other Book" not in html, url
        select = _select(html, r'<select id="reading-status-filter".*?</select>')
        options = {v: (a, t) for v, a, t in _options(select)}
        assert "selected" in options["paused"][0], url
        assert options["paused"][1].endswith("(1)"), url
        assert "selected" not in options["read"][0], url
