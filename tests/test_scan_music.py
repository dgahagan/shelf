"""A scanned music barcode asks MusicBrainz (issue #251, plan T3).

`items_music_scan` forks `items_common._scan_upc` at three points: an explicit
music type (before UPC Item DB), detected music (after it), and Auto with no
UPC Item DB record. Providers are patched on the modules that define them
(G37): `musicbrainz.search_by_barcode` / `lookup_release` / `cover_art` and
`upcitemdb.lookup`. Each test asserts the stub's own call list as well as the
stored fields, so a pin cannot pass on the request alone (G74).
"""

import pytest

from app import household
from app.database import get_db
from app.services import musicbrainz, provider_result, upcitemdb
from app.services import lists
from app.services import upc as upc_svc
from app.services.item_write import trash_item, update_item_fields
from tests.conftest import _assert_ownership_partition, _insert_borrower, _insert_item, _insert_location
from tests.test_scan_upc_enrichment import _stub_tmdb_search

CODE = "0098707418228"
KEY = upc_svc.normalize_upc(CODE)
MBID = "11111111-1111-1111-1111-111111111111"
MBID_2 = "22222222-2222-2222-2222-222222222222"


def _summary(mbid=MBID, title="Sap", fmt="CD", **over):
    """A search summary: `musicbrainz._search_summary`'s shape, no `media`."""
    summary = {
        "title": title, "artist_credit": "Alice in Chains", "musicbrainz_release_id": mbid,
        "musicbrainz_release_group_id": None, "release_type": "EP", "release_status": "Official",
        "release_date": "1992-02-04", "country": "US", "label": "Columbia",
        "catalog_number": "44K 74269", "barcode": "098707418228", "packaging": None,
        "media_count": 1, "format_summary": fmt,
    }
    summary.update(over)
    return summary


def _release(mbid=MBID, title="Sap", fmt="CD", **over):
    """A full release: `musicbrainz.normalise_release`'s shape."""
    release = {**_summary(mbid, title, fmt), "first_release_date": "1992-02-04",
               "media": [{"position": 1, "format": fmt, "title": None, "track_count": 0, "tracks": []}],
               "source": "musicbrainz"}
    release.update(over)
    return release


@pytest.fixture
def mb(monkeypatch):
    """Patch the MusicBrainz client. Returns a dict of call lists and the
    answers each stub gives; a test sets `search` / `lookup` before scanning."""
    state = {"search": provider_result.no_match("musicbrainz"), "lookup": None,
             "search_calls": [], "lookup_calls": [], "art_calls": []}

    async def _search(barcode, client, **kwargs):
        state["search_calls"].append(barcode)
        return state["search"]

    async def _lookup(release_id, client):
        state["lookup_calls"].append(release_id)
        answer = state["lookup"]
        if answer is None:
            summary = next(r for r in state["search"].payload if r["musicbrainz_release_id"] == release_id)
            return provider_result.found("musicbrainz", _release(release_id, summary["title"],
                                                                 summary["format_summary"]))
        return answer

    async def _art(release_id, client):
        state["art_calls"].append(release_id)
        return provider_result.found("coverartarchive", [], status=404)

    monkeypatch.setattr(musicbrainz, "search_by_barcode", _search)
    monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)
    monkeypatch.setattr(musicbrainz, "cover_art", _art)
    return state


@pytest.fixture
def upc(monkeypatch):
    """Patch `upcitemdb.lookup`; `upc["title"]` is the record's title (None → unknown)."""
    state = {"title": None, "category": None, "calls": [], "offline": False}

    async def _lookup(code, client):
        state["calls"].append(code)
        if state["offline"]:
            return provider_result.transport_failed("upcitemdb")
        if state["title"] is None:
            return provider_result.no_match("upcitemdb")
        return provider_result.found("upcitemdb", {"title": state["title"], "category": state["category"],
                                                   "brand": None, "images": []})

    monkeypatch.setattr(upcitemdb, "lookup", _lookup)
    return state


def _scan(client, media_type, code=CODE, mode="add"):
    return client.post("/api/scan", data={"isbn": code, "media_type": media_type, "mode": mode})


def _row(db):
    return db.execute("SELECT * FROM items WHERE upc = ?", (KEY,)).fetchone()


def _release_rows(db, item_id):
    return db.execute("SELECT musicbrainz_release_id FROM music_releases WHERE item_id = ?",
                      (item_id,)).fetchall()


def _scan_log_count(db):
    return db.execute("SELECT COUNT(*) FROM scan_log").fetchone()[0]


# 1
def test_an_explicit_cd_with_one_match_files_the_release_and_never_asks_upc_item_db(editor_client, db, mb, upc):
    mb["search"] = provider_result.found("musicbrainz", [_summary()])
    upc["title"] = "ALICE IN CHAINS - Sap - CD - Ep - **BRAND NEW/STILL SEALED**"

    resp = _scan(editor_client, "cd")

    assert resp.status_code == 200
    row = _row(db)
    assert row["title"] == "Sap"
    assert row["authors"] == "Alice in Chains"
    assert row["publisher"] == "Columbia"
    assert row["publish_year"] == 1992
    assert row["upc"] == KEY
    assert row["source"] == "musicbrainz"
    assert row["media_type"] == "cd"
    assert [r["musicbrainz_release_id"] for r in _release_rows(db, row["id"])] == [MBID]
    assert upc["calls"] == []
    assert mb["search_calls"] == [CODE]
    assert mb["lookup_calls"] == [MBID]
    assert 'data-scan-status="added"' in resp.text
    assert "Alice in Chains" in resp.text


# 2
def test_an_explicit_vinyl_hint_is_kept_over_the_release_format(editor_client, db, mb, upc):
    mb["search"] = provider_result.found("musicbrainz", [_summary()])

    resp = _scan(editor_client, "vinyl")

    assert resp.status_code == 200
    assert _row(db)["media_type"] == "vinyl"


# 3
def test_auto_detected_as_cd_files_from_musicbrainz_not_the_record_title(editor_client, db, mb, upc):
    upc["title"] = "Alice in Chains - Sap - CD"
    mb["search"] = provider_result.found("musicbrainz", [_summary()])

    resp = _scan(editor_client, "auto")

    assert resp.status_code == 200
    row = _row(db)
    assert row["title"] == "Sap"
    assert row["source"] == "musicbrainz"
    assert row["media_type"] == "cd"
    assert upc["calls"] == [CODE]
    assert mb["search_calls"] == [CODE]


# 4
def test_auto_unknown_to_upc_item_db_files_a_musicbrainz_cd(editor_client, db, mb, upc):
    mb["search"] = provider_result.found("musicbrainz", [_summary()])

    resp = _scan(editor_client, "auto")

    assert resp.status_code == 200
    row = _row(db)
    assert row["media_type"] == "cd"
    assert row["title"] == "Sap"
    # Detection's "filed as DVD" fallback is not the reason this was filed.
    assert "filed as DVD" not in resp.text


def test_auto_unknown_to_upc_item_db_files_a_cd_and_dvd_edition_as_a_cd(editor_client, db, mb, upc):
    """triage codex-R5: a summary's formats are joined, and `"CD, DVD"` as a
    whole infers to nothing."""
    mb["search"] = provider_result.found("musicbrainz", [_summary(fmt="CD, DVD")])
    mb["lookup"] = provider_result.found("musicbrainz", _release(fmt="CD"))

    resp = _scan(editor_client, "auto")

    assert resp.status_code == 200
    assert _row(db)["media_type"] == "cd"


def test_auto_unknown_to_upc_item_db_with_a_non_music_release_reaches_not_found(editor_client, db, mb, upc):
    mb["search"] = provider_result.found("musicbrainz", [_summary(fmt="DVD")])

    resp = _scan(editor_client, "auto")

    assert resp.status_code == 200
    assert 'data-scan-status="not_found"' in resp.text
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
    assert mb["lookup_calls"] == []


def test_auto_unknown_with_a_full_first_page_and_one_music_survivor_asks_instead_of_filing(
        editor_client, db, mb, upc):
    """diff review codex-B1: page 2 may hold another pressing of the barcode (G74)."""
    ids = [f"{n:08d}-0000-0000-0000-000000000000" for n in range(1, 11)]
    mb["search"] = provider_result.found("musicbrainz", [
        _summary(ids[0], fmt="CD")] + [_summary(i, fmt="DVD") for i in ids[1:]])

    resp = _scan(editor_client, "auto")

    assert resp.status_code == 200
    assert 'data-scan-status="music_choice"' in resp.text
    assert resp.text.count('name="release_id"') == 1
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
    assert mb["lookup_calls"] == []


# 5
def test_several_releases_render_the_choice_card_and_file_nothing(editor_client, db, mb, upc):
    mb["search"] = provider_result.found("musicbrainz", [
        _summary(MBID, fmt="CD"), _summary(MBID_2, fmt="12\" Vinyl")])

    resp = _scan(editor_client, "cd")

    assert resp.status_code == 200
    assert 'data-scan-status="music_choice"' in resp.text
    assert resp.text.count('name="release_id"') == 2
    assert f'value="{MBID}"' in resp.text and f'value="{MBID_2}"' in resp.text
    assert f'name="upc" value="{CODE}"' in resp.text
    assert 'hx-post="/api/music/scan-add"' in resp.text
    assert "data-scan-badge" in resp.text
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
    assert _scan_log_count(db) == 0
    assert mb["lookup_calls"] == []


def test_auto_choice_rows_carry_each_releases_own_type(editor_client, db, mb, upc):
    mb["search"] = provider_result.found("musicbrainz", [
        _summary(MBID, fmt="CD"), _summary(MBID_2, fmt="12\" Vinyl")])

    resp = _scan(editor_client, "auto")

    assert resp.text.count('name="media_type" value="cd"') == 1
    assert resp.text.count('name="media_type" value="vinyl"') == 1


def test_a_real_miss_is_an_empty_found_and_files_title_only_with_the_no_match_notice(editor_client, db, mb, upc):
    """triage codex-R3: the live service answers a miss as HTTP 200 with
    `releases: []`, which `search_releases` returns as `found([])`."""
    mb["search"] = provider_result.found("musicbrainz", [])
    upc["title"] = "Kind of Blue - Miles Davis"

    resp = _scan(editor_client, "cd")

    assert resp.status_code == 200
    assert "no MusicBrainz match for this barcode" in resp.text
    row = _row(db)
    assert row["source"] == "upc"
    assert row["media_type"] == "cd"
    assert mb["search_calls"] == [CODE]
    assert mb["lookup_calls"] == []


# 6
@pytest.mark.parametrize("answer, copy", [
    (provider_result.rate_limited("musicbrainz"), "rate-limiting us right now"),
    (provider_result.transport_failed("musicbrainz", status=503), "MusicBrainz returned an error"),
    (provider_result.transport_failed("musicbrainz"), "could not reach MusicBrainz"),
    (provider_result.no_match("musicbrainz"), "no MusicBrainz match for this barcode"),
], ids=["quota", "unavailable", "offline", "no_match"])
def test_each_failure_files_title_only_with_a_named_notice_and_asks_once(
    editor_client, db, mb, upc, answer, copy
):
    mb["search"] = answer
    upc["title"] = "Kind of Blue - Miles Davis"

    resp = _scan(editor_client, "cd")

    assert resp.status_code == 200
    assert copy in resp.text
    row = _row(db)
    assert row["source"] == "upc"
    assert row["media_type"] == "cd"
    assert row["title"] == upcitemdb.search_queries("Kind of Blue - Miles Davis")[0]
    assert _release_rows(db, row["id"]) == []
    assert mb["search_calls"] == [CODE]
    if answer.outcome != "no_match":
        # #253: a re-scan answers "Already in collection" and asks nobody, so
        # the card points at the edit page instead.
        assert "re-scan" not in resp.text.lower()
        assert f'/item/{row["id"]}/edit' in resp.text


# 6b — #253: no retail title and a failed MusicBrainz → the not-found card
# names MusicBrainz and its state, files nothing, and asks once.
_MB_FAILURES = pytest.mark.parametrize("answer, copy, logged", [
    (provider_result.rate_limited("musicbrainz"), "MusicBrainz is rate-limiting us right now", "not_found"),
    (provider_result.transport_failed("musicbrainz"), "Could not reach MusicBrainz", "error"),
    (provider_result.transport_failed("musicbrainz", status=503), "MusicBrainz returned an error", "error"),
], ids=["quota", "offline", "unavailable"])

_MB_FAILURE_COPY = ("MusicBrainz is rate-limiting", "Could not reach MusicBrainz",
                    "MusicBrainz returned an error")


@_MB_FAILURES
@pytest.mark.parametrize("hint", ["cd", "auto"])
def test_no_title_and_a_failed_musicbrainz_renders_a_not_found_card_naming_it(
    editor_client, db, mb, upc, hint, answer, copy, logged
):
    mb["search"] = answer
    upc["title"] = None

    resp = _scan(editor_client, hint)

    assert resp.status_code == 200
    assert 'data-scan-status="not_found"' in resp.text
    assert copy in resp.text
    assert "this may not be a genuine miss" in resp.text
    assert "HX-Trigger" not in resp.headers  # G62
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
    assert mb["search_calls"] == [CODE]
    results = [r["result"] for r in db.execute("SELECT result FROM scan_log WHERE isbn = ?", (KEY,))]
    assert results == [logged]


def test_no_title_and_a_clean_musicbrainz_miss_keeps_todays_not_found_card(
    editor_client, db, mb, upc, monkeypatch
):
    """Today's card is the film path's: the music router hands back `None`.

    A MusicBrainz card with no state renders the same words, so the copy
    alone cannot tell the two apart — the spy on the fall-through can.
    """
    from app.routers import items_film_scan

    mb["search"] = provider_result.no_match("musicbrainz")
    upc["title"] = None
    real_scan_film, film_calls = items_film_scan.scan_film, []

    async def _spy(*args, **kwargs):
        film_calls.append(kwargs.get("upc_norm"))
        return await real_scan_film(*args, **kwargs)

    monkeypatch.setattr(items_film_scan, "scan_film", _spy)

    resp = _scan(editor_client, "cd")

    assert resp.status_code == 200
    assert 'data-scan-status="not_found"' in resp.text
    for line in _MB_FAILURE_COPY:
        assert line not in resp.text
    assert film_calls == [KEY]
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


# 7
def test_an_explicit_cd_whose_record_is_a_dvd_runs_the_film_path(editor_client, db, mb, upc, monkeypatch):
    upc["title"] = "Goodfellas [DVD]"
    monkeypatch.setenv("TMDB_API_KEY", "0123456789abcdef0123456789abcdef")
    tmdb_calls = []

    async def _lookup_by_title(query, key, client, **kwargs):
        tmdb_calls.append(query)
        return provider_result.found("tmdb", {"title": "Goodfellas", "description": "Mob.",
                                              "publish_year": 1990, "cover_url": None})

    _stub_tmdb_search(monkeypatch, _lookup_by_title)

    resp = _scan(editor_client, "cd")

    assert resp.status_code == 200
    row = _row(db)
    assert row["media_type"] == "dvd"
    assert row["source"] == "tmdb"
    assert tmdb_calls
    assert mb["search_calls"] == [CODE]


# 8
@pytest.mark.parametrize("holder_type", ["cd", "book"])
def test_a_release_another_household_holds_is_filed_unbound_and_names_nobody(
        shared_keys, mb, upc, holder_type):
    k = shared_keys
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE items SET media_type = ? WHERE id = ?", (holder_type, k["holder"]))
    mb["search"] = provider_result.found("musicbrainz", [_summary(k["mbid"])])
    with household.household_scope(None), get_db() as db:
        h1_name = db.execute("SELECT name FROM households WHERE id = 1").fetchone()["name"]

    resp = _scan(k["client"], "cd")

    assert resp.status_code == 200
    assert "another library" not in resp.text
    assert k["secret"] not in resp.text
    assert h1_name not in resp.text
    with household.household_scope(None), get_db() as db:
        row = db.execute("SELECT * FROM items WHERE upc = ? AND household_id = 2", (KEY,)).fetchone()
        assert row is not None
        assert row["source"] == "musicbrainz"
        assert db.execute("SELECT COUNT(*) FROM music_releases WHERE item_id = ?",
                          (row["id"],)).fetchone()[0] == 0
        assert db.execute("SELECT item_id FROM music_releases WHERE musicbrainz_release_id = ?",
                          (k["mbid"],)).fetchone()["item_id"] == k["holder"]


# 9
class TestAReleaseThisHouseholdHolds:
    """The release is ours, on a row with no barcode (added through Explore
    with none). The barcode guard misses it; the holder check finds it."""

    def _seed(self, db, **kwargs):
        item_id = _insert_item(db, title="Our Sap", isbn=None, media_type="cd", **kwargs)
        db.execute("INSERT INTO music_releases (item_id, musicbrainz_release_id) VALUES (?, ?)",
                   (item_id, MBID))
        db.commit()
        return item_id

    def test_answers_the_duplicate_card_for_that_row(self, editor_client, db, mb, upc):
        item_id = self._seed(db)
        mb["search"] = provider_result.found("musicbrainz", [_summary()])

        resp = _scan(editor_client, "cd")

        assert resp.status_code == 200
        assert 'data-scan-status="duplicate"' in resp.text
        assert "Our Sap" in resp.text
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
        assert [r["musicbrainz_release_id"] for r in _release_rows(db, item_id)] == [MBID]

    def test_a_trashed_row_is_restored(self, editor_client, db, mb, upc):
        item_id = self._seed(db)
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item_id,))
        db.commit()
        mb["search"] = provider_result.found("musicbrainz", [_summary()])

        resp = _scan(editor_client, "cd")

        assert resp.status_code == 200
        assert db.execute("SELECT deleted_at FROM items WHERE id = ?", (item_id,)).fetchone()[0] is None
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
        assert f"/item/{item_id}" in resp.text

    @pytest.mark.parametrize("deleted_at", [None, "2026-01-02 03:04:05"], ids=["live", "trashed"])
    def test_a_row_that_is_now_a_book_is_not_the_holder(self, editor_client, db, mb, upc, deleted_at):
        book = self._seed(db, owned=0, wishlisted=True)
        db.execute("UPDATE items SET media_type = 'book', deleted_at = ? WHERE id = ?", (deleted_at, book))
        db.commit()
        before = tuple(db.execute("SELECT * FROM items WHERE id = ?", (book,)).fetchone())
        mb["search"] = provider_result.found("musicbrainz", [_summary()])

        resp = _scan(editor_client, "cd")

        assert 'data-scan-status="added"' in resp.text
        row = _row(db)
        assert row["id"] != book and row["media_type"] == "cd"
        assert [r["musicbrainz_release_id"] for r in _release_rows(db, row["id"])] == [MBID]
        assert [r["musicbrainz_release_id"] for r in _release_rows(db, book)] == [None]
        assert tuple(db.execute("SELECT * FROM items WHERE id = ?", (book,)).fetchone()) == before
        assert lists.is_member(db, lists.WISHLIST, book)

    def _wished_then_a_book(self, client, db, mb):
        """A CD wished by a scan, then changed to a book. It keeps its barcode."""
        mb["search"] = provider_result.found("musicbrainz", [_summary()])
        _scan(client, "cd", mode="wishlist")
        book = _row(db)["id"]
        update_item_fields(db, book, {"media_type": "book"})
        db.commit()
        assert _row(db)["upc"] == KEY
        mb["search_calls"].clear()
        return book

    def test_its_own_barcode_files_the_cd_and_leaves_the_book(self, editor_client, db, mb, upc):
        """Diff review codex-B1: the barcode check answered with the book."""
        book = self._wished_then_a_book(editor_client, db, mb)

        cards = [_scan(editor_client, "cd").text for _ in range(3)]

        rows = db.execute("SELECT id, media_type, owned FROM items WHERE upc = ? ORDER BY id", (KEY,)).fetchall()
        assert [(r["media_type"], r["owned"]) for r in rows] == [("book", 0), ("cd", 1)]
        cd = rows[1]["id"]
        assert rows[0]["id"] == book and lists.is_member(db, lists.WISHLIST, book)
        assert [r["musicbrainz_release_id"] for r in _release_rows(db, cd)] == [MBID]
        assert [r["musicbrainz_release_id"] for r in _release_rows(db, book)] == [None]
        assert 'data-scan-status="added"' in cards[0]
        for card in cards[1:]:
            assert 'data-scan-status="duplicate"' in card and f"/item/{cd}" in card
        assert mb["search_calls"] == [CODE]

    @pytest.mark.parametrize("media_type", ["auto", "dvd", "book"])
    def test_another_pick_still_answers_with_the_book(self, editor_client, db, mb, upc, media_type):
        book = self._wished_then_a_book(editor_client, db, mb)

        resp = _scan(editor_client, media_type)

        assert 'data-scan-status="promoted"' in resp.text and f"/item/{book}" in resp.text
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
        assert mb["search_calls"] == [] and upc["calls"] == []

    @pytest.mark.parametrize("cd_first", [True, False])
    @pytest.mark.parametrize("pick,answer", [
        ("auto", "cd"), ("book", "book"), ("cd", "cd"), ("dvd", "cd")])
    def test_an_owned_cd_and_a_wished_book_share_a_barcode(
            self, editor_client, db, mb, upc, pick, answer, cd_first):
        """The picked type answers, else the owned item. A wish is bought only
        when its own type is picked."""
        ids = self._share_a_barcode(editor_client, db, mb, upc, cd_first)

        resp = _scan(editor_client, pick)

        status = "promoted" if answer == "book" else "duplicate"
        assert f'data-scan-status="{status}"' in resp.text and f"/item/{ids[answer]}" in resp.text
        owned = {r["media_type"]: r["owned"] for r in db.execute("SELECT media_type, owned FROM items")}
        assert owned == {"cd": 1, "book": 1 if answer == "book" else 0}
        assert lists.is_member(db, lists.WISHLIST, ids["book"]) is (answer != "book")
        assert mb["search_calls"] == [] and upc["calls"] == []

    @pytest.mark.parametrize("cd_first", [True, False])
    def test_the_modes_for_an_item_you_have_name_the_owned_one(
            self, editor_client, db, mb, upc, cd_first):
        ids = self._share_a_barcode(editor_client, db, mb, upc, cd_first)
        fields = {"borrower_id": _insert_borrower(db), "location_id": _insert_location(db, "Loft")}
        db.commit()

        for mode in ("lookup", "lend", "return", "move"):
            resp = editor_client.post("/api/scan", data={"isbn": CODE, "mode": mode, **fields})
            assert f"/item/{ids['cd']}" in resp.text, mode
        assert [r["item_id"] for r in db.execute("SELECT item_id FROM checkouts")] == [ids["cd"]]

    def test_a_live_wish_is_named_before_an_owned_item_in_trash(self, editor_client, db, mb, upc):
        ids = self._share_a_barcode(editor_client, db, mb, upc, cd_first=True)
        trash_item(db, ids["cd"])
        db.commit()

        resp = editor_client.post("/api/scan", data={"isbn": CODE, "mode": "lookup"})

        assert f"/item/{ids['book']}" in resp.text

    def _share_a_barcode(self, client, db, mb, upc, cd_first):
        """A CD changed to a book keeps its barcode, and the CD filed again takes
        the same one (G303). `cd_first` gives the owned CD the lower id."""
        if cd_first:
            cd = _insert_item(db, title="Sap", isbn=None, media_type="cd", upc=KEY)
            book = _insert_item(db, title="Sap", isbn=None, media_type="book", upc=KEY,
                                owned=0, wishlisted=True)
            db.commit()
        else:
            book = self._wished_then_a_book(client, db, mb)
            _scan(client, "cd")
            cd = db.execute("SELECT id FROM items WHERE media_type = 'cd'").fetchone()["id"]
        rows = db.execute("SELECT id, upc, owned FROM items ORDER BY id").fetchall()
        assert [tuple(r) for r in rows] == sorted([(cd, KEY, 1), (book, KEY, 0)])
        mb["search_calls"].clear()
        upc["calls"].clear()
        return {"book": book, "cd": cd}

    def test_a_row_that_never_held_a_release_still_answers_a_music_pick(self, editor_client, db, mb, upc):
        dvd = _insert_item(db, title="Concert", isbn=None, media_type="dvd", upc=KEY)
        db.commit()

        resp = _scan(editor_client, "cd")

        assert 'data-scan-status="duplicate"' in resp.text and f"/item/{dvd}" in resp.text
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
        assert mb["search_calls"] == [] and upc["calls"] == []

    def test_a_music_row_wins_over_another_row_with_the_barcode(self, editor_client, db, mb, upc):
        _insert_item(db, title="Concert", isbn=None, media_type="book", upc=KEY)
        cd = _insert_item(db, title="Concert", isbn=None, media_type="cd", upc=KEY)
        db.commit()

        resp = _scan(editor_client, "vinyl")

        assert 'data-scan-status="duplicate"' in resp.text and f"/item/{cd}" in resp.text
        assert mb["search_calls"] == []

    def test_a_restore_fetches_artwork_for_the_release_the_row_stays_bound_to(self, editor_client, db, mb, upc):
        """diff review codex-B2: the stored binding (A) survives; B's art is not fetched."""
        item_id = _insert_item(db, title="Our Sap", isbn=None, media_type="cd", upc=KEY)
        db.execute("INSERT INTO music_releases (item_id, musicbrainz_release_id) VALUES (?, ?)",
                   (item_id, MBID))
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item_id,))
        db.commit()
        mb["search"] = provider_result.found("musicbrainz", [_summary(MBID_2)])

        resp = _scan(editor_client, "cd")

        assert resp.status_code == 200
        assert [r["musicbrainz_release_id"] for r in _release_rows(db, item_id)] == [MBID]
        assert mb["art_calls"] == [MBID]

    def test_a_wishlisted_row_is_promoted_in_add_mode(self, editor_client, db, mb, upc):
        item_id = self._seed(db, owned=0, wishlisted=True)
        mb["search"] = provider_result.found("musicbrainz", [_summary()])

        resp = _scan(editor_client, "cd")

        assert resp.status_code == 200
        assert 'data-scan-status="promoted"' in resp.text
        assert db.execute("SELECT owned FROM items WHERE id = ?", (item_id,)).fetchone()["owned"] == 1
        assert not lists.is_member(db, lists.WISHLIST, item_id)
        _assert_ownership_partition(db)


# 10
def test_an_existing_barcode_is_promoted_above_musicbrainz(editor_client, db, mb, upc):
    item_id = _insert_item(db, title="Wished Sap", isbn=None, media_type="cd", upc=KEY,
                           owned=0, wishlisted=True)
    db.commit()

    resp = _scan(editor_client, "cd")

    assert resp.status_code == 200
    assert 'data-scan-status="promoted"' in resp.text
    assert db.execute("SELECT owned FROM items WHERE id = ?", (item_id,)).fetchone()["owned"] == 1
    assert mb["search_calls"] == []
    assert upc["calls"] == []


# 11
def test_a_failed_release_lookup_after_one_match_files_title_only(editor_client, db, mb, upc):
    mb["search"] = provider_result.found("musicbrainz", [_summary()])
    mb["lookup"] = provider_result.transport_failed("musicbrainz", status=503)

    resp = _scan(editor_client, "cd")

    assert resp.status_code == 200
    assert "MusicBrainz returned an error" in resp.text
    row = _row(db)
    # UPC Item DB was never asked (explicit hint), so the summary's title.
    assert row["title"] == "Sap"
    assert row["source"] == "upc"
    assert _release_rows(db, row["id"]) == []
    assert upc["calls"] == []


def test_a_lost_race_after_a_partial_insert_commits_nothing_and_answers_the_duplicate(
    editor_client, db, mb, upc, monkeypatch
):
    """triage codex-R4: an IntegrityError after `insert_item` wrote the row
    (here, from the release save) must roll the whole block back. Caught
    inside `with get_db()`, which commits on a normal exit, the half-written
    item would commit beside the row the re-find answers."""
    import sqlite3

    from app.routers import items_common
    from app.services import music_catalog

    rival_id = _insert_item(db, title="Rival Sap", isbn=None, media_type="cd")
    db.commit()
    mb["search"] = provider_result.found("musicbrainz", [_summary()])

    def _collide(conn, item_id, release):
        raise sqlite3.IntegrityError("UNIQUE constraint failed: music_media.item_id, music_media.position")

    monkeypatch.setattr(music_catalog, "save_release", _collide)
    calls = {"n": 0}

    def _find(conn, key, media_type):
        calls["n"] += 1  # the guard misses; the re-find finds the winner
        return None if calls["n"] == 1 else {"id": rival_id, "title": "Rival Sap"}

    monkeypatch.setattr(items_common, "_find_upc_row", _find)

    resp = _scan(editor_client, "cd")

    titles = [r["title"] for r in db.execute("SELECT title FROM items ORDER BY id")]
    assert titles == ["Rival Sap"], titles
    assert resp.status_code == 200
    assert 'data-scan-status="duplicate"' in resp.text
    assert calls["n"] == 2


# 6c — #269: UPC Item DB unreachable too. A failed MusicBrainz search keeps its
# card (and the manual form); a clean miss or Auto keeps the connectivity card.
@_MB_FAILURES
def test_upc_offline_and_a_failed_musicbrainz_shows_the_musicbrainz_card(
    editor_client, db, mb, upc, answer, copy, logged
):
    mb["search"] = answer
    upc["offline"] = True

    resp = _scan(editor_client, "cd")

    assert resp.status_code == 200
    assert 'data-scan-status="not_found"' in resp.text
    assert copy in resp.text
    assert 'name="title"' in resp.text
    assert "check connectivity" not in resp.text
    assert [r["result"] for r in db.execute("SELECT result FROM scan_log WHERE isbn = ?", (KEY,))] == ["error"]


def test_upc_offline_and_a_clean_musicbrainz_miss_keeps_the_connectivity_card(editor_client, db, mb, upc):
    mb["search"] = provider_result.no_match("musicbrainz")
    upc["offline"] = True

    resp = _scan(editor_client, "cd")

    assert "check connectivity" in resp.text
    assert [r["result"] for r in db.execute("SELECT result FROM scan_log WHERE isbn = ?", (KEY,))] == ["error"]


def test_upc_offline_with_auto_keeps_the_connectivity_card_and_never_asks_musicbrainz(editor_client, mb, upc):
    upc["offline"] = True

    resp = _scan(editor_client, "auto")

    assert "check connectivity" in resp.text
    assert mb["search_calls"] == []
