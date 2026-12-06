"""A malformed stored Hardcover list reads as never checked everywhere (#273).

The series page already treated a non-NULL `hc_books` of the wrong shape as
never checked. The /series cards, Watch all and the item page now read it
through the same `series_completeness.parse_stored_books`, so a malformed list
shows no counts, no ✓ Complete and no "N in series (Hardcover)", and Watch all
never adds it. A NULL `hc_books` is a check from before 0.113.0 stored the
list: it keeps its counts and still qualifies.
"""

import json
import re

from app.services import series_completeness
from app.services.series_list import series_list
from tests.conftest import _insert_item

HX = {"HX-Request": "true"}
MALFORMED = '{"a": 1}'
VALID = json.dumps([
    {"hardcover_book_id": 1, "title": "Dune", "authors": "Frank Herbert",
     "series_position": 1},
    {"hardcover_book_id": 2, "title": "Dune Messiah", "authors": "Frank Herbert",
     "series_position": 2},
])
CHECKED_AT = "2026-12-01 10:00:00"


def _seed(db, dune_books=MALFORMED, foundation_books=None):
    _insert_item(db, title="Dune", isbn=None, series_name="Dune Saga")
    _insert_item(db, title="Foundation", isbn=None, series_name="Foundation")
    for name, books in (("Dune Saga", dune_books), ("Foundation", foundation_books)):
        db.execute(
            "INSERT INTO series_meta (name, hc_total, hc_missing, hc_checked_at, hc_books) "
            "VALUES (?, 2, 0, ?, ?)",
            (name, CHECKED_AT, books),
        )
    db.commit()


def _entry(db, name):
    return next(s for s in series_list(db) if s["name"] == name)


def _card_attrs(html, name):
    """The data-hc-* attributes of the card whose data-series-name is `name`."""
    start = html.index(f'data-series-name="{name}"')
    tag = html[start:html.index("data-watched=", start)]
    return {k: v for k, v in re.findall(r'data-(hc-[a-z-]+)="([^"]*)"', tag)}


def _watched(db):
    return sorted(r[0] for r in db.execute("SELECT series_name FROM release_watches").fetchall())


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]["message"]


class TestParseStoredBooks:
    def test_none_is_not_a_list(self):
        assert series_completeness.parse_stored_books(None) is None

    def test_an_empty_list_is_well_formed(self):
        assert series_completeness.parse_stored_books("[]") == []


class TestSeriesList:
    def test_a_malformed_list_reads_as_never_checked_and_null_keeps_its_counts(self, db):
        _seed(db)
        dune = _entry(db, "Dune Saga")
        assert (dune["hc_total"], dune["hc_missing"], dune["hc_checked_at"]) == (None, None, None)
        foundation = _entry(db, "Foundation")
        assert (foundation["hc_total"], foundation["hc_missing"],
                foundation["hc_checked_at"]) == (2, 0, CHECKED_AT)

    def test_a_valid_list_keeps_its_counts(self, db):
        _seed(db, dune_books=VALID)
        dune = _entry(db, "Dune Saga")
        assert (dune["hc_total"], dune["hc_missing"], dune["hc_checked_at"]) == (2, 0, CHECKED_AT)


class TestSeriesCards:
    def test_the_malformed_card_carries_no_hardcover_counts(self, viewer_client, db):
        """gemini-R3: the ✓ Complete badge is always rendered and shown by
        Alpine from these attributes, so the attributes are what to assert."""
        _seed(db)
        html = viewer_client.get("/series").text
        assert _card_attrs(html, "Dune Saga") == {
            "hc-total": "", "hc-missing": "", "hc-checked-at": ""}
        assert _card_attrs(html, "Foundation") == {
            "hc-total": "2", "hc-missing": "0", "hc-checked-at": CHECKED_AT}


class TestWatchAll:
    def _post(self, client):
        return client.post("/api/series/watch-all", headers=HX)

    def test_a_malformed_list_is_not_added(self, editor_client, db):
        _seed(db)
        resp = self._post(editor_client)
        assert resp.status_code == 200
        assert _toast(resp) == "Watching 1 more series"
        assert _watched(db) == ["Foundation"]

    def test_only_a_malformed_list_eligible_adds_nothing(self, editor_client, db):
        _insert_item(db, title="Dune", isbn=None, series_name="Dune Saga")
        db.execute(
            "INSERT INTO series_meta (name, hc_total, hc_missing, hc_checked_at, hc_books) "
            "VALUES ('Dune Saga', 2, 0, ?, ?)",
            (CHECKED_AT, MALFORMED),
        )
        db.commit()
        resp = self._post(editor_client)
        assert _toast(resp) == "No checked, complete series to add — run Check completeness first"
        assert _watched(db) == []

    def test_a_valid_list_is_added(self, editor_client, db):
        _seed(db, dune_books=VALID)
        resp = self._post(editor_client)
        assert _toast(resp) == "Watching 2 more series"
        assert _watched(db) == ["Dune Saga", "Foundation"]


class TestItemPage:
    def test_a_malformed_list_shows_no_hardcover_total(self, viewer_client, db):
        """gemini-R4: the item page's "N in series (Hardcover)" reads the same
        definition as the cards."""
        dune_id = _insert_item(db, title="Dune", isbn=None, series_name="Dune Saga")
        foundation_id = _insert_item(db, title="Foundation", isbn=None, series_name="Foundation")
        for name, books in (("Dune Saga", MALFORMED), ("Foundation", None)):
            db.execute(
                "INSERT INTO series_meta (name, hc_total, hc_missing, hc_checked_at, hc_books) "
                "VALUES (?, 2, 0, ?, ?)",
                (name, CHECKED_AT, books),
            )
        db.commit()
        assert 'data-testid="series-hc-total"' not in viewer_client.get(f"/item/{dune_id}").text
        assert 'data-testid="series-hc-total"' in viewer_client.get(f"/item/{foundation_id}").text
