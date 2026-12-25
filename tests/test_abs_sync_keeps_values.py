"""An Audiobookshelf sync writes only the values Audiobookshelf sent."""
import asyncio
import re

import httpx
import pytest
import respx

import app.config
from app.database import get_db
from app.services.audiobookshelf import sync
from app.services.item_write import trash_item
from tests.conftest import _insert_item

ABS = "http://abs.example:13378"
ISBN = "9780000009982"
OTHER_ISBN = "9780000000026"
ASIN = "B00EXAMPLE"
UPC = "0012345678905"
OLD_STAMP = "2000-01-01 00:00:00"

# column -> (ABS metadata key, typed value, value ABS sends, that value stored)
FIELDS = {
    "authors": ("authorName", "Typed Author", "ABS Author", "ABS Author"),
    "narrator": ("narratorName", "Typed Narrator", "ABS Narrator", "ABS Narrator"),
    "isbn": ("isbn", ISBN, OTHER_ISBN, OTHER_ISBN),
    "series_name": ("seriesName", "Typed Series", "ABS Series", "ABS Series"),
    "publisher": ("publisher", "Typed Publisher", "ABS Publisher", "ABS Publisher"),
    "publish_year": ("publishedYear", 1984, "1999", 1999),
    "description": ("description", "Typed text", "ABS text", "ABS text"),
    "duration_mins": ("duration", 77, 7200, 120),
}
TEXT_AND_YEAR = [c for c in FIELDS if c not in ("isbn", "duration_mins")]

BLANKS = (
    [(c, None) for c in FIELDS]
    + [(c, 0 if c == "duration_mins" else "") for c in FIELDS]
    + [(c, "  ") for c in TEXT_AND_YEAR]
    + [("duration_mins", 30)]
)


def _record(abs_id="li_1", title="Book", *, ebook=False, duration=None, **metadata):
    media = {"metadata": {"title": title, **metadata}, "duration": duration}
    media.update({"ebookFormat": "epub"} if ebook else {"numAudioFiles": 1})
    return {"id": abs_id, "media": media}


def _with(column, value):
    return _record(**{FIELDS[column][0]: value})


def _run(*records, on_progress=None, cover=None):
    """One sync against a server listing exactly `records`. Every cover request
    is answered with `cover`, or 404, and recorded in `_run.cover_requests`."""
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ABS}/api/libraries").mock(return_value=httpx.Response(200, json={
            "libraries": [{"id": "lib_audio", "name": "Audiobooks", "mediaType": "book"}]}))
        router.get(f"{ABS}/api/libraries/lib_audio/items").mock(
            return_value=httpx.Response(200, json={"results": list(records)}))
        covers = router.get(url__regex=rf"{ABS}/api/items/[^/]+/cover.*").mock(
            return_value=httpx.Response(200, content=cover) if cover else httpx.Response(404))
        stats = asyncio.run(sync(ABS, "token", on_progress=on_progress))
        _run.cover_requests = covers.call_count
        return stats


def _stats(**counts):
    return {"added": 0, "updated": 0, "unchanged": 0, "skipped": 0, "errors": 0, **counts}


def _seed(db, *, abs_id="li_1", title="Book", isbn=None, media_type="audiobook", **fields):
    """A committed row (G48), linked to ABS unless abs_id is None."""
    item_id = _insert_item(
        db, title=title, isbn=isbn, media_type=media_type, abs_id=abs_id,
        abs_library_id="lib_audio" if abs_id else None, updated_at=OLD_STAMP, **fields)
    db.execute("COMMIT")
    return item_id


def _row(db, item_id):
    return dict(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())


@pytest.mark.parametrize("column,blank", BLANKS)
def test_a_value_abs_lacks_is_kept_and_the_item_is_unchanged(db, column, blank):
    typed = FIELDS[column][1]
    item_id = _seed(db, **{column: typed})

    stats = _run(_with(column, blank))

    row = _row(db, item_id)
    assert row[column] == typed
    assert stats == _stats(unchanged=1)
    assert row["updated_at"] == OLD_STAMP


@pytest.mark.parametrize("column", FIELDS)
def test_a_value_abs_sends_wins(db, column):
    _, typed, sent, stored = FIELDS[column]
    item_id = _seed(db, **{column: typed})

    stats = _run(_with(column, sent))

    assert stats == _stats(updated=1)
    assert _row(db, item_id)[column] == stored


def test_an_edit_between_two_syncs_survives_the_second(db):
    record = _record(authorName="ABS Author", description=None)
    assert _run(record) == _stats(added=1)
    item_id = db.execute("SELECT id FROM items").fetchone()["id"]
    db.execute("UPDATE items SET description = 'Typed text', updated_at = ? WHERE id = ?",
               (OLD_STAMP, item_id))
    db.execute("COMMIT")

    assert _run(record) == _stats(unchanged=1)

    row = _row(db, item_id)
    assert row["description"] == "Typed text"
    assert row["updated_at"] == OLD_STAMP


@pytest.mark.parametrize("stored", ["", None])
def test_a_blank_narrator_in_abs_leaves_a_blank_row_unchanged(db, stored):
    item_id = _seed(db, narrator=stored)

    assert _run(_record(narratorName="")) == _stats(unchanged=1)
    assert _row(db, item_id)["narrator"] == stored


def test_a_new_item_stores_no_value_for_a_blank(db):
    assert _run(_record(narratorName="", publisher=" ", publishedYear=" ",
                        duration=30)) == _stats(added=1)

    row = db.execute(
        "SELECT narrator, publisher, publish_year, duration_mins FROM items").fetchone()
    assert tuple(row) == (None, None, None, None)


def test_a_padded_value_is_stored_as_sent(db):
    item_id = _seed(db, narrator="Old")
    record = _record(narratorName=" Jane Doe ")

    assert _run(record) == _stats(updated=1)
    assert _row(db, item_id)["narrator"] == " Jane Doe "
    assert _run(record) == _stats(unchanged=1)


def test_a_non_string_author_is_stored_as_none_and_the_sync_goes_on(db):
    stats = _run(_record("li_1", "First", author=["A", "B"]), _record("li_2", "Second"))

    assert stats == _stats(added=2)
    rows = db.execute("SELECT title, authors FROM items ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("First", None), ("Second", None)]


@pytest.mark.parametrize("blank", [None, "", "  "])
def test_a_blank_author_name_falls_back_to_author(db, blank):
    item_id = _seed(db)

    _run(_record(authorName=blank, author="Real Author"))

    assert _row(db, item_id)["authors"] == "Real Author"


def test_a_typed_isbn_survives_an_invalid_one_from_abs(db):
    item_id = _seed(db, isbn=ISBN)

    assert _run(_record(isbn="9780000009983")) == _stats(unchanged=1)
    assert _row(db, item_id)["isbn"] == ISBN


def test_an_asin_in_isbn_is_cleared_when_abs_sends_no_isbn(db):
    item_id = _seed(db, isbn=ASIN)

    assert _run(_record()) == _stats(updated=1)
    assert _row(db, item_id)["isbn"] is None


def test_an_item_adopted_by_isbn_keeps_its_own_values(db):
    item_id = _seed(db, abs_id=None, isbn=ISBN, narrator="Typed Narrator",
                    description="Typed text", publish_year=1984)

    assert _run(_record(isbn=ISBN, narratorName="", authorName="ABS Author")) == _stats(updated=1)

    row = _row(db, item_id)
    assert row["abs_id"] == "li_1"
    assert row["authors"] == "ABS Author"
    assert (row["narrator"], row["description"], row["publish_year"]) == (
        "Typed Narrator", "Typed text", 1984)


def test_a_format_change_onto_a_live_twin_is_skipped(db, caplog):
    item_id = _seed(db, isbn=ISBN)
    twin_id = _seed(db, abs_id=None, title="Twin", isbn=ISBN, media_type="ebook")
    before = _row(db, item_id), _row(db, twin_id)
    progress = []

    async def on_progress(current, total, title, status):
        progress.append((title, status))

    with caplog.at_level("WARNING"):
        stats = _run(_record("li_1", ebook=True), _record("li_2", "Next"),
                     on_progress=on_progress)

    assert stats == _stats(skipped=1, added=1)
    assert (_row(db, item_id), _row(db, twin_id)) == before
    assert progress[0] == (f"ISBN conflict with Shelf item {twin_id} — Book ({ISBN})", "skipped")
    assert f"ISBN {ISBN} already belongs" in caplog.text


def test_a_format_change_onto_a_trashed_twin_counts_in_trash(db):
    item_id = _seed(db, isbn=ISBN)
    twin_id = _seed(db, abs_id=None, title="Twin", isbn=ISBN, media_type="ebook")
    trash_item(db, twin_id)
    db.commit()
    before = _row(db, item_id), _row(db, twin_id)

    stats = _run(_record("li_1", ebook=True), _record("li_2", "Next"))

    assert stats == _stats(added=1, in_trash=1)
    assert (_row(db, item_id), _row(db, twin_id)) == before


@pytest.mark.parametrize("upc", [UPC, ""])
def test_a_format_change_onto_a_live_twins_barcode_is_skipped(db, caplog, upc):
    item_id = _seed(db, upc=upc)
    twin_id = _seed(db, abs_id=None, title="Twin", upc=upc, media_type="ebook")
    before = _row(db, item_id), _row(db, twin_id)
    progress = []

    async def on_progress(current, total, title, status):
        progress.append((title, status))

    with caplog.at_level("WARNING"):
        stats = _run(_record("li_1", ebook=True), _record("li_2", "Next"),
                     on_progress=on_progress)

    assert stats == _stats(skipped=1, added=1)
    assert (_row(db, item_id), _row(db, twin_id)) == before
    assert progress[0] == (f"Barcode conflict with Shelf item {twin_id} — Book ({upc})", "skipped")
    assert f"barcode {upc} already belongs to Shelf item {twin_id}" in caplog.text


def test_a_format_change_with_a_free_barcode_updates_the_item(db):
    item_id = _seed(db, upc=UPC)
    _seed(db, abs_id=None, title="Print", upc=UPC, media_type="book")

    assert _run(_record(ebook=True)) == _stats(updated=1)

    row = _row(db, item_id)
    assert (row["upc"], row["media_type"]) == (UPC, "ebook")


def test_a_format_change_onto_a_trashed_twins_barcode_counts_in_trash(db):
    item_id = _seed(db, upc=UPC)
    twin_id = _seed(db, abs_id=None, title="Twin", upc=UPC, media_type="ebook")
    trash_item(db, twin_id)
    db.commit()
    before = _row(db, item_id), _row(db, twin_id)

    stats = _run(_record("li_1", ebook=True), _record("li_2", "Next"))

    assert stats == _stats(added=1, in_trash=1)
    assert (_row(db, item_id), _row(db, twin_id)) == before


def test_an_item_with_no_barcode_is_not_blocked_by_another_with_none(db):
    item_id = _seed(db)
    _seed(db, abs_id=None, title="Other", media_type="ebook")

    assert _run(_record(ebook=True)) == _stats(updated=1)
    assert _row(db, item_id)["media_type"] == "ebook"


def test_a_cleared_asin_does_not_block_a_format_change(db):
    item_id = _seed(db, isbn=ASIN)
    twin_id = _seed(db, abs_id=None, title="Twin", isbn=ASIN, media_type="ebook")

    assert _run(_record(ebook=True)) == _stats(updated=1)

    row = _row(db, item_id)
    assert (row["isbn"], row["media_type"]) == (None, "ebook")
    assert _row(db, twin_id)["isbn"] == ASIN


# --- covers ---------------------------------------------------------------

JPEG = b"\xff\xd8\xff\xe0"
ABS_COVER = JPEG + b"A" * 5000
MY_COVER = JPEG + b"MINE" * 2000


def _seed_with_cover(db, **fields):
    item_id = _seed(db, **fields)
    app.config.COVERS_DIR.mkdir(parents=True, exist_ok=True)
    _cover_file(item_id).write_bytes(MY_COVER)
    db.execute("UPDATE items SET cover_path = ? WHERE id = ?", (f"covers/{item_id}.jpg", item_id))
    db.execute("COMMIT")
    return item_id


def _cover_file(item_id):
    return app.config.COVERS_DIR / f"{item_id}.jpg"


def test_a_changed_item_keeps_its_chosen_cover(db):
    item_id = _seed_with_cover(db, narrator="Old")

    assert _run(_record(narratorName="New"), cover=ABS_COVER) == _stats(updated=1)

    assert _run.cover_requests == 0
    assert _cover_file(item_id).read_bytes() == MY_COVER


def test_an_adopted_item_keeps_its_chosen_cover(db):
    item_id = _seed_with_cover(db, abs_id=None, isbn=ISBN)

    assert _run(_record(isbn=ISBN), cover=ABS_COVER) == _stats(updated=1)

    assert _row(db, item_id)["abs_id"] == "li_1"
    assert _run.cover_requests == 0
    assert _cover_file(item_id).read_bytes() == MY_COVER


@pytest.mark.parametrize("sent,counted", [("Old", "unchanged"), ("New", "updated")])
def test_an_item_without_a_cover_gets_one(db, sent, counted):
    item_id = _seed(db, narrator="Old")

    assert _run(_record(narratorName=sent), cover=ABS_COVER) == _stats(**{counted: 1})

    assert _row(db, item_id)["cover_path"] == f"covers/{item_id}.jpg"
    assert _cover_file(item_id).read_bytes() == ABS_COVER


def test_removing_the_cover_and_syncing_takes_the_abs_one(admin_client, db):
    item_id = _seed_with_cover(db)
    record = _record()
    _run(record, cover=ABS_COVER)
    assert _run.cover_requests == 0

    assert admin_client.post(f"/api/items/{item_id}/cover-remove").status_code == 200
    _run(record, cover=ABS_COVER)

    assert _run.cover_requests == 1
    assert _cover_file(item_id).read_bytes() == ABS_COVER


def test_abs_sync_keeps_values_abs_does_not_have(admin_client):
    """Through the edit form: the details and the cover typed there survive."""
    record = _record(duration=3600)
    _run(record, cover=ABS_COVER)
    with get_db() as db:
        item_id = db.execute("SELECT id FROM items").fetchone()[0]
    admin_client.post(
        f"/api/items/{item_id}",
        data={"title": "Book", "description": "my words", "narrator": "Me", "publish_year": "1999"},
        files={"cover": ("c.jpg", MY_COVER, "image/jpeg")}, follow_redirects=False)
    with get_db() as db:
        assert db.execute("SELECT narrator FROM items").fetchone()[0] == "Me", "setup: the edit was saved"

    _run(record, cover=ABS_COVER)

    with get_db() as db:
        row = tuple(db.execute("SELECT description, narrator, publish_year FROM items").fetchone())
    assert row == ("my words", "Me", 1999)
    assert _cover_file(item_id).read_bytes() == MY_COVER


def _stored_year(db):
    return tuple(db.execute("SELECT publish_year, typeof(publish_year) FROM items").fetchone())


@pytest.mark.parametrize("sent,stored", [
    ("2016-12-13", 2016), ("2016-12", 2016), ("2016-12-13T00:00:00.000Z", 2016),
    ("2016", 2016), (2016, 2016), ("800", 800), (800, 800)])
def test_a_publication_date_is_stored_as_its_year(db, sent, stored):
    record = _record(publishedYear=sent)

    assert _run(record) == _stats(added=1)
    assert _stored_year(db) == (stored, "integer")
    assert _run(record) == _stats(unchanged=1)


NO_YEAR = [False, [], {}, 0, -5, 20161213, "20161213", "c. 2023"]


@pytest.mark.parametrize("sent", NO_YEAR, ids=repr)
def test_a_value_that_names_no_year_keeps_the_stored_one(db, sent):
    item_id = _seed(db, publish_year=1984)

    stats = _run(_record(publishedYear=sent), _record("li_2", "Next"))

    assert stats == _stats(unchanged=1, added=1)
    assert _row(db, item_id)["publish_year"] == 1984


@pytest.mark.parametrize("sent", NO_YEAR, ids=repr)
def test_a_value_that_names_no_year_adds_an_item_with_none(db, sent):
    stats = _run(_record(publishedYear=sent), _record("li_2", "Next"))

    assert stats == _stats(added=2)
    rows = db.execute("SELECT title, publish_year FROM items ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("Book", None), ("Next", None)]


def test_a_synced_year_survives_the_edit_form(admin_client):
    """The number input showed a stored date blank, so saving cleared the year."""
    record = _record(publishedYear="2016-12-13")
    _run(record)
    with get_db() as db:
        item_id = db.execute("SELECT id FROM items").fetchone()[0]

    page = admin_client.get(f"/item/{item_id}/edit").text
    tag = re.search(r'<input[^>]*name="publish_year"[^>]*>', page).group(0)
    assert 'type="number"' in tag
    year = re.search(r'value="([^"]*)"', tag).group(1)
    assert year == "2016"
    saved = admin_client.post(f"/api/items/{item_id}", data={"title": "Book", "publish_year": year},
                              follow_redirects=False)
    # A refused save is a 303 too, back to the edit form.
    assert saved.headers["location"] == f"/item/{item_id}", saved.text

    with get_db() as db:
        assert _stored_year(db) == (2016, "integer")
    assert _run(record) == _stats(unchanged=1)


def _run_raw(*items):
    """One sync of raw JSON item texts: httpx's `json=` refuses NaN and 1e400."""
    body = '{"results": [' + ", ".join(items) + "]}"
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ABS}/api/libraries").mock(return_value=httpx.Response(200, json={
            "libraries": [{"id": "lib_audio", "name": "Audiobooks", "mediaType": "book"}]}))
        router.get(f"{ABS}/api/libraries/lib_audio/items").mock(
            return_value=httpx.Response(200, content=body))
        router.get(url__regex=rf"{ABS}/api/items/[^/]+/cover.*").mock(
            return_value=httpx.Response(404))
        return asyncio.run(sync(ABS, "token"))


def _filed(db):
    return {r["abs_id"]: (r["media_type"], r["duration_mins"]) for r in db.execute(
        "SELECT abs_id, media_type, duration_mins FROM items")}


@pytest.mark.parametrize("duration, media_type, minutes", [
    ("-120", "ebook", None),
    ('"3600"', "audiobook", 60),
    ("3600.5", "audiobook", 60),
    ('"abc"', "ebook", None),
    ('"nan"', "ebook", None),
    ("[]", "ebook", None),
    ("[3600]", "ebook", None),
    ("{}", "ebook", None),
    ("true", "ebook", None),
    ("null", "ebook", None),
    ("0", "ebook", None),
    ("NaN", "ebook", None),
    ("1e400", "ebook", None),
    ("1e25", "ebook", None),
    ("1" + "0" * 400, "ebook", None),
    # Under a minute is no length to store, and still audio.
    ("30", "audiobook", None),
])
def test_an_odd_duration_costs_only_itself(db, duration, media_type, minutes):
    odd = ('{"id": "li_odd", "media": {"metadata": {"title": "Odd"}, '
           f'"ebookFormat": "epub", "duration": {duration}}}}}')
    good = '{"id": "li_good", "media": {"metadata": {"title": "Good"}, "duration": 7200}}'

    assert _run_raw(odd, good) == _stats(added=2)
    assert _filed(db) == {"li_odd": (media_type, minutes), "li_good": ("audiobook", 120)}


@pytest.mark.parametrize("count", ['"3"', "[]", "[1]", "{}", "-1", "true", "null", "0", "1.5"])
def test_an_odd_audio_file_count_is_none(db, count):
    odd = ('{"id": "li_odd", "media": {"metadata": {"title": "Odd"}, '
           f'"ebookFormat": "epub", "numAudioFiles": {count}}}}}')
    good = '{"id": "li_good", "media": {"metadata": {"title": "Good"}, "numAudioFiles": 2}}'

    assert _run_raw(odd, good) == _stats(added=2)
    assert _filed(db) == {"li_odd": ("ebook", None), "li_good": ("audiobook", None)}


@pytest.mark.parametrize("key, value, warned", [
    ("isbn", "  ", False), ("isbn", "\t\n", False), ("isbn", "", False), ("isbn", None, False),
    ("asin", "  ", False), ("asin", "\n", False), ("asin", "", False), ("asin", None, False),
    ("isbn", "12345", True), ("isbn", 12345, True), ("isbn", ["x"], True),
    ("asin", "12345", True), ("asin", 12345, True), ("asin", ["x"], True),
    # Diff review codex-M1: a falsy value that is not blank is still a bad one.
    *[(key, odd, True) for key in ("isbn", "asin") for odd in (0, False, [], {})],
])
def test_a_blank_identifier_is_missing_and_a_bad_one_is_named(db, caplog, key, value, warned):
    """A blank one was logged as "not valid" at every sync."""
    assert _run(_record(**{key: value})) == _stats(added=1)
    named = [r for r in caplog.records if f"is not a valid {key.upper()}" in r.getMessage()]
    assert len(named) == warned
    assert db.execute(f"SELECT {key} FROM items").fetchone()[0] is None
