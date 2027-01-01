"""The edition rows and adaptations behind the item page (`app/services/editions.py`)."""

import pytest
from starlette.datastructures import QueryParams

from app import features, household
from app.database import get_db, set_setting
from app.services import (
    browse_query, editions, item_copies, item_write, komga_records, komga_sync, media_groups,
    romm_records, romm_sync,
)
from app.services.audiobookshelf import _auto_link_items, get_playback_url
from tests.conftest import _insert_borrower, _insert_item, _insert_location


def _item(db, title="Dune", media_type="book", **kwargs):
    return _insert_item(db, title=title, isbn=None, media_type=media_type, **kwargs)


def _format(db, *ids):
    """Link a chain: each item to the next one only."""
    for a, b in zip(ids, ids[1:]):
        assert media_groups.link_items(db, a, b, link_type="format")


def _rows(db, item_id):
    return editions.block(db, item_id)["editions"]


def _row(db, page_id, row_id):
    (row,) = [r for r in _rows(db, page_id) if r["id"] == row_id]
    return row


def _ids(rows):
    return [row["id"] for row in rows]


def _facts(rows):
    """Rows without the two keys that depend on whose page it is."""
    return {r["id"]: {k: v for k, v in r.items() if k not in ("current", "title")} for r in rows}


# --- Which items are listed ---------------------------------------------------


class TestMembership:
    def _library(self, db):
        paper = _item(db)
        ebook = _item(db, media_type="ebook")
        audio = _item(db, media_type="audiobook")
        film = _item(db, media_type="dvd", publish_year=1984)
        essay = _item(db, title="On Dune")
        _format(db, paper, ebook, audio)
        media_groups.link_items(db, audio, film, link_type="adaptation")
        media_groups.link_items(db, paper, essay, link_type="related")
        return paper, ebook, audio, film, essay

    def test_a_chain_lists_every_edition_from_each_page(self, db):
        paper, ebook, audio, film, essay = self._library(db)
        for page in (paper, ebook, audio):
            rows = _rows(db, page)
            assert sorted(_ids(rows)) == sorted([paper, ebook, audio])
            assert [r["id"] for r in rows if r["current"]] == [page]
        # Neither the film nor the essay is an edition of anything.
        assert _rows(db, film) == []
        assert _rows(db, essay) == []

    def test_an_adaptation_shows_only_where_it_is_linked(self, db):
        paper, ebook, audio, film, essay = self._library(db)
        assert editions.block(db, audio)["adaptations"] == [
            {"id": film, "title": "Dune", "media_type": "dvd", "publish_year": 1984}
        ]
        assert _ids(editions.block(db, film)["adaptations"]) == [audio]
        for page in (paper, ebook, essay):
            assert editions.block(db, page)["adaptations"] == []

    def test_one_film_linked_both_ways_is_one_row(self, db):
        book = _item(db)
        first = _item(db, media_type="dvd")
        second = _item(db, media_type="dvd")
        # A merge can leave both orientations; link_items cannot.
        for a, b in ((book, first), (first, book), (book, second)):
            db.execute(
                "INSERT INTO item_links (item_a_id, item_b_id, link_type) VALUES (?, ?, 'adaptation')",
                (a, b),
            )
        assert _ids(editions.block(db, book)["adaptations"]) == [first, second]

    def test_adaptations_sort_by_title_without_case(self, db):
        book = _item(db)
        zulu, alpha, beta = (_item(db, title=t, media_type="dvd") for t in ("Zulu", "alpha", "Beta"))
        for film in (zulu, alpha, beta):
            media_groups.link_items(db, book, film, link_type="adaptation")
        assert _ids(editions.block(db, book)["adaptations"]) == [alpha, beta, zulu]

    def test_same_title_without_a_link_stays_apart(self, db):
        first, second = _item(db), _item(db)
        empty = {"editions": [], "adaptations": []}
        assert editions.block(db, first) == empty
        assert editions.block(db, second) == empty

    def test_an_item_the_reader_may_not_see_gives_nothing(self, viewer_user, admin_user, db):
        hidden, shown = _item(db), _item(db, media_type="ebook")
        film = _item(db, media_type="dvd")
        _format(db, hidden, shown)
        media_groups.link_items(db, hidden, film, link_type="adaptation")
        item_write.update_item_fields(db, hidden, {"visibility": "private"})
        db.commit()
        with household.user_scope(viewer_user["id"]), get_db() as scoped:
            for page in (hidden, shown, film):
                assert editions.block(scoped, page) == {"editions": [], "adaptations": []}
        with household.user_scope(admin_user["id"]), get_db() as scoped:
            assert len(_rows(scoped, shown)) == 2
            assert _ids(editions.block(scoped, film)["adaptations"]) == [hidden]


class TestOrderOfArrival:
    @pytest.mark.parametrize("swap", [False, True])
    def test_linking_in_either_order_gives_the_same_rows(self, db, swap):
        paper, audio = _item(db), _item(db, media_type="audiobook")
        _format(db, *((audio, paper) if swap else (paper, audio)))
        assert _ids(_rows(db, paper)) == [paper, audio]
        assert _ids(_rows(db, audio)) == [audio, paper]

    @pytest.mark.parametrize("audiobook_first", [False, True])
    def test_auto_link_gives_the_same_formats_either_way(self, db, audiobook_first):
        def paper():
            return _item(db, authors="Frank Herbert")

        def audio():
            return _item(db, media_type="audiobook", authors="Frank Herbert", abs_id="li_abc")

        if audiobook_first:
            a = audio()
            p = paper()
        else:
            p = paper()
            a = audio()
        db.commit()
        _auto_link_items()
        assert [r["media_type"] for r in _rows(db, p)] == ["book", "audiobook"]
        assert [r["media_type"] for r in _rows(db, a)] == ["audiobook", "book"]


# --- What a row says ----------------------------------------------------------


class TestRowFacts:
    def test_ownership_reads_the_same_from_every_page(self, db):
        wish = _item(db, owned=0, wishlisted=True)
        ebook = _item(db, media_type="ebook")
        neither = _item(db, media_type="audiobook", owned=0)
        _format(db, wish, ebook, neither)
        for page in (wish, ebook, neither):
            states = {r["id"]: (r["owned"], r["wishlisted"]) for r in _rows(db, page)}
            assert states == {wish: (False, True), ebook: (True, False), neither: (False, False)}

    def test_places_equal_the_browse_list(self, db):
        hall, attic, shelf = (_insert_location(db, n) for n in ("Hall", "Attic", "Shelf"))
        two = _item(db)
        for number, place in ((1, hall), (2, attic)):
            item_copies.insert_copy(db, {"item_id": two, "copy_number": number, "location_id": place})
        placed = _item(db, media_type="ebook", location_id=shelf)  # a place, no copy
        nowhere = _item(db, media_type="audiobook")
        _format(db, two, placed, nowhere)

        page = browse_query.page(
            db, browse_query.read_values(QueryParams("")), page=1, per_page=50)
        browse = {r["id"]: r["location_names"] for r in page.rows}
        assert {r["id"]: r["locations"] for r in _rows(db, placed)} == browse
        assert browse[placed] == "Shelf"
        assert browse[nowhere] is None
        assert sorted(browse[two].split(", ")) == ["Attic", "Hall"]

    def test_title_only_when_it_differs_beyond_case(self, db):
        paper = _item(db, title="Dune")
        same = _item(db, title=" DUNE ", media_type="ebook")
        other = _item(db, title="Dune: Unabridged", media_type="audiobook")
        _format(db, paper, same, other)
        titles = {r["id"]: r["title"] for r in _rows(db, paper)}
        assert titles == {paper: None, same: None, other: "Dune: Unabridged"}
        assert _row(db, other, paper)["title"] == "Dune"

    def test_title_comparison_folds_cyrillic(self, db):
        paper = _item(db, title="Война и мир")
        ebook = _item(db, title="ВОЙНА И МИР", media_type="ebook")
        _format(db, paper, ebook)
        assert [r["title"] for r in _rows(db, paper)] == [None, None]

    def test_details_hold_only_what_is_known(self, db):
        full = _item(db, publisher="Ace", publish_year=1990)
        year_only = _item(db, media_type="ebook", publisher="  ", publish_year=2001)
        bare = _item(db, media_type="audiobook")
        _format(db, full, year_only, bare)
        assert {r["id"]: r["details"] for r in _rows(db, full)} == {
            full: ["Ace", "1990"], year_only: ["2001"], bare: [],
        }

    def test_an_open_loan_names_the_borrower_while_lending_is_on(self, db):
        lent, returned = _item(db), _item(db, media_type="ebook")
        _format(db, lent, returned)
        ada = _insert_borrower(db, "Ada")
        db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (lent, ada))
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_in) VALUES (?, ?, datetime('now'))",
            (returned, ada),
        )
        db.commit()
        assert {r["id"]: r["lent_to"] for r in _rows(db, returned)} == {lent: "Ada", returned: None}
        features.set_feature_enabled(db, "lending", False)
        db.commit()
        assert [r["lent_to"] for r in _rows(db, returned)] == [None, None]


class TestOrder:
    def test_current_then_owned_then_format_year_and_id(self, db):
        wish_book = _item(db, owned=0, wishlisted=True, publish_year=1900)
        audio = _item(db, media_type="audiobook")
        undated = _item(db)
        late = _item(db, publish_year=2001)
        early = _item(db, publish_year=1965)
        early_twin = _item(db, publish_year=1965)
        unknown = _item(db, media_type="papyrus", publish_year=100)
        current = _item(db, media_type="ebook", owned=0, publish_year=2020)
        _format(db, wish_book, audio, undated, late, early, early_twin, unknown, current)
        assert _ids(_rows(db, current)) == [
            current, early, early_twin, late, undated, audio, unknown, wish_book,
        ]

    def test_a_text_year_sorts_last_and_does_not_raise(self, db):
        current = _item(db, media_type="ebook")
        text = _item(db, publish_year="c1965")
        number = _item(db, publish_year=2001)
        _format(db, current, text, number)
        assert db.execute(
            "SELECT typeof(publish_year) FROM items WHERE id = ?", (text,)).fetchone()[0] == "text"
        rows = _rows(db, current)
        assert _ids(rows) == [current, number, text]
        assert rows[-1]["details"] == ["c1965"]


class TestMusic:
    def _pressing(self, db, **kwargs):
        release = {k: kwargs.pop(k) for k in ("label", "catalog_number")}
        item = _item(db, title="Blue Train", **kwargs)
        db.execute(
            "INSERT INTO music_releases (item_id, label, catalog_number) VALUES (?, ?, ?)",
            (item, release["label"], release["catalog_number"]),
        )
        return item

    def test_a_pressing_shows_its_label_and_catalogue_number(self, db):
        first = self._pressing(db, media_type="vinyl", publisher="Blue Note", publish_year=1957,
                               label="BLUE NOTE", catalog_number="BLP 1577")
        second = self._pressing(db, media_type="cd", publisher="EMI", publish_year=2003,
                                label="Blue Note", catalog_number="7243 5 91721")
        # Not a music type, so its stray release row says nothing.
        book = self._pressing(db, publisher="Ace", label="Stray", catalog_number="X1")
        _format(db, first, second, book)
        assert {r["id"]: r["details"] for r in _rows(db, first)} == {
            first: ["Blue Note", "BLP 1577", "1957"],
            second: ["EMI", "Blue Note", "7243 5 91721", "2003"],
            book: ["Ace"],
        }
        db.commit()
        features.set_feature_enabled(db, "music", False)
        db.commit()
        assert {r["id"]: r["details"] for r in _rows(db, first)} == {
            first: ["Blue Note", "1957"], second: ["EMI", "2003"], book: ["Ace"],
        }


# --- Links to open an edition -------------------------------------------------

ABS = "http://abs:1"
ABS_PUBLIC = "https://abs.example"


def _configure_servers(db):
    for key, value in (
        ("abs_url", ABS), ("abs_public_url", ABS_PUBLIC),
        ("komga_url", "http://komga:1"), ("romm_url", "http://romm:1"),
    ):
        set_setting(db, key, value)


def _served_editions(db):
    """Three linked editions, one on each server, and a fourth on none."""
    comic = komga_records.persist_candidate(db, {
        "komga_id": "book-1", "komga_library_id": "lib", "library_kind": "comic", "title": "Comic",
    })["item_id"]
    game = romm_records.persist_candidate(db, {
        "romm_id": "rom-1", "romm_platform_id": "1", "title": "Game",
        "platform": "snes", "platform_name": "SNES",
    })["item_id"]
    audio = _item(db, media_type="audiobook", abs_id="li_abc")
    paper = _item(db)
    _format(db, paper, audio, comic, game)
    db.commit()
    return paper, audio, comic, game


class TestAccessLinks:
    def test_kavita_opens_the_ebook(self, viewer_user, admin_user, db):
        set_setting(db, "kavita_url", "http://kavita:1")
        paper, ebook = _item(db), _item(db, media_type="ebook")
        _format(db, paper, ebook)
        db.execute("INSERT INTO kavita_records (chapter_id, item_id, library_id, series_id) VALUES (8, ?, 1, 7)",
                   (ebook,))
        db.commit()
        assert _row(db, paper, ebook)["links"] == [
            {"service": "kavita", "url": "http://kavita:1/library/1/series/7/chapter/8"}]
        features.set_feature_enabled(db, "kavita", False)
        db.commit()
        assert _row(db, paper, ebook)["links"] == []

    def test_each_link_equals_the_items_own(self, db):
        _configure_servers(db)
        paper, audio, comic, game = _served_editions(db)
        expected = {
            paper: [],
            audio: [{"service": "audiobookshelf", "url": get_playback_url(ABS, "li_abc", ABS_PUBLIC)}],
            comic: [{"service": "komga", "url": komga_sync.item_action(comic)}],
            game: [{"service": "romm", "url": romm_sync.item_action(game)}],
        }
        assert expected[comic][0]["url"] and expected[game][0]["url"]
        for page in (paper, audio, comic, game):
            assert {r["id"]: r["links"] for r in _rows(db, page)} == expected

    def test_one_item_on_every_server_lists_them_in_a_fixed_order(self, db):
        _configure_servers(db)
        paper, _, comic, game = _served_editions(db)
        db.execute("UPDATE items SET abs_id = 'li_x' WHERE id = ?", (comic,))
        db.execute("UPDATE romm_records SET item_id = ? WHERE item_id = ?", (comic, game))
        assert [link["service"] for link in _row(db, paper, comic)["links"]] == [
            "audiobookshelf", "komga", "romm"]

    @pytest.mark.parametrize("feature, service", [
        ("abs_sync", "audiobookshelf"), ("komga", "komga"), ("romm", "romm"),
    ])
    @pytest.mark.parametrize("how", ["feature off", "no address"])
    def test_no_link_without_the_feature_or_the_address(self, db, feature, service, how):
        _configure_servers(db)
        paper, *_ = _served_editions(db)
        if how == "feature off":
            features.set_feature_enabled(db, feature, False)
        else:
            set_setting(db, "abs_url" if feature == "abs_sync" else f"{feature}_url", "")
        db.commit()
        services = {link["service"] for r in _rows(db, paper) for link in r["links"]}
        assert services == {"audiobookshelf", "komga", "romm"} - {service}

    def test_a_private_edition_gives_a_viewer_no_link(self, viewer_user, admin_user, db):
        _configure_servers(db)
        paper, audio, comic, game = _served_editions(db)
        # Linked to the paperback directly, so hiding one leaves the others.
        _format(db, paper, comic)
        _format(db, paper, game)
        for hidden, service in ((audio, "audiobookshelf"), (comic, "komga"), (game, "romm")):
            item_write.update_item_fields(db, hidden, {"visibility": "private"})
            db.commit()
            for user, seen in ((viewer_user, False), (admin_user, True)):
                with household.user_scope(user["id"]), get_db() as scoped:
                    rows = _rows(scoped, paper)
                assert (hidden in _ids(rows)) is seen
                assert (service in {x["service"] for r in rows for x in r["links"]}) is seen
            item_write.update_item_fields(db, hidden, {"visibility": "household"})
            db.commit()


def test_statement_count_does_not_grow_with_editions(db):
    _configure_servers(db)

    def count(n):
        ids = []
        for k in range(n):
            item = komga_records.persist_candidate(db, {
                "komga_id": f"book-{n}-{k}", "komga_library_id": "lib",
                "library_kind": "comic", "title": f"Comic {n} {k}",
            })["item_id"]
            game = romm_records.persist_candidate(db, {
                "romm_id": f"rom-{n}-{k}", "romm_platform_id": "1", "title": f"Game {n} {k}",
                "platform": "snes", "platform_name": "SNES",
            })["item_id"]
            db.execute("UPDATE romm_records SET item_id = ? WHERE item_id = ?", (item, game))
            db.execute("UPDATE items SET abs_id = ? WHERE id = ?", (f"li_{n}_{k}", item))
            ids.append(item)
        _format(db, *ids)
        db.commit()
        statements = []
        db.set_trace_callback(statements.append)
        try:
            rows = _rows(db, ids[0])
        finally:
            db.set_trace_callback(None)
        assert len(rows) == n
        assert all(len(row["links"]) == 3 for row in rows)
        return len(statements)

    assert count(2) == count(20)
