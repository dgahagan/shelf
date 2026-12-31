"""The single-series page, GET /series/{name:path} (series-detail-page T5).

The page renders one series through the shared card include and labels the
stored Hardcover list against the viewer's own items, with no outbound call.
"""
import html as html_lib
import json
import re
from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import _create_user, _insert_item, signed_in
from tests.test_features_gate import off

BOOKS = [
    {"hardcover_book_id": 501, "title": "Ember One", "authors": "A. Writer",
     "cover_url": None, "year": 2001, "series_position": 1},
    {"hardcover_book_id": 502, "title": "Ember Two", "authors": "A. Writer",
     "cover_url": None, "year": 2002, "series_position": 2},
    {"hardcover_book_id": 503, "title": "Ember Three", "authors": "A. Writer",
     "cover_url": None, "year": 2003, "series_position": 3},
]


def _token(db):
    db.execute("INSERT INTO settings (key, value) VALUES ('hardcover_token', 'tok')")


def _store(db, name, books=BOOKS, *, total=None, missing=None):
    db.execute(
        "INSERT INTO series_meta (name, hc_total, hc_missing, hc_checked_at, hc_books) "
        "VALUES (?, ?, ?, '2026-12-01T00:00:00', ?)",
        (name, len(books) if total is None else total, 0 if missing is None else missing,
         None if books is None else json.dumps(books)),
    )


def _stored(page_html):
    """The page's embedded stored result, parsed; None when absent."""
    m = re.search(r"data-stored-result='([^']*)'", page_html)
    return None if m is None else json.loads(html_lib.unescape(m.group(1)))


def _statuses(page_html):
    return {b["hardcover_book_id"]: b["status"] for b in _stored(page_html)["books"]}


def _h1(page_html):
    m = re.search(r'<h1[^>]*data-testid="series-title"[^>]*>(.*?)</h1>', page_html, re.S)
    assert m, "no series <h1>"
    return m.group(1).strip()


def _ember(db):
    _insert_item(db, title="Ember One", isbn="9789000070107", series_name="Ember Saga",
                 series_position=1, owned=1, hardcover_book_id=501)


# --- the page ------------------------------------------------------------------


class TestPage:
    def test_renders_the_series_items_in_position_order(self, viewer_client, db):
        _insert_item(db, title="Third Tome", isbn="9789000070206", series_name="Order Saga",
                     series_position=3, owned=1)
        _insert_item(db, title="First Tome", isbn="9789000070213", series_name="Order Saga",
                     series_position=1, owned=1)
        _insert_item(db, title="Second Tome", isbn="9789000070220", series_name="Order Saga",
                     series_position=2, owned=1)
        _insert_item(db, title="Elsewhere", isbn="9789000070237", series_name="Other Saga",
                     series_position=1, owned=1)
        db.commit()
        resp = viewer_client.get("/series/Order%20Saga")
        assert resp.status_code == 200
        body = resp.text
        assert _h1(body) == "Order Saga"
        assert body.index("First Tome") < body.index("Second Tome") < body.index("Third Tome")
        assert "Elsewhere" not in body
        assert body.count('data-testid="series-card"') == 1
        assert 'data-series-host="page"' in body
        # The page's <h1> carries the name; the card links nowhere.
        assert 'data-testid="series-card-link"' not in body

    def test_the_h1_holds_the_majority_spelling_whatever_the_url_case(self, viewer_client, db):
        _insert_item(db, title="Dune", isbn="9789000070305", series_name="Dune Saga", series_position=1)
        _insert_item(db, title="Messiah", isbn="9789000070312", series_name="Dune Saga", series_position=2)
        _insert_item(db, title="Children", isbn="9789000070329", series_name="dune saga", series_position=3)
        db.commit()
        body = viewer_client.get("/series/DUNE%20SAGA").text
        assert _h1(body) == "Dune Saga"
        assert "Children" in body  # the NOCASE twin's item is on the page too

    def test_the_datalist_holds_every_series_name(self, editor_client, db):
        _insert_item(db, title="A1", isbn="9789000070404", series_name="Alpha Saga", series_position=1)
        _insert_item(db, title="B1", isbn="9789000070411", series_name="Beta Saga", series_position=1)
        db.commit()
        body = editor_client.get("/series/Alpha%20Saga").text
        datalist = re.search(r'<datalist id="series-names">(.*?)</datalist>', body, re.S).group(1)
        assert '<option value="Alpha Saga">' in datalist
        assert '<option value="Beta Saga">' in datalist


class TestNotFound:
    @pytest.mark.parametrize("path", ["/series/", "/series/%20", "/series/No%20Such%20Saga"])
    def test_blank_or_unknown_names_are_404(self, viewer_client, db, path):
        _ember(db)
        db.commit()
        assert viewer_client.get(path).status_code == 404

    def test_a_series_meta_row_alone_is_not_a_series(self, viewer_client, db):
        _store(db, "Ghost Saga")
        db.commit()
        assert viewer_client.get("/series/Ghost%20Saga").status_code == 404

    def test_bulk_edit_stores_a_padded_series_name_stripped(self, admin_client, db):
        item = _insert_item(db, title="Padded One", isbn="9789000070510")
        db.commit()
        update = admin_client.post("/api/items/bulk-update", json={
            "item_ids": [item], "updates": {"series_name": " Padded Saga "},
        })
        assert update.json()["ok"]
        stored = db.execute("SELECT series_name FROM items WHERE id = ?", (item,)).fetchone()
        assert stored["series_name"] == "Padded Saga"
        assert admin_client.get("/series/Padded%20Saga").status_code == 200

    def test_a_legacy_padded_name_opens_with_its_items_and_stored_list(self, viewer_client, db):
        """A row written padded before bulk edit stripped still opens: the
        name filter, the `local` read and the series_meta read match TRIM."""
        _insert_item(db, title="Ember One", isbn="9789000070527", series_name=" Ember Saga ",
                     series_position=1, owned=1, hardcover_book_id=501)
        _store(db, " Ember Saga ")
        db.commit()
        listing = viewer_client.get("/series").text
        href = re.search(r'<a href="(/series/[^"]+)"[^>]*data-testid="series-card-link"',
                         listing).group(1)
        for url in (href, "/series/Ember%20Saga"):
            resp = viewer_client.get(url)
            assert resp.status_code == 200, url
            assert "Ember One" in resp.text
            assert _statuses(resp.text)[501] == "owned"

    def test_a_name_held_only_by_a_trashed_item_is_404(self, viewer_client, db):
        _insert_item(db, title="Gone", isbn="9789000070503", series_name="Trashed Saga",
                     series_position=1, deleted_at="2026-12-01T00:00:00")
        db.commit()
        assert viewer_client.get("/series/Trashed%20Saga").status_code == 404


class TestLinks:
    def test_the_item_page_link_round_trips_a_name_with_url_syntax(self, viewer_client, db):
        name = "A/B #1? & C"
        item = _insert_item(db, title="Odd Name", isbn="9789000070602", series_name=name,
                            series_position=1, owned=1)
        db.commit()
        item_page = viewer_client.get(f"/item/{item}").text
        href = re.search(r'href="(/series/[^"]+)"', item_page).group(1)
        assert "#" not in href and "?" not in href
        resp = viewer_client.get(href)
        assert resp.status_code == 200
        assert html_lib.unescape(_h1(resp.text)) == name

    def test_both_links_encode_a_dot_segment_name_as_one_segment(self, viewer_client, db):
        """`|urlencode` kept "/" literal, so a browser resolved "A/../B" into
        /series/B — another series, or a 404. Both links now encode "/" too.
        A name that is wholly "." or ".." may still normalise even as %2E;
        that is not pinned here."""
        name = "Act I/../Act II"
        item = _insert_item(db, title="Dotted", isbn="9789000070619", series_name=name,
                            series_position=1, owned=1)
        db.commit()
        want = "/series/Act%20I%2F..%2FAct%20II"
        item_href = re.search(r'href="(/series/[^"]+)"', viewer_client.get(f"/item/{item}").text)
        card_href = re.search(r'<a href="(/series/[^"]+)"[^>]*data-testid="series-card-link"',
                              viewer_client.get("/series").text)
        assert item_href.group(1) == card_href.group(1) == want
        resp = viewer_client.get(want)
        assert resp.status_code == 200
        assert html_lib.unescape(_h1(resp.text)) == name

    def test_the_list_card_title_links_to_the_page(self, viewer_client, db):
        _ember(db)
        db.commit()
        body = viewer_client.get("/series").text
        assert re.search(r'<a href="/series/Ember%20Saga"[^>]*data-testid="series-card-link"', body)
        assert 'data-series-host="list"' in body

    def test_the_list_carries_no_stored_result(self, viewer_client, db):
        """The seed is page-only: /series never embeds the stored list."""
        _ember(db)
        _store(db, "Ember Saga")
        db.commit()
        resp = viewer_client.get("/series")
        assert resp.status_code == 200
        assert "data-stored-result" not in resp.text


# --- the stored list -------------------------------------------------------------


class TestStoredList:
    def test_the_page_labels_the_stored_list_with_no_outbound_call(self, viewer_client, db):
        _ember(db)
        _insert_item(db, title="Ember Two", isbn="9789000070701", series_name="Ember Saga",
                     series_position=2, owned=0, wishlisted=True)
        _store(db, "Ember Saga")
        _token(db)
        db.commit()
        with patch("app.services.hardcover.get_series_books", new=AsyncMock()) as fetch:
            body = viewer_client.get("/series/Ember%20Saga").text
        fetch.assert_not_called()
        assert _statuses(body) == {501: "owned", 502: "wishlist", 503: "missing"}
        assert _stored(body)["series"] == "Ember Saga"
        assert 'data-testid="series-book-owned"' in body
        assert 'data-testid="series-book-wishlist"' in body
        assert 'data-testid="series-book-missing"' in body
        assert "Refresh" in body

    def test_a_missing_book_held_under_another_series_name_links_to_its_item(self, editor_client, db):
        """What **+ Wishlist** answers after a press, known before it: on the page
        as it loads, and in the answer of a new check."""
        _ember(db)
        _store(db, "Ember Saga")
        _token(db)
        held = _insert_item(db, title="Two", isbn="9789000070701", series_name="Other Cycle",
                            owned=1, hardcover_book_id=502)
        # On no list and not owned: + Wishlist adds this one.
        _insert_item(db, title="Three", isbn="9789000070718", series_name="Other Cycle",
                     owned=0, hardcover_book_id=503)
        db.commit()

        def rows():
            with patch("app.services.hardcover.get_series_books", new=AsyncMock(return_value=BOOKS)):
                check = editor_client.get("/api/series/check?name=Ember Saga").json()
            page = _stored(editor_client.get("/series/Ember%20Saga").text)
            assert check["missing"] == page["missing"] == 2
            assert check["books"] == page["books"]
            return [(b["status"], b.get("held_item_id")) for b in page["books"]]

        assert rows() == [("owned", None), ("missing", held), ("missing", None)]
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (held,))
        db.commit()
        assert rows() == [("owned", None), ("missing", None), ("missing", None)]

    def test_a_list_cut_at_the_limit_still_says_so_after_a_reload(self, editor_client, db):
        _ember(db)
        _token(db)
        db.commit()
        for more in ({}, {"list_cut": True}):
            books = [*BOOKS[:2], {**BOOKS[2], **more}]
            with patch("app.services.hardcover.get_series_books", new=AsyncMock(return_value=books)):
                check = editor_client.get("/api/series/check?name=Ember Saga").json()
            page = editor_client.get("/series/Ember%20Saga").text
            assert check["cut"] is _stored(page)["cut"] is bool(more)
            assert "This one may have more." in page

    def test_a_scan_flips_the_label_on_the_next_load(self, viewer_client, db):
        _ember(db)
        _store(db, "Ember Saga")
        db.commit()
        with patch("app.services.hardcover.get_series_books", new=AsyncMock()) as fetch:
            assert _statuses(viewer_client.get("/series/Ember%20Saga").text)[503] == "missing"
            _insert_item(db, title="Ember Three", isbn="9789000070718", series_name="Ember Saga",
                         series_position=3, owned=1, hardcover_book_id=503)
            db.commit()
            assert _statuses(viewer_client.get("/series/Ember%20Saga").text)[503] == "owned"
        fetch.assert_not_called()

    def test_counts_but_no_list_shows_the_badge_and_no_stored_result(self, viewer_client, db):
        _ember(db)
        _store(db, "Ember Saga", books=None, total=3, missing=2)
        _token(db)
        db.commit()
        body = viewer_client.get("/series/Ember%20Saga").text
        assert "data-stored-result" not in body
        assert 'data-testid="series-missing-badge"' in body
        assert 'data-hc-missing="2"' in body
        assert "Check completeness" in body
        assert "Refresh" not in body

    def test_a_stored_list_without_hardcover_still_shows_but_offers_no_check(self, viewer_client, db):
        _ember(db)
        _store(db, "Ember Saga")
        db.commit()
        body = viewer_client.get("/series/Ember%20Saga").text
        assert _statuses(body)[501] == "owned"
        assert 'data-testid="check-series"' not in body

    def test_a_corrupt_stored_list_reads_as_none(self, viewer_client, db):
        _ember(db)
        db.execute("INSERT INTO series_meta (name, hc_total, hc_missing, hc_books) "
                   "VALUES ('Ember Saga', 3, 2, '{not json')")
        db.commit()
        resp = viewer_client.get("/series/Ember%20Saga")
        assert resp.status_code == 200
        assert "data-stored-result" not in resp.text

    # #262 ride-along, widened by triage gemini-R1: every row must carry the
    # fields build_result indexes, with types it can use. The valid case is
    # test_the_page_labels_the_stored_list_with_no_outbound_call above.
    @pytest.mark.parametrize("raw", [
        '{"a": 1}',
        '[1, 2]',
        '[{"title": "x"}]',
        '[{"hardcover_book_id": 1}]',
        '[{"hardcover_book_id": 1, "title": "x"}]',
        '[{"hardcover_book_id": [1], "title": "x", "series_position": 1}]',
        '[{"hardcover_book_id": 1, "title": 123, "series_position": 1}]',
        '[{"hardcover_book_id": 1, "title": "x", "series_position": 1, "authors": ["A"]}]',
        '"text"',
        'null',
        # Diff-review codex-M1: three hand-edited shapes that parsed, then 500ed.
        b'\xff[]',
        '[{"hardcover_book_id": 1, "title": "x", "series_position": 1' + "0" * 400 + '}]',
        '[{"hardcover_book_id": 1, "title": "x", "series_position": 1, "buy_links": 5}]',
    ], ids=[
        "obj", "list-of-ints", "no-id", "no-title", "no-position", "id-list", "title-int",
        "authors-list", "string", "null", "invalid-utf8", "oversized-position",
        "non-iterable-buy-links",
    ])
    def test_a_stored_list_of_the_wrong_shape_reads_as_never_checked(self, viewer_client, db, raw):
        _ember(db)
        _token(db)
        # Buy links on, so the `authors` row reaches buy_links.for_book.
        db.execute("INSERT INTO settings (key, value) VALUES ('buy_links_amazon_tag', 'shelf-20')")
        db.execute("INSERT INTO series_meta (name, hc_total, hc_missing, "
                   "hc_checked_at, hc_books) VALUES ('Ember Saga', 3, 2, "
                   "'2026-12-01T00:00:00', ?)", (raw,))
        db.commit()
        resp = viewer_client.get("/series/Ember%20Saga")
        assert resp.status_code == 200
        assert "data-stored-result" not in resp.text
        assert "Check completeness" in resp.text
        assert "Refresh" not in resp.text

    def test_a_stored_row_with_no_authors_still_renders(self, viewer_client, db):
        """Hardcover sends `authors: None` for an uncredited book; that is a
        valid stored row, not a wrong shape."""
        _ember(db)
        _token(db)
        _store(db, "Ember Saga", books=[dict(b, authors=None) for b in BOOKS])
        db.commit()
        body = viewer_client.get("/series/Ember%20Saga").text
        assert _statuses(body)[501] == "owned"


class TestVisibility:
    def test_a_private_volume_reads_missing_to_a_viewer_and_owned_to_its_owner(self, client, db):
        owner = _create_user("owner", "password123", "Owner", "admin")
        viewer = _create_user("viewer", "password123", "Viewer", "viewer")
        _ember(db)
        _insert_item(db, title="Ember Two", isbn="9789000070800", series_name="Ember Saga",
                     series_position=2, owned=1, hardcover_book_id=502, visibility="private")
        _store(db, "Ember Saga")
        db.commit()

        signed_in(client, viewer)
        body = client.get("/series/Ember%20Saga").text
        assert _statuses(body)[502] == "missing"
        assert _statuses(body)[501] == "owned"

        signed_in(client, owner)
        assert _statuses(client.get("/series/Ember%20Saga").text)[502] == "owned"


# --- the controls (triage gemini-R2) ---------------------------------------------


class TestControls:
    EDITOR_ONLY = ('data-testid="series-actions"', 'data-testid="rename-series"',
                   'data-testid="remove-all"', 'data-testid="toggle-complete"',
                   'data-testid="edit-synopsis"', 'data-testid="fetch-synopsis"')

    def _seed(self, db):
        _ember(db)
        _token(db)
        db.execute("INSERT INTO release_watches (series_name, check_state) VALUES ('Ember Saga', 'ok')")
        db.commit()

    def test_an_editor_gets_the_editor_controls_and_the_watch_button(self, editor_client, db):
        self._seed(db)
        body = editor_client.get("/series/Ember%20Saga").text
        for marker in self.EDITOR_ONLY:
            assert marker in body, marker
        assert 'data-testid="watch-series"' in body
        assert 'data-testid="check-series"' in body

    def test_a_viewer_gets_no_editor_controls_and_the_watching_pill(self, viewer_client, db):
        self._seed(db)
        body = viewer_client.get("/series/Ember%20Saga").text
        for marker in self.EDITOR_ONLY:
            assert marker not in body, marker
        assert 'data-testid="watch-series"' not in body
        assert 'data-testid="watching-pill"' in body
        assert 'data-testid="check-series"' in body

    def test_radar_off_hides_the_watch_controls(self, editor_client, db):
        self._seed(db)
        off("release_radar")
        body = editor_client.get("/series/Ember%20Saga").text
        assert 'data-testid="watch-series"' not in body
        assert 'data-testid="series-actions"' in body


class TestFeatureOff:
    def test_the_page_answers_as_the_list_does_when_series_is_off(self, admin_client, db):
        _ember(db)
        db.commit()
        off("series")
        page = admin_client.get("/series/Ember%20Saga", follow_redirects=False)
        listing = admin_client.get("/series", follow_redirects=False)
        assert (page.status_code, page.headers.get("location")) == (
            listing.status_code, listing.headers.get("location"))
        assert 'data-testid="feature-disabled"' in page.text
        assert "Ember One" not in page.text
