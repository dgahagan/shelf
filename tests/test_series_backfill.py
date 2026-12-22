"""Settings → Data → Maintenance: fetch the series of books that have none."""

import json

import pytest

from app.database import get_db
from app.services import hardcover, provider_result
from tests.conftest import _insert_item

URL = "/api/hardcover/series-backfill/stream"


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
    _insert_item(db, title="Film", isbn=None, upc="4010884500010", media_type="dvd")
    db.execute("COMMIT")
    asked = _answers(monkeypatch, {
        "9783651025769": ("Albin Leclerc", 4), "9783442178582": (None, None),
        "9783463406657": ("Other", 1)})

    events = _events(admin_client.get(URL))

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
    admin_client.get(URL)
    assert _series(db, item) == ("Albin Leclerc", 9)

    other = _insert_item(db, title="Raced", isbn="9783463406657")
    db.execute("COMMIT")

    def typed_meanwhile():
        with get_db() as conn:
            conn.execute("UPDATE items SET series_name = 'Typed' WHERE id = ?", (other,))

    _answers(monkeypatch, {"9783463406657": ("Miss Merkel", 1)}, during=typed_meanwhile)
    assert _events(admin_client.get(URL))[-1]["success"] == 0
    assert _series(db, other) == ("Typed", None)


@pytest.mark.parametrize("answer", [
    provider_result.rejected("hardcover", status=401), provider_result.rate_limited("hardcover")])
def test_a_refusal_stops_the_run_and_keeps_what_was_found(admin_client, db, token, monkeypatch, answer):
    first = _insert_item(db, title="One", isbn="9783651025769")
    _insert_item(db, title="Two", isbn="9783463406657")
    _insert_item(db, title="Three", isbn="9783442178582")
    db.execute("COMMIT")
    asked = _answers(monkeypatch, {"9783651025769": ("Albin Leclerc", 4), "9783463406657": answer})
    events = _events(admin_client.get(URL))
    assert len(asked) == 2
    assert events[-1]["type"] == "error" and events[-1]["message"]
    assert _series(db, first) == ("Albin Leclerc", 4)


def test_without_a_token_nothing_is_asked(admin_client, db, monkeypatch):
    _insert_item(db, isbn="9783651025769")
    db.execute("COMMIT")
    asked = _answers(monkeypatch, {})
    assert [e["type"] for e in _events(admin_client.get(URL))] == ["error"]
    assert asked == []


def test_owner_only(editor_client):
    assert editor_client.get(URL).status_code in (401, 403)
