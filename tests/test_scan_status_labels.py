"""The Scan card's default-status options: ordered [value, word] pairs
(`_status_label_sets`), their emission on the page root, and the funnel's
acceptance of the new defaults."""

import html
import json
import re
from unittest.mock import AsyncMock, patch

from app.config import READING_STATUSES, STATUS_MEDIA_TYPES
from app.routers.pages import _status_label_sets
from tests.test_reading_status_defaults import (
    _found_and_enqueue,
    _row_status,
)


def test_each_set_is_ordered_value_word_pairs():
    sets = _status_label_sets()
    assert set(sets) == {"auto", *STATUS_MEDIA_TYPES}
    for key, pairs in sets.items():
        assert [p[0] for p in pairs] == list(READING_STATUSES), key
        assert all(isinstance(p, list) and len(p) == 2 and p[1] for p in pairs), key
    assert dict(sets["dvd"])["dnf"] == "Stopped watching"
    assert dict(sets["auto"])["paused"] == "Paused"


def test_scan_page_emits_parsable_pairs_with_five_in_auto(admin_client):
    page = admin_client.get("/scan").text
    raw = re.search(r"data-status-labels='([^']*)'", page).group(1)
    sets = json.loads(html.unescape(raw))
    assert [p[0] for p in sets["auto"]] == list(READING_STATUSES)
    assert len(sets["auto"]) == 5


def test_scan_page_renders_one_option_per_status(admin_client):
    page = admin_client.get("/scan").text
    select = re.search(r'<select id="default-reading-status".*?</select>', page, re.S).group(0)
    values = re.findall(r'<option value="([^"]*)"', select)
    assert values == ["", *READING_STATUSES]
    assert 'x-text="statusWords.dnf"' in select


class TestScanDefaultStatus:
    ISBN = "9780441013593"

    def _scan(self, client, **extra):
        data = {"isbn": self.ISBN, "media_type": "book", "mode": "add", **extra}
        return client.post("/api/scan", data=data)

    def test_dnf_default_creates_the_item_as_dnf(self, admin_client, db):
        with _found_and_enqueue():
            resp = self._scan(admin_client, reading_status="dnf")
        assert 'data-scan-status="added"' in resp.text
        assert _row_status(db, self.ISBN) == "dnf"

    def test_paused_default_creates_the_item_as_paused(self, admin_client, db):
        with _found_and_enqueue():
            self._scan(admin_client, reading_status="paused")
        assert _row_status(db, self.ISBN) == "paused"

    def test_stored_done_is_refused_and_files_nothing(self, admin_client, db):
        lookup = AsyncMock(side_effect=AssertionError("lookup must not run"))
        with patch("app.routers.items_common._lookup_metadata", new=lookup):
            resp = self._scan(admin_client, reading_status="done")
        assert 'data-scan-status="error"' in resp.text
        assert db.execute("SELECT COUNT(*) FROM items WHERE isbn = ?",
                          (self.ISBN,)).fetchone()[0] == 0
