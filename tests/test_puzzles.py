"""The Jigsaw Puzzle media type (#339): its piece count, its scan and its words.

No test here reaches a provider: UPC Item DB is a stand-in, and every other
lookup fails the test.
"""

import csv
import io
import json
import re
import shutil
import sqlite3
import zipfile

import pytest

from app import browse_filters, config
from app.database import MIGRATIONS, SCHEMA, _run_migrations
from app.services import archive, covers, item_write, provider_result, puzzles, title_pairs, upcitemdb
from tests.conftest import _insert_item, bootstrap_sql_before, replay_entry

UPC = "4005556123452"


def _puzzle(db, title="Old Harbour", **fields):
    item_id = _insert_item(db, title=title, isbn=None, media_type="puzzle", **fields)
    db.commit()
    return item_id


def _row(db, title):
    return db.execute("SELECT * FROM items WHERE title = ?", (title,)).fetchone()


class TestPieceCount:
    @pytest.mark.parametrize("value, stored", [
        (None, None), ("", None), ("  ", None), (1, 1), ("1000", 1000), (" 500 ", 500),
        (puzzles.MAX_PIECES, puzzles.MAX_PIECES),
    ])
    def test_what_is_stored(self, value, stored):
        assert puzzles.parse_pieces(value) == stored

    @pytest.mark.parametrize("value", [
        0, "0", -5, "-5", 1.5, "1.5", "1,000", "many", True, "١٠٠", puzzles.MAX_PIECES + 1, "9" * 5000])
    def test_what_is_refused(self, value):
        with pytest.raises(ValueError):
            puzzles.parse_pieces(value)

    @pytest.mark.parametrize("title, count", [
        ("Ravensburger Old Harbour 1000 Piece Jigsaw Puzzle", 1000),
        ("Harbour 1,000-Piece Puzzle", 1000),
        ("Hafen Puzzle 1.000 Teile", 1000),
        ("Port, 500 pièces", 500),
        ("Harbour 1500pc", 1500),
        ("Harbour 500 pcs. (500 Pieces)", 500),
        ("Hafen, 1000-teiliges Puzzle", 1000), ("Hafen 500 tlg.", 500), ("Porto 1000 pz", 1000),
        ("Harbour 300 Large Pieces", 300),
        ("Harbour", None), ("", None), (None, None),
        ("Paris 1889 Puzzle", None),
        ("2 x 500 Piece Puzzles", None),
        ("Set: 300 pieces and 500 pieces", None),
        ("Harbour 0 pieces", None),
        ("Harbour 999999 pieces", None),
        ("A 1000 Pieceful Evening", None),
    ])
    def test_the_count_a_product_name_states(self, title, count):
        assert puzzles.from_title(title) == count

    def test_the_funnel_refuses_a_bad_count_on_insert_and_update(self, db):
        with pytest.raises(item_write.InvalidPieceCount):
            item_write.insert_item(db, title="Old Harbour", media_type="puzzle", piece_count=0)
        item_id = _puzzle(db, piece_count="500")
        with pytest.raises(item_write.InvalidPieceCount):
            item_write.update_item_fields(db, item_id, {"piece_count": "lots"})
        assert _row(db, "Old Harbour")["piece_count"] == 500


def _v152(tmp_path):
    """A database at version 152 holding one board game."""
    conn = sqlite3.connect(str(tmp_path / "v152.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > 152:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)", (version, description))
    conn.executescript(bootstrap_sql_before(152))
    conn.execute("INSERT OR IGNORE INTO households (id, name) VALUES (1, 'Home')")
    conn.execute("INSERT INTO items (title, media_type, upc, notes, min_players, household_id) "
                 "VALUES ('Old Game', 'board_game', '012345678905', 'kept', 2, 1)")
    conn.commit()
    return conn


class TestMigration:
    def test_the_entry(self):
        assert {v: (d, sql) for v, d, sql in MIGRATIONS if v == 153} == {
            153: ("Add items piece count", "ALTER TABLE items ADD COLUMN piece_count INTEGER")}

    def test_an_upgrade_adds_the_column_and_changes_no_row(self, tmp_path):
        conn = _v152(tmp_path)
        try:
            before = dict(conn.execute("SELECT * FROM items").fetchone())
            assert "piece_count" not in before
            _run_migrations(conn)
            after = dict(conn.execute("SELECT * FROM items").fetchone())
            assert after.pop("piece_count") is None
            assert {k: after[k] for k in before} == before
        finally:
            conn.close()


class TestWords:
    def test_status_words(self):
        words = config.status_labels("puzzle")
        assert (words.want, words.doing, words.done, words.again) == (
            "Want to Do", "In progress", "Completed", "Do again")

    def test_brand_and_artist(self):
        assert config.publisher_label("puzzle") == "Brand"
        assert config.publisher_label("board_game") == config.publisher_label(None) == "Publisher"
        assert config.creator_label("puzzle") == "Artist"

    @pytest.mark.parametrize("media_type, heading", [
        ("book", "Add a past read"), ("dvd", "Add a past viewing"), ("video_game", "Add a past play"),
        ("board_game", "Add a past play"), ("puzzle", "Add a past completion")])
    def test_the_form_for_an_earlier_finish_has_the_words_of_the_type(self, admin_client, db, media_type, heading):
        item_id = _insert_item(db, title="Old Harbour", isbn=None, media_type=media_type)
        db.commit()
        page = admin_client.get(f"/item/{item_id}").text
        assert heading in page
        assert ("past read" in page) is (media_type == "book")
        refused = admin_client.post(f"/api/items/{item_id}/reads", data={"started": "2020-01-01", "ended": ""}).text
        assert 'data-testid="read-error"' in refused
        assert ("past read" in refused) is (media_type == "book")
        added = admin_client.post(f"/api/items/{item_id}/reads", data={"started": "", "ended": "2020-01-01"})
        assert ("Read added" in added.headers["HX-Trigger"]) is (media_type == "book")
        assert ("Delete this read?" in added.text) is (media_type == "book")

    @pytest.mark.parametrize("types, words", [
        (["puzzle"], "1 item on this wishlist"), (["board_game", "book"], "2 items on this wishlist"),
        (["book"], "1 book on this wishlist"), (["book", "comic"], "2 books on this wishlist")])
    def test_a_shared_wishlist_says_books_only_of_books(self, admin_client, db, types, words):
        for n, media_type in enumerate(types):
            _insert_item(db, title=f"Wish {n}", isbn=None, media_type=media_type, owned=0, wishlisted=True)
        db.commit()
        admin_client.post("/api/share", data={"scope": "wishlist"})
        token = db.execute("SELECT token FROM share_links").fetchone()[0]
        assert words in admin_client.get(f"/share/{token}").text

    def test_a_finished_puzzle_is_counted_as_completed(self, admin_client, db):
        item_id = _puzzle(db)
        done = admin_client.post(f"/api/items/{item_id}/reading-status", data={"status": "read"})
        assert done.status_code == 200
        for url in ("/stats", "/stats/wrapup"):
            page = admin_client.get(url)
            assert page.status_code == 200
            assert re.search(r"1\s*(</[a-z]+>)?\s*(<[^>]+>)?\s*completed", page.text), url


@pytest.fixture
def upc_db(monkeypatch):
    """UPC Item DB as a stand-in; `asked` lists the codes. Every other host fails."""
    class Stub:
        result = provider_result.no_match("upcitemdb")
        asked = []

        def names(self, title, brand=None):
            self.result = provider_result.found("upcitemdb", {
                "title": title, "brand": brand, "category": None, "images": []})

    stub = Stub()
    stub.asked = []

    async def lookup(code, client):
        stub.asked.append(code)
        return stub.result

    async def refused(self, request, **kwargs):
        raise AssertionError(f"asked {request.url}")

    monkeypatch.setattr(upcitemdb, "lookup", lookup)
    monkeypatch.setattr("httpx.AsyncClient.send", refused)
    return stub


def _scan(client, code=UPC, media_type="puzzle", **more):
    answer = client.post("/api/scan", data={"isbn": code, "media_type": media_type, "mode": "add", **more})
    assert answer.status_code == 200
    return answer.text


class TestScan:
    def test_a_named_barcode_files_the_puzzle(self, editor_client, db, upc_db):
        # A platform in the name must not turn the pick into a video game.
        upc_db.names("Super Mario  500 Piece Puzzle Nintendo Switch", "USAopoly")
        page = _scan(editor_client)
        assert 'data-scan-status="added"' in page
        row = db.execute("SELECT * FROM items").fetchone()
        assert (row["title"], row["media_type"], row["publisher"], row["piece_count"], row["upc"], row["source"]) == (
            "Super Mario 500 Piece Puzzle Nintendo Switch", "puzzle", "USAopoly", 500, UPC, "upc")
        assert upc_db.asked == [UPC]
        assert "no metadata source" not in page

    def test_a_second_scan_is_a_duplicate_and_asks_nobody(self, editor_client, db, upc_db):
        _puzzle(db, upc=UPC)
        assert 'data-scan-status="duplicate"' in _scan(editor_client)
        assert upc_db.asked == []

    def test_an_unknown_barcode_opens_the_form_with_the_barcode_and_the_type(self, editor_client, db, upc_db):
        page = _scan(editor_client)
        assert 'data-scan-status="not_found"' in page
        assert re.search(rf'<input[^>]*name="isbn"[^>]*value="{UPC}"', page)
        assert re.search(r'name="media_type"[^>]*value="puzzle"', page)
        assert 'name="piece_count"' in page and 'placeholder="Brand"' in page
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0

        added = editor_client.post("/api/items/manual", data={
            "isbn": UPC, "title": "Old Harbour", "media_type": "puzzle", "publisher": "Trefl", "piece_count": "1000"})
        assert 'data-scan-status="added"' in added.text
        row = _row(db, "Old Harbour")
        assert (row["upc"], row["publisher"], row["piece_count"]) == (UPC, "Trefl", 1000)

    def test_the_form_of_another_type_has_no_piece_count(self, editor_client, upc_db):
        page = _scan(editor_client, media_type="dvd")
        assert 'data-scan-status="not_found"' in page
        assert 'name="piece_count"' not in page and 'placeholder="Publisher"' in page

    def test_an_unreachable_lookup_says_so_and_files_nothing(self, editor_client, db, upc_db):
        upc_db.result = provider_result.transport_failed("upcitemdb")
        page = _scan(editor_client)
        assert 'data-scan-status="added"' not in page and 'data-scan-status="not_found"' not in page
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0

    @pytest.mark.parametrize("mode", ["add", "wishlist"])
    def test_a_board_game_in_trash_is_found(self, editor_client, db, upc_db, mode):
        item_id = _insert_item(db, title="Old Harbour", isbn=None, media_type="board_game", upc=UPC)
        item_write.trash_item(db, item_id)
        db.commit()
        page = _scan(editor_client, mode=mode)
        assert 'data-scan-status="in_trash"' in page and "Old Harbour" in page
        assert f"/api/trash/items/{item_id}/restore" in page and "to lend, move" not in page
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1

    def test_a_puzzle_in_trash_gets_the_form_which_makes_it_owned(self, editor_client, db, upc_db):
        """The form does more than Restore does; also with a board game in Trash beside it."""
        for kind in ("board_game", "puzzle"):
            item_write.trash_item(db, _insert_item(db, title="Old", isbn=None, media_type=kind, upc=UPC, owned=0))
        db.commit()
        assert 'data-scan-status="not_found"' in _scan(editor_client)

    def test_a_named_puzzle_is_added_beside_a_board_game_in_trash(self, editor_client, db, upc_db):
        item_write.trash_item(db, _insert_item(db, title="Wrong Type", isbn=None, media_type="board_game", upc=UPC))
        db.commit()
        upc_db.names("Old Harbour 1000 Piece Jigsaw Puzzle")
        assert 'data-scan-status="added"' in _scan(editor_client)

    def test_auto_never_guesses_a_puzzle(self, editor_client, db, upc_db, monkeypatch):
        upc_db.names("Old Harbour 1000 Piece Jigsaw Puzzle", "Trefl")
        _scan(editor_client, media_type="auto")
        assert db.execute("SELECT COUNT(*) FROM items WHERE media_type = 'puzzle'").fetchone()[0] == 0

    def test_check_before_adding_shows_the_brand_and_add_keeps_the_pieces(self, editor_client, db, upc_db):
        upc_db.names("Old Harbour 1000 Piece Jigsaw Puzzle", "Trefl")
        page = _scan(editor_client, check="1")
        assert 'data-scan-status="scan_check"' in page and "Trefl" in page
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
        ticket = re.search(r'name="ticket" value="([^"]*)"', page).group(1)
        assert 'data-scan-status="added"' in editor_client.post("/api/scan/add", data={"ticket": ticket}).text
        row = db.execute("SELECT publisher, piece_count, media_type FROM items").fetchone()
        assert tuple(row) == ("Trefl", 1000, "puzzle")

    def test_title_search_says_there_is_none(self, editor_client, upc_db):
        page = editor_client.get("/api/title-search", params={"q": "Harbour", "media_type": "puzzle"})
        assert page.status_code == 200 and "no-title-search" in page.text


class TestAddByHand:
    def _add(self, client, **more):
        return client.post("/api/items/manual", data={"title": "Old Harbour", "media_type": "puzzle", **more}).text

    @pytest.mark.parametrize("value", ["0", "-1", "100001", "many"])
    def test_a_bad_count_adds_nothing_and_says_why(self, editor_client, db, value):
        assert "A piece count is a whole number from 1 to 100,000" in self._add(editor_client, piece_count=value)
        assert _row(db, "Old Harbour") is None

    def test_a_blank_count_is_none(self, editor_client, db):
        self._add(editor_client, piece_count="")
        assert _row(db, "Old Harbour")["piece_count"] is None

    def test_an_isbn_on_a_puzzle_box_keeps_the_chosen_type(self, editor_client, db, monkeypatch):
        monkeypatch.setenv("SHELF_DISABLE_COVER_ENRICH", "1")
        self._add(editor_client, isbn="9780306406157")
        assert _row(db, "Old Harbour")["media_type"] == "puzzle"


class TestEditAndItemPage:
    def _save(self, client, item_id, **more):
        return client.post(f"/api/items/{item_id}", follow_redirects=False, data={
            "title": "Old Harbour", "media_type": "puzzle", **more})

    def test_the_form_has_the_field_and_saves_it(self, editor_client, db):
        item_id = _puzzle(db, piece_count=500)
        page = editor_client.get(f"/item/{item_id}/edit").text
        field = re.search(r'<input[^>]*name="piece_count"[^>]*>', page).group(0)
        assert 'value="500"' in field
        assert "Brand" in page
        self._save(editor_client, item_id, piece_count="1500", publisher="Trefl")
        assert _row(db, "Old Harbour")["piece_count"] == 1500
        self._save(editor_client, item_id, piece_count="")
        assert _row(db, "Old Harbour")["piece_count"] is None

    def test_a_bad_count_is_refused_and_nothing_is_saved(self, editor_client, db):
        item_id = _puzzle(db, piece_count=500)
        answer = self._save(editor_client, item_id, piece_count="100001", publisher="Trefl")
        where = answer.headers.get("location")
        page = editor_client.get(where).text if where else answer.text
        assert "A piece count is a whole number from 1 to 100,000. Nothing was saved." in page
        row = _row(db, "Old Harbour")
        assert (row["piece_count"], row["publisher"]) == (500, None)

    def test_a_form_without_the_field_keeps_the_count(self, editor_client, db):
        item_id = _puzzle(db, piece_count=500)
        self._save(editor_client, item_id, notes="two edges missing")
        assert _row(db, "Old Harbour")["piece_count"] == 500

    def test_the_item_page(self, editor_client, db):
        item_id = _puzzle(db, piece_count=1000, publisher="Trefl")
        page = editor_client.get(f"/item/{item_id}").text
        assert "Pieces:" in page and "Brand:" in page and "Publisher:" not in page
        assert 'data-testid="cover-controls"' not in page
        assert "Want to Do" in page

    def test_the_item_page_of_another_type(self, editor_client, db):
        item_id = _insert_item(db, title="Catan", isbn=None, media_type="board_game", publisher="Kosmos")
        db.commit()
        page = editor_client.get(f"/item/{item_id}").text
        assert "Pieces:" not in page and "Publisher:" in page
        assert 'data-testid="cover-controls"' in page

    async def test_a_cover_search_asks_nobody(self, upc_db):
        result = await covers.search_covers(
            {"media_type": "puzzle", "title": "Old Harbour"}, "Old Harbour", None, creds={})
        assert (result.outcome, result.provider) == ("no_match", "none")

    def test_the_cover_picker_says_there_is_no_source(self, editor_client, db, upc_db):
        item_id = _puzzle(db)
        answer = editor_client.get(f"/api/items/{item_id}/cover-search")
        assert answer.status_code == 200
        assert "Shelf has no cover source for this type" in answer.text

    def test_board_games_become_puzzles_in_bulk_and_keep_their_data(self, admin_client, db):
        item_id = _insert_item(db, title="Harbour", isbn=None, media_type="board_game", upc=UPC, notes="kept")
        db.commit()
        done = admin_client.post("/api/items/bulk-update", json={"item_ids": [item_id], "updates": {"media_type": "puzzle"}})
        assert done.status_code == 200, done.text
        row = _row(db, "Harbour")
        assert (row["media_type"], row["upc"], row["notes"]) == ("puzzle", UPC, "kept")


@pytest.fixture
def shelf_of_puzzles(db):
    for title, pieces in (("Tiny", 99), ("Edge", 499), ("Half", 500), ("Grand", 1000), ("Vast", 2000), ("Nocount", None)):
        _puzzle(db, title=title, piece_count=pieces)
    # A count left on an item whose type changed is not a puzzle's.
    _insert_item(db, title="Exgame", isbn=None, media_type="board_game", piece_count=1000)
    db.commit()


class TestBrowse:
    @pytest.mark.parametrize("value, titles", [
        ("small", {"Tiny", "Edge"}), ("medium", {"Half"}), ("large", {"Grand"}), ("huge", {"Vast"}), ("bogus", set())])
    def test_the_filter(self, admin_client, shelf_of_puzzles, value, titles):
        page = admin_client.get("/api/search", params={"pieces": value}).text
        # The titles in the grid only: the filter options come after it.
        assert {t for t in ("Tiny", "Edge", "Half", "Grand", "Vast", "Nocount", "Exgame")
                if re.search(rf">\s*{t}\s*<", page)} == titles

    def test_the_control_shows_counts(self, admin_client, shelf_of_puzzles):
        page = admin_client.get("/browse").text
        assert 'data-testid="pieces-filter"' in page
        assert "Under 500 pieces (2)" in page and "2,000 or more pieces (1)" in page

    def test_no_control_without_a_counted_puzzle(self, admin_client, db):
        _puzzle(db)
        page = admin_client.get("/browse").text
        assert 'data-testid="pieces-filter"' not in page and 'id="pieces-control"' in page

    def test_the_ranges_leave_no_gap(self):
        bounds = list(puzzles.PIECE_BUCKETS.values())
        assert bounds[0][0] is None and bounds[-1][1] is None
        assert all(low[1] + 1 == high[0] for low, high in zip(bounds, bounds[1:]))
        assert set(puzzles.PIECE_LABELS) == set(puzzles.PIECE_BUCKETS)
        assert "pieces" in {f.name for f in browse_filters.FILTERS}


class TestInAndOut:
    def _import(self, client, text, mode="skip"):
        answer = client.post("/api/import/csv", data={"mode": mode},
                             files={"file": ("x.csv", text.encode(), "text/csv")})
        assert answer.status_code == 200
        return answer.text

    def test_the_csv_carries_it_there_and_back(self, admin_client, db):
        item_id = _puzzle(db, piece_count=1000, publisher="Trefl")
        text = admin_client.get("/api/export/csv").text
        row = next(csv.DictReader(io.StringIO(text)))
        assert (row["media_type"], row["piece_count"], row["publisher"]) == ("puzzle", "1000", "Trefl")
        db.execute("DELETE FROM items WHERE id = ?", (item_id,))
        db.commit()
        self._import(admin_client, text)
        got = _row(db, "Old Harbour")
        assert (got["media_type"], got["piece_count"], got["publisher"]) == ("puzzle", 1000, "Trefl")

    @pytest.mark.parametrize("cell, stored, told", [("500", 500, False), ("", 1000, False), ("0", 1000, False),
                                                    ("many", 1000, True), ("900000", 1000, True),
                                                    ("500.0", 500, False), ('"1,500"', 1500, False),
                                                    ('"1,500.00"', 1500, False), ("0.0", 1000, False),
                                                    ("1.500", 1000, True), ("500.5", 1000, True),
                                                    ('"1,50"', 1000, True)])
    def test_an_update_sets_a_count_it_can_read(self, admin_client, db, cell, stored, told):
        _puzzle(db, piece_count=1000)
        page = self._import(admin_client, f"title,media_type,piece_count\nOld Harbour,puzzle,{cell}\n", "update")
        assert _row(db, "Old Harbour")["piece_count"] == stored
        assert ('"invalid_number"' in page) is told

    def test_the_archive_carries_it_and_an_older_shelf_leaves_only_puzzles_out(self, db, tmp_path, monkeypatch):
        _puzzle(db, piece_count=1000)
        _insert_item(db, title="Dune", isbn="9780306406157")
        db.commit()
        path = tmp_path / "a.zip"
        shutil.copy(archive.build_archive(db), path)
        with zipfile.ZipFile(path) as z:
            library = json.loads(z.read("library.json"))
        assert {i["title"]: i["piece_count"] for i in library["items"]} == {"Old Harbour": 1000, "Dune": None}

        db.execute("DELETE FROM items")
        db.commit()
        with archive.read_archive(path) as reader:
            archive.merge_archive(db, reader)
        db.commit()
        assert _row(db, "Old Harbour")["piece_count"] == 1000

        db.execute("DELETE FROM items")
        db.commit()
        monkeypatch.delitem(config.MEDIA_TYPES, "puzzle")
        with archive.read_archive(path) as reader:
            archive.merge_archive(db, reader)
        assert [r["title"] for r in db.execute("SELECT title FROM items")] == ["Dune"]

    def test_two_piece_counts_of_one_title_are_two_puzzles(self, admin_client, db):
        for pieces in (500, 1000):
            _puzzle(db, piece_count=pieces)
        text = admin_client.get("/api/export/csv").text
        db.execute("DELETE FROM items")
        db.commit()
        self._import(admin_client, text)
        got = db.execute("SELECT piece_count FROM items ORDER BY piece_count").fetchall()
        assert [r[0] for r in got] == [500, 1000]
        assert "piece_count" in title_pairs.HARD
