"""Tests for series completion tracking (routers/series.py, hardcover series query)."""
import sqlite3
from unittest.mock import AsyncMock, patch

import pytest

from app.database import MIGRATIONS, SCHEMA, _run_migrations
from app.routers.series import find_gaps
from tests.conftest import replay_entry, _insert_item


class TestFindGaps:
    def test_simple_gap(self):
        assert find_gaps([1, 2, 5]) == [3, 4]

    def test_no_gaps(self):
        assert find_gaps([1, 2, 3]) == []

    def test_fractional_positions_ignored(self):
        # Novella at 2.5 doesn't create or fill gaps
        assert find_gaps([1, 2.5, 3]) == [2]

    def test_none_and_garbage_ignored(self):
        assert find_gaps([None, "x", 1, 3]) == [2]

    def test_empty(self):
        assert find_gaps([]) == []
        assert find_gaps([None]) == []

    def test_missing_first_volume(self):
        assert find_gaps([2, 3]) == [1]


class TestSeriesPage:
    def _seed(self, db):
        _insert_item(db, title="Dune", isbn="9789000003013", series_name="Dune Saga", series_position=1)
        _insert_item(db, title="Dune Messiah", isbn="9789000003181", series_name="Dune Saga", series_position=2)
        _insert_item(db, title="God Emperor", isbn="9789000003259", series_name="Dune Saga", series_position=4)
        _insert_item(db, title="Hobbit", isbn="9789000003327", series_name="Middle Earth", series_position=1)
        _insert_item(db, title="No Series", isbn="9789000003495")
        db.execute("COMMIT")

    def test_groups_and_orders(self, admin_client, db):
        self._seed(db)
        html = admin_client.get("/series").text
        assert "Dune Saga" in html
        assert "Middle Earth" in html
        # The seriesless book does not get a series card of its own — it
        # lands in the Unassigned block instead.
        assert html.count('data-testid="series-card"') == 2
        assert html.index('data-testid="unassigned-card"') < html.index("No Series")
        # Largest series first
        assert html.index("Dune Saga") < html.index("Middle Earth")

    def test_members_sort_naturally(self, admin_client, db):
        # (title, position, label) as series_number.parse would store them
        rows = [
            ("M-three-ten", 3.1, "3.10"),
            ("M-forty-five", 45.0, None),
            ("M-null", None, None),
            ("M-forty-four-a", 44.0, "44a"),
            ("M-three-nine", 3.9, "3.9"),
            ("M-forty-four", 44.0, None),
            ("M-three-two", 3.2, "3.2"),
        ]
        for n, (title, pos, label) in enumerate(rows):
            _insert_item(db, title=title, isbn=f"97890000200{n:02d}",
                         series_name="Natural", series_position=pos,
                         series_label=label)
        db.execute("COMMIT")
        html = admin_client.get("/series").text
        order = ["M-three-two", "M-three-nine", "M-three-ten", "M-forty-four",
                 "M-forty-four-a", "M-forty-five", "M-null"]
        idx = [html.index(t) for t in order]
        assert idx == sorted(idx)

    def test_gap_callout(self, admin_client, db):
        self._seed(db)
        html = admin_client.get("/series").text
        assert "possibly missing" in html
        assert "#3" in html

    def test_wishlist_items_badged(self, admin_client, db):
        _insert_item(db, title="Want It", isbn="9789000003563", series_name="Solo", series_position=1,
                     owned=0, wishlisted=True)
        db.execute("COMMIT")
        html = admin_client.get("/series").text
        assert "Solo" in html
        assert "1 wishlisted" in html

    def test_check_button_only_with_token(self, admin_client, db):
        self._seed(db)
        assert "Check completeness" not in admin_client.get("/series").text
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")
        assert "Check completeness" in admin_client.get("/series").text


class TestUnassignedBlock:
    def test_unassigned_block_books_only(self, admin_client, db):
        _insert_item(db, title="Loose Book", isbn="9789000010011", media_type="book")
        _insert_item(db, title="Loose Comic", isbn="9789000010028", media_type="comic")
        _insert_item(db, title="Loose Manga", isbn="9789000010035", media_type="manga")
        _insert_item(db, title="Loose DVD", isbn="9789000010042", media_type="dvd")
        _insert_item(db, title="Loose CD", isbn="9789000010059", media_type="cd")
        _insert_item(db, title="Loose Game", isbn="9789000010066", media_type="video_game")
        db.execute("COMMIT")
        html = admin_client.get("/series").text
        assert 'data-testid="unassigned-card"' in html
        assert "3 books with no series" in html
        block_start = html.index('data-testid="unassigned-card"')
        after_block = html[block_start:]
        assert "Loose Book" in after_block
        assert "Loose Comic" in after_block
        assert "Loose Manga" in after_block
        assert "Loose DVD" not in html
        assert "Loose CD" not in html
        assert "Loose Game" not in html

    def test_item_with_series_not_in_unassigned(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000010103", series_name="Dune Saga", series_position=1)
        db.execute("COMMIT")
        html = admin_client.get("/series").text
        assert html.count('data-testid="series-card"') == 1
        assert 'data-testid="unassigned-card"' not in html

    def test_whitespace_series_name_counts_as_unassigned(self, admin_client, db):
        _insert_item(db, title="Blank Series Name", isbn="9789000010110", series_name="   ")
        db.execute("COMMIT")
        html = admin_client.get("/series").text
        assert 'data-testid="unassigned-card"' in html
        assert "Blank Series Name" in html
        assert html.count('data-testid="series-card"') == 0

    def test_unassigned_count_is_true_total_when_capped(self, admin_client, db):
        from app.routers.series import UNASSIGNED_STRIP_CAP

        n = UNASSIGNED_STRIP_CAP + 3
        for i in range(n):
            _insert_item(db, title=f"Cap Book {i:03d}", isbn=f"978090000{2000 + i}")
        db.execute("COMMIT")
        html = admin_client.get("/series").text
        assert f"{n} books with no series" in html
        block_start = html.index('data-testid="unassigned-card"')
        after_block = html[block_start:]
        assert after_block.count("?from=series") == UNASSIGNED_STRIP_CAP
        # The remainder rides in the count line, not as a trailing strip tile:
        # the tile sat past the strip's right edge at every viewport width
        # (live QA 2026-08-22), and this matches the gaps[:8] / "+N more"
        # idiom the design cited at series.html:59-63.
        assert f"showing {UNASSIGNED_STRIP_CAP}" in after_block
        assert 'data-testid="unassigned-more"' not in html

    def test_unassigned_count_omits_showing_when_not_capped(self, admin_client, db):
        """Below the cap the strip is the whole set, so the count line must not
        imply a remainder."""
        _insert_item(db, title="Lonely Book", isbn="9789000010608")
        db.execute("COMMIT")
        html = admin_client.get("/series").text
        assert "1 book with no series" in html
        assert "showing" not in html[html.index('data-testid="unassigned-card"'):]

    def test_series_header_counts_real_series_only(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000010202", series_name="Dune Saga", series_position=1)
        _insert_item(db, title="Hobbit", isbn="9789000010219", series_name="Middle Earth", series_position=1)
        _insert_item(db, title="No Series", isbn="9789000010226")
        db.execute("COMMIT")
        html = admin_client.get("/series").text
        assert 'Series <span class="text-shelf-muted text-lg font-normal">(2)</span>' in html

    def test_unassigned_block_renders_with_zero_series(self, admin_client, db):
        _insert_item(db, title="Only Loose Book", isbn="9789000010301")
        db.execute("COMMIT")
        html = admin_client.get("/series").text
        assert "No series yet" in html
        assert 'data-testid="unassigned-card"' in html
        assert 'data-testid="series-filter"' not in html

    def test_unassigned_block_has_no_series_controls(self, admin_client, db):
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        _insert_item(db, title="Only Loose Book", isbn="9789000010400")
        db.execute("COMMIT")
        html = admin_client.get("/series").text
        assert 'data-testid="unassigned-card"' in html
        for marker in (
            'data-testid="series-actions"',
            "rename-series",
            "remove-all",
            "toggle-complete",
            "edit-synopsis",
            "check-series",
            "fetch-synopsis",
            'x-data="seriesCard"',
        ):
            assert marker not in html
        assert '<option value="Unassigned">' not in html

    def test_real_series_named_unassigned_coexists(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000010509", series_name="Unassigned", series_position=1)
        _insert_item(db, title="Loose Book", isbn="9789000010516")
        db.execute("COMMIT")
        html = admin_client.get("/series").text
        assert html.count('data-testid="series-card"') == 1
        assert html.count('data-testid="unassigned-card"') == 1
        assert html.count('<option value="Unassigned">') == 1


class TestSeriesCheck:
    def _seed(self, db):
        _insert_item(db, title="Dune", isbn="9789000003013", series_name="Dune Saga",
                     series_position=1, hardcover_book_id=101)
        _insert_item(db, title="Dune Messiah", isbn="9789000003181", series_name="Dune Saga",
                     series_position=2, owned=0, wishlisted=True)  # matched by title, wishlisted
        _insert_item(db, title="Children of Dune", isbn="9789000003198", series_name="Dune Saga",
                     series_position=3, owned=0, hardcover_book_id=103)  # matched by id, neither
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")

    def _hc_books(self):
        return [
            {"hardcover_book_id": 101, "title": "Dune", "authors": "Frank Herbert",
             "cover_url": None, "year": 1965, "series_position": 1},
            {"hardcover_book_id": 102, "title": "DUNE MESSIAH", "authors": "Frank Herbert",
             "cover_url": None, "year": 1969, "series_position": 2},
            {"hardcover_book_id": 103, "title": "Children of Dune", "authors": "Frank Herbert",
             "cover_url": None, "year": 1976, "series_position": 3},
            {"hardcover_book_id": 104, "title": "God Emperor of Dune", "authors": "Frank Herbert",
             "cover_url": None, "year": 1981, "series_position": 4},
        ]

    def test_classification(self, admin_client, db):
        self._seed(db)
        with patch("app.services.hardcover.get_series_books",
                   new=AsyncMock(return_value=self._hc_books())):
            data = admin_client.get("/api/series/check", params={"name": "Dune Saga"}).json()
        assert data["ok"] is True
        assert data["total"] == 4
        assert data["missing"] == 2
        by_id = {b["hardcover_book_id"]: b["status"] for b in data["books"]}
        assert by_id[101] == "owned"        # matched by hardcover_book_id
        assert by_id[102] == "wishlist"     # matched case-insensitively by title
        assert by_id[103] == "missing"      # matched by hardcover_book_id, but neither owned nor wishlisted
        assert by_id[104] == "missing"      # no local match at all

    def test_position_fallback_when_title_differs(self, admin_client, db):
        """#166: a volume catalogued under a different-language or edition
        title (no hardcover_book_id, no title match) still matches at its
        shelved series_position instead of reading as missing."""
        _insert_item(db, title="Il settimo volume", isbn="9789000007771",
                     series_name="Dune Saga", series_position=7)
        _insert_item(db, title="Il dodicesimo volume", isbn="9789000007788",
                     series_name="Dune Saga", series_position=12)
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")
        books = [
            {"hardcover_book_id": 501, "title": "Volume Seven", "authors": "A",
             "cover_url": None, "year": 2000, "series_position": 7},
            {"hardcover_book_id": 502, "title": "Volume Eight", "authors": "A",
             "cover_url": None, "year": 2001, "series_position": 8},
            {"hardcover_book_id": 503, "title": "Volume Twelve", "authors": "A",
             "cover_url": None, "year": 2002, "series_position": 12},
        ]
        with patch("app.services.hardcover.get_series_books",
                   new=AsyncMock(return_value=books)):
            data = admin_client.get("/api/series/check", params={"name": "Dune Saga"}).json()
        by_id = {b["hardcover_book_id"]: b["status"] for b in data["books"]}
        assert by_id == {501: "owned", 502: "missing", 503: "owned"}
        assert data["missing"] == 1

    def test_position_fallback_wishlisted_row(self, admin_client, db):
        """A wishlisted local row at the position reports 'wishlist',
        not 'missing'."""
        _insert_item(db, title="Il terzo volume", isbn="9789000007795",
                     series_name="Dune Saga", series_position=3,
                     owned=0, wishlisted=True)
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")
        books = [
            {"hardcover_book_id": 501, "title": "Volume Three", "authors": "A",
             "cover_url": None, "year": 2000, "series_position": 3},
        ]
        with patch("app.services.hardcover.get_series_books",
                   new=AsyncMock(return_value=books)):
            data = admin_client.get("/api/series/check", params={"name": "Dune Saga"}).json()
        assert data["books"][0]["status"] == "wishlist"

    def test_position_fallback_skips_claimed_rows(self, admin_client, db):
        """A local row already matched by id/title cannot also fill a
        position for a different Hardcover book."""
        _insert_item(db, title="Dune", isbn="9789000003013",
                     series_name="Dune Saga", series_position=2,
                     hardcover_book_id=101)
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")
        books = [
            {"hardcover_book_id": 101, "title": "Dune", "authors": "Frank Herbert",
             "cover_url": None, "year": 1965, "series_position": 1},
            {"hardcover_book_id": 102, "title": "Dune Messiah", "authors": "Frank Herbert",
             "cover_url": None, "year": 1969, "series_position": 2},
        ]
        with patch("app.services.hardcover.get_series_books",
                   new=AsyncMock(return_value=books)):
            data = admin_client.get("/api/series/check", params={"name": "Dune Saga"}).json()
        by_id = {b["hardcover_book_id"]: b["status"] for b in data["books"]}
        assert by_id == {101: "owned", 102: "missing"}

    def _run_check(self, admin_client, db, books):
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")
        with patch("app.services.hardcover.get_series_books",
                   new=AsyncMock(return_value=books)):
            return admin_client.get("/api/series/check", params={"name": "Dune Saga"}).json()

    @staticmethod
    def _book(hc_id, title, pos):
        return {"hardcover_book_id": hc_id, "title": title, "authors": "A",
                "cover_url": None, "year": 2000, "series_position": pos}

    def test_typographic_apostrophe_matches_by_title(self, admin_client, db):
        """`Ender’s Game` (curly) is Hardcover's `Ender's Game` (straight)."""
        _insert_item(db, title="Ender’s Game", isbn="9780000000101", series_name="Dune Saga")
        data = self._run_check(admin_client, db, [self._book(601, "Ender's Game", 1)])
        assert data["books"][0]["status"] == "owned"

    def test_title_match_claims_its_row_whatever_the_listing_order(self, admin_client, db):
        """A row shelved at #2 whose title is Hardcover's #1 is book 1, even
        when Hardcover lists #2 first — the position fallback may not take it."""
        _insert_item(db, title="Dune", isbn="9780000000118",
                     series_name="Dune Saga", series_position=2)
        data = self._run_check(admin_client, db, [self._book(702, "Dune Messiah", 2),
                                              self._book(701, "Dune", 1)])
        by_id = {b["hardcover_book_id"]: b["status"] for b in data["books"]}
        assert by_id == {701: "owned", 702: "missing"}

    def test_owned_omnibus_fills_a_position_an_unowned_edition_matched(self, admin_client, db):
        """An owned omnibus at #1 beside an unowned single edition titled as
        book 1: the position reads owned, as #200's owned-wins rule says."""
        _insert_item(db, title="The Complete Saga", isbn="9780000000125",
                     series_name="Dune Saga", series_position=1)
        _insert_item(db, title="Dune", isbn="9780000000132",
                     series_name="Dune Saga", series_position=1, owned=0)
        data = self._run_check(admin_client, db, [self._book(801, "Dune", 1)])
        assert data["books"][0]["status"] == "owned"

    def test_owned_omnibus_beats_a_wishlisted_edition_at_its_position(self, admin_client, db):
        _insert_item(db, title="The Complete Saga", isbn="9780000000163",
                     series_name="Dune Saga", series_position=1)
        _insert_item(db, title="Dune", isbn="9780000000170", series_name="Dune Saga",
                     series_position=1, owned=0, wishlisted=True)
        data = self._run_check(admin_client, db, [self._book(1001, "Dune", 1)])
        assert data["books"][0]["status"] == "owned"

    def test_wishlisted_count_is_reported(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9780000000149", series_name="Dune Saga",
                     series_position=1, owned=0, wishlisted=True)
        _insert_item(db, title="Dune Messiah", isbn="9780000000156",
                     series_name="Dune Saga", series_position=2)
        data = self._run_check(admin_client, db, [self._book(901, "Dune", 1),
                                              self._book(902, "Dune Messiah", 2)])
        assert (data["missing"], data["wishlisted"]) == (0, 1)

    def test_no_token(self, admin_client):
        data = admin_client.get("/api/series/check", params={"name": "X"}).json()
        assert data["ok"] is False
        assert "not configured" in data["message"]

    def test_lookup_failure(self, admin_client, db):
        self._seed(db)
        with patch("app.services.hardcover.get_series_books", new=AsyncMock(return_value=None)):
            data = admin_client.get("/api/series/check", params={"name": "Dune Saga"}).json()
        assert data["ok"] is False

    def test_name_required(self, admin_client, db):
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")
        assert admin_client.get("/api/series/check").json()["ok"] is False

    # --- buy links on missing rows -------------------------------------

    def _set_settings(self, db, **kv):
        for k, v in kv.items():
            db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))
        db.execute("COMMIT")

    def _check(self, client):
        with patch("app.services.hardcover.get_series_books",
                   new=AsyncMock(return_value=self._hc_books())):
            return client.get("/api/series/check", params={"name": "Dune Saga"}).json()

    def test_amazon_tag_links_on_missing_rows(self, admin_client, db):
        self._seed(db)
        self._set_settings(db, buy_links_amazon_tag="shelf-20")
        data = self._check(admin_client)
        missing = [b for b in data["books"] if b["status"] == "missing"]
        assert len(missing) == 2
        for b in missing:
            assert len(b["buy_links"]) == 1
            assert b["buy_links"][0]["store"] == "amazon"
            assert "tag=shelf-20" in b["buy_links"][0]["url"]
        assert data["buy_links_disclosure"] == {"bookshop": False, "tagged": True, "openlibrary": False}

    def test_non_missing_rows_have_no_buy_links_key(self, admin_client, db):
        self._seed(db)
        self._set_settings(db, buy_links_amazon_tag="shelf-20")
        data = self._check(admin_client)
        for b in data["books"]:
            assert ("buy_links" in b) == (b["status"] == "missing")

    def test_flag_off_empty_links_and_null_disclosure(self, admin_client, db):
        from tests.test_features_gate import off
        self._seed(db)
        self._set_settings(db, buy_links_amazon_tag="shelf-20")
        off("buy_links")
        data = self._check(admin_client)
        assert [b["buy_links"] for b in data["books"] if b["status"] == "missing"] == [[], []]
        assert data["buy_links_disclosure"] is None

    def test_no_tag_empty_links(self, admin_client, db):
        self._seed(db)
        data = self._check(admin_client)
        assert [b["buy_links"] for b in data["books"] if b["status"] == "missing"] == [[], []]
        assert data["buy_links_disclosure"] is None

    def test_bookshop_id_untagged_search_link_and_disclosure(self, admin_client, db):
        self._seed(db)
        self._set_settings(db, buy_links_bookshop_id="513")
        data = self._check(admin_client)
        for b in data["books"]:
            if b["status"] == "missing":
                assert [l["store"] for l in b["buy_links"]] == ["bookshop"]
                assert "/search?keywords=" in b["buy_links"][0]["url"]
                assert "513" not in b["buy_links"][0]["url"]
        assert data["buy_links_disclosure"] == {"bookshop": True, "tagged": True, "openlibrary": False}

    def test_viewer_gets_same_payload(self, admin_client, viewer_client, db):
        self._seed(db)
        self._set_settings(db, buy_links_amazon_tag="shelf-20", buy_links_bookshop_id="513")
        assert self._check(viewer_client) == self._check(admin_client)


class TestSeriesCheckPersistence:
    """A successful /api/series/check call persists hc_total/hc_missing/
    hc_checked_at to series_meta (T7) — everything else about check_series's
    behavior lives in TestSeriesCheck above."""

    def _seed(self, db):
        _insert_item(db, title="Dune", isbn="9789000009015", series_name="Dune Saga",
                     series_position=1, hardcover_book_id=101)
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")

    def _hc_books(self):
        return [
            {"hardcover_book_id": 101, "title": "Dune", "authors": "Frank Herbert",
             "cover_url": None, "year": 1965, "series_position": 1},
            {"hardcover_book_id": 102, "title": "Dune Messiah", "authors": "Frank Herbert",
             "cover_url": None, "year": 1969, "series_position": 2},
        ]

    def _meta(self, db, name="Dune Saga"):
        return db.execute(
            "SELECT description, source, complete, hc_total, hc_missing, hc_checked_at "
            "FROM series_meta WHERE name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()

    def test_success_persists_hc_fields(self, admin_client, db):
        self._seed(db)
        with patch("app.services.hardcover.get_series_books",
                   new=AsyncMock(return_value=self._hc_books())):
            data = admin_client.get("/api/series/check", params={"name": "Dune Saga"}).json()
        assert data["ok"] is True

        row = self._meta(db)
        assert row is not None
        assert row["hc_total"] == 2
        assert row["hc_missing"] == 1
        assert row["hc_checked_at"] is not None

    def test_no_token_writes_nothing(self, admin_client, db):
        data = admin_client.get("/api/series/check", params={"name": "Dune Saga"}).json()
        assert data["ok"] is False
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 0

    def test_lookup_failure_writes_nothing(self, admin_client, db):
        self._seed(db)
        with patch("app.services.hardcover.get_series_books", new=AsyncMock(return_value=None)):
            data = admin_client.get("/api/series/check", params={"name": "Dune Saga"}).json()
        assert data["ok"] is False
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 0

    def test_series_with_no_local_items_writes_nothing(self, admin_client, db):
        """check is a viewer-role GET, so it must not let any Hardcover-known
        name create a series_meta row for a series this library doesn't hold."""
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")

        with patch("app.services.hardcover.get_series_books",
                   new=AsyncMock(return_value=self._hc_books())):
            data = admin_client.get("/api/series/check", params={"name": "Not Mine"}).json()
        assert data["ok"] is True
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 0

    def test_check_does_not_disturb_existing_description(self, admin_client, db):
        self._seed(db)
        admin_client.post("/api/series/Dune%20Saga/description",
                          data={"description": "A desert planet saga."})
        with patch("app.services.hardcover.get_series_books",
                   new=AsyncMock(return_value=self._hc_books())):
            admin_client.get("/api/series/check", params={"name": "Dune Saga"})

        row = self._meta(db)
        assert row["description"] == "A desert planet saga."
        assert row["source"] == "manual"
        assert row["hc_total"] == 2
        assert row["hc_missing"] == 1

    def test_setting_description_does_not_disturb_stored_hc_fields(self, admin_client, db):
        self._seed(db)
        with patch("app.services.hardcover.get_series_books",
                   new=AsyncMock(return_value=self._hc_books())):
            admin_client.get("/api/series/check", params={"name": "Dune Saga"})
        admin_client.post("/api/series/Dune%20Saga/description",
                          data={"description": "A desert planet saga."})

        row = self._meta(db)
        assert row["description"] == "A desert planet saga."
        assert row["hc_total"] == 2
        assert row["hc_missing"] == 1


class TestSeriesComplete:
    """POST /api/series/{name:path}/complete — manual completeness override
    (T7). Form contract: complete=1 sets the flag, complete=0 clears it back
    to NULL (auto)."""

    def _complete(self, client, name, value):
        from urllib.parse import quote
        return client.post(f"/api/series/{quote(name)}/complete",
                           data={"complete": value})

    def _row(self, db, name="Dune Saga"):
        return db.execute(
            "SELECT description, source, complete, hc_total, hc_missing "
            "FROM series_meta WHERE name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()

    def test_sets_and_clears_flag(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000009107", series_name="Dune Saga")
        db.execute("COMMIT")

        resp = self._complete(admin_client, "Dune Saga", "1")
        data = resp.json()
        assert data["ok"] is True
        assert data["complete"] is True
        assert self._row(db)["complete"] == 1

        resp = self._complete(admin_client, "Dune Saga", "0")
        data = resp.json()
        assert data["ok"] is True
        assert data["complete"] is False
        assert self._row(db)["complete"] is None

    def test_does_not_touch_description_or_hc_fields(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9780900000911", series_name="Dune Saga")
        db.execute(
            "INSERT INTO series_meta (name, description, source, hc_total, hc_missing, "
            "hc_checked_at, updated_at) VALUES (?, ?, 'manual', 2, 1, datetime('now'), "
            "datetime('now'))",
            ("Dune Saga", "A desert planet saga."),
        )
        db.execute("COMMIT")

        assert self._complete(admin_client, "Dune Saga", "1").json()["ok"] is True

        row = self._row(db)
        assert row["complete"] == 1
        assert row["description"] == "A desert planet saga."
        assert row["source"] == "manual"
        assert row["hc_total"] == 2
        assert row["hc_missing"] == 1

    def test_unknown_series_rejected(self, admin_client, db):
        data = self._complete(admin_client, "Nothing Here", "1").json()
        assert data["ok"] is False
        assert data["message"] == "Series not found"
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 0

    def test_invalid_value_rejected(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000009121", series_name="Dune Saga")
        db.execute("COMMIT")

        data = self._complete(admin_client, "Dune Saga", "yes").json()
        assert data["ok"] is False
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 0

    def test_viewer_forbidden(self, viewer_client, db):
        _insert_item(db, title="Dune", isbn="9789000009138", series_name="Dune Saga")
        db.execute("COMMIT")

        resp = self._complete(viewer_client, "Dune Saga", "1")
        assert resp.status_code in (401, 403)
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 0


class TestSeriesPageMetaContext:
    """/series page context carries complete/hc_* alongside description
    (T7) — same casefold-matching join, extended to the new columns."""

    def test_context_carries_new_fields_for_decorated_series(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000009206", series_name="Dune Saga",
                     series_position=1)
        _insert_item(db, title="Hobbit", isbn="9789000009213", series_name="Middle Earth",
                     series_position=1)
        db.execute(
            "INSERT INTO series_meta (name, complete, hc_total, hc_missing, hc_checked_at) "
            "VALUES ('Dune Saga', 1, 3, 0, '2026-08-01 00:00:00')"
        )
        db.execute("COMMIT")

        from app.main import app
        original = app.state.templates.TemplateResponse
        captured = {}

        def capture(request, name, context=None, *a, **kw):
            if name == "series.html":
                captured["context"] = context
            return original(request, name, context, *a, **kw)

        with patch.object(app.state.templates, "TemplateResponse", side_effect=capture):
            admin_client.get("/series")

        by_name = {s["name"]: s for s in captured["context"]["series_list"]}
        dune = by_name["Dune Saga"]
        assert dune["complete"] == 1
        assert dune["hc_total"] == 3
        assert dune["hc_missing"] == 0
        assert dune["hc_checked_at"] == "2026-08-01 00:00:00"

        middle_earth = by_name["Middle Earth"]
        assert middle_earth["complete"] is None
        assert middle_earth["hc_total"] is None
        assert middle_earth["hc_missing"] is None
        assert middle_earth["hc_checked_at"] is None


class TestSeriesPageCompletenessRendering:
    """/series renders the completeness data the card component reads (T9).

    The badge itself is drawn client-side from these data-* attributes, so the
    server's contract is the attributes plus the filter chips.
    """

    def test_card_carries_completeness_data_attributes(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000009305", series_name="Dune Saga")
        _insert_item(db, title="Hobbit", isbn="9789000009312", series_name="Middle Earth")
        db.execute(
            "INSERT INTO series_meta (name, complete, hc_total, hc_missing, hc_checked_at) "
            "VALUES ('Dune Saga', 1, 3, 0, '2026-08-01 00:00:00')"
        )
        db.execute("COMMIT")

        html = admin_client.get("/series").text

        assert 'data-complete="1"' in html
        assert 'data-hc-total="3"' in html
        assert 'data-hc-missing="0"' in html
        assert 'data-hc-checked-at="2026-08-01 00:00:00"' in html
        # The undecorated series renders empty attributes, not "None" — the
        # component treats '' as unknown and 0 as a real count.
        assert 'data-hc-missing="None"' not in html
        assert 'data-complete="None"' not in html
        assert html.count('data-complete=""') == 1

    def test_filter_chips_render_with_series(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000009329", series_name="Dune Saga")
        db.execute("COMMIT")

        html = admin_client.get("/series").text
        assert 'data-testid="series-filter"' in html
        assert 'data-testid="filter-complete"' in html
        assert 'data-testid="filter-incomplete"' in html
        assert 'data-testid="toggle-complete"' in html

    def test_no_filter_chips_without_series(self, admin_client):
        html = admin_client.get("/series").text
        assert 'data-testid="series-filter"' not in html


class TestSeriesMetaMigrations:
    """Migrations 16-19 add series_meta.complete/hc_total/hc_missing/
    hc_checked_at (app/database.py MIGRATIONS). Mirrors
    TestManualValueMigration in tests/test_items.py for migration 15."""

    NEW_COLUMNS = {"complete", "hc_total", "hc_missing", "hc_checked_at"}

    def test_upgrade_without_series_meta_table_does_not_crash(self, tmp_path):
        """The second crash-loop on the same path (#24, unreported upstream).

        series_meta is created by MIGRATION_TABLES, which runs *after* the
        migration loop. A pre-0.5.0 database whose schema_version stops at 15
        therefore reaches migrations 16-19 before the table exists at all, and
        crashed with "no such table: series_meta" — the same wedge as the
        reported bug, with a different message that PR #25's duplicate-column
        check did not match.

        Recording the versions here is correct rather than a concession: G1
        requires every MIGRATION_TABLES CREATE to bake in the columns its
        ALTERs add, so the table created after the loop already has them.
        """
        db_path = tmp_path / "no_series_meta.db"
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)  # SCHEMA only — no series_meta anywhere
        for version, description, sql in MIGRATIONS:
            if version > 15:
                continue
            try:
                conn.execute(sql)
            except sqlite3.OperationalError:
                pass
            conn.execute(
                "INSERT INTO schema_version (version, description) VALUES (?, ?)",
                (version, description),
            )
        conn.commit()

        tables = {
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "series_meta" not in tables

        _run_migrations(conn)
        conn.commit()

        applied = {r["version"] for r in conn.execute("SELECT version FROM schema_version").fetchall()}
        assert {16, 17, 18, 19} <= applied
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(series_meta)").fetchall()}
        assert self.NEW_COLUMNS <= cols
        conn.close()

    def test_fresh_db_has_columns_and_version_rows(self, db):
        # The autouse _isolated_db fixture already ran init_db() on a brand
        # new database before this test — verify migrations 16-19 landed.
        cols = {r["name"] for r in db.execute("PRAGMA table_info(series_meta)").fetchall()}
        assert self.NEW_COLUMNS <= cols
        applied = {r["version"] for r in db.execute("SELECT version FROM schema_version").fetchall()}
        assert {16, 17, 18, 19} <= applied

    def test_migrations_apply_to_legacy_db_missing_columns(self, tmp_path):
        """Simulate a pre-T7 database: series_meta already exists in its old
        4-column shape (name/description/source/updated_at — predating
        complete/hc_*), migrations 1-15 applied.

        series_meta's CREATE TABLE lives in MIGRATION_TABLES, not SCHEMA (a
        different situation from items, whose table SCHEMA already contains).
        On a truly fresh boot, MIGRATIONS' ALTERs for 16-19 run *before*
        MIGRATION_TABLES creates series_meta, so those ALTERs are silently
        swallowed there — which is why the new columns are also baked
        straight into MIGRATION_TABLES' CREATE TABLE (mirroring the existing
        users.token_version precedent for migration 13). This test instead
        exercises the upgrade path: an already-existing series_meta table
        (as a real pre-T7 install would have on disk) picking up 16-19 via
        their ALTERs once schema_version already has rows.
        """
        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        conn.execute(
            "CREATE TABLE series_meta ("
            "name TEXT PRIMARY KEY COLLATE NOCASE, description TEXT, "
            "source TEXT, updated_at TEXT)"
        )
        for version, description, sql in MIGRATIONS:
            if version in (16, 17, 18, 19):
                continue
            try:
                replay_entry(conn, sql)
            except sqlite3.OperationalError:
                pass
            conn.execute(
                "INSERT INTO schema_version (version, description) VALUES (?, ?)",
                (version, description),
            )
        conn.commit()

        cols_before = {r["name"] for r in conn.execute("PRAGMA table_info(series_meta)").fetchall()}
        assert not (self.NEW_COLUMNS & cols_before)

        _run_migrations(conn)
        conn.commit()

        cols_after = {r["name"] for r in conn.execute("PRAGMA table_info(series_meta)").fetchall()}
        assert self.NEW_COLUMNS <= cols_after
        applied = {r["version"] for r in conn.execute("SELECT version FROM schema_version").fetchall()}
        assert {16, 17, 18, 19} <= applied
        conn.close()


class TestSeriesDescription:
    def _set_description(self, client, name, description):
        from urllib.parse import quote
        # quote() defaults to safe='/', so a literal slash in the series
        # name survives into the URL path (exercising {name:path}) while
        # spaces and other reserved characters still get encoded.
        return client.post(f"/api/series/{quote(name)}/description",
                           data={"description": description})

    def test_description_in_page_context(self, admin_client, db):
        # Template rendering of the description is a separate (not-yet-done)
        # piece of work, so assert on the context passed to series.html
        # rather than on rendered HTML text.
        _insert_item(db, title="Dune", isbn="9789000005017", series_name="Dune Saga", series_position=1)
        _insert_item(db, title="Hobbit", isbn="9780900000508", series_name="Middle Earth", series_position=1)
        db.execute("COMMIT")
        resp = self._set_description(admin_client, "Dune Saga", "A desert planet saga.")
        assert resp.json()["ok"] is True

        from app.main import app
        original = app.state.templates.TemplateResponse
        captured = {}

        def capture(request, name, context=None, *a, **kw):
            if name == "series.html":
                captured["context"] = context
            return original(request, name, context, *a, **kw)

        with patch.object(app.state.templates, "TemplateResponse", side_effect=capture):
            admin_client.get("/series")

        by_name = {s["name"]: s for s in captured["context"]["series_list"]}
        assert by_name["Dune Saga"]["description"] == "A desert planet saga."
        assert by_name["Middle Earth"]["description"] is None

    def test_upsert_overwrites_and_keeps_source(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000005024", series_name="Dune Saga")
        db.execute("COMMIT")
        self._set_description(admin_client, "Dune Saga", "First version")
        resp = self._set_description(admin_client, "Dune Saga", "Second version")
        assert resp.json()["ok"] is True
        row = db.execute(
            "SELECT description, source FROM series_meta WHERE name = 'Dune Saga'"
        ).fetchone()
        assert row["description"] == "Second version"
        assert row["source"] == "manual"
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 1

    def test_nocase_name_matching(self, admin_client, db):
        resp = self._set_description(admin_client, "the expanse", "Belters and beratnas.")
        assert resp.json()["ok"] is True
        row = db.execute(
            "SELECT description FROM series_meta WHERE name = 'The Expanse'"
        ).fetchone()
        assert row is not None
        assert row["description"] == "Belters and beratnas."

    def test_viewer_forbidden(self, viewer_client, db):
        resp = self._set_description(viewer_client, "Dune Saga", "nope")
        assert resp.status_code in (401, 403)
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 0

    def test_name_with_slash_and_spaces_round_trips(self, admin_client, db):
        name = "Foo / Bar"
        resp = self._set_description(admin_client, name, "Crossover series.")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["name"] == name
        row = db.execute(
            "SELECT description FROM series_meta WHERE name = ?", (name,)
        ).fetchone()
        assert row is not None
        assert row["description"] == "Crossover series."

    def test_empty_description_deletes_row(self, admin_client, db):
        self._set_description(admin_client, "Dune Saga", "Something")
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 1
        resp = self._set_description(admin_client, "Dune Saga", "   ")
        assert resp.json()["ok"] is True
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 0

    def test_empty_description_keeps_row_carrying_completeness(self, admin_client, db):
        """Clearing a synopsis must not take the #15 columns down with it —
        before those existed the handler simply deleted the whole row."""
        self._set_description(admin_client, "Dune Saga", "Something")
        db.execute(
            "UPDATE series_meta SET complete = 1 WHERE name = 'Dune Saga' COLLATE NOCASE"
        )
        db.execute("COMMIT")

        assert self._set_description(admin_client, "Dune Saga", "").json()["ok"] is True

        row = db.execute(
            "SELECT description, source, complete FROM series_meta "
            "WHERE name = 'Dune Saga' COLLATE NOCASE"
        ).fetchone()
        assert row is not None
        assert row["description"] is None
        assert row["source"] is None
        assert row["complete"] == 1

    def test_empty_description_keeps_row_carrying_stored_check(self, admin_client, db):
        self._set_description(admin_client, "Dune Saga", "Something")
        db.execute(
            "UPDATE series_meta SET hc_total = 5, hc_missing = 2, "
            "hc_checked_at = '2026-08-05 10:00:00' WHERE name = 'Dune Saga' COLLATE NOCASE"
        )
        db.execute("COMMIT")

        assert self._set_description(admin_client, "Dune Saga", "").json()["ok"] is True

        row = db.execute(
            "SELECT description, hc_total, hc_missing, hc_checked_at FROM series_meta "
            "WHERE name = 'Dune Saga' COLLATE NOCASE"
        ).fetchone()
        assert row is not None
        assert row["description"] is None
        assert row["hc_total"] == 5
        assert row["hc_missing"] == 2
        assert row["hc_checked_at"] == "2026-08-05 10:00:00"

    def test_clearing_the_last_field_still_deletes_the_row(self, admin_client, db):
        """Marked complete, then unmarked, then synopsis cleared — nothing is
        left, so the row goes."""
        _insert_item(db, title="Dune", isbn="9789000005215", series_name="Dune Saga")
        db.execute("COMMIT")
        self._set_description(admin_client, "Dune Saga", "Something")
        admin_client.post("/api/series/Dune%20Saga/complete", data={"complete": "1"})
        admin_client.post("/api/series/Dune%20Saga/complete", data={"complete": "0"})

        assert self._set_description(admin_client, "Dune Saga", "").json()["ok"] is True
        assert db.execute(
            "SELECT COUNT(*) as c FROM series_meta WHERE name = 'Dune Saga' COLLATE NOCASE"
        ).fetchone()["c"] == 0


class TestSeriesRename:
    """POST /api/series/{name:path}/rename — moves every item in a series to
    another name; renaming onto an existing series merges the two."""

    def _rename(self, client, name, new_name):
        from urllib.parse import quote
        # safe='/' (quote's default) keeps a literal slash in the path so
        # {name:path} is exercised, matching the description tests.
        return client.post(f"/api/series/{quote(name)}/rename",
                           data={"new_name": new_name})

    def _seed_meta(self, db, name, description, source="manual"):
        db.execute(
            "INSERT INTO series_meta (name, description, source, updated_at) "
            "VALUES (?, ?, ?, datetime('now'))",
            (name, description, source),
        )
        db.execute("COMMIT")

    def _names(self, db):
        return sorted(
            (r["title"], r["series_name"])
            for r in db.execute("SELECT title, series_name FROM items").fetchall()
        )

    def _meta(self, db, name):
        return db.execute(
            "SELECT description, source FROM series_meta WHERE name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()

    def test_moves_every_item_and_only_that_series(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000007011", series_name="Dune Saga")
        # Differently-cased rows belong to the same series (NOCASE) and move too.
        _insert_item(db, title="Dune Messiah", isbn="9789000007028", series_name="dune saga")
        # A similarly-named series is a different series and must not move.
        _insert_item(db, title="Sandworms", isbn="9789000007035", series_name="Dune Saga Extras")
        _insert_item(db, title="Loner", isbn="9789000007042")
        db.execute("COMMIT")

        data = self._rename(admin_client, "Dune Saga", "Dune Chronicles").json()
        assert data["ok"] is True
        assert data["name"] == "Dune Chronicles"
        assert data["merged"] is False
        assert data["count"] == 2

        assert self._names(db) == [
            ("Dune", "Dune Chronicles"),
            ("Dune Messiah", "Dune Chronicles"),
            ("Loner", None),
            ("Sandworms", "Dune Saga Extras"),
        ]

    def test_carries_the_series_meta_row(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000007059", series_name="Dune Saga")
        self._seed_meta(db, "Dune Saga", "A desert planet saga.", source="hardcover")

        assert self._rename(admin_client, "Dune Saga", "Dune Chronicles").json()["ok"] is True

        assert self._meta(db, "Dune Saga") is None
        moved = self._meta(db, "Dune Chronicles")
        assert moved["description"] == "A desert planet saga."
        assert moved["source"] == "hardcover"

    def test_merge_keeps_destination_description(self, admin_client, db):
        _insert_item(db, title="Hyperion", isbn="9780900000706", series_name="Hyperion Cantos")
        _insert_item(db, title="Endymion", isbn="9789000007073", series_name="Cantos Dupe")
        self._seed_meta(db, "Hyperion Cantos", "The good synopsis.")
        self._seed_meta(db, "Cantos Dupe", "The stale synopsis.")

        data = self._rename(admin_client, "Cantos Dupe", "Hyperion Cantos").json()
        assert data["ok"] is True
        assert data["merged"] is True
        assert data["count"] == 1

        assert self._names(db) == [
            ("Endymion", "Hyperion Cantos"),
            ("Hyperion", "Hyperion Cantos"),
        ]
        assert self._meta(db, "Cantos Dupe") is None
        assert self._meta(db, "Hyperion Cantos")["description"] == "The good synopsis."

    def test_merge_moves_description_when_destination_has_none(self, admin_client, db):
        _insert_item(db, title="Hyperion", isbn="9789000007080", series_name="Hyperion Cantos")
        _insert_item(db, title="Endymion", isbn="9789000007097", series_name="Cantos Dupe")
        self._seed_meta(db, "Cantos Dupe", "The only synopsis.", source="hardcover")

        assert self._rename(admin_client, "Cantos Dupe", "Hyperion Cantos").json()["merged"] is True

        assert self._meta(db, "Cantos Dupe") is None
        moved = self._meta(db, "Hyperion Cantos")
        assert moved["description"] == "The only synopsis."
        assert moved["source"] == "hardcover"

    def _seed_completeness(self, db, name, complete=None, hc_total=None,
                           hc_missing=None, hc_checked_at=None):
        """Seed (or decorate) a series_meta row with the #15 columns."""
        db.execute(
            "INSERT INTO series_meta (name, complete, hc_total, hc_missing, hc_checked_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(household_id, name) DO UPDATE SET "
            "complete = excluded.complete, hc_total = excluded.hc_total, "
            "hc_missing = excluded.hc_missing, hc_checked_at = excluded.hc_checked_at",
            (name, complete, hc_total, hc_missing, hc_checked_at),
        )
        db.execute("COMMIT")

    def _completeness(self, db, name):
        return db.execute(
            "SELECT complete, hc_total, hc_missing, hc_checked_at "
            "FROM series_meta WHERE name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()

    def test_plain_rename_carries_completeness_and_check(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000008018", series_name="Dune Saga")
        self._seed_completeness(db, "Dune Saga", complete=1, hc_total=6,
                                hc_missing=2, hc_checked_at="2026-08-01 10:00:00")

        assert self._rename(admin_client, "Dune Saga", "Dune Chronicles").json()["ok"] is True

        assert self._completeness(db, "Dune Saga") is None
        moved = self._completeness(db, "Dune Chronicles")
        assert moved["complete"] == 1
        assert moved["hc_total"] == 6
        assert moved["hc_missing"] == 2
        # The original check date survives — a carried result must not claim
        # to have been checked at rename time.
        assert moved["hc_checked_at"] == "2026-08-01 10:00:00"

    def test_merge_keeps_destination_completeness(self, admin_client, db):
        _insert_item(db, title="Hyperion", isbn="9789000008025", series_name="Hyperion Cantos")
        _insert_item(db, title="Endymion", isbn="9789000008032", series_name="Cantos Dupe")
        self._seed_completeness(db, "Hyperion Cantos", complete=1, hc_total=4,
                                hc_missing=0, hc_checked_at="2026-08-02 10:00:00")
        self._seed_completeness(db, "Cantos Dupe", complete=None, hc_total=99,
                                hc_missing=42, hc_checked_at="2026-01-01 10:00:00")

        assert self._rename(admin_client, "Cantos Dupe", "Hyperion Cantos").json()["merged"] is True

        assert self._completeness(db, "Cantos Dupe") is None
        kept = self._completeness(db, "Hyperion Cantos")
        assert kept["complete"] == 1
        assert kept["hc_total"] == 4
        assert kept["hc_missing"] == 0
        assert kept["hc_checked_at"] == "2026-08-02 10:00:00"

    def test_merge_moves_completeness_when_destination_has_none(self, admin_client, db):
        _insert_item(db, title="Hyperion", isbn="9789000008049", series_name="Hyperion Cantos")
        _insert_item(db, title="Endymion", isbn="9780900000805", series_name="Cantos Dupe")
        self._seed_completeness(db, "Cantos Dupe", complete=1, hc_total=4,
                                hc_missing=1, hc_checked_at="2026-08-03 10:00:00")

        assert self._rename(admin_client, "Cantos Dupe", "Hyperion Cantos").json()["merged"] is True

        moved = self._completeness(db, "Hyperion Cantos")
        assert moved["complete"] == 1
        assert moved["hc_total"] == 4
        assert moved["hc_missing"] == 1
        assert moved["hc_checked_at"] == "2026-08-03 10:00:00"

    def test_merge_carries_column_groups_independently(self, admin_client, db):
        """Destination has a synopsis but no check; source has a check but no
        synopsis. Each group resolves on its own — neither write clobbers the
        other, which is exactly what the separate upserts exist to guarantee."""
        _insert_item(db, title="Hyperion", isbn="9789000008063", series_name="Hyperion Cantos")
        _insert_item(db, title="Endymion", isbn="9789000008070", series_name="Cantos Dupe")
        self._seed_meta(db, "Hyperion Cantos", "The destination synopsis.")
        self._seed_completeness(db, "Cantos Dupe", complete=1, hc_total=7,
                                hc_missing=3, hc_checked_at="2026-08-04 10:00:00")

        assert self._rename(admin_client, "Cantos Dupe", "Hyperion Cantos").json()["merged"] is True

        assert self._meta(db, "Hyperion Cantos")["description"] == "The destination synopsis."
        merged = self._completeness(db, "Hyperion Cantos")
        assert merged["complete"] == 1
        assert merged["hc_total"] == 7
        assert merged["hc_missing"] == 3

    def test_merge_keeps_positions_as_is(self, admin_client, db):
        """Merging deliberately does not renumber — duplicate #1s are fine and
        the existing gap detection surfaces them."""
        _insert_item(db, title="Hyperion", isbn="9789000007103",
                     series_name="Hyperion Cantos", series_position=1)
        _insert_item(db, title="Endymion", isbn="9789000007110",
                     series_name="Cantos Dupe", series_position=1)
        db.execute("COMMIT")

        assert self._rename(admin_client, "Cantos Dupe", "Hyperion Cantos").json()["ok"] is True

        positions = sorted(
            r["series_position"] for r in
            db.execute("SELECT series_position FROM items").fetchall()
        )
        assert positions == [1, 1]

    def test_case_only_rename_rejected(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000007127", series_name="dune saga")
        db.execute("COMMIT")

        data = self._rename(admin_client, "dune saga", "Dune Saga").json()
        assert data["ok"] is False
        assert "already" in data["message"]
        row = db.execute("SELECT series_name FROM items").fetchone()
        assert row["series_name"] == "dune saga"

    def test_empty_new_name_rejected(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9780900000713", series_name="Dune Saga")
        db.execute("COMMIT")

        assert self._rename(admin_client, "Dune Saga", "   ").json()["ok"] is False
        assert db.execute("SELECT series_name FROM items").fetchone()["series_name"] == "Dune Saga"

    def test_over_length_new_name_rejected(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000007141", series_name="Dune Saga")
        db.execute("COMMIT")

        data = self._rename(admin_client, "Dune Saga", "x" * 1001).json()
        assert data["ok"] is False
        assert "too long" in data["message"]
        assert db.execute("SELECT series_name FROM items").fetchone()["series_name"] == "Dune Saga"

    def test_unknown_series_rejected(self, admin_client, db):
        data = self._rename(admin_client, "Nothing Here", "Something Else").json()
        assert data["ok"] is False
        assert data["message"] == "Series not found"

    def test_name_with_slash_round_trips(self, admin_client, db):
        _insert_item(db, title="Crossover", isbn="9789000007158", series_name="Foo / Bar")
        self._seed_meta(db, "Foo / Bar", "Crossover series.")

        data = self._rename(admin_client, "Foo / Bar", "Baz / Qux").json()
        assert data["ok"] is True
        assert data["name"] == "Baz / Qux"
        assert db.execute("SELECT series_name FROM items").fetchone()["series_name"] == "Baz / Qux"
        assert self._meta(db, "Baz / Qux")["description"] == "Crossover series."

    def test_viewer_forbidden(self, viewer_client, db):
        _insert_item(db, title="Dune", isbn="9789000007165", series_name="Dune Saga")
        db.execute("COMMIT")

        resp = self._rename(viewer_client, "Dune Saga", "Dune Chronicles")
        assert resp.status_code in (401, 403)
        assert db.execute("SELECT series_name FROM items").fetchone()["series_name"] == "Dune Saga"

    def _watch_row(self, db, name):
        cur = db.execute("INSERT INTO release_watches (series_name) VALUES (?)", (name,))
        db.execute("INSERT INTO upcoming_releases (watch_id, hc_book_id, title) VALUES (?, ?, ?)",
                   (cur.lastrowid, cur.lastrowid, f"{name} next"))
        db.execute("COMMIT")

    def _watches(self, db):
        return sorted(
            (r["series_name"], r["title"]) for r in db.execute(
                "SELECT w.series_name, u.title FROM release_watches w "
                "LEFT JOIN upcoming_releases u ON u.watch_id = w.id").fetchall()
        )

    def test_moves_the_release_watch(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000007301", series_name="Dune Saga")
        self._watch_row(db, "dune saga")

        assert self._rename(admin_client, "Dune Saga", "Dune Chronicles").json()["ok"] is True
        assert self._watches(db) == [("Dune Chronicles", "dune saga next")]

    def test_rename_onto_a_watched_name_keeps_the_targets_watch(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000007318", series_name="Dune Saga")
        _insert_item(db, title="Messiah", isbn="9789000007325", series_name="Dune")
        self._watch_row(db, "Dune Saga")
        self._watch_row(db, "Dune")

        data = self._rename(admin_client, "Dune Saga", "Dune").json()
        assert data["ok"] is True and data["merged"] is True
        assert self._watches(db) == [("Dune", "Dune next")]


class TestSeriesRemoveAll:
    """POST /api/series/{name:path}/remove-all — disbands a series by
    clearing series_name on every item that belongs to it."""

    def _remove_all(self, client, name):
        from urllib.parse import quote
        # safe='/' (quote's default) keeps a literal slash in the path so
        # {name:path} is exercised, matching the rename/description tests.
        return client.post(f"/api/series/{quote(name)}/remove-all")

    def _seed_meta(self, db, name, description, source="manual"):
        db.execute(
            "INSERT INTO series_meta (name, description, source, updated_at) "
            "VALUES (?, ?, ?, datetime('now'))",
            (name, description, source),
        )
        db.execute("COMMIT")

    def _meta(self, db, name):
        return db.execute(
            "SELECT description, source FROM series_meta WHERE name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()

    def _names(self, db):
        return sorted(
            (r["title"], r["series_name"])
            for r in db.execute("SELECT title, series_name FROM items").fetchall()
        )

    def test_clears_every_item_and_only_that_series(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000008018", series_name="Dune Saga")
        # Differently-cased rows belong to the same series (NOCASE) and clear too.
        _insert_item(db, title="Dune Messiah", isbn="9789000008025", series_name="dune saga")
        # A similarly-named series is a different series and must not clear.
        _insert_item(db, title="Sandworms", isbn="9789000008032", series_name="Dune Saga Extras")
        db.execute("COMMIT")

        data = self._remove_all(admin_client, "Dune Saga").json()
        assert data["ok"] is True
        assert data["count"] == 2

        assert self._names(db) == [
            ("Dune", None),
            ("Dune Messiah", None),
            ("Sandworms", "Dune Saga Extras"),
        ]

    def test_gcs_the_series_meta_row(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000008049", series_name="Dune Saga")
        self._seed_meta(db, "Dune Saga", "A desert planet saga.", source="hardcover")

        assert self._remove_all(admin_client, "Dune Saga").json()["ok"] is True

        assert self._meta(db, "Dune Saga") is None

    def test_items_survive_series_less(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9780900000805", series_name="Dune Saga")
        db.execute("COMMIT")

        assert self._remove_all(admin_client, "Dune Saga").json()["ok"] is True

        row = db.execute(
            "SELECT title, series_name FROM items WHERE isbn = ?", ("9780900000805",)
        ).fetchone()
        assert row is not None
        assert row["title"] == "Dune"
        assert row["series_name"] is None

    def test_name_with_slash_round_trips(self, admin_client, db):
        _insert_item(db, title="Crossover", isbn="9789000008063", series_name="Foo / Bar")
        db.execute("COMMIT")

        data = self._remove_all(admin_client, "Foo / Bar").json()
        assert data["ok"] is True
        assert data["count"] == 1
        assert db.execute("SELECT series_name FROM items").fetchone()["series_name"] is None

    def test_viewer_forbidden(self, viewer_client, db):
        _insert_item(db, title="Dune", isbn="9789000008070", series_name="Dune Saga")
        db.execute("COMMIT")

        resp = self._remove_all(viewer_client, "Dune Saga")
        assert resp.status_code in (401, 403)
        assert db.execute("SELECT series_name FROM items").fetchone()["series_name"] == "Dune Saga"

    def test_unknown_series_rejected(self, admin_client, db):
        data = self._remove_all(admin_client, "Nothing Here").json()
        assert data["ok"] is False
        assert data["message"] == "Series not found"

    def test_drops_the_release_watch_and_its_releases(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000008301", series_name="Dune Saga")
        _insert_item(db, title="Other", isbn="9789000008318", series_name="Other")
        for name in ("Dune Saga", "Other"):
            cur = db.execute("INSERT INTO release_watches (series_name) VALUES (?)", (name,))
            db.execute("INSERT INTO upcoming_releases (watch_id, hc_book_id, title) VALUES (?, 1, 'x')",
                       (cur.lastrowid,))
        db.execute("COMMIT")

        assert self._remove_all(admin_client, "dune saga").json()["ok"] is True
        assert [r[0] for r in db.execute("SELECT series_name FROM release_watches")] == ["Other"]
        assert db.execute("SELECT COUNT(*) FROM upcoming_releases").fetchone()[0] == 1


class TestGetSeriesDescription:
    @pytest.mark.asyncio
    async def test_happy_path(self):
        from app.services import hardcover as hc
        payload = {"series": [{"description": "A desert planet saga."}]}
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=payload)):
            desc = await hc.get_series_description("Dune Saga", "tok")
        assert desc == "A desert planet saga."

    @pytest.mark.asyncio
    async def test_schema_drift_or_graphql_error_returns_none(self):
        # _graphql already returns None on HTTP errors, GraphQL "errors", or
        # exceptions — this simulates that (e.g. Hardcover rejecting the
        # `description` field) and confirms get_series_description never raises.
        from app.services import hardcover as hc
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=None)):
            desc = await hc.get_series_description("Dune Saga", "tok")
        assert desc is None

    @pytest.mark.asyncio
    async def test_series_not_found_returns_none(self):
        from app.services import hardcover as hc
        payload = {"series": []}
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=payload)):
            desc = await hc.get_series_description("Nope", "tok")
        assert desc is None

    @pytest.mark.asyncio
    async def test_blank_description_returns_none(self):
        from app.services import hardcover as hc
        payload = {"series": [{"description": "   "}]}
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=payload)):
            desc = await hc.get_series_description("Dune Saga", "tok")
        assert desc is None

    @pytest.mark.asyncio
    async def test_picks_first_described_duplicate(self):
        """Hardcover carries several series rows under one name and often only
        a later one has a description (real case: three "Hyperion Cantos", three
        "Dune"). Taking series[0] blindly missed synopses that did exist."""
        from app.services import hardcover as hc
        payload = {"series": [
            {"description": None},
            {"description": "   "},
            {"description": "Seconds before the Earth is demolished..."},
        ]}
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=payload)):
            desc = await hc.get_series_description("The Hitchhiker's Guide", "tok")
        assert desc == "Seconds before the Earth is demolished..."

    @pytest.mark.asyncio
    async def test_all_duplicates_blank_returns_none(self):
        from app.services import hardcover as hc
        payload = {"series": [{"description": None}, {"description": ""},
                              {"description": "  "}]}
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=payload)):
            desc = await hc.get_series_description("Dune", "tok")
        assert desc is None


class TestFetchSeriesDescriptionEndpoint:
    def _seed_token(self, db):
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")

    def test_persists_with_hardcover_source(self, admin_client, db):
        self._seed_token(db)
        with patch("app.services.hardcover.get_series_description",
                   new=AsyncMock(return_value="A desert planet saga.")):
            resp = admin_client.post("/api/series/Dune%20Saga/fetch-description")
        data = resp.json()
        assert data["ok"] is True
        assert data["description"] == "A desert planet saga."
        row = db.execute(
            "SELECT description, source FROM series_meta WHERE name = 'Dune Saga'"
        ).fetchone()
        assert row["description"] == "A desert planet saga."
        assert row["source"] == "hardcover"

    def test_no_description_found_writes_nothing(self, admin_client, db):
        self._seed_token(db)
        with patch("app.services.hardcover.get_series_description",
                   new=AsyncMock(return_value=None)):
            resp = admin_client.post("/api/series/Dune%20Saga/fetch-description")
        data = resp.json()
        assert data["ok"] is False
        # Flagged as `empty` so the UI reports "Hardcover has none" rather than
        # an error — most Hardcover series genuinely carry no description.
        assert data["empty"] is True
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 0

    def test_no_token_configured(self, admin_client, db):
        resp = admin_client.post("/api/series/Dune%20Saga/fetch-description")
        data = resp.json()
        assert data["ok"] is False
        # A missing integration IS a real error, not the `empty` case.
        assert data.get("empty") is not True
        assert "not configured" in data["message"]
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 0

    def test_viewer_forbidden(self, viewer_client, db):
        self._seed_token(db)
        resp = viewer_client.post("/api/series/Dune%20Saga/fetch-description")
        assert resp.status_code in (401, 403)
        assert db.execute("SELECT COUNT(*) as c FROM series_meta").fetchone()["c"] == 0


class TestGetSeriesBooksParsing:
    def _entry(self, book_id, title, position, authors=("Frank Herbert",), **book_extra):
        return {
            "position": position,
            "book": {
                "id": book_id, "title": title, "release_year": 1965,
                "cached_image": {"url": f"https://img.example/{book_id}.jpg"},
                "contributions": [{"author": {"name": a}} for a in authors],
                **book_extra,
            },
        }

    @pytest.mark.asyncio
    async def test_root_book_series_shape(self):
        from app.services import hardcover as hc
        payload = {"book_series": [self._entry(1, "Dune", 1), self._entry(2, "Dune Messiah", 2)]}
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=payload)):
            books = await hc.get_series_books("Dune Saga", "tok")
        assert [b["title"] for b in books] == ["Dune", "Dune Messiah"]
        assert books[0]["authors"] == "Frank Herbert"
        assert books[0]["cover_url"] == "https://img.example/1.jpg"

    @pytest.mark.asyncio
    async def test_fallback_series_shape(self):
        from app.services import hardcover as hc
        fallback = {"series": [{"name": "Dune Saga",
                                "book_series": [self._entry(1, "Dune", 1)]}]}
        calls = iter([None, fallback])
        with patch.object(hc, "_graphql", new=AsyncMock(side_effect=lambda *a, **k: next(calls))):
            books = await hc.get_series_books("Dune Saga", "tok")
        assert books and books[0]["title"] == "Dune"

    @pytest.mark.asyncio
    async def test_both_shapes_failing_returns_none(self):
        from app.services import hardcover as hc
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=None)):
            assert await hc.get_series_books("Nope", "tok") is None

    @pytest.mark.asyncio
    async def test_duplicate_books_deduped_and_sorted(self):
        from app.services import hardcover as hc
        payload = {"book_series": [
            self._entry(2, "Dune Messiah", 2),
            self._entry(1, "Dune", 1),
            self._entry(1, "Dune", 1),  # duplicate row
            {"position": None, "book": {"id": 3, "title": "Companion", "release_year": None,
                                        "cached_image": None, "contributions": []}},
        ]}
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=payload)):
            books = await hc.get_series_books("Dune Saga", "tok")
        assert [b["title"] for b in books] == ["Dune", "Dune Messiah", "Companion"]

    @pytest.mark.asyncio
    async def test_translations_and_compilations_dropped(self):
        """Rows with canonical_id (translations/dupes) or compilation=true
        (box sets) never appear, regardless of popularity."""
        from app.services import hardcover as hc
        payload = {"book_series": [
            self._entry(1, "Dungeon Crawler Carl", 1, users_count=8106),
            self._entry(2, "Carl, o Explorador de Masmorras", 1, users_count=500,
                        canonical_id=1),
            self._entry(3, "DCC 3 Books Collection", 1, users_count=500,
                        compilation=True),
            self._entry(4, "Carl's Doomsday Scenario", 2, users_count=4294),
        ]}
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=payload)):
            books = await hc.get_series_books("Dungeon Crawler Carl", "tok")
        assert [b["title"] for b in books] == [
            "Dungeon Crawler Carl", "Carl's Doomsday Scenario"]

    @pytest.mark.asyncio
    async def test_position_ties_collapse_to_most_shelved(self):
        from app.services import hardcover as hc
        payload = {"book_series": [
            self._entry(1, "Backstage Novella", 1, users_count=4),
            self._entry(2, "Dungeon Crawler Carl", 1, users_count=8106),
        ]}
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=payload)):
            books = await hc.get_series_books("Dungeon Crawler Carl", "tok")
        assert [b["title"] for b in books] == ["Dungeon Crawler Carl"]

    @pytest.mark.asyncio
    async def test_popularity_floor_drops_foreign_split_volumes(self):
        """Foreign split volumes sit at unique fractional positions with no
        canonical link; the 1%-of-max floor is what removes them. Legit
        novellas well above the floor survive."""
        from app.services import hardcover as hc
        payload = {"book_series": [
            self._entry(1, "Hyperion", 1, users_count=5335),
            self._entry(2, "La Chute d'Hypérion 2", 2.2, users_count=6),
            self._entry(3, "Orphans of the Helix", 4.5, users_count=96),
        ]}
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=payload)):
            books = await hc.get_series_books("Hyperion Cantos", "tok")
        assert [b["title"] for b in books] == ["Hyperion", "Orphans of the Helix"]

    @pytest.mark.asyncio
    async def test_no_users_data_keeps_everything(self):
        """An obscure series where Hardcover has no shelf counts must not be
        filtered to nothing — the floor is relative, never absolute."""
        from app.services import hardcover as hc
        payload = {"book_series": [
            self._entry(1, "Obscure Vol 1", 1),
            self._entry(2, "Obscure Vol 2", 2),
        ]}
        with patch.object(hc, "_graphql", new=AsyncMock(return_value=payload)):
            books = await hc.get_series_books("Obscure", "tok")
        assert [b["title"] for b in books] == ["Obscure Vol 1", "Obscure Vol 2"]

    def test_parse_series_entries_joins_multiple_authors(self):
        """T3 — `_parse_series_entries` is pure; call it directly beside the
        single-author pin above (`books[0]["authors"] == "Frank Herbert"`)."""
        from app.services import hardcover as hc
        entries = [self._entry(1, "Dune", 1, authors=("Frank Herbert", "Brian Herbert"))]
        books = hc._parse_series_entries(entries)
        assert books[0]["authors"] == "Frank Herbert, Brian Herbert"


class TestSeriesMetaOrphanGC:
    """Orphan GC for series_meta (issue #6): a series_meta row should be
    deleted once no item's series_name still points at it, whether the
    write came through the single-item edit form (update_item) or the
    bulk-edit endpoint (bulk_update, including its __clear__ sentinel)."""

    def _seed_meta(self, db, name, description="desc"):
        db.execute(
            "INSERT INTO series_meta (name, description, source, updated_at) "
            "VALUES (?, ?, 'manual', datetime('now'))",
            (name, description),
        )
        db.execute("COMMIT")

    def _count(self, db, name):
        return db.execute(
            "SELECT COUNT(*) as c FROM series_meta WHERE name = ? COLLATE NOCASE", (name,)
        ).fetchone()["c"]

    # -- single-item edit path (update_item) --------------------------------

    def test_rename_last_item_of_series_removes_orphaned_row(self, admin_client, db):
        item_id = _insert_item(db, title="Dune", isbn="9789000006014", series_name="Dune Saga")
        self._seed_meta(db, "Dune Saga")

        resp = admin_client.post(f"/api/items/{item_id}", data={"series_name": "New Series"})
        assert resp.status_code in (200, 303)
        assert self._count(db, "Dune Saga") == 0

    def test_rename_one_of_several_keeps_row(self, admin_client, db):
        item1 = _insert_item(db, title="Dune", isbn="9789000006021", series_name="Dune Saga")
        _insert_item(db, title="Dune Messiah", isbn="9789000006038", series_name="Dune Saga")
        self._seed_meta(db, "Dune Saga")

        resp = admin_client.post(f"/api/items/{item1}", data={"series_name": "Other Series"})
        assert resp.status_code in (200, 303)
        assert self._count(db, "Dune Saga") == 1

    def test_rename_item_without_series_does_not_error(self, admin_client, db):
        item_id = _insert_item(db, title="No Series Yet", isbn="9789000006045")
        db.execute("COMMIT")

        resp = admin_client.post(f"/api/items/{item_id}", data={"series_name": "New Series"})
        assert resp.status_code in (200, 303)
        assert self._count(db, "New Series") == 0

    def test_partial_update_without_series_field_does_not_error(self, admin_client, db):
        """A POST that omits series_name entirely (partial edit, cover-only
        upload) must not touch the GC path — `fields` has no series_name key."""
        item_id = _insert_item(db, title="Partial Update", isbn="9789000006106",
                               series_name="Kept Series")
        self._seed_meta(db, "Kept Series")

        resp = admin_client.post(f"/api/items/{item_id}", data={"reading_status": "read"})
        assert resp.status_code in (200, 303)
        # Untouched: the series is still referenced and the meta row survives.
        assert self._count(db, "Kept Series") == 1
        row = db.execute("SELECT series_name FROM items WHERE id = ?", (item_id,)).fetchone()
        assert row["series_name"] == "Kept Series"

    def test_nocase_still_referenced_row_not_deleted(self, admin_client, db):
        # meta row and items use different casing of the same series name
        item1 = _insert_item(db, title="Leviathan Wakes", isbn="9789000006052",
                              series_name="the expanse")
        _insert_item(db, title="Caliban's War", isbn="9789000006069",
                     series_name="THE EXPANSE")
        self._seed_meta(db, "The Expanse")

        # Move item1 off the series; item2's differently-cased series_name
        # must still be recognized as referencing the same meta row.
        resp = admin_client.post(f"/api/items/{item1}", data={"series_name": "Somewhere Else"})
        assert resp.status_code in (200, 303)
        assert self._count(db, "The Expanse") == 1

    # -- bulk edit path (bulk_update) ----------------------------------------

    def test_bulk_move_all_items_removes_orphaned_row(self, admin_client, db):
        item1 = _insert_item(db, title="Dune", isbn="9780900000607", series_name="Dune Saga")
        item2 = _insert_item(db, title="Dune Messiah", isbn="9789000006083", series_name="Dune Saga")
        self._seed_meta(db, "Dune Saga")

        resp = admin_client.post(
            "/api/items/bulk-update",
            json={"item_ids": [item1, item2], "updates": {"series_name": "New Series"}},
        )
        assert resp.json()["ok"] is True
        assert self._count(db, "Dune Saga") == 0

    def test_bulk_clear_removes_orphaned_row(self, admin_client, db):
        item_id = _insert_item(db, title="Dune", isbn="9789000006090", series_name="Dune Saga")
        self._seed_meta(db, "Dune Saga")

        resp = admin_client.post(
            "/api/items/bulk-update",
            json={"item_ids": [item_id], "updates": {"series_name": "__clear__"}},
        )
        assert resp.json()["ok"] is True
        assert self._count(db, "Dune Saga") == 0

    def test_bulk_move_some_items_keeps_row(self, admin_client, db):
        item1 = _insert_item(db, title="Dune", isbn="9789000006106", series_name="Dune Saga")
        _insert_item(db, title="Dune Messiah", isbn="9789000006113", series_name="Dune Saga")
        self._seed_meta(db, "Dune Saga")

        resp = admin_client.post(
            "/api/items/bulk-update",
            json={"item_ids": [item1], "updates": {"series_name": "New Series"}},
        )
        assert resp.json()["ok"] is True
        assert self._count(db, "Dune Saga") == 1


class TestHardcoverSearchFragment:
    """T3 — the Hardcover search fragment renders fractional series positions."""

    def test_hardcover_search_fragment_renders_fractional_position(self, admin_client, db):
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")

        book = {
            "hardcover_book_id": 1,
            "title": "Novella",
            "authors": "A",
            "series_name": "S",
            "series_position": 2.5,
            "year": 2020,
            "pages": 120,
            "rating": 4.0,
            "description": "",
            "cover_url": "",
        }
        with patch("app.routers.hardcover.hardcover.search_books",
                   AsyncMock(return_value=[book])):
            html = admin_client.get("/api/hardcover/search?q=novella").text

        assert "#2.5" in html
        assert "#2<" not in html

    def test_hardcover_search_fragment_renders_whole_position_without_decimal(self, admin_client, db):
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")

        book = {
            "hardcover_book_id": 2,
            "title": "Volume Three",
            "authors": "A",
            "series_name": "S",
            "series_position": 3.0,
            "year": 2021,
            "pages": 300,
            "rating": 4.0,
            "description": "",
            "cover_url": "",
        }
        with patch("app.routers.hardcover.hardcover.search_books",
                   AsyncMock(return_value=[book])):
            html = admin_client.get("/api/hardcover/search?q=volume").text

        assert "#3" in html
        assert "#3.0" not in html


class TestSeriesCheckStoresHardcoverList:
    """T2 of series-detail-page: a check stores Hardcover's list, raw, in
    series_meta.hc_books, on the same rules that guard the counts."""

    _HC = [
        {"hardcover_book_id": 101, "title": "Dune", "authors": "Frank Herbert",
         "cover_url": None, "year": 1965, "series_position": 1},
        {"hardcover_book_id": 102, "title": "Dune Messiah", "authors": "Frank Herbert",
         "cover_url": None, "year": 1969, "series_position": 2},
    ]
    # A later listing that differs from _HC, so "unchanged" cannot be met by
    # writing the same list twice.
    _HC_LATER = _HC + [
        {"hardcover_book_id": 103, "title": "Children of Dune", "authors": "Frank Herbert",
         "cover_url": None, "year": 1976, "series_position": 3},
    ]

    def _check(self, client, books, name="Dune Saga"):
        with patch("app.services.hardcover.get_series_books",
                   new=AsyncMock(return_value=books)):
            return client.get("/api/series/check", params={"name": name}).json()

    def _stored(self, db, name="Dune Saga"):
        return db.execute(
            "SELECT hc_total, hc_missing, hc_books FROM series_meta "
            "WHERE name = ? COLLATE NOCASE",
            (name,),
        ).fetchone()

    def test_an_owners_check_stores_the_raw_list(self, admin_client, db):
        import json
        _insert_item(db, title="Dune", isbn="9789000009909", series_name="Dune Saga",
                     series_position=1, hardcover_book_id=101)
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")

        assert self._check(admin_client, self._HC)["ok"] is True

        stored = json.loads(self._stored(db)["hc_books"])
        # No label first: the store must hold what Hardcover said, not the
        # labelled rows the response carries.
        assert not any(k in row for row in stored
                       for k in ("status", "series_name", "buy_links"))
        assert stored == self._HC

    def test_a_viewers_check_stores_nothing(self, client, db):
        import json
        from tests.conftest import _create_user, signed_in
        owner = _create_user("owner", "password123", "Owner", "admin")
        viewer = _create_user("viewer", "password123", "Viewer", "viewer")
        _insert_item(db, title="Saga One", isbn="9780000000501", owned=1,
                     series_name="Dune Saga", series_position=1, hardcover_book_id=101)
        _insert_item(db, title="Saga Two", isbn="9780000000502", owned=1,
                     series_name="Dune Saga", series_position=2, hardcover_book_id=102,
                     visibility="private")
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.commit()

        signed_in(client, owner)
        assert self._check(client, self._HC)["missing"] == 0
        before = tuple(self._stored(db))
        assert json.loads(before[2]) == self._HC

        signed_in(client, viewer)
        data = self._check(client, self._HC_LATER)
        assert data["ok"] is True
        assert tuple(self._stored(db)) == before

    def test_a_failed_lookup_leaves_the_stored_list(self, admin_client, db):
        """G137: cache an answer, never a failure."""
        import json
        _insert_item(db, title="Dune", isbn="9789000009916", series_name="Dune Saga",
                     series_position=1, hardcover_book_id=101)
        db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
        db.execute("COMMIT")
        self._check(admin_client, self._HC)
        before = tuple(self._stored(db))

        assert self._check(admin_client, None)["ok"] is False

        after = self._stored(db)
        assert json.loads(after["hc_books"]) == self._HC
        assert tuple(after) == before


class TestSeriesRenameCarriesHardcoverList:
    def _rename(self, client, name, new_name):
        from urllib.parse import quote
        return client.post(f"/api/series/{quote(name)}/rename",
                           data={"new_name": new_name})

    def _seed_check(self, db, name, hc_books, checked_at="2026-08-01 10:00:00"):
        db.execute(
            "INSERT INTO series_meta (name, hc_total, hc_missing, hc_checked_at, hc_books) "
            "VALUES (?, 2, 1, ?, ?)",
            (name, checked_at, hc_books),
        )
        db.execute("COMMIT")

    def _hc_books(self, db, name):
        row = db.execute(
            "SELECT hc_books FROM series_meta WHERE name = ? COLLATE NOCASE", (name,)
        ).fetchone()
        return row["hc_books"] if row else None

    def test_plain_rename_carries_the_list(self, admin_client, db):
        _insert_item(db, title="Dune", isbn="9789000009923", series_name="Dune Saga")
        self._seed_check(db, "Dune Saga", '[{"title": "Dune"}]')

        assert self._rename(admin_client, "Dune Saga", "Dune Chronicles").json()["ok"] is True

        assert self._hc_books(db, "Dune Saga") is None
        assert self._hc_books(db, "Dune Chronicles") == '[{"title": "Dune"}]'

    def test_merge_keeps_the_destinations_list(self, admin_client, db):
        _insert_item(db, title="Hyperion", isbn="9789000009930", series_name="Hyperion Cantos")
        _insert_item(db, title="Endymion", isbn="9789000009947", series_name="Cantos Dupe")
        self._seed_check(db, "Hyperion Cantos", '[{"title": "Hyperion"}]')
        self._seed_check(db, "Cantos Dupe", '[{"title": "Endymion"}]')

        assert self._rename(admin_client, "Cantos Dupe", "Hyperion Cantos").json()["merged"] is True

        assert self._hc_books(db, "Hyperion Cantos") == '[{"title": "Hyperion"}]'


class TestArchiveSeriesColumnsUnchanged:
    def test_export_row_keys_are_unchanged_and_format_is_3(self, db):
        """The archive does not carry hc_books (T2 leaves archive_export.py
        alone). A later edit that exports it goes red here, and must bump the
        format with it."""
        from app.services import archive_export, archive_format
        db.execute(
            "INSERT INTO series_meta (name, hc_total, hc_missing, hc_checked_at, hc_books) "
            "VALUES ('Dune Saga', 2, 1, '2026-08-01 10:00:00', '[]')"
        )
        db.execute("COMMIT")

        rows = archive_export._fetch_series(db)
        assert len(rows) == 1
        assert set(rows[0]) == {"name", "description", "source", "complete", "hc_total",
                                "hc_missing", "hc_checked_at", "updated_at",
                                "tags", "default_location"}  # #342: an older Shelf ignores both, so no bump
        assert archive_format.FORMAT_VERSION == 3
