"""Settings → Data → Maintenance: fetch the series of books that have none."""

import asyncio
import json

import httpx
import pytest
import respx
from starlette.requests import Request

from app import config, household
from app.database import get_db
from app.services import hardcover, provider_result
from tests.conftest import _insert_item

STREAM = "/api/hardcover/series-backfill/stream"


@pytest.fixture
def token(db):
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
    db.execute("COMMIT")


def _answers(monkeypatch, by_isbn, during=None):
    asked = []

    async def lookup(isbn, client, token=None):
        asked.append(isbn)
        if during:
            during()
        answer = by_isbn.get(isbn)
        if isinstance(answer, provider_result.ProviderResult):
            return answer
        if answer is None:
            return provider_result.no_match("hardcover")
        name, position = answer
        return provider_result.found("hardcover", {
            "title": "x", "series_name": name, "series_position": position})

    monkeypatch.setattr(hardcover, "lookup_by_isbn", lookup)
    return asked


def _events(resp):
    return [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]


def _series(db, item_id):
    return tuple(db.execute(
        "SELECT series_name, series_position FROM items WHERE id = ?", (item_id,)).fetchone())


def test_fills_only_books_without_a_series(admin_client, db, token, monkeypatch):
    missing = _insert_item(db, title="Fourth", isbn="9783651025769")
    unknown = _insert_item(db, title="Unknown", isbn="9780000000262")
    alone = _insert_item(db, title="Standalone", isbn="9783442178582")
    typed = _insert_item(db, title="Typed", isbn="9783463406657", series_name="Mine", series_position=7)
    _insert_item(db, title="No ISBN", isbn=None)
    _insert_item(db, title="Film", isbn="9780306406157", media_type="dvd")  # only its type rules it out
    db.execute("COMMIT")
    asked = _answers(monkeypatch, {
        "9783651025769": ("Albin Leclerc", 4), "9783442178582": (None, None),
        "9783463406657": ("Other", 1)})

    events = _events(admin_client.get(STREAM))

    assert asked == ["9783651025769", "9780000000262", "9783442178582"]
    assert [e["status"] for e in events[:-1]] == ["found", "no series", "no series"]
    assert events[-1] == {"type": "done", "success": 1, "failed": 0, "total": 3}
    assert _series(db, missing) == ("Albin Leclerc", 4)
    assert _series(db, unknown) == _series(db, alone) == (None, None)
    assert _series(db, typed) == ("Mine", 7)


def test_a_number_entered_before_and_a_series_entered_meanwhile_both_stay(
        admin_client, db, token, monkeypatch):
    item = _insert_item(db, title="Numbered", isbn="9783651025769", series_position=9)
    db.execute("COMMIT")
    _answers(monkeypatch, {"9783651025769": ("Albin Leclerc", 4)})
    admin_client.get(STREAM)
    assert _series(db, item) == ("Albin Leclerc", 9)

    other = _insert_item(db, title="Raced", isbn="9783463406657")
    db.execute("COMMIT")

    def typed_meanwhile():
        with get_db() as conn:
            conn.execute("UPDATE items SET series_name = 'Typed' WHERE id = ?", (other,))

    _answers(monkeypatch, {"9783463406657": ("Miss Merkel", 1)}, during=typed_meanwhile)
    events = _events(admin_client.get(STREAM))
    assert events[0]["status"] == "skipped" and events[-1]["success"] == 0
    assert _series(db, other) == ("Typed", None)


def test_the_write_reads_the_book_under_the_lock(admin_client, db, token, monkeypatch):
    import app.routers.hardcover as hardcover_router
    from tests.test_intake import _install_lock_probe

    _insert_item(db, title="Locked", isbn="9783651025769")
    db.execute("COMMIT")
    _answers(monkeypatch, {"9783651025769": ("Albin Leclerc", 4)})
    probed = []
    _install_lock_probe(monkeypatch, hardcover_router,
                        lambda sql: "SELECT series_position, media_type" in sql, probed)
    assert _events(admin_client.get(STREAM))[-1]["success"] == 1
    assert len(probed) == 1 and probed[0].startswith("locked"), probed


@pytest.mark.parametrize("answer", [
    provider_result.rejected("hardcover", status=401), provider_result.rate_limited("hardcover")])
def test_a_refusal_stops_the_run_and_keeps_what_was_found(admin_client, db, token, monkeypatch, answer):
    first = _insert_item(db, title="One", isbn="9783651025769")
    _insert_item(db, title="Two", isbn="9783463406657")
    _insert_item(db, title="Three", isbn="9783442178582")
    db.execute("COMMIT")
    asked = _answers(monkeypatch, {"9783651025769": ("Albin Leclerc", 4), "9783463406657": answer})
    events = _events(admin_client.get(STREAM))
    assert len(asked) == 2
    assert events[-1]["type"] == "error" and events[-1]["message"]
    assert _series(db, first) == ("Albin Leclerc", 4)


def test_without_a_token_nothing_is_asked(admin_client, db, monkeypatch):
    _insert_item(db, isbn="9783651025769")
    db.execute("COMMIT")
    asked = _answers(monkeypatch, {})
    assert [e["type"] for e in _events(admin_client.get(STREAM))] == ["error"]
    assert asked == []


def test_owner_only(editor_client):
    assert editor_client.get(STREAM).status_code in (401, 403)


def test_a_viewer_is_refused(viewer_client):
    assert viewer_client.get(STREAM).status_code in (401, 403)


# --- one book's error, and five in a row -----------------------------------------

NO_ANSWER = "Hardcover did not answer five times in a row. Try again later; what was found is saved."
OWN_FAULT = "Series lookup failed — check server logs"
NOT_STARTED = ("This page is open for another person or library. Nothing was started. "
               "Reload the page to go on as you are now.")
RUNNING = "A series lookup is already running in this library."
DOWN = provider_result.transport_failed("hardcover")


def _isbn(n):
    core = f"978{n:09d}"
    return f"{core}{(10 - sum(int(d) * (1, 3)[i % 2] for i, d in enumerate(core)) % 10) % 10}"


def _seed(db, count, household_id=1, first=1):
    """`count` books without a series; {isbn: item id} in id order."""
    books = {_isbn(n): _insert_item(db, title=f"Book {n}", isbn=_isbn(n), household_id=household_id)
             for n in range(first, first + count)}
    db.execute("COMMIT")
    return books


def _raising(monkeypatch, answers):
    """Like `_answers`, but an exception in `answers` is raised."""
    asked = []

    async def lookup(isbn, client, token=None):
        asked.append(isbn)
        answer = answers.get(isbn, provider_result.no_match("hardcover"))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(hardcover, "lookup_by_isbn", lookup)
    return asked


def _found(name, position):
    return provider_result.found("hardcover", {
        "title": "x", "series_name": name, "series_position": position})


def test_one_bad_book_does_not_end_the_run(admin_client, db, token, monkeypatch):
    books = _seed(db, 4)
    one, two, three, four = books
    _raising(monkeypatch, {
        one: RuntimeError("odd answer"),
        two: _found("Unwritable", object()),  # the write refuses this number
        three: _found("Albin Leclerc", 3), four: _found("Miss Merkel", 1)})

    events = _events(admin_client.get(STREAM))

    assert [e["status"] for e in events[:-1]] == ["error", "error", "found", "found"]
    assert events[-1] == {"type": "done", "success": 2, "failed": 2, "total": 4}
    assert [_series(db, i) for i in books.values()] == [
        (None, None), (None, None), ("Albin Leclerc", 3), ("Miss Merkel", 1)]


@pytest.mark.parametrize("failures,message", [
    ([DOWN] * 5, NO_ANSWER), ([RuntimeError("x")] * 5, OWN_FAULT),
    # The message follows the last of the five.
    ([RuntimeError("x")] * 4 + [DOWN], NO_ANSWER), ([DOWN] * 4 + [RuntimeError("x")], OWN_FAULT),
], ids=["no answer", "own fault", "last is no answer", "last is own fault"])
def test_five_failures_in_a_row_end_the_run(admin_client, db, token, monkeypatch, failures, message):
    isbns = list(_seed(db, 8))
    asked = _raising(monkeypatch, dict(zip(isbns, failures)))
    events = _events(admin_client.get(STREAM))
    assert asked == isbns[:5]
    assert [e.get("status") for e in events[:-1]] == ["error"] * 5
    assert events[-1] == {"type": "error", "message": message}


def test_an_answer_between_failures_resets_the_count(admin_client, db, token, monkeypatch):
    isbns = list(_seed(db, 9))
    failing = isbns[:4] + isbns[5:]
    asked = _raising(monkeypatch, dict.fromkeys(failing, DOWN))
    events = _events(admin_client.get(STREAM))
    assert asked == isbns
    assert events[-1] == {"type": "done", "success": 0, "failed": 8, "total": 9}


# --- where the next run begins ---------------------------------------------------

def test_after_five_failures_the_next_run_begins_with_them(admin_client, db, token, monkeypatch):
    isbns = list(_seed(db, 8))
    _raising(monkeypatch, dict.fromkeys(isbns[2:7], DOWN))
    assert _events(admin_client.get(STREAM))[-1]["message"] == NO_ANSWER
    asked = _raising(monkeypatch, {})
    assert _events(admin_client.get(STREAM))[-1]["type"] == "done"
    assert asked == isbns[2:] + isbns[:2]


def test_after_a_full_run_the_next_begins_at_the_first_book(admin_client, db, token, monkeypatch):
    """The full run is itself a resumed one: only that ends on another book than the last."""
    isbns = list(_seed(db, 3))
    _raising(monkeypatch, {isbns[1]: provider_result.rate_limited("hardcover")})
    assert _events(admin_client.get(STREAM))[-1]["type"] == "error"
    for expected in (isbns[1:] + isbns[:1], isbns):
        asked = _raising(monkeypatch, {})
        assert _events(admin_client.get(STREAM))[-1]["type"] == "done"
        assert asked == expected


# --- one run for each library ----------------------------------------------------

async def _start(library=1):
    """The stream's frames, as an iterator the test can leave half-read."""
    from app.routers.hardcover import backfill_series_stream

    request = Request({"type": "http", "query_string": b""})
    with household.household_scope(library):
        response = await backfill_series_stream(request, None, None)
    return response.body_iterator


async def _next(frames):
    return json.loads((await anext(frames))[6:])


async def _rest(frames):
    return [json.loads(f[6:]) async for f in frames]


async def test_a_second_start_is_refused_while_the_first_runs(db, token, monkeypatch):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    mine = list(_seed(db, 3))
    theirs = list(_seed(db, 1, household_id=2, first=50))
    asked = _raising(monkeypatch, {})

    first = await _start()
    assert (await _next(first))["type"] == "progress"
    for _ in range(2):  # a refused start must not free the first run's place
        assert await _rest(await _start()) == [{"type": "error", "message": RUNNING}]
    assert asked == mine[:1]

    assert (await _rest(await _start(library=2)))[-1]["type"] == "done"
    assert asked == mine[:1] + theirs

    assert (await _rest(first))[-1]["type"] == "done"
    assert (await _rest(await _start()))[-1]["type"] == "done"


async def test_a_closed_run_frees_its_place_and_is_picked_up_there(db, token, monkeypatch):
    isbns = list(_seed(db, 4))
    _raising(monkeypatch, {})
    frames = await _start()
    await _next(frames)
    await _next(frames)
    await frames.aclose()

    asked = _raising(monkeypatch, {})
    assert (await _rest(await _start()))[-1]["type"] == "done"
    assert asked == isbns[2:] + isbns[:2]


async def test_a_run_cancelled_during_a_lookup_frees_its_place(db, token, monkeypatch):
    isbns = list(_seed(db, 2))
    waiting = asyncio.Event()

    async def never(isbn, client, token=None):
        waiting.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(hardcover, "lookup_by_isbn", never)
    run = asyncio.create_task(_rest(await _start()))
    await asyncio.wait_for(waiting.wait(), 30)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run

    asked = _raising(monkeypatch, {})
    assert (await _rest(await _start()))[-1]["type"] == "done"
    assert asked == isbns


def test_a_run_ended_by_an_error_frees_its_place(admin_client, db, token, monkeypatch):
    isbns = list(_seed(db, 2))
    _raising(monkeypatch, {isbns[0]: provider_result.rate_limited("hardcover")})
    assert _events(admin_client.get(STREAM))[-1]["type"] == "error"
    asked = _raising(monkeypatch, {})
    assert _events(admin_client.get(STREAM))[-1]["type"] == "done"
    assert asked == isbns


# --- what the messages say -------------------------------------------------------

def test_the_token_messages_name_who_can_help(admin_client, db, monkeypatch):
    isbn, = _seed(db, 1)
    _raising(monkeypatch, {isbn: provider_result.rejected("hardcover", status=401)})
    assert _events(admin_client.get(STREAM)) == [{"type": "error", "message":
        "Shelf has no Hardcover token. A server admin can save one under Settings → Integrations."}]
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('hardcover_token', 'tok')")
    db.execute("COMMIT")
    assert _events(admin_client.get(STREAM)) == [{"type": "error", "message":
        "Hardcover refused the token. A server admin can check it under Settings → Integrations."}]


# --- the book changed while Hardcover was asked ----------------------------------

@pytest.mark.parametrize("change", [
    "isbn = '9783463406657'",
    "media_type = 'dvd'",  # keeps its number, so only the type can stop the write
    "deleted_at = datetime('now')",
], ids=["isbn", "type", "trash"])
def test_a_book_changed_during_the_lookup_gets_nothing(admin_client, db, token, monkeypatch, change):
    item = _insert_item(db, title="Edited", isbn="9783651025769")
    db.execute("COMMIT")

    def edit():
        with get_db() as conn:
            conn.execute(f"UPDATE items SET {change} WHERE id = ?", (item,))

    _answers(monkeypatch, {"9783651025769": ("Old number's series", 4)}, during=edit)
    events = _events(admin_client.get(STREAM))
    assert events[0]["status"] == "skipped"  # Hardcover did know a series
    assert events[-1] == {"type": "done", "success": 0, "failed": 0, "total": 1}
    assert _series(db, item) == (None, None)


def test_only_a_plain_space_counts_as_no_series(admin_client, db, token, monkeypatch):
    """The write asks what the selection asks: SQLite's TRIM, not Python's strip."""
    item = _insert_item(db, title="Edited", isbn="9783651025769")
    db.execute("COMMIT")

    def edit():
        with get_db() as conn:
            conn.execute("UPDATE items SET series_name = ? WHERE id = ?", ("\u00a0", item))

    _answers(monkeypatch, {"9783651025769": ("Albin Leclerc", 4)}, during=edit)
    assert _events(admin_client.get(STREAM))[-1]["success"] == 0
    assert _series(db, item) == ("\u00a0", None)


@pytest.mark.parametrize("owner", ["1:{me}:", "2:{other}:", "", "x"],
                         ids=["other library", "other person", "empty", "junk"])
def test_a_page_drawn_for_another_library_starts_nothing(
        admin_client, admin_user, db, token, monkeypatch, owner):
    """One cookie serves every tab: this owner of both switched to library 2 elsewhere."""
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.execute("INSERT INTO household_members (household_id, user_id, role) VALUES (2, ?, 'owner')",
               (admin_user["id"],))
    mine, theirs = _seed(db, 1), _seed(db, 1, household_id=2, first=2)
    asked = _raising(monkeypatch, {i: _found("S", 1) for i in (*mine, *theirs)})
    admin_client.cookies.set("shelf_library", "2")

    def run(value):
        return _events(admin_client.get(STREAM, params={"page_owner": value},
                                        headers={"Accept": "text/event-stream"}))

    wrong = owner.format(me=admin_user["id"], other=admin_user["id"] + 1)
    assert run(wrong) == [{"type": "error", "message": NOT_STARTED}]
    assert asked == []

    # The page drawn for library 2 starts, and only there.
    assert run(f"2:{admin_user['id']}:")[-1]["success"] == 1
    assert asked == list(theirs)
    assert [_series(db, i) for i in (*mine.values(), *theirs.values())] == [(None, None), ("S", 1)]


def test_another_librarys_book_is_not_asked_for(admin_client, db, token, monkeypatch):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    theirs, = _seed(db, 1, household_id=2).items()
    mine, = _seed(db, 1, first=2)
    asked = _raising(monkeypatch, {theirs[0]: _found("Theirs", 1), mine: _found("Mine", 1)})
    assert _events(admin_client.get(STREAM))[-1]["success"] == 1
    assert asked == [mine]
    assert _series(db, theirs[1]) == (None, None)


@respx.mock
def test_an_answer_with_empty_fields_is_no_series(admin_client, db, token, monkeypatch):
    """Through the real `lookup_by_isbn`: nulls where a series, author and number belong."""
    async def at_once():
        pass

    monkeypatch.setattr(hardcover, "_rate_limit", at_once)
    books = _seed(db, 2)
    entries = [{"series": None, "position": None}], [{"series": {"name": "Kept"}, "position": None}]
    respx.post(config.hardcover_api_url()).mock(side_effect=[
        httpx.Response(200, json={"data": {"editions": [{"id": 1, "book": {
            "id": 2, "title": "T", "contributions": [{"author": None}], "book_series": series}}]}})
        for series in entries])
    events = _events(admin_client.get(STREAM))
    assert [e.get("status") for e in events] == ["no series", "found", None]
    assert [_series(db, i) for i in books.values()] == [(None, None), ("Kept", None)]
