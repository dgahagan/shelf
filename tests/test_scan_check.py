"""Check before adding: a scan with `check=1` asks, and Add files it (#340).

Every kind of item a scan can file is one row of `KINDS`, and the two main
contracts run over all of them: the check card writes nothing anywhere, and Add
leaves the same database as the scan without the switch. A new way to file from
a scan belongs in that table. No test here reaches a provider.
"""

import html as html_mod
import re
import sqlite3
import time
import uuid

import jwt
import pytest
from fastapi import Request

from app import auth, config
from app.database import get_db
from app.routers import items, items_board_games, items_common
from app.services import (
    bgg, cover_queue, covers, gameupc, igdb, item_write, lists, music_match, musicbrainz,
    periodical_records, provider_result, scan_check, tmdb, upcitemdb,
)
from app.services import isbn as isbn_svc
from app.services import upc as upc_svc
from tests import conftest
from tests.conftest import _create_user, signed_in
from tests.test_board_games import CATAN_EAN, _candidates, _catan_meta
from tests.test_scan_music import CODE, MBID, _release, _summary

ISBN = "9780306406157"
ISSUE = "977228014790460066"
BOOK = {"title": "Dune <script>x</script>", "subtitle": "The first book", "authors": "Frank Herbert",
        "publisher": "Chilton", "publish_year": 1965, "page_count": 412, "description": "Sand.",
        "series_name": "Dune", "series_position": 1.0, "language": "en",
        "cover_url": "https://covers.openlibrary.org/b/id/42-L.jpg", "cover_id": 42}


def _insert_item(db, *args, **kwargs):
    item_id = conftest._insert_item(db, *args, **kwargs)
    db.commit()  # G48
    return item_id


def _insert_location(db, name):
    location_id = conftest._insert_location(db, name)
    db.commit()
    return location_id


@pytest.fixture
def net(monkeypatch):
    """Every provider a scan may ask, as stand-ins; `calls` names each one asked.

    `net.closed = True` makes any of them fail the test: Add may ask nobody.
    The cover steps are apart, because Add may load a cover."""
    class Net:
        closed = False
        calls = []
        jobs = []
        book = dict(BOOK)
        only = None  # the ISBNs the book providers know; None: all
        source = "openlibrary"
        hc_ids = {}
        product = None
        films = games = releases = board = ()

        def ask(self, name):
            assert not self.closed, f"Add asked {name}"
            self.calls.append(name)

    n = Net()
    n.calls, n.jobs = [], []

    async def lookup(isbn13, token, client, *, google_api_key=None):
        n.ask("books")
        if n.book is None or (n.only is not None and isbn13 not in n.only):
            return None, "manual", {}, provider_result.no_match("openlibrary")
        return dict(n.book), n.source, dict(n.hc_ids), provider_result.found("openlibrary", n.book)

    async def product(code, client):
        n.ask("products")
        if n.product is None:
            return provider_result.no_match("upcitemdb")
        return provider_result.found(
            "upcitemdb", {"title": n.product, "category": None, "brand": None, "images": []})

    async def films(query, key, client, **kwargs):
        n.ask("films")
        return provider_result.found("tmdb", list(n.films)) if n.films else provider_result.no_match("tmdb")

    async def film(tmdb_id, key, client):
        n.ask("film")
        return provider_result.found("tmdb", {"directors": "J. Isaac", "duration_mins": 93})

    async def games(query, cid, secret, client, platform=None, limit=10):
        n.ask("games")
        return provider_result.found("igdb", list(n.games)) if n.games else provider_result.no_match("igdb")

    async def releases(code, client, **kwargs):
        n.ask("releases")
        if not n.releases:
            return provider_result.no_match("musicbrainz")
        return provider_result.found("musicbrainz", [_summary(x["musicbrainz_release_id"]) for x in n.releases])

    async def release(release_id, client):
        n.ask("release")
        return provider_result.found(
            "musicbrainz", next(x for x in n.releases if x["musicbrainz_release_id"] == release_id))

    async def board_barcode(code, client, *, api_key=None, search=None):
        n.ask("board barcode")
        return provider_result.found("gameupc", {"name": "Catan", "candidates": n.board})

    async def board_game(bgg_id, token, client, **kwargs):
        n.ask("board game")
        return provider_result.found("bgg", _catan_meta())

    async def board_games(ids, token, client):
        n.ask("board games")
        return provider_result.found("bgg", [{**_catan_meta(), "bgg_id": i} for i in ids])

    # The cover steps, which Add may take: each leaves its address with the jobs.
    async def picture(item_id, url, client, **kwargs):
        n.jobs.append(url)

    async def artwork(release_id, client):
        n.jobs.append(release_id)
        return provider_result.found("coverartarchive", [], status=404)

    for key in ("TMDB_API_KEY", "IGDB_CLIENT_ID", "IGDB_CLIENT_SECRET"):
        monkeypatch.setenv(key, "0123456789abcdef0123456789abcdef")
    monkeypatch.setattr(items_board_games, "_credentials", lambda: ("token", None))
    monkeypatch.setattr(upcitemdb, "lookup", product)
    monkeypatch.setattr(tmdb, "search_movies", films)
    monkeypatch.setattr(tmdb, "movie_details", film)
    monkeypatch.setattr(igdb, "search_games", games)
    monkeypatch.setattr(musicbrainz, "search_by_barcode", releases)
    monkeypatch.setattr(musicbrainz, "lookup_release", release)
    monkeypatch.setattr(musicbrainz, "cover_art", artwork)
    monkeypatch.setattr(gameupc, "lookup", board_barcode)
    monkeypatch.setattr(bgg, "lookup_game", board_game)
    monkeypatch.setattr(bgg, "fetch_things", board_games)
    monkeypatch.setattr(covers, "_download_to_item", picture)
    monkeypatch.setattr(items_common, "_lookup_metadata", lookup)
    monkeypatch.setattr(cover_queue, "enqueue", lambda item_id, hints=None: n.jobs.append(hints))
    return n


def _scan(client, code=ISBN, media_type="book", mode="add", check="1", url="/api/scan", **more):
    data = {"isbn": code, "media_type": media_type, "mode": mode, **more}
    if check is not None:
        data["check"] = check
    answer = client.post(url, data=data)
    assert answer.status_code == 200
    assert "HX-Trigger" not in answer.headers  # G62
    return answer.text


def _status(page):
    return re.search(r'data-scan-status="([^"]+)"', page).group(1)


def _ticket(page):
    return html_mod.unescape(re.search(r'name="ticket" value="([^"]*)"', page).group(1))


def _add(client, ticket, **more):
    answer = client.post("/api/scan/add", data={"ticket": ticket, **more})
    assert answer.status_code == 200
    assert "HX-Trigger" not in answer.headers
    return answer.text


#: Times and random numbers: they differ between two runs of the same scan.
_MOVING = {"created_at", "updated_at", "scanned_at", "added_at", "deleted_at", "metadata_updated_at"}


def _open():
    return sqlite3.connect(str(config.DATABASE_PATH))


def _everything():
    """Every row of every table, without its times."""
    conn = _open()
    conn.row_factory = sqlite3.Row
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
        return {name: [{k: v for k, v in dict(row).items() if k not in _MOVING}
                       for row in conn.execute(f"SELECT * FROM {name}")] for name in names}
    finally:
        conn.close()


def _copy(old, new):
    old.backup(new)
    return new


def _saved():
    """The database as it is now, for `_rewind`."""
    conn = _open()
    try:
        return _copy(conn, sqlite3.connect(":memory:"))
    finally:
        conn.close()


def _rewind(saved):
    conn = _open()
    try:
        _copy(saved, conn)
    finally:
        conn.close()
        saved.close()


def _files():
    return sorted(p.name for p in config.COVERS_DIR.iterdir()) if config.COVERS_DIR.exists() else []


def _owned(db, item_id):
    return db.execute("SELECT owned FROM items WHERE id = ?", (item_id,)).fetchone()[0]


# --- Each kind of item ------------------------------------------------------


UPC, GAME_UPC = "085391163121", "045496590741"
JASON_X = {"tmdb_id": 11470, "title": "Jason X", "description": "In space.", "publish_year": 2001,
           "cover_url": "https://image.tmdb.org/t/p/w500/x.jpg"}
MARIO = {"title": "Super Mario Bros. Wonder", "description": "Flowers.", "publisher": "Nintendo",
         "developer": "Nintendo EPD", "publish_year": 2023, "series_name": "Super Mario", "platforms": [],
         "cover_url": "https://images.igdb.com/x.jpg"}


def _tracks(n):
    return [{"position": i, "number": f"A{i}", "title": f"Track {i}", "artist_credit": "Alice in Chains",
             "duration_ms": 1000 * i, "musicbrainz_recording_id": str(uuid.UUID(int=i))}
            for i in range(1, n + 1)]


def _sap(tracks=3, mbid=MBID):
    return _release(mbid, media=[{"position": 1, "format": "CD", "title": None, "track_count": tracks,
                                  "tracks": _tracks(tracks)}])


def _film(net):
    net.product, net.films = "Jason X [Blu-ray]", (JASON_X,)
    # The pick is wrong on purpose: this is what the reporters of #340 met.
    return {"code": UPC, "media_type": "book"}


def _console(net):
    net.product = "Sony PlayStation 5 Console"
    return {"code": UPC, "media_type": "auto"}


def _no_provider(net):
    net.product = "A Tale of Two Cities"
    return {"code": UPC, "media_type": "magazine"}


def _game(net):
    net.product, net.games = "Super Mario Bros. Wonder", (MARIO,)
    return {"code": GAME_UPC, "media_type": "video_game", "platform": "switch"}


def _unknown_game(net):
    net.product = "Super Mario Bros. Wonder"
    return {"code": GAME_UPC, "media_type": "video_game"}


def _record(net):
    net.releases = (_sap(),)
    return {"code": CODE, "media_type": "cd"}


def _unknown_record(net):
    net.product = "Alice in Chains - Sap - CD"
    return {"code": CODE, "media_type": "cd"}


def _board_game(net):
    net.board = _candidates((13, "Catan", 84))
    return {"code": CATAN_EAN, "media_type": "board_game"}


def _puzzle(net):
    net.product = "Ravensburger Krypt 1000 Piece Puzzle"
    return {"code": UPC, "media_type": "puzzle"}


#: name -> a function that sets the providers up and returns the scan's fields.
KINDS = {"book": lambda net: {"code": ISBN, "media_type": "book"}, "film": _film, "console": _console,
         "no provider": _no_provider, "game": _game, "unknown game": _unknown_game,
         "record": _record, "unknown record": _unknown_record, "board game": _board_game,
         "puzzle": _puzzle}
#: The type each one files as.
FILED_AS = {"book": "book", "film": "dvd", "console": "dvd", "no provider": "magazine", "game": "video_game",
            "unknown game": "video_game", "record": "cd", "unknown record": "cd", "board game": "board_game",
            "puzzle": "puzzle"}
kinds = pytest.mark.parametrize("kind", list(KINDS))


@kinds
def test_the_check_card_writes_nothing_anywhere(editor_client, db, net, kind):
    """1. The main test: it catches a filing path without the stop."""
    fields = KINDS[kind](net)
    shelf = _insert_location(db, "Shelf A")
    before, files = _everything(), _files()

    page = _scan(editor_client, location_id=shelf, tags="Kids; Signed", **fields)

    assert _status(page) == "scan_check", page
    assert _everything() == before
    assert _files() == files
    assert net.jobs == []
    assert "Shelf A" in page and "Kids, Signed" in page
    assert ' id="' not in page and "autofocus" not in page  # G327, G237
    assert editor_client.get("/api/recent-scans?mode=add").text.count("scan-result") == 0


@kinds
@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_add_files_what_the_scan_without_the_switch_files(editor_client, db, net, kind, mode):
    """2 and 3. The same rows, tags, copy, log and cover job, and no second lookup."""
    fields = KINDS[kind](net)
    shelf = _insert_location(db, "Shelf A")
    settings = {"location_id": shelf, "tags": "Kids; Signed", "reading_status": "want_to_read", "mode": mode}
    start = _saved()

    plain = _scan(editor_client, check=None, **settings, **fields)
    expected, jobs, asked = _everything(), list(net.jobs), len(net.calls)
    net.jobs.clear()
    _rewind(start)

    page = _scan(editor_client, **settings, **fields)
    assert len(net.calls) == 2 * asked
    net.closed = True
    answer = _add(editor_client, _ticket(page))

    assert _status(answer) == _status(plain) == ("wishlisted" if mode == "wishlist" else "added")
    assert answer == plain
    assert _everything() == expected
    assert net.jobs == jobs
    assert expected["items"] and expected["scan_log"] and expected["item_tags"]
    assert expected["items"][0]["media_type"] == FILED_AS[kind]


def _hold(db, fields, media_type, **more):
    """An item that holds the scan's identifier."""
    code = fields["code"]
    slot = {"isbn": code} if isbn_svc.canonical_isbn_pair(code) else {"isbn": None, "upc": upc_svc.normalize_upc(code)}
    return _insert_item(db, "The stored title", media_type=media_type, **slot, **more)


@kinds
def test_an_owned_item_is_a_duplicate_at_once(editor_client, db, net, kind):
    """4."""
    fields = KINDS[kind](net)
    _hold(db, fields, FILED_AS[kind])

    page = _scan(editor_client, **fields)

    assert _status(page) == "duplicate"
    assert "ticket" not in page


@kinds
def test_a_wish_is_bought_by_add_and_not_by_the_scan(editor_client, db, net, kind):
    """5."""
    fields = KINDS[kind](net)
    item_id = _hold(db, fields, FILED_AS[kind], owned=0, wishlisted=True)
    shelf = _insert_location(db, "Shelf A")
    before = _everything()

    page = _scan(editor_client, location_id=shelf, **fields)

    assert _status(page) == "scan_check"
    assert "On your wishlist. Add marks it as owned." in page and "The stored title" in page
    assert _everything() == before

    net.closed = True
    answer = _add(editor_client, _ticket(page))
    assert _status(answer) == "promoted"
    row = db.execute("SELECT owned, location_id FROM items WHERE id = ?", (item_id,)).fetchone()
    assert tuple(row) == (1, shelf)
    assert [r["result"] for r in db.execute("SELECT result FROM scan_log")] == ["promoted"]
    assert _status(_add(editor_client, _ticket(page))) == "duplicate"


@kinds
def test_a_wish_in_wishlist_mode_is_a_duplicate(editor_client, db, net, kind):
    """5."""
    fields = KINDS[kind](net)
    item_id = _hold(db, fields, FILED_AS[kind], owned=0, wishlisted=True)

    assert _status(_scan(editor_client, mode="wishlist", **fields)) == "duplicate"
    assert _owned(db, item_id) == 0


@kinds
def test_an_item_in_trash_comes_back_on_add(editor_client, db, net, kind):
    """6."""
    fields = KINDS[kind](net)
    item_id = _hold(db, fields, FILED_AS[kind])
    with get_db() as conn:
        item_write.trash_item(conn, item_id)
    before = _everything()

    page = _scan(editor_client, **fields)

    assert _status(page) == "scan_check"
    assert "In Trash. Add brings it back as it was." in page
    assert "The stored title" in page 
    assert _everything() == before

    net.closed = True
    assert _status(_add(editor_client, _ticket(page))) == "restored"
    row = db.execute("SELECT title, deleted_at FROM items").fetchall()
    assert [tuple(r) for r in row] == [("The stored title", None)]


@kinds
def test_a_rival_that_was_faster_makes_it_a_duplicate(editor_client, db, net, kind):
    """7."""
    fields = KINDS[kind](net)
    page = _scan(editor_client, **fields)
    _scan(editor_client, check=None, **fields)

    assert _status(_add(editor_client, _ticket(page))) == "duplicate"
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1


@kinds
def test_add_pressed_twice_files_one_item(editor_client, db, net, kind):
    """7."""
    fields = KINDS[kind](net)
    ticket = _ticket(_scan(editor_client, **fields))

    assert _status(_add(editor_client, ticket)) == "added"
    assert _status(_add(editor_client, ticket)) == "duplicate"
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1


def test_an_old_isbn10_row_is_found_live_and_in_trash(editor_client, db, net):
    item_id = _insert_item(db, "Old row", isbn=isbn_svc.isbn13_to_isbn10(ISBN))
    assert _status(_scan(editor_client)) == "duplicate"
    with get_db() as conn:
        item_write.trash_item(conn, item_id)
    page = _scan(editor_client)
    assert "In Trash." in page and "Old row" in page


def test_a_wish_deleted_for_good_meanwhile_says_scan_again(editor_client, db, net):
    item_id = _insert_item(db, "Gone", isbn=ISBN, owned=0, wishlisted=True)
    ticket = _ticket(_scan(editor_client))
    db.execute("DELETE FROM items WHERE id = ?", (item_id,))
    db.commit()

    answer = _add(editor_client, ticket)

    assert _status(answer) == "error" and "no longer valid" in answer


# --- What a ticket is good for ----------------------------------------------


def _signed(key, **claims):
    return jwt.encode(claims, key, algorithm="HS256")


def _claims(ticket):
    return jwt.decode(ticket, options={"verify_signature": False})


def _refused(client, ticket):
    before = _everything()
    answer = _add(client, ticket)
    assert _status(answer) == "error", answer
    assert "This check is no longer valid. Scan the item again." in answer
    assert _everything() == before


def test_a_ticket_that_was_tampered_with_files_nothing(editor_client, db, net):
    """8."""
    ticket = _ticket(_scan(editor_client))
    head, body, tail = ticket.split(".")
    for bad in ("", "x", "a.b.c", ticket[:-4] + "AAAA", f"{head}.{body[:-6]}AAAAAA.{tail}",
                "ü" * 50, "x" * (scan_check.MAX_TICKET + 1)):
        _refused(editor_client, bad)
    claims = _claims(ticket)
    for key in (auth.get_secret_key(), music_match.review_key(), b"another key" * 4):
        _refused(editor_client, _signed(key, **claims))
    _refused(editor_client, _signed(scan_check._key(), **{**claims, "filer": "drop_table"}))
    _refused(editor_client, _signed(scan_check._key(), **{**claims, "exp": int(time.time()) - 1}))
    _refused(editor_client, _signed(scan_check._key(), **{k: v for k, v in claims.items() if k != "exp"}))
    _refused(editor_client, _signed(scan_check._key(), **{k: v for k, v in claims.items() if k != "args"}))
    assert _status(_add(editor_client, _signed(scan_check._key(), **claims))) == "added"


def test_a_ticket_lasts_two_hours(editor_client, net):
    """8."""
    left = _claims(_ticket(_scan(editor_client)))["exp"] - time.time()
    assert 7100 < left <= 7200


def test_a_ticket_is_no_sign_in(editor_client, client, net):
    ticket = _ticket(_scan(editor_client))
    assert auth.decode_token(ticket) is None


def test_a_ticket_is_good_for_one_person_library_and_session(editor_client, client, editor_user, db, net):
    """8."""
    ticket = _ticket(_scan(editor_client))
    claims = _claims(ticket)
    library, person, reader, version = claims["owner"].split(":")
    assert (int(person), reader, version) == (editor_user["id"], "", "1")
    for owner in (f"{int(library) + 1}:{person}:{reader}:{version}",
                  f"{library}:{person}:7:{version}",
                  f"{library}:{person}:{reader}:2"):
        _refused(editor_client, _signed(scan_check._key(), **{**claims, "owner": owner}))

    signed_in(client, _create_user("rival", "Passw0rd!x", "Rival", "editor"))
    _refused(client, ticket)


def test_a_viewer_may_not_add(viewer_client, db):
    """8."""
    answer = viewer_client.post("/api/scan/add", data={"ticket": "x"})
    assert answer.status_code == 403


# --- The settings of the scan -----------------------------------------------


def test_the_settings_are_those_of_the_scan(editor_client, db, net):
    """9."""
    here, there = _insert_location(db, "Here"), _insert_location(db, "There")
    page = _scan(editor_client, location_id=here, tags="Signed", mode="wishlist")
    assert "Add to wishlist: Dune" in page

    _add(editor_client, _ticket(page), location_id=there, tags="Other", mode="add", title="Mine", filer="buy")

    row = db.execute("SELECT id, title, owned, location_id FROM items").fetchone()
    assert (row["title"], row["owned"], row["location_id"]) == (BOOK["title"], 0, here)
    assert lists.is_member(db, lists.WISHLIST, row["id"])
    assert [r["name"] for r in db.execute("SELECT name FROM tags")] == ["Signed"]


def test_a_location_deleted_meanwhile_gives_the_normal_error_card(editor_client, db, net):
    shelf = _insert_location(db, "Here")
    ticket = _ticket(_scan(editor_client, location_id=shelf))
    db.execute("DELETE FROM locations WHERE id = ?", (shelf,))
    db.commit()

    assert _status(_add(editor_client, ticket)) == "error"
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


# --- What the card shows ----------------------------------------------------


def test_the_card_shows_the_record_escaped(editor_client, net):
    """10."""
    page = _scan(editor_client, reading_status="reading")
    assert "<script>" not in page
    assert "Dune &lt;script&gt;x&lt;/script&gt;" in page
    for text in ("The first book", "Frank Herbert", "Chilton · 1965", ISBN, "Reading", "Not added yet"):
        assert text in page, text
    assert 'src="https://covers.openlibrary.org/b/id/42-M.jpg"' in page
    assert "Shelf found only the title." not in page
    assert "you picked" not in page


@pytest.mark.parametrize("address", ["https://evil.example/x.jpg", "http://covers.openlibrary.org/x.jpg",
                                     "javascript:alert(1)"])
def test_a_picture_from_another_host_is_not_shown(editor_client, net, address):
    """10."""
    net.book = {**BOOK, "cover_id": None, "cover_url": address}
    page = _scan(editor_client)
    assert "<img" not in page
    assert not covers.is_allowed_cover_url(address)


def test_hardcovers_picture_is_shown_when_it_is_the_only_one(editor_client, net):
    net.book = {**BOOK, "cover_id": None, "cover_url": None}
    net.hc_ids = {"cover_url": "https://assets.hardcover.app/x.jpg"}
    assert 'src="https://assets.hardcover.app/x.jpg"' in _scan(editor_client)


def test_little_was_found(editor_client, net):
    net.book = {"title": "Dune"}
    assert "Shelf found only the title." in _scan(editor_client)


@pytest.mark.parametrize("failure, said", [
    (provider_result.transport_failed, "Could not reach {}"), (provider_result.rate_limited, "{} is rate-limiting us"),
    (lambda p: provider_result.transport_failed(p, status=503), "{} returned an error"),
    (lambda p: provider_result.rejected(p, status=401), "{} rejected the configured key"),
    (provider_result.no_match, None), (provider_result.no_credential, None)])
@pytest.mark.parametrize("kind, stub, provider, name", [
    ("film", (tmdb, "search_movies"), "tmdb", "TMDb"), ("unknown game", (igdb, "search_games"), "igdb", "IGDB"),
    ("unknown record", (musicbrainz, "search_by_barcode"), "musicbrainz", "MusicBrainz"),
    ("board game", (bgg, "lookup_game"), "bgg", "BGG")])
def test_the_card_says_when_a_source_did_not_answer(editor_client, net, monkeypatch, kind, stub, provider, name,
                                                    failure, said):
    fields = KINDS[kind](net)

    async def failed(*args, **kwargs):
        return failure(provider)

    monkeypatch.setattr(*stub, failed)
    page = _scan(editor_client, **fields)
    assert _status(page) == "scan_check"
    assert ("data-search-status" in page) is bool(said)
    if said:
        assert said.format(name) in page
    if kind != "board game":  # GameUPC knows the players too
        assert "Shelf found only the title." in page


@pytest.mark.parametrize("mode, named", [("add", True), ("wishlist", False)])
def test_a_wish_card_names_no_location_the_page_hides(editor_client, db, net, mode, named):
    page = _scan(editor_client, mode=mode, tags="Signed", location_id=_insert_location(db, "Attic"))
    assert ("Attic" in page) is named and "Signed" in page


@pytest.mark.parametrize("picked, said", [("dvd", True), ("auto", False), ("book", False), ("kids_book", False)])
def test_the_card_says_when_another_type_was_picked(editor_client, net, picked, said):
    page = _scan(editor_client, media_type=picked)
    assert ("Book (you picked DVD / Blu-ray)" in page) is said
    assert ("you picked" in page) is said


def test_a_record_that_is_too_large_is_refused(editor_client, db, net):
    net.book = {**BOOK, "description": "x" * scan_check.MAX_TICKET}
    page = _scan(editor_client)
    assert _status(page) == "error" and "too large" in page
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


# --- Which scans ask --------------------------------------------------------


@pytest.mark.parametrize("check", [None, "", "0", "on", "true"])
def test_without_the_switch_a_scan_files_at_once(editor_client, db, net, check):
    """12."""
    assert _status(_scan(editor_client, check=check)) == "added"


@pytest.mark.parametrize("mode", ["lend", "return", "move", "inventory", "lookup", "quick_rate"])
def test_the_other_modes_never_ask(editor_client, db, net, mode):
    """12."""
    _insert_item(db, "Mine", isbn=ISBN)
    shelf = _insert_location(db, "Shelf A")
    db.execute("INSERT INTO borrowers (name, household_id) VALUES ('Ann', 1)")
    db.commit()
    more = {"location_id": shelf, "borrower_id": 1}
    start = _saved()
    plain = _scan(editor_client, mode=mode, check=None, **more)
    _rewind(start)
    checked = _scan(editor_client, mode=mode, **more)
    random_id = re.compile(r"scan-\d{6}")
    assert random_id.sub("", checked) == random_id.sub("", plain)
    assert _status(checked) != "scan_check"


def test_not_found_and_an_invalid_code_are_as_always(editor_client, net, monkeypatch):
    async def no_preview(isbn13, client):
        return None

    monkeypatch.setattr(items_common, "_fetch_preview_cover", no_preview)
    net.book = None
    assert _status(_scan(editor_client)) == "not_found"
    assert _status(_scan(editor_client, code="9780306406158")) == "error"


# --- Older book barcodes ----------------------------------------------------

#: Tor's barcode for a price, its five digits, and the ISBN they make (#340).
OLD_CODE, DIGITS, OLD_ISBN = "037145006994", "51599", "9780812515992"
#: Bantam's: no real book has proved the publisher number, so its card asks.
UNPROVED_CODE, UNPROVED_ISBN = "07678300395826000", "9780553260007"


def test_the_five_digits_are_no_check_of_the_book_they_name(editor_client, db, net):
    """11."""
    net.only = {OLD_ISBN}
    page = _scan(editor_client, code=OLD_CODE)
    assert _status(page) == "legacy_incomplete"
    assert '<input type="hidden" name="check" value="1">' in page

    page = _scan(editor_client, code=OLD_CODE, legacy_supplement=DIGITS)
    assert _status(page) == "scan_check"
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0

    net.closed = True
    assert _status(_add(editor_client, _ticket(page))) == "added"
    assert db.execute("SELECT isbn FROM items").fetchone()[0] == OLD_ISBN


def test_the_five_digits_card_says_nothing_of_the_check_without_the_switch(editor_client, net):
    assert 'name="check"' not in _scan(editor_client, code=OLD_CODE, check=None)


def test_is_this_the_book_asks_once(editor_client, db, net):
    """11. The card for an unproved match asks already, and its pick files."""
    net.only = {UNPROVED_ISBN}
    page = _scan(editor_client, code=UNPROVED_CODE)
    assert _status(page) == "legacy_ambiguous"
    assert "Is this the book in your hand?" in page
    assert 'name="check"' not in page

    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page))
    answer = editor_client.post("/api/scan", data=fields)
    assert _status(answer.text) == "added"


# --- Music, magazines, and the ways a scan does not ask ---------------------


def test_a_record_too_large_for_its_ticket_asks_with_the_choice_card(editor_client, db, net):
    """15. The pick looks the release up again by its exact id."""
    net.releases = (_sap(tracks=3000),)
    page = _scan(editor_client, code=CODE, media_type="cd")

    assert _status(page) == "music_choice", page
    assert page.count(MBID) >= 1 and "ticket" not in page
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


@pytest.mark.parametrize("front", [True, False])
def test_a_music_card_shows_the_front_cover_musicbrainz_names(editor_client, net, front):
    """Only then, and the card costs no request for it: the browser loads the picture."""
    net.releases = ({**_sap(), "front_cover": front},)
    page = _scan(editor_client, code=CODE, media_type="cd")
    assert "Sap" in page and "Alice in Chains" in page
    assert (f'src="https://coverartarchive.org/release/{MBID}/front-250"' in page) is front
    assert ("<img" in page) is front
    assert net.calls == ["releases", "release"] and net.jobs == []

    assert _status(_add(editor_client, _ticket(page))) == "added"
    assert net.jobs == [MBID]  # the cover steps of every music scan, and no other


def test_a_choice_card_does_not_ask_a_second_time(editor_client, db, net):
    """15. Not for a film, whose title two films carry."""
    net.product = "Jason X [Blu-ray]"
    net.films = (JASON_X, {**JASON_X, "tmdb_id": 2, "publish_year": 1999})
    page = _scan(editor_client, code=UPC, media_type="dvd")
    assert _status(page) == "film_choice", page
    assert 'name="check"' not in page


@pytest.mark.parametrize("mode", ["add", "wishlist"])
def test_a_wished_magazine_issue_is_bought_by_add_alone(editor_client, db, net, mode):
    """5, for the way that reads a printed issue code."""
    item_id = _insert_item(db, "Held Weekly", media_type="magazine", isbn=None, owned=0, wishlisted=True)
    publication = periodical_records.upsert_publication(db, title="Held Weekly")
    periodical_records.link_issue(db, item_id=item_id, publication_id=publication,
                                  barcode_ean=ISSUE[:13], barcode_supplement=ISSUE[13:])
    db.commit()
    before = _everything()

    page = _scan(editor_client, code=ISSUE, media_type="magazine", mode=mode)

    if mode == "wishlist":
        assert _status(page) == "duplicate"
        assert _owned(db, item_id) == 0
        return
    assert _status(page) == "scan_check" and "On your wishlist." in page
    assert _everything() == before
    net.closed = True
    assert _status(_add(editor_client, _ticket(page))) == "promoted"
    assert _owned(db, item_id) == 1


def test_an_owned_magazine_issue_gives_the_card_of_every_scan(editor_client, db, net):
    item_id = _insert_item(db, "Held Weekly", media_type="magazine", isbn=None)
    publication = periodical_records.upsert_publication(db, title="Held Weekly")
    periodical_records.link_issue(db, item_id=item_id, publication_id=publication,
                                  barcode_ean=ISSUE[:13], barcode_supplement=ISSUE[13:])
    db.commit()
    page = _scan(editor_client, code=ISSUE, media_type="magazine")
    assert _status(page) == "duplicate"
    assert page == _scan(editor_client, code=ISSUE, media_type="magazine", check=None)


def test_a_caller_that_does_not_say_check_files_at_once(editor_client, db, net, monkeypatch):
    """13. Only the scan route's own form field turns the check on: a new
    caller of `scan_isbn` that cannot ask must keep filing."""
    seen = []
    real = items.scan_isbn

    async def caller(request: Request):
        seen.append(getattr(request.state, "scan_check", None))
        return await real(
            request, isbn=ISBN, media_type="book", location_id=None, platform="", mode="add",
            borrower_id=None, legacy_confirm_isbn13="", legacy_supplement="", tags="", reading_status="", _=None)

    app = editor_client.app
    routes = list(app.router.routes)
    app.add_api_route("/api/scan-by-hand", caller, methods=["POST"])
    try:
        answer = editor_client.post("/api/scan-by-hand", data={"check": "1"})
    finally:
        app.router.routes[:] = routes
    assert _status(answer.text) == "added"
    assert seen == [None]


def test_shelf_fill_files_at_once_even_when_asked_to_check(editor_client, db, net):
    """14."""
    shelf = _insert_location(db, "Shelf A")
    answer = editor_client.post("/api/shelf-fill/scan", data={
        "isbn": ISBN, "media_type": "book", "location_id": shelf, "check": "1"})
    assert answer.status_code == 200 and "scan_check" not in answer.text
    row = db.execute("SELECT owned, location_id FROM items").fetchone()
    assert tuple(row) == (1, shelf)
