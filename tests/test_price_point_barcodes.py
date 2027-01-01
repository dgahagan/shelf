"""Old US paperbacks whose UPC-A names a publisher and a price (issue #340).

The 36 rows beside Scholastic's, the ISBN prefixes of five and six digits, and
the card that asks before a match no real book has proved is filed. No test
here reaches a provider: the book cascade and UPC Item DB are both stand-ins.
"""

import asyncio
import re
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

import pytest

from app.routers import items_common
from app.services import isbn as isbn_svc
from app.services import gameupc, legacy_book, provider_result, upcitemdb
from tests.conftest import _insert_borrower, _insert_item, _insert_location

# The three books of issue #340. The ISBN-10 check digit by hand, weights 10 to 2:
#   0812 51599: 0+72+8+14+30+5+20+27+18 = 194, 194 mod 11 = 7, 11-7 = 4
#   0425 07160: 0+36+16+35+0+35+4+18+0  = 144, 144 mod 11 = 1, 11-1 = 10 = X
#   0671 69848: 0+54+56+7+36+45+32+12+16 = 258, 258 mod 11 = 5, 11-5 = 6
OTHER = ("037145006994", "51599", "9780812515992", "Other")
DUNE = ("071831003959", "07160", "9780425071601", "Dune")
IMMORTAL = ("076714003958", "69848", "9780671698485", "This Immortal")
BOOKS = [OTHER, DUNE, IMMORTAL]
BOOK_IDS = ["tor", "berkley", "baen"]

# A row known from the list only: Bantam, 076783 = 0553. The number is made up.
#   0553 26000: 0+45+40+21+12+30+0+0+0 = 148, 148 mod 11 = 5, 11-5 = 6
UNPROVED_UPC, UNPROVED_ADDON, UNPROVED_ISBN = "076783003958", "26000", "9780553260007"
UNPROVED_FULL = UNPROVED_UPC + UNPROVED_ADDON


def _md(title):
    return {"title": title, "authors": "A. Author"}


@contextmanager
def _known(books):
    """The book cascade knows exactly ``books`` ({isbn13: title})."""

    async def lookup(isbn, hc_token, client, *, google_api_key=None):
        if isbn in books:
            md = _md(books[isbn])
            return md, "openlibrary", {}, provider_result.found("openlibrary", md)
        return None, "manual", {}, provider_result.no_match("openlibrary")

    mock = AsyncMock(side_effect=lookup)
    with patch("app.routers.items_common._lookup_metadata", new=mock), \
         patch("app.routers.items.cover_queue.enqueue"):
        yield mock


@pytest.fixture
def product_calls(monkeypatch):
    """Every UPC Item DB lookup, answered with "no product"."""
    calls = []

    async def lookup(upc, client):
        calls.append(upc)
        return provider_result.no_match("upcitemdb")

    monkeypatch.setattr(upcitemdb, "lookup", lookup)
    return calls


def _scan(client, code, media_type="book", mode="add", url="/api/scan", **extra):
    response = client.post(
        url, data={"isbn": code, "media_type": media_type, "mode": mode, **extra})
    assert response.status_code == 200
    return response.text


def _status(html):
    return re.search(r'data-scan-status="([^"]+)"', html).group(1)


def _hidden(html):
    return dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', html))


def _count(db, table="items"):
    return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


class TestTable:
    def test_every_row_is_well_formed_and_names_a_source(self):
        rows = legacy_book._PUBLISHER_PREFIXES
        assert len(rows) == 37  # the 36 of the list, and Scholastic's
        for upc_prefix, row in rows.items():
            assert re.fullmatch(r"\d{6}", upc_prefix)
            assert row.isbn10_prefixes and row.sources
            assert all(source.startswith("https://") for source in row.sources)
            assert row.proved <= set(row.isbn10_prefixes)
            for prefix in row.isbn10_prefixes:
                assert re.fullmatch(r"\d{4,6}", prefix)

    def test_only_books_in_hand_prove_a_prefix(self):
        proved = {(upc, isbn) for upc, row in legacy_book._PUBLISHER_PREFIXES.items()
                  for isbn in row.proved}
        assert proved == {
            ("078073", "0590"), ("078073", "0439"),
            ("037145", "0812"), ("071831", "0425"), ("076714", "0671"),
        }

    def test_the_second_list_gives_alternatives_and_no_rows_of_its_own(self):
        rows = legacy_book._PUBLISHER_PREFIXES
        assert {upc: row.isbn10_prefixes for upc, row in rows.items()
                if len(row.isbn10_prefixes) > 1} == {
            "078073": ("0590", "0439"),
            "037145": ("0812", "0765"),
            "046594": ("0064", "0694"),
            "076714": ("0671", "0743", "07434"),
            "076814": ("0449", "0445"),
        }
        assert "034057" not in rows

    @pytest.mark.parametrize("upc_prefix", sorted(legacy_book._PUBLISHER_PREFIXES))
    def test_every_row_gives_valid_isbns(self, upc_prefix):
        body = upc_prefix + "00395"
        total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(body))
        upc = body + str(-total % 10)
        candidates = legacy_book.isbn13_candidates(upc + "12345")
        assert len(candidates) == len(
            legacy_book._PUBLISHER_PREFIXES[upc_prefix].isbn10_prefixes)
        assert all(isbn_svc.validate_isbn13(c) for c in candidates)

    @pytest.mark.parametrize("upc,addon,isbn13", [b[:3] for b in BOOKS], ids=BOOK_IDS)
    def test_the_three_reported_books(self, upc, addon, isbn13):
        assert legacy_book.isbn13_candidates(upc + addon)[0] == isbn13
        assert legacy_book.incomplete(upc) == upc

    def test_a_five_digit_prefix_uses_the_last_four_digits(self):
        # *The Joy Luck Club*, Ivy, 0-8041-0630-4:
        # 0+72+0+28+6+0+24+9+0 = 139, 139 mod 11 = 7, 11-7 = 4
        for addon in ("10630", "90630"):
            assert legacy_book.isbn13_candidates("014794004953" + addon) == ("9780804106306",)

    def test_a_six_digit_prefix_uses_the_last_three_digits(self):
        # *Magic's Pawn*, DAW, 0-88677-352-0:
        # 0+72+64+42+42+35+12+15+4 = 286 = 26 x 11, so the check digit is 0
        assert legacy_book.isbn13_candidates("071125003955" + "77352") == ("9780886773526",)

    def test_an_alternative_that_gives_the_same_isbn_is_one_candidate(self):
        # 0743 + 4xxxx and 07434 + xxxx are the same nine digits.
        assert len(legacy_book.isbn13_candidates("076714003958" + "49848")) == 2


class TestResolve:
    def _resolve(self, raw, known):
        async def lookup(isbn):
            if isbn in known:
                return _md("T"), "openlibrary", {}, provider_result.found("openlibrary", {})
            return None, "manual", {}, provider_result.no_match("openlibrary")
        return asyncio.run(legacy_book.resolve(raw, lookup))

    def test_a_proved_prefix_is_found(self):
        assert self._resolve(OTHER[0] + OTHER[1], {OTHER[2]}).outcome == "found"

    @pytest.mark.parametrize("raw,isbn13", [
        (UNPROVED_FULL, UNPROVED_ISBN),
        (OTHER[0] + OTHER[1], "9780765515995"),  # Tor's other prefix, on a proved row
    ], ids=["row", "alternative"])
    def test_any_other_prefix_is_unproved(self, raw, isbn13):
        resolution = self._resolve(raw, {isbn13})
        assert resolution.outcome == "unproved"
        assert resolution.isbn13 is None
        assert [m.isbn13 for m in resolution.matches] == [isbn13]

    def test_two_matches_are_ambiguous(self):
        assert self._resolve(
            OTHER[0] + OTHER[1], {OTHER[2], "9780765515995"}).outcome == "ambiguous"


class TestReportedBooks:
    @pytest.mark.parametrize("form", ["17", "18", "spaced", "typed"])
    @pytest.mark.parametrize("upc,addon,isbn13,title", BOOKS, ids=BOOK_IDS)
    def test_the_five_digits_file_the_right_book(
            self, admin_client, db, product_calls, upc, addon, isbn13, title, form):
        code = {"17": upc + addon, "18": "0" + upc + addon,
                "spaced": f"{upc[0]} {upc[1:6]} {upc[6:11]} {upc[11]} {addon}",
                "typed": upc}[form]
        extra = {"legacy_supplement": addon} if form == "typed" else {}
        with _known({isbn13: title}):
            html = _scan(admin_client, code, **extra)
        assert _status(html) == "added"
        [row] = db.execute("SELECT title, isbn, upc, media_type FROM items").fetchall()
        assert tuple(row) == (title, isbn13, None, "book")
        assert product_calls == []

    @pytest.mark.parametrize("mode", ["add", "wishlist"])
    @pytest.mark.parametrize("media_type", ["auto", "book", "comic", "audiobook"])
    @pytest.mark.parametrize("upc", [b[0] for b in BOOKS] + ["0" + UNPROVED_UPC])
    def test_the_bare_barcode_asks_and_stores_nothing(
            self, admin_client, db, product_calls, upc, media_type, mode):
        with _known({}) as cascade:
            html = _scan(admin_client, upc, media_type, mode)
        assert _status(html) == "legacy_incomplete"
        assert "Many older books share this barcode." in html
        assert "Scholastic" not in html
        assert product_calls == []
        cascade.assert_not_awaited()
        for table in ("items", "scan_log", "legacy_book_mappings"):
            assert _count(db, table) == 0

    def test_a_second_book_with_the_same_barcode_is_not_a_duplicate(self, admin_client, db):
        # 0425 07161: 144 + 1x2 = 146, 146 mod 11 = 3, 11-3 = 8
        second = isbn_svc.isbn10_to_isbn13("0425071618")
        with _known({DUNE[2]: "Dune", second: "Another Berkley Book"}):
            first = _scan(admin_client, DUNE[0], legacy_supplement="07160")
            other = _scan(admin_client, DUNE[0], legacy_supplement="07161")
            again = _scan(admin_client, DUNE[0] + "07160")
        assert [_status(h) for h in (first, other, again)] == ["added", "added", "duplicate"]
        assert _count(db) == 2


class TestConfirmation:
    @pytest.mark.parametrize("mode,wished", [("add", False), ("wishlist", True)])
    def test_an_unproved_match_is_filed_only_after_add(self, admin_client, db, mode, wished):
        with _known({UNPROVED_ISBN: "A Bantam Book"}):
            card = _scan(admin_client, UNPROVED_FULL, "auto", mode)
            assert _status(card) == "legacy_ambiguous"
            assert "Is this the book in your hand?" in card
            assert "A Bantam Book" in card
            assert re.search(r">Add</span>\s*</button>", card)
            assert _count(db) == _count(db, "legacy_book_mappings") == 0

            payload = _hidden(card)
            assert payload["legacy_confirm_isbn13"] == UNPROVED_ISBN
            added = admin_client.post("/api/scan", data=payload).text
        assert _status(added) == ("wishlisted" if wished else "added")
        [row] = db.execute("SELECT isbn, upc, media_type FROM items").fetchall()
        assert tuple(row) == (UNPROVED_ISBN, None, "book")
        assert [tuple(r) for r in db.execute(
            "SELECT barcode, isbn13 FROM legacy_book_mappings")] == [
                (UNPROVED_FULL, UNPROVED_ISBN)]

    def test_the_answer_is_remembered(self, admin_client, db):
        db.execute("INSERT INTO legacy_book_mappings (barcode, isbn13) VALUES (?, ?)",
                   (UNPROVED_FULL, UNPROVED_ISBN))
        db.commit()
        with _known({UNPROVED_ISBN: "A Bantam Book"}):
            assert _status(_scan(admin_client, "0" + UNPROVED_FULL)) == "added"

    def test_two_matches_ask_which_book(self, admin_client, db):
        with _known({OTHER[2]: "Other", "9780765515995": "A Later Tor Book"}):
            html = _scan(admin_client, OTHER[0] + OTHER[1])
        assert "Which book is this?" in html
        assert "Other" in html and "A Later Tor Book" in html
        assert ">Add</span>" not in html
        assert _count(db) == 0

    def test_a_confirmation_for_another_isbn_files_nothing(self, admin_client, db):
        with _known({UNPROVED_ISBN: "A Bantam Book"}):
            html = _scan(admin_client, UNPROVED_FULL, legacy_confirm_isbn13=DUNE[2])
        assert _status(html) == "legacy_ambiguous"
        assert _count(db) == _count(db, "legacy_book_mappings") == 0

    @pytest.mark.parametrize("mode", ["lend", "return", "move", "inventory", "lookup", "quick_rate"])
    def test_the_other_modes_ask_before_they_act(self, admin_client, db, mode):
        shelf = _insert_location(db, "Shelf")
        borrower = _insert_borrower(db, "Pat")
        item = _insert_item(db, title="A Bantam Book", isbn=UNPROVED_ISBN)
        db.commit()
        with _known({UNPROVED_ISBN: "A Bantam Book"}):
            # The type picker is hidden here, so a stale DVD in it must not count.
            card = _scan(admin_client, UNPROVED_FULL, "dvd", mode,
                         location_id=shelf, borrower_id=borrower)
            assert _status(card) == "legacy_ambiguous"
            assert "Yes, this book" in card and ">Add</span>" not in card
            assert _count(db, "checkouts") == 0
            assert db.execute("SELECT location_id FROM items WHERE id = ?",
                              (item,)).fetchone()[0] is None
            done = admin_client.post("/api/scan", data=_hidden(card)).text
        assert "A Bantam Book" in done
        assert _status(done) not in {"legacy_ambiguous", "error", "not_owned"}


class TestPickedType:
    @pytest.mark.parametrize("media_type", ["dvd", "cd", "video_game", "vinyl", "board_game"])
    def test_a_picked_product_type_goes_on_to_the_product_lookup(
            self, admin_client, db, product_calls, monkeypatch, media_type):
        monkeypatch.setattr(gameupc, "lookup", AsyncMock(return_value=provider_result.no_match("gameupc")))
        with patch("app.routers.items_common._scan_upc", new=AsyncMock(
                side_effect=items_common._scan_upc)) as scan:
            html = _scan(admin_client, UNPROVED_UPC, media_type)
        assert scan.await_args.args[2:4] == (UNPROVED_UPC, media_type)
        assert not _status(html).startswith("legacy")

    def test_a_picked_dvd_is_still_filed_from_its_product(self, admin_client, db, monkeypatch):
        product = {"title": "Some Film [DVD]", "category": "Media > DVDs & Videos"}

        async def lookup(upc, client):
            return provider_result.found("upcitemdb", product)

        monkeypatch.setattr(upcitemdb, "lookup", lookup)
        with patch("app.routers.items.cover_queue.enqueue"):
            _scan(admin_client, UNPROVED_UPC, "dvd")
        [row] = db.execute("SELECT media_type, upc FROM items").fetchall()
        assert tuple(row) == ("dvd", "0" + UNPROVED_UPC)

    def test_a_picked_dvd_with_the_five_digits_answers_as_before(self, admin_client, db):
        with _known({UNPROVED_ISBN: "A Bantam Book"}) as cascade:
            html = _scan(admin_client, UNPROVED_FULL, "dvd")
        assert _status(html) == "error" and "Invalid ISBN" in html
        cascade.assert_not_awaited()

    def test_scholastic_still_stops_every_pick(self, admin_client, product_calls):
        for code in ("078073003501", "0078073003501"):
            assert _status(_scan(admin_client, code, "dvd")) == "legacy_incomplete"
        assert product_calls == []


class TestOldMisfiledRow:
    def test_the_other_modes_still_find_it_by_its_barcode(self, admin_client, db):
        item = _insert_item(db, title="God Emperor Of Dune", isbn=None,
                            upc="0" + DUNE[0], media_type="dvd")
        borrower = _insert_borrower(db, "Pat")
        shelf = _insert_location(db, "Shelf")
        db.commit()
        assert _status(_scan(admin_client, DUNE[0], mode="lookup")) == "found"
        assert _status(_scan(admin_client, DUNE[0], mode="move", location_id=shelf)) == "moved"
        assert _status(_scan(
            admin_client, DUNE[0], mode="lend", borrower_id=borrower)) == "checked_out"
        assert db.execute("SELECT item_id FROM checkouts").fetchone()[0] == item

    def test_it_does_not_answer_an_add_as_a_duplicate(self, admin_client, db, product_calls):
        _insert_item(db, title="God Emperor Of Dune", isbn=None,
                     upc="0" + DUNE[0], media_type="dvd")
        db.commit()
        assert _status(_scan(admin_client, DUNE[0])) == "legacy_incomplete"
        with _known({DUNE[2]: "Dune"}):
            assert _status(_scan(admin_client, DUNE[0] + DUNE[1])) == "added"


def test_shelf_fill_keeps_the_shelf_and_the_place_through_both_cards(editor_client, db):
    shelf = _insert_location(db, "Paperbacks")
    db.commit()
    url = "/api/shelf-fill/scan"
    with _known({DUNE[2]: "Dune", UNPROVED_ISBN: "A Bantam Book"}):
        _scan(editor_client, DUNE[0] + DUNE[1], url=url, location_id=shelf)
        digits = _scan(editor_client, UNPROVED_UPC, "auto", url=url, location_id=shelf)
        assert _status(digits) == "legacy_incomplete"
        assert f'hx-post="{url}"' in digits
        check = editor_client.post(
            url, data={**_hidden(digits), "legacy_supplement": UNPROVED_ADDON}).text
        assert "Is this the book in your hand?" in check
        assert f'hx-post="{url}"' in check
        filed = editor_client.post(url, data=_hidden(check)).text
    assert 'data-testid="shelf-fill-position"' in filed
    assert [tuple(r) for r in db.execute(
        "SELECT i.title, c.location_id, c.position_order FROM item_copies c "
        "JOIN items i ON i.id = c.item_id ORDER BY c.position_order")] == [
            ("Dune", shelf, 1), ("A Bantam Book", shelf, 2)]
