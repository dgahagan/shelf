"""What follows the reader, what stays the guardian's, and what is refused
while reading as (managed readers, impl plan T8).

Every case runs over HTTP with the `shelf_reading_as` cookie set, as a
browser holding it would. Where a write lands is read from the physical
tables on an unscoped connection; every seed is committed before the first
request (G48). The client fixtures share one TestClient (G173), so a test
that changes who is signed in re-mints the session with `signed_in`.
"""

import asyncio
import contextvars
import io
import json
import re
import zipfile
from datetime import date

import httpx
import pytest
import respx

from app import household
from app.database import get_db, set_setting
from app.services import user_settings
from tests.conftest import _create_reader, _create_user, _insert_item, signed_in

COOKIE = "shelf_reading_as"
THIS_YEAR = date.today().year
TODAY = date.today().isoformat()
REFUSAL = "Switch back to yourself to do this."
MISMATCH = "This plan was previewed for a different person. Preview it again."


# --- helpers ------------------------------------------------------------------


def _physical(sql, params=()):
    with household.household_scope(None), household.user_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(sql, params)]


def _one(sql, params=()):
    rows = _physical(sql, params)
    return rows[0][0] if rows else None


def _state(user, item, col="reading_status"):
    return _one(f"SELECT {col} FROM user_item_state WHERE user_id = ? AND item_id = ?", (user, item))


def _reads(user, item=None):
    if item is None:
        return _physical("SELECT id, item_id, outcome FROM user_reads WHERE user_id = ? ORDER BY id",
                         (user,))
    return _physical("SELECT id, started_at, ended_at, outcome FROM user_reads "
                     "WHERE user_id = ? AND item_id = ? ORDER BY id", (user, item))


def _reading_as(client, reader):
    client.cookies.set(COOKIE, str(reader))


def _back_to_me(client):
    client.cookies.delete(COOKIE)


def _section(page, testid):
    """The markup from `data-testid="<testid>"` to the end of its section."""
    start = page.index(f'data-testid="{testid}"')
    end = page.find("</section>", start)
    return page[start:end if end != -1 else None]


@pytest.fixture
def world(client):
    """Olive (owner, signed in) guards Mia. Each holds personal state on
    their own book; a third book is shared ground with no state at all."""
    owner = _create_user("olive", "password123", "Olive", "admin")
    reader = _create_reader("Mia", guardians=(owner["id"],))
    with get_db() as db:
        olive_book = _insert_item(db, title="Goose Diary", isbn="9780000000309",
                                  reading_status="reading", date_started="2026-01-02",
                                  state_user=owner["id"])
        mia_book = _insert_item(db, title="Rabbit Diary", isbn="9780000000316",
                                reading_status="reading", date_started="2026-01-03",
                                state_user=reader)
        blank = _insert_item(db, title="Plain Book", isbn="9780000000323")
    signed_in(client, owner)
    return {"owner": owner, "reader": reader, "olive_book": olive_book,
            "mia_book": mia_book, "blank": blank}


# --- land on the reader -------------------------------------------------------


def test_a_status_lands_on_the_reader(client, world):
    _reading_as(client, world["reader"])
    resp = client.post(f"/api/items/{world['blank']}/reading-status", data={"status": "read"})
    assert resp.status_code == 200
    assert _state(world["reader"], world["blank"]) == "read"
    assert _state(world["owner"]["id"], world["blank"]) is None


def test_a_rating_lands_on_the_reader(client, world):
    _reading_as(client, world["reader"])
    assert client.post(f"/api/items/{world['blank']}/rating", data={"rating": "8"}).status_code == 200
    assert _state(world["reader"], world["blank"], "rating") == 8
    assert _state(world["owner"]["id"], world["blank"], "rating") is None


def test_reads_are_added_edited_and_deleted_on_the_reader(client, world):
    reader, owner, item = world["reader"], world["owner"]["id"], world["blank"]
    _reading_as(client, reader)
    resp = client.post(f"/api/items/{item}/reads", data={"started": "2025-01-01", "ended": "2025-02-01"})
    assert resp.status_code == 200, resp.text
    [(read_id, started, ended, _outcome)] = _reads(reader, item)
    assert (started, ended) == ("2025-01-01", "2025-02-01")
    assert _reads(owner, item) == []

    resp = client.post(f"/api/items/{item}/reads/{read_id}",
                       data={"started": "2025-01-05", "ended": "2025-02-01"})
    assert resp.status_code == 200, resp.text
    assert _reads(reader, item)[0][1] == "2025-01-05"

    resp = client.post(f"/api/items/{item}/reads/{read_id}/delete", data={"entries": "0"})
    assert resp.status_code == 200, resp.text
    assert _reads(reader, item) == []


def test_a_finish_for_several_people_follows_the_guardian_and_shows_the_readers_history(
        client, world):
    reader, owner, item = world["reader"], world["owner"]["id"], world["blank"]
    _reading_as(client, reader)
    resp = client.post(f"/api/items/{item}/finish", data={
        "who": [str(owner), str(reader)], "ended": "2026-03-10", "how": "own", "key": "k" * 22})
    assert resp.status_code == 200, resp.text
    [(read_id, *read)], [(_, *mine)] = _reads(reader, item), _reads(owner, item)
    assert read == mine == [None, "2026-03-10", "finished"]
    # The people offered are the guardian's own; the reads listed are Mia's.
    assert "Olive (you)" in resp.text
    assert re.findall(r'data-read-id="(\d+)"', resp.text) == [str(read_id)]


def test_a_journal_entry_lands_on_the_readers_read(client, world):
    _reading_as(client, world["reader"])
    resp = client.post("/api/journal/entries", data={
        "item_id": str(world["mia_book"]), "entered_on": TODAY, "kind": "note", "body": "mia-note"})
    assert resp.status_code == 200, resp.text
    rows = _physical("SELECT r.user_id FROM reading_entries e JOIN user_reads r ON r.id = e.read_id "
                     "WHERE e.body = 'mia-note'")
    assert rows == [(world["reader"],)]


def test_up_next_lands_on_the_reader(client, world):
    _reading_as(client, world["reader"])
    resp = client.post(f"/api/items/{world['blank']}/up-next", data={"queued": "1"})
    assert resp.status_code == 200, resp.text
    assert _physical("SELECT user_id FROM user_up_next WHERE item_id = ?",
                     (world["blank"],)) == [(world["reader"],)]


def test_the_next_volume_in_a_series_is_the_readers(client, world):
    """Olive has finished two volumes and Mia one, so each is at another place."""
    reader, owner = world["reader"], world["owner"]["id"]
    with get_db() as db:
        one, two, three = (
            _insert_item(db, title=f"Saga {n}", isbn=f"97800000004{n}0", series_name="Saga", series_position=n,
                         **({"reading_status": "read", "state_user": owner} if n < 3 else {}))
            for n in (1, 2, 3))

    def line(page):
        return page.split('data-testid="series-next-volume"')[1].split("</p>")[0]

    assert "#3 Saga 3" in line(client.get("/series/Saga").text)
    _reading_as(client, reader)
    assert client.post(f"/api/items/{one}/reading-status", data={"status": "read"}).status_code == 200
    assert "#2 Saga 2" in line(client.get("/series").text)
    page = client.get("/series/Saga").text
    assert "#2 Saga 2" in line(page) and "Saga 3" not in line(page)

    address = re.search(r'id="up-next-toggle".*?hx-post="([^"]+)"', page, re.S)[1]
    assert address == f"/api/items/{two}/up-next"
    assert client.post(address, data={"queued": "1"}).status_code == 200
    assert _physical("SELECT user_id, item_id FROM user_up_next") == [(reader, two)]

    _back_to_me(client)
    assert "#3 Saga 3" in line(client.get("/series/Saga").text)


def test_the_trip_suggestions_are_the_readers_and_the_list_is_the_librarys(client, world):
    """Olive picks as Mia: Mia's unread books, on the one list of the library."""
    blank = world["blank"]

    def picks():
        return set(re.findall(r'data-testid="trip-pick-(\d+)"', client.get("/trip?plan=1").text))

    with get_db() as db:
        db.execute("UPDATE items SET owned = 1, media_type = 'book'")
    assert client.post(f"/api/items/{blank}/reading-status", data={"status": "read"}).status_code == 200
    mine = picks()
    assert str(blank) not in mine and str(world["mia_book"]) in mine
    _reading_as(client, world["reader"])
    assert str(blank) in picks() and str(world["mia_book"]) not in picks()
    assert client.post("/api/trip/add", data={"item_ids": [blank]}).status_code == 200
    _back_to_me(client)
    assert _physical("SELECT item_id, household_id FROM trip_items") == [(blank, 1)]
    assert f'data-testid="trip-row-{blank}"' in client.get("/trip").text


def test_the_reading_goal_is_the_readers(client, world):
    _reading_as(client, world["reader"])
    resp = client.post("/api/stats/reading-goal",
                       data={"household_id": "1", "year": str(THIS_YEAR), "goal": "12"})
    assert resp.status_code == 200, resp.text
    key = f"reading_goal.1.{THIS_YEAR}"
    assert _physical("SELECT user_id, value FROM user_settings WHERE key = ?", (key,)) == [
        (world["reader"], "12")]


def test_the_shared_reads_choice_is_the_readers(client, world):
    _reading_as(client, world["reader"])
    resp = client.post("/api/stats/count-shared-reads", data={"household_id": "1"})
    assert resp.status_code == 200, resp.text
    assert _physical("SELECT user_id, value FROM user_settings WHERE key = 'count_shared_reads'") == [
        (world["reader"], "0")]


def test_the_quick_rate_scan_mode_lands_on_the_reader(client, world):
    _reading_as(client, world["reader"])
    resp = client.post("/api/scan", data={"isbn": "9780000000323", "mode": "quick_rate"})
    assert b"Marked as read" in resp.content
    assert _state(world["reader"], world["blank"]) == "read"
    assert _state(world["owner"]["id"], world["blank"]) is None


def test_a_csv_imports_reading_fields_land_on_the_reader(client, world):
    _reading_as(client, world["reader"])
    csv_text = ("Title,Author,ISBN13,My Rating,Exclusive Shelf,Date Read,Owned Copies\n"
                "Csv Book,Ann,9780000000330,3,read,2025/05/05,1\n")  # Goodreads
    resp = client.post("/api/import/csv",
                       files={"file": ("in.csv", io.BytesIO(csv_text.encode()), "text/csv")})
    assert resp.status_code == 200, resp.text
    item = _one("SELECT id FROM items WHERE isbn = '9780000000330'")
    assert item is not None
    assert _state(world["reader"], item) == "read"
    assert _state(world["reader"], item, "rating") == 6  # three stars, in half-stars
    assert _state(world["owner"]["id"], item) is None


# --- the portable archive -----------------------------------------------------

_MANIFEST = json.dumps({"format": "shelf-archive", "version": 1,
                        "exported_at": "2026-08-18T00:00:00Z", "app_version": None, "counts": {}})


def _archive(isbn="9780000000347"):
    library = {"items": [{"id": 1, "title": "Archive Book", "isbn": isbn, "media_type": "book"}],
               "reads": [{"item_id": 1, "outcome": "finished", "ended_at": "2024-04-04"}]}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", _MANIFEST)
        zf.writestr("library.json", json.dumps(library))
    return buf.getvalue()


def _preview(client, content=None):
    resp = client.post("/api/import/archive/plan", data={"mode": "skip"},
                       files={"file": ("a.zip", io.BytesIO(content or _archive()), "application/zip")})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _apply(client, upload_id):
    resp = client.post("/api/import/archive/apply", data={"upload_id": upload_id, "mode": "skip"})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _archive_rows():
    return (_physical("SELECT id FROM items WHERE isbn = '9780000000347'"),
            _physical("SELECT user_id, item_id FROM user_reads WHERE ended_at = '2024-04-04'"))


def test_an_archive_import_lands_its_reads_on_the_reader_and_names_them(client, world):
    _reading_as(client, world["reader"])
    planned = _preview(client)
    assert planned["reading_as"] == "Mia"
    report = _apply(client, planned["upload_id"])
    assert report.get("error") is None and report["imported"] == 1
    [(item,)], reads = _archive_rows()
    assert reads == [(world["reader"], item)]


def test_a_preview_drawn_for_yourself_says_so(client, world):
    assert _preview(client)["reading_as"] is None


def _staged():
    from app import config
    root = config.DATA_DIR / "import_staging"
    return sorted(p.name for p in root.iterdir()) if root.is_dir() else []


def _assert_refused_and_staged(client, upload_id):
    before = _archive_rows()
    report = _apply(client, upload_id)
    assert report["error"] == MISMATCH
    assert _archive_rows() == before == ([], [])
    assert any(name.startswith(upload_id) for name in _staged()), _staged()


def test_previewed_as_the_reader_and_applied_as_yourself_is_refused(client, world):
    _reading_as(client, world["reader"])
    upload_id = _preview(client)["upload_id"]
    _back_to_me(client)
    _assert_refused_and_staged(client, upload_id)


def test_previewed_as_yourself_and_applied_as_the_reader_is_refused(client, world):
    upload_id = _preview(client)["upload_id"]
    _reading_as(client, world["reader"])
    _assert_refused_and_staged(client, upload_id)


def test_previewed_as_one_reader_and_applied_as_another_is_refused(client, world):
    other = _create_reader("Theo", guardians=(world["owner"]["id"],))
    _reading_as(client, world["reader"])
    upload_id = _preview(client)["upload_id"]
    _reading_as(client, other)
    _assert_refused_and_staged(client, upload_id)


def test_a_reader_promoted_between_preview_and_apply_is_refused(client, world):
    _reading_as(client, world["reader"])
    upload_id = _preview(client)["upload_id"]
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE users SET managed = 0, username = 'mia' WHERE id = ?", (world["reader"],))
    # The cookie is now stale: the apply runs as Olive, not as Mia.
    _assert_refused_and_staged(client, upload_id)


def test_a_staged_plan_with_no_recorded_person_is_refused(client, world):
    from app.services import import_staging
    upload_id = _preview(client)["upload_id"]
    plan = import_staging.load_plan(upload_id, 1, world["owner"]["id"])
    plan.pop("drawn_for")
    import_staging.save_plan(upload_id, plan)
    _assert_refused_and_staged(client, upload_id)


def test_an_unchanged_target_applies(client, world):
    upload_id = _preview(client)["upload_id"]
    report = _apply(client, upload_id)
    assert report.get("error") is None and report["imported"] == 1
    [(item,)], reads = _archive_rows()
    assert reads == [(world["owner"]["id"], item)]


def test_an_archive_export_carries_the_readers_reads_and_none_of_the_guardians(client, world):
    _reading_as(client, world["reader"])
    resp = client.get("/api/export/archive")
    assert resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        library = json.loads(zf.read("library.json"))
    assert {r["item_id"] for r in library["reads"]} == {world["mia_book"]}
    by_id = {i["id"]: i for i in library["items"]}
    assert by_id[world["mia_book"]]["reading_status"] == "reading"
    assert by_id[world["olive_book"]].get("reading_status") is None


# The download is bound to the page's person (diff triage codex-B1): the
# Settings link carries `reading_as=`, and a word that is no longer the
# request's person builds no file.


def _export_ids(resp):
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        library = json.loads(zf.read("library.json"))
    return {r["item_id"] for r in library["reads"]}


def _refused_export(resp):
    assert resp.status_code == 409
    assert resp.headers["content-type"].startswith("text/html")
    assert 'data-testid="reading-as-stale"' in resp.text
    assert "zip" not in resp.headers.get("content-type", "")
    assert "content-disposition" not in resp.headers


def test_the_settings_export_link_names_the_pages_person(client, world):
    html = client.get("/settings").text
    assert 'href="/api/export/archive?reading_as=self"' in html
    _reading_as(client, world["reader"])
    html = client.get("/settings").text
    assert f'href="/api/export/archive?reading_as={world["reader"]}"' in html


def test_an_export_drawn_for_yourself_is_refused_while_reading_as(client, world):
    _reading_as(client, world["reader"])
    _refused_export(client.get("/api/export/archive?reading_as=self"))


def test_an_export_drawn_for_the_reader_is_refused_as_yourself(client, world):
    _refused_export(client.get(f"/api/export/archive?reading_as={world['reader']}"))


def test_an_export_whose_word_matches_downloads(client, world):
    resp = client.get("/api/export/archive?reading_as=self")
    assert resp.status_code == 200
    assert _export_ids(resp) == {world["olive_book"]}
    _reading_as(client, world["reader"])
    resp = client.get(f"/api/export/archive?reading_as={world['reader']}")
    assert resp.status_code == 200
    assert _export_ids(resp) == {world["mia_book"]}


def test_an_export_with_no_word_downloads_as_before(client, world):
    resp = client.get("/api/export/archive")
    assert resp.status_code == 200
    assert _export_ids(resp) == {world["olive_book"]}


def test_the_one_shot_archive_import_is_refused_while_reading_as(client, world):
    _reading_as(client, world["reader"])
    resp = client.post("/api/import/archive", data={"mode": "skip"},
                       files={"file": ("a.zip", io.BytesIO(_archive()), "application/zip")})
    assert resp.status_code == 403
    assert resp.json() == {"ok": False, "message": REFUSAL}
    assert _archive_rows() == ([], [])


def test_the_one_shot_archive_import_still_works_for_yourself(client, world):
    resp = client.post("/api/import/archive", data={"mode": "skip"},
                       files={"file": ("a.zip", io.BytesIO(_archive()), "application/zip")})
    assert resp.status_code == 200 and resp.json()["imported"] == 1


# --- show the reader's --------------------------------------------------------


@pytest.fixture
def lives(world):
    """Each person has a finished read this year with a journal entry, and
    one book in Up Next. Titles name whose they are."""
    owner, reader = world["owner"]["id"], world["reader"]
    with household.household_scope(None), get_db() as db:
        for who, prefix, isbns in ((owner, "Goose", ("9780000000354", "9780000000361")),
                                   (reader, "Rabbit", ("9780000000378", "9780000000385"))):
            done = _insert_item(db, title=f"{prefix} Finished", isbn=isbns[0], household_id=1)
            read = db.execute(
                "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
                "VALUES (?, ?, ?, ?, 'finished') RETURNING id",
                (who, done, f"{THIS_YEAR}-01-01", TODAY)).fetchone()[0]
            db.execute("INSERT INTO user_item_state (user_id, item_id, reading_status, date_finished) "
                       "VALUES (?, ?, 'read', ?)", (who, done, TODAY))
            db.execute("INSERT INTO reading_entries (read_id, entered_on, kind, body) "
                       "VALUES (?, ?, 'note', ?)", (read, TODAY, f"{prefix.lower()}-secret-note"))
            queued = _insert_item(db, title=f"{prefix} Queued", isbn=isbns[1], household_id=1)
            db.execute("INSERT INTO user_up_next (user_id, item_id, position) VALUES (?, ?, 1)",
                       (who, queued))
    return world


def test_home_shows_the_readers_reading_and_queue(client, lives):
    _reading_as(client, lives["reader"])
    page = client.get("/").text
    in_progress = _section(page, "home-in-progress")
    assert "Rabbit Diary" in in_progress and "Goose Diary" not in in_progress
    queue = _section(page, "home-up-next")
    assert "Rabbit Queued" in queue and "Goose Queued" not in queue


def _finished_count(page):
    block = page[page.index('data-testid="stats-finished-year"'):]
    return re.search(r'<p class="text-3xl font-bold">(\d+)', block).group(1)


def test_stats_and_the_wrap_up_count_the_readers_reads(client, lives):
    # One finished each; give Olive a second so the counts differ.
    with household.household_scope(None), get_db() as db:
        extra = _insert_item(db, title="Goose Again", isbn="9780000000392", household_id=1)
        db.execute("INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
                   "VALUES (?, ?, ?, ?, 'finished')",
                   (lives["owner"]["id"], extra, f"{THIS_YEAR}-01-01", TODAY))
    assert _finished_count(client.get("/stats").text) == "2"
    _reading_as(client, lives["reader"])
    assert _finished_count(client.get("/stats").text) == "1"
    wrapup = client.get(f"/stats/wrapup?period={THIS_YEAR}").text
    data = wrapup[wrapup.index('data-testid="wrapup-data"'):]
    assert re.search(r'data-wrapup-finished data-count="(\d+)"', data).group(1) == "1"


def test_the_journal_page_shows_the_readers_entries(client, lives):
    _reading_as(client, lives["reader"])
    page = client.get("/journal").text
    assert "rabbit-secret-note" in page and "goose-secret-note" not in page


def test_the_up_next_page_shows_the_readers_queue(client, lives):
    _reading_as(client, lives["reader"])
    page = client.get("/up-next").text
    assert "Rabbit Queued" in page and "Goose Queued" not in page


# --- stay the guardian's ------------------------------------------------------


def test_a_checkout_names_the_guardian_as_lender(client, world):
    from tests.conftest import _insert_borrower
    with get_db() as db:
        borrower = _insert_borrower(db, "Nan")
    _reading_as(client, world["reader"])
    resp = client.post(f"/api/items/{world['blank']}/checkout", data={"borrower_id": str(borrower)},
                       follow_redirects=False)
    assert resp.status_code < 400, resp.text
    assert _physical("SELECT lent_by FROM checkouts WHERE item_id = ?",
                     (world["blank"],)) == [(world["owner"]["id"],)]


def test_a_share_link_names_the_guardian(client, world):
    _reading_as(client, world["reader"])
    resp = client.post("/api/share", data={"scope": "wishlist"}, follow_redirects=False)
    assert resp.status_code < 400, resp.text
    assert _physical("SELECT created_by FROM share_links") == [(world["owner"]["id"],)]


def test_an_invite_names_the_guardian(client, world):
    _reading_as(client, world["reader"])
    resp = client.post("/api/library/invites", data={"role": "viewer"})
    assert resp.status_code == 200, resp.text
    assert _physical("SELECT created_by FROM household_invites") == [(world["owner"]["id"],)]


def test_a_gift_claim_is_the_guardians(client, world):
    gifter = _create_user("gil", "password123", "Gil", "viewer")
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE household_members SET can_see_wishlist = 1 WHERE user_id = ?",
                   (gifter["id"],))
        db.execute("INSERT INTO reader_guardians (household_id, reader_id, guardian_id) "
                   "VALUES (1, ?, ?)", (world["reader"], gifter["id"]))
    with get_db() as db:
        wish = _insert_item(db, title="Wish", isbn="9780000000408", owned=0, wishlisted=True)
    signed_in(client, gifter)
    _reading_as(client, world["reader"])
    resp = client.post(f"/api/gifts/{wish}/claim")
    assert resp.status_code == 200, resp.text
    assert _physical("SELECT claimed_by FROM wishlist_claims WHERE item_id = ?", (wish,)) == [
        (gifter["id"],)]


def test_a_saved_search_is_the_guardians(client, world):
    _reading_as(client, world["reader"])
    resp = client.post("/api/saved-searches", data={"household_id": "1", "name": "Moon", "q": "moon"})
    assert resp.status_code == 200, resp.text
    assert _physical("SELECT user_id FROM saved_searches") == [(world["owner"]["id"],)]


def test_account_writes_are_the_guardians(client, world):
    owner, reader = world["owner"]["id"], world["reader"]
    _reading_as(client, reader)
    assert client.post("/api/account/hardcover", data={"hardcover_token": "olive-token"}).json()["ok"]
    assert client.post("/api/account/start-page", data={"start_page": "browse"}).json()["ok"]
    assert client.post("/api/account/theme", data={"theme": "light"}).json()["ok"]
    assert client.post("/api/account/share-finished/1", data={"on": "1"}).json()["ok"]
    assert _physical("SELECT user_id FROM household_members WHERE share_finished = 1") == [(owner,)]
    # Last: it re-mints the session and rotates the CSRF token.
    assert client.post("/api/account/display-name", data={"display_name": "Olive B"}).status_code == 200
    names = dict(_physical("SELECT id, display_name FROM users WHERE id IN (?, ?)", (owner, reader)))
    assert names == {owner: "Olive B", reader: "Mia"}
    settings = _physical("SELECT user_id, key FROM user_settings WHERE key IN "
                         "('hardcover_token', 'start_page', 'theme') ORDER BY key")
    assert settings == [(owner, "hardcover_token"), (owner, "start_page"), (owner, "theme")]


def test_the_start_page_is_the_guardians(client, world):
    with get_db() as db:
        user_settings.put(db, world["owner"]["id"], "start_page", "browse")
    _reading_as(client, world["reader"])
    resp = client.get("/start", follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"].endswith("/browse")


def test_dismissing_a_newer_shelf_is_the_guardians(client, world):
    """A tab opened before the switch still holds the card's form."""
    with get_db() as db:
        set_setting(db, "update_check", "1")
        set_setting(db, "update_check_answer", json.dumps({"version": "999.0.0", "notes": ""}))
    _reading_as(client, world["reader"])
    resp = client.post("/settings/version/dismiss", data={"version": "999.0.0"}, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/"
    assert _physical("SELECT user_id, value FROM user_settings WHERE key = 'update_check_dismissed'") == [
        (world["owner"]["id"], "999.0.0")]


def test_the_account_page_is_the_guardians(client, world):
    _reading_as(client, world["reader"])
    page = client.get("/account").text
    assert 'data-display-name="Olive"' in page and 'value="olive"' in page
    assert 'data-display-name="Mia"' not in page


ABS = "http://abs.example:13378"


def test_an_audiobookshelf_finished_import_lands_on_the_guardian(client, world, monkeypatch):
    from tests.test_abs_finished_import import _listen, _me, _picks
    monkeypatch.delenv("ABS_URL", raising=False)
    monkeypatch.delenv("ABS_TOKEN", raising=False)
    owner, reader = world["owner"]["id"], world["reader"]
    with get_db() as db:
        set_setting(db, "abs_url", ABS)
        user_settings.put(db, owner, "abs_token", "abs-personal-secret-0123456789")
        user_settings.put(db, owner, "abs_token_url", ABS)
        item = _insert_item(db, title="Heard", isbn=None, abs_id="li_1", media_type="audiobook")
    before, hers = _reads(owner), _reads(reader)
    _reading_as(client, reader)
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ABS}/api/me").mock(return_value=_me(_listen("li_1")))
        page = client.post("/api/account/audiobookshelf/finished").text
        resp = client.post("/api/account/audiobookshelf/import",
                           data={"account_id": "usr_1", "pick": _picks(page)})
    assert resp.status_code == 200, resp.text
    assert [r[1] for r in _reads(owner) if r not in before] == [item]
    assert _reads(reader) == hers


# --- history stays private ----------------------------------------------------


def test_an_owner_who_is_not_a_guardian_cannot_read_as_the_reader(client, lives):
    other = _create_user("otto", "password123", "Otto", "admin")
    signed_in(client, other)
    resp = client.post("/reading-as", data={"reader_id": str(lives["reader"])}, follow_redirects=False)
    assert resp.status_code == 404
    _reading_as(client, lives["reader"])  # a forged cookie is ignored
    for path in ("/", "/journal", "/up-next", "/stats", f"/item/{lives['mia_book']}",
                 f"/stats/wrapup?period={THIS_YEAR}"):
        page = client.get(path).text
        assert "rabbit-secret-note" not in page, path
    home = client.get("/").text
    assert 'data-testid="home-up-next"' not in home  # Otto's own queue is empty
    with zipfile.ZipFile(io.BytesIO(client.get("/api/export/archive").content)) as zf:
        assert json.loads(zf.read("library.json"))["reads"] == []


# --- silent: the background Hardcover push ------------------------------------


def _linked(db, user, isbn):
    return _insert_item(db, title=f"Linked {isbn}", isbn=isbn, hardcover_book_id=7,
                        hardcover_user_book_id=8, reading_status="want_to_read", state_user=user)


def _status_capturing_push(client, item, monkeypatch):
    """Toggle `item`'s status, then run the push the toggle scheduled in the
    context it was scheduled from (the request's scope), to completion."""
    from app.routers import items as items_router
    from app.services import hardcover
    scheduled = []

    def capture(item_id, status):
        scheduled.append((contextvars.copy_context(), item_id))
        return asyncio.sleep(0)

    monkeypatch.setattr(items_router, "_push_status_to_hardcover", capture)
    resp = client.post(f"/api/items/{item}/reading-status", data={"status": "reading"})
    assert resp.status_code == 200
    assert [i for _ctx, i in scheduled] == [item]
    for ctx, item_id in scheduled:
        ctx.run(asyncio.run, hardcover.push_reading_state(item_id))


def test_a_guardians_token_never_carries_the_readers_status(client, world, monkeypatch):
    owner, reader = world["owner"]["id"], world["reader"]
    with get_db() as db:
        user_settings.put(db, owner, "hardcover_token", "olive-token")
        mine = _linked(db, owner, "9780000000415")
        hers = _linked(db, reader, "9780000000422")
    me = httpx.Response(200, json={"data": {"me": [{"id": 1}]}})
    with respx.mock(assert_all_called=False) as router:
        route = router.route().mock(return_value=me)
        _reading_as(client, reader)
        _status_capturing_push(client, hers, monkeypatch)
        assert _state(reader, hers) == "reading"
        assert not route.called
        # The control: the same toggle on her own book reaches Hardcover.
        _back_to_me(client)
        _status_capturing_push(client, mine, monkeypatch)
        assert route.called


# --- refused ------------------------------------------------------------------


def _assert_sse_refusal(resp):
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    frames = [f for f in resp.text.split("\n\n") if f]
    assert len(frames) == 1
    assert json.loads(frames[0].removeprefix("data: ")) == {"type": "error", "message": REFUSAL}


@pytest.fixture
def hc_world(world):
    with get_db() as db:
        user_settings.put(db, world["owner"]["id"], "hardcover_token", "olive-token")
    return world


def test_opening_the_bell_is_refused_while_reading_as(client, world):
    """The notices are the guardian's: opening would mark them as seen."""
    _reading_as(client, world["reader"])
    resp = client.post("/api/notices/open", data={"household_id": "1"})
    assert resp.status_code == 403
    assert resp.json() == {"ok": False, "message": REFUSAL}
    assert _physical("SELECT key FROM user_settings") == []
    _back_to_me(client)
    assert client.post("/api/notices/open", data={"household_id": "1"}).status_code == 200
    assert _physical("SELECT user_id, key FROM user_settings") == [(world["owner"]["id"], "bell_seen.1")]


def test_the_hardcover_push_is_refused_while_reading_as(client, hc_world):
    _reading_as(client, hc_world["reader"])
    with respx.mock(assert_all_called=False) as router:
        route = router.route().mock(return_value=httpx.Response(500))
        resp = client.post(f"/api/hardcover/push/{hc_world['mia_book']}")
    assert resp.status_code == 403
    assert resp.json() == {"ok": False, "message": REFUSAL}
    assert not route.called


@pytest.mark.parametrize("path", ["/api/hardcover/export/stream", "/api/hardcover/import/stream"])
def test_the_hardcover_streams_are_refused_with_one_error_frame(client, hc_world, path):
    _reading_as(client, hc_world["reader"])
    with respx.mock(assert_all_called=False) as router:
        route = router.route().mock(return_value=httpx.Response(500))
        resp = client.get(path, headers={"Accept": "text/event-stream"})
    _assert_sse_refusal(resp)
    assert not route.called


@pytest.mark.parametrize("path", ["/api/hardcover/export/stream", "/api/hardcover/import/stream"])
def test_the_hardcover_streams_are_not_refused_for_yourself(client, hc_world, path):
    with respx.mock(assert_all_called=False) as router:
        router.route().mock(return_value=httpx.Response(500))
        resp = client.get(path, headers={"Accept": "text/event-stream"})
    assert resp.status_code == 200
    assert REFUSAL not in resp.text


# --- no control offers what the routes refuse --------------------------------


def test_the_item_page_hides_the_push_while_reading_as(client, hc_world):
    path = f"/item/{hc_world['mia_book']}"
    assert 'x-data="hardcoverPush"' in client.get(path).text
    _reading_as(client, hc_world["reader"])
    assert 'x-data="hardcoverPush"' not in client.get(path).text
    _back_to_me(client)
    assert 'x-data="hardcoverPush"' in client.get(path).text


def _stream_controls(page):
    return ('data-testid="hc-import"' in page, 'data-testid="hc-export"' in page)


@pytest.mark.parametrize("path", ["/account", "/settings"])
def test_the_streams_controls_hide_while_reading_as(client, hc_world, path):
    assert _stream_controls(client.get(path).text) == (True, True)
    _reading_as(client, hc_world["reader"])
    assert _stream_controls(client.get(path).text) == (False, False)
    _back_to_me(client)
    assert _stream_controls(client.get(path).text) == (True, True)


# --- a reader deleted mid-request ---------------------------------------------


def test_a_reader_deleted_mid_request_answers_as_user_gone_and_keeps_the_session(
        client, world, monkeypatch):
    from app.services import guardians
    original = guardians.acting_reader

    def then_delete(db, user_id, raw):
        reader = original(db, user_id, raw)
        with household.household_scope(None), get_db() as other:
            other.execute("DELETE FROM users WHERE id = ?", (world["reader"],))
        return reader

    monkeypatch.setattr(guardians, "acting_reader", then_delete)
    _reading_as(client, world["reader"])
    resp = client.post(f"/api/items/{world['blank']}/reading-status", data={"status": "read"},
                       follow_redirects=False)
    assert resp.status_code == 401
    assert not any(h.startswith("access_token=") for h in resp.headers.get_list("set-cookie"))
    assert _physical("SELECT user_id FROM user_item_state WHERE item_id = ?", (world["blank"],)) == []
