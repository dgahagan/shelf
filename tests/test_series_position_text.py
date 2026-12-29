"""A series number is a number: Google's "1-3" is not stored, and a row that
already holds such text breaks no page."""
import httpx
import pytest

from app.services import googlebooks, series_number
from app.services.series_list import find_gaps
from tests.conftest import _insert_item
from tests.test_item_edit_asin import _rendered_form

ISBN = "9780306406157"


@pytest.mark.parametrize("sent, stored", [
    ("1-3", None), ("Book 2", None), ("\u0664", None), ("inf", None), ("", None),
    ("2", 2), (" 2.5 ", 2.5), ("-1", -1), (2, 2), (2.5, 2.5),
])
def test_a_scan_stores_only_a_plain_number_from_google(admin_client, db, monkeypatch, sent, stored):
    body = {"items": [{"volumeInfo": {
        "title": "Omnibus", "seriesInfo": {"title": "Saga", "bookDisplayNumber": sent}}}]}

    async def send(client, request, **kwargs):
        # At the transport, so no client of the cascade can reach the network.
        status, payload = (200, body) if str(request.url).startswith(googlebooks.VOLUMES_URL) else (404, {})
        return httpx.Response(status, json=payload, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    assert admin_client.post("/api/scan", data={"isbn": ISBN, "media_type": "book"}).status_code == 200

    row = db.execute("SELECT series_name, series_position, typeof(series_position) AS kind FROM items").fetchone()
    assert (row["series_name"], row["series_position"]) == ("Saga", stored)
    assert row["kind"] == ("null" if stored is None else "real")


def _odd_row(db, series, value="1-3"):
    item_id = _insert_item(db, title="Omnibus", isbn=None, series_name=series)
    db.execute("UPDATE items SET series_position = ? WHERE id = ?", (value, item_id))
    db.commit()
    kind = db.execute("SELECT typeof(series_position) FROM items WHERE id = ?", (item_id,)).fetchone()[0]
    assert kind == "text"
    return item_id


def test_a_series_with_a_text_position_opens_everywhere(admin_client, db):
    # A read volume, so /series and the Trip page work out the next one.
    first = _insert_item(db, title="Saga 1", isbn=None, series_name="Saga", series_position=1,
                         reading_status="read")
    _insert_item(db, title="Saga 3", isbn=None, series_name="Saga", series_position=3)
    odd = _odd_row(db, "Saga")

    for url in ("/browse", "/browse?sort=series", "/api/search", "/api/search?sort=series",
                "/series", "/series/Saga", f"/item/{odd}", f"/item/{first}",
                f"/item/{odd}/edit", f"/item/{first}/edit", "/api/export/csv", "/trip?plan=1"):
        assert admin_client.get(url).status_code == 200, url
    assert 'data-testid="trip-section-next"' in admin_client.get("/trip?plan=1").text


def test_the_next_volume_pages_open_when_only_a_text_row_is_left(admin_client, db):
    """The case in which the next volume compared the text with a number."""
    _insert_item(db, title="Saga 1", isbn=None, series_name="Saga", series_position=1,
                 reading_status="read")
    _odd_row(db, "Saga")
    for url in ("/series", "/series/Saga", "/trip?plan=1"):
        assert admin_client.get(url).status_code == 200, url


def test_a_text_position_without_a_series_opens_and_exports(admin_client, db):
    odd = _odd_row(db, None)
    for url in (f"/item/{odd}/edit", "/api/export/csv"):
        assert admin_client.get(url).status_code == 200, url


def test_an_old_inf_row_saves_when_only_its_note_changes(admin_client, db):
    odd = _odd_row(db, "Saga", "inf")
    _, form = _rendered_form(admin_client, odd)
    assert form["series_position"] == ""

    resp = admin_client.post(f"/api/items/{odd}", data=form | {"notes": "Signed"}, follow_redirects=False)
    assert resp.status_code == 303 and "error=" not in resp.headers["location"]
    row = db.execute("SELECT notes, series_position FROM items WHERE id = ?", (odd,)).fetchone()
    assert (row["notes"], row["series_position"]) == ("Signed", "inf")


@pytest.mark.parametrize("odd", ["\u0664", "inf", "1-3"])
def test_text_in_the_number_column_is_no_number(odd):
    assert series_number.display(odd, None) is None
    assert series_number.sort_key(odd, None) == series_number.sort_key(None, None)
    assert find_gaps([1.0, 2.0, odd]) == []
