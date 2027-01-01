"""Every route that reads a JSON body by hand answers a bad one, never a 500.

`app/json_body.py` is the helper. `READERS` lists each function that reads a
body and the routes that reach it; the scan at the end fails when a new reader
is missing from it.
"""

import ast
import pathlib

import pytest
import respx

from app.database import get_db
from tests.conftest import _insert_item, _insert_location

NEST = b"[" * 100_000
#: Sent as bytes: `json=None` sends an empty body, not `null` (G289).
BODIES = {
    "empty": b"", "broken": b"{", "list": b"[]", "null": b"null", "number": b"5",
    "text": b'"x"', "nested": NEST, "nested-objects": b'{"a":' * 100_000,
    "long-number": b'{"a": ' + b"9" * 5000 + b"}", "not-utf8": b"\xff\xfe",
}

INVALID = (400, {"ok": False, "message": "Invalid request"})
INVALID_200 = (200, {"ok": False, "message": "Invalid request"})
INVALID_IDS = (400, {"ok": False, "message": "Invalid item IDs"})

#: (module, function): [(method, path, the refusal of a body that is no object)].
#: None: the route has its own rule for some of the bodies, so only "no 500,
#: nothing written" is checked.
READERS = {
    ("items", "bulk_update"): [("POST", "/api/items/bulk-update", INVALID)],
    ("items", "bulk_visibility"): [("POST", "/api/items/bulk-visibility", INVALID_IDS)],
    ("items", "merge_items"): [("POST", "/api/items/merge", INVALID)],
    ("items", "test_igdb_key"): [("POST", "/api/igdb/test-key", INVALID)],
    ("hardcover", "test_hardcover"): [("POST", "/api/hardcover/test", INVALID)],
    ("hardcover", "add_hardcover_to_shelf"): [("POST", "/api/hardcover/add-to-shelf", INVALID)],
    ("store", "store_queue"): [
        ("POST", "/api/store/queue", (400, {"error": "Invalid JSON body"}))],
    ("tags", "bulk_tags"): [("POST", "/api/items/bulk-tags", INVALID_IDS)],
    ("digitization", "set_bulk_digitization"): [("POST", "/api/digitization/bulk", INVALID_IDS)],
    ("borrowings", "bulk_borrowed"): [("POST", "/api/borrowings/bulk", INVALID_IDS)],
    ("duplicates", "_ids"): [("POST", "/api/duplicates/dismiss", INVALID_200),
                             ("DELETE", "/api/duplicates/dismiss", INVALID_200)],
    ("account", "test_hardcover_token"): [
        ("POST", "/api/account/hardcover-test",
         (200, {"ok": False, "message": "No token provided"}))],
    ("account", "test_abs_key"): [("POST", "/api/account/audiobookshelf-test", INVALID_200)],
    ("account", "test_notify_url"): [("POST", "/api/account/notify-test", INVALID_200)],
    ("komga", "_json_body"): [("POST", f"/api/komga/{p}", None)
                              for p in ("settings", "test", "libraries")],
    ("kavita", "_json_body"): [("POST", f"/api/kavita/{p}", None)
                               for p in ("settings", "test", "libraries", "schedule")],
    ("romm", "_json_body"): [("POST", f"/api/romm/{p}", None)
                             for p in ("settings", "test", "platforms")],
    ("valuation", "_optional_test_key"): [("POST", "/api/valuate/test-key", None),
                                          ("POST", "/api/tmdb/test-key", None)],
    ("location_order", "save_location_order"): [("POST", "/api/locations/{loc}/order", None)],
    ("location_order", "auto_location_order"): [
        ("POST", "/api/locations/{loc}/auto-order", None)],
    ("sync", "test_audiobookshelf"): [("POST", "/api/sync/audiobookshelf/test", None)],
    ("sync", "save_abs_libraries"): [("POST", "/api/sync/audiobookshelf/libraries", None)],
    ("settings", "test_google_books"): [("POST", "/api/settings/google-books/test", None)],
    ("settings", "notify_test"): [("POST", "/api/settings/notify-test", None)],
}
ROUTES = [route for routes in READERS.values() for route in routes]


def _dump():
    """Every row of every table a request could write, apart from the log."""
    with get_db() as conn:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM main.sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' AND name != 'log_entries' ORDER BY name")]
        return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in tables}


def _send(client, method, path, content):
    return client.request(method, path, content=content,
                          headers={"Content-Type": "application/json"})


@pytest.mark.parametrize("method,path,refusal", ROUTES, ids=[f"{m} {p}" for m, p, _ in ROUTES])
def test_a_body_that_is_no_object_is_refused(admin_client, db, method, path, refusal):
    loc = _insert_location(db)
    _insert_item(db, location_id=loc)
    db.commit()
    before = _dump()
    for name, body in BODIES.items():
        r = _send(admin_client, method, path.format(loc=loc), body)
        assert r.status_code < 500, name
        assert r.status_code not in (404, 405), "the path reaches no route"
        if refusal is not None:
            assert (r.status_code, r.json()) == refusal, name
            assert _dump() == before, name


# --- wrong types inside the object -------------------------------------------

_KEYS = ("token", "client_id", "client_secret", "url", "format", "key", "api_key", "item_ids",
         "updates", "keep_id", "merge_ids", "add", "state", "visibility", "copy_ids", "sort_key",
         "isbns", "libraries", "library_ids", "platforms")
#: JSON values no field takes as an id, a credential or a title.
_ODD = {"true": True, "list": [1], "object": {"a": 1}, "infinity": float("inf"),
        "long": int("9" * 30), "text": "12", "fraction": 1.5}


@pytest.mark.parametrize("odd", _ODD.values(), ids=_ODD.keys())
def test_an_odd_value_inside_is_never_a_500(admin_client, db, monkeypatch, odd):
    """Every reader, each key any of them reads. No provider is reached: a typed
    credential goes to a stub."""
    import json

    from app.services import audiobookshelf, googlebooks, hardcover, igdb, notify

    async def stub(*args, **kwargs):
        return {"ok": False, "message": "stub"}

    async def abs_stub(*args, **kwargs):
        return audiobookshelf.AbsFailure("unreachable")

    for module, name in [(hardcover, "test_connection"), (igdb, "test_credentials"),
                         (googlebooks, "test_connection"), (notify, "send_test")]:
        monkeypatch.setattr(module, name, stub)
    monkeypatch.setattr(audiobookshelf, "finished_listens", abs_stub)
    loc = _insert_location(db)
    item = _insert_item(db, location_id=loc)
    db.commit()
    base = {"item_ids": [item], "keep_id": item, "merge_ids": [item + 1]}
    with respx.mock(assert_all_called=False) as providers:
        providers.get(host__in=["api2.isbndb.com", "api.themoviedb.org"]).respond(401, json={})
        for key in _KEYS:
            content = json.dumps({**base, key: odd}).encode()
            for method, path, _ in ROUTES:
                r = _send(admin_client, method, path.format(loc=loc), content)
                assert r.status_code < 500, (path, key, r.text[:200])


BAD_IDS = {"true": "true", "infinity": "Infinity", "text": '"12"', "long": "9" * 30,
           "zero": "0", "negative": "-1", "fraction": "1.0", "null": "null"}


@pytest.mark.parametrize("raw", BAD_IDS.values(), ids=BAD_IDS.keys())
@pytest.mark.parametrize("path,template,status", [
    ("/api/items/bulk-update", '{"item_ids": [%s], "updates": {"owned": 0}}', 200),
    ("/api/items/bulk-tags", '{"item_ids": [%s], "add": ["x"]}', 400),
    ("/api/items/merge", '{"keep_id": {item}, "merge_ids": [%s]}', 200),
    ("/api/items/merge", '{"keep_id": %s, "merge_ids": [{item}]}', 200),
], ids=["bulk-update", "bulk-tags", "merge-others", "merge-keep"])
def test_a_selection_takes_whole_ids_only(admin_client, db, path, template, status, raw):
    first, item = _insert_item(db, title="One"), _insert_item(db, title="Two", isbn=None)
    assert first == 1  # what `true` would name
    db.commit()
    before = _dump()
    r = _send(admin_client, "POST", path,
              (template.replace("{item}", str(item)) % raw).encode())
    assert r.status_code == status
    if '"keep_id": %s' in template and raw in ("0", "null"):
        assert r.json()["message"] == "Specify keep_id and merge_ids"
    else:
        assert r.json() == {"ok": False, "message": "Invalid item IDs"}
    assert _dump() == before


@pytest.mark.parametrize("path,body,status", [
    ("/api/items/bulk-update", {"updates": {"owned": 0}}, 200),
    ("/api/items/bulk-tags", {"add": ["x"]}, 400),
    ("/api/items/merge", {"keep_id": 1}, 200)])
def test_a_selection_has_a_limit(admin_client, db, monkeypatch, path, body, status):
    from app.routers import items, tags

    monkeypatch.setattr(items, "BULK_VISIBILITY_MAX", 2)
    monkeypatch.setattr(tags, "BULK_VISIBILITY_MAX", 2)
    r = admin_client.post(path, json={"item_ids": [1, 2, 3], "merge_ids": [2, 3, 4], **body})
    assert (r.status_code, r.json()["message"]) == (status, "Invalid item IDs")


@pytest.mark.parametrize("path,body,message", [
    ("/api/items/bulk-update", {}, "No items or updates specified"),
    ("/api/items/bulk-update", {"item_ids": [], "updates": {"owned": 0}}, "No items or updates specified"),
    ("/api/items/bulk-update", {"item_ids": [1], "updates": {}}, "No items or updates specified"),
    ("/api/items/merge", {}, "Specify keep_id and merge_ids"),
    ("/api/items/merge", {"keep_id": 1, "merge_ids": []}, "Specify keep_id and merge_ids")])
def test_an_empty_selection_answers_as_before(admin_client, path, body, message):
    r = admin_client.post(path, json=body)
    assert (r.status_code, r.json()) == (200, {"ok": False, "message": message})


# --- bulk update -------------------------------------------------------------

@pytest.mark.parametrize("updates", [
    [1], "x", 5, True, {"location_id": [1]}, {"media_type": [1]}, {"media_type": {"a": 1}},
    {"series_name": 1.5}, {"language": float("inf")}, {"location_id": True}, {"location_id": False},
], ids=repr)
def test_updates_of_the_wrong_shape_are_refused(admin_client, db, updates):
    import json

    shelf, other = _insert_location(db, "One"), _insert_location(db, "Two")
    assert shelf == 1  # where `true` would file the selection
    item = _insert_item(db, location_id=other)
    db.commit()
    before = _dump()
    r = _send(admin_client, "POST", "/api/items/bulk-update",
              json.dumps({"item_ids": [item], "updates": updates}).encode())
    assert (r.status_code, r.json()) == INVALID
    assert _dump() == before


@pytest.mark.parametrize("updates", [
    {"location_id": int("9" * 30)}, {"location_id": "9" * 5000}, {"media_type": 5},
    {"reading_status": 5}, {"disc_format": 5}, {"owned": int("9" * 30)}, {"wishlisted": 7}], ids=lambda u: next(iter(u)))
def test_a_value_the_funnel_does_not_know_is_refused(admin_client, db, updates):
    item = _insert_item(db, media_type="dvd")
    db.commit()
    before = _dump()
    r = admin_client.post("/api/items/bulk-update", json={"item_ids": [item], "updates": updates})
    assert r.status_code == 200
    assert r.json()["ok"] is False
    assert _dump() == before


def test_a_flag_still_takes_a_boolean(admin_client, db):
    item = _insert_item(db, owned=0)
    db.commit()
    r = admin_client.post("/api/items/bulk-update",
                          json={"item_ids": [item], "updates": {"wishlisted": True}})
    assert r.json() == {"ok": True, "updated": 1}


# --- credentials -------------------------------------------------------------

@pytest.mark.parametrize("path,body", [
    ("/api/hardcover/test", {"token": 5}), ("/api/hardcover/test", {"token": ["a"]}),
    ("/api/igdb/test-key", {"client_id": 5, "client_secret": "s"}),
    ("/api/igdb/test-key", {"client_id": "i", "client_secret": ["s"]})])
def test_a_credential_that_is_not_text_is_refused(admin_client, path, body):
    r = admin_client.post(path, json=body)
    assert (r.status_code, r.json()) == INVALID


@pytest.mark.parametrize("path,body,message", [
    ("/api/hardcover/test", {"token": None}, "No token provided"),
    ("/api/hardcover/test", {}, "No token provided"),
    ("/api/igdb/test-key", {"client_id": None}, "Both Client ID and Client Secret are required")])
def test_a_missing_credential_falls_back_to_the_saved_one(admin_client, path, body, message):
    r = admin_client.post(path, json=body)
    assert (r.status_code, r.json()["message"]) == (200, message)


# --- Hardcover add -----------------------------------------------------------

@pytest.mark.parametrize("extra", [
    {"title": 5}, {"title": ["x"]}, {"isbn": 9780000000019}, {"authors": [1]}, {"cover_url": 5},
    {"description": {}}, {"publisher": 5}, {"series_name": 5},
    {"hardcover_book_id": True}, {"hardcover_book_id": "5"}, {"hardcover_book_id": int("9" * 30)},
    {"pages": int("9" * 30)}, {"pages": 1.5}, {"pages": "300"},
    {"year": int("9" * 30)}, {"year": True}, {"year": 1999.5}, {"year": [1999]},
    {"year": "9" * 5000}, {"year": "9" * 30}, {"year": "abc"}, {"year": "0"},
    {"series_position": "unknown"}, {"series_position": int("9" * 30)},
    {"series_position": "9" * 30}, {"series_position": "inf"}, {"series_position": "nan"},
    {"series_position": True}, {"series_position": {}},
], ids=lambda e: ascii(e)[1:32])
def test_a_hardcover_book_with_a_wrong_field_is_refused(admin_client, extra):
    before = _dump()
    r = admin_client.post("/api/hardcover/add-to-shelf", json={"title": "Book", **extra})
    assert (r.status_code, r.json()) == INVALID
    assert _dump() == before


@pytest.mark.parametrize("sent,stored", [
    ("1999", 1999), (" 1999 ", 1999), ("2016-12-13", 2016), ("", None), ("  ", None)], ids=repr)
def test_a_hardcover_year_sent_as_text_is_stored_as_a_number(admin_client, db, sent, stored):
    r = admin_client.post("/api/hardcover/add-to-shelf", json={"title": "Book", "year": sent})
    assert r.json()["ok"] is True, r.text
    row = db.execute("SELECT publish_year, typeof(publish_year) FROM items").fetchone()
    assert tuple(row) == (stored, "null" if stored is None else "integer")


@pytest.mark.parametrize("raw", ["Infinity", "NaN", "1e400"])
def test_a_hardcover_position_is_finite(admin_client, raw):
    r = _send(admin_client, "POST", "/api/hardcover/add-to-shelf",
              b'{"title": "Book", "series_position": %s}' % raw.encode())
    assert (r.status_code, r.json()) == INVALID


@pytest.mark.parametrize("sent,stored", [
    (2, 2.0), (1.5, 1.5), ("2.5", 2.5), (" 3 ", 3.0), ("", None), (None, None)], ids=repr)
def test_a_hardcover_series_position_is_stored_as_a_number(admin_client, db, sent, stored):
    """Every page of the series reads the column as a number."""
    sibling = _insert_item(db, title="Sibling", series_name="Saga", series_position=1)
    db.commit()
    r = admin_client.post("/api/hardcover/add-to-shelf", json={
        "title": "Book", "series_name": "Saga", "series_position": sent,
        "hardcover_book_id": 77, "year": 1999, "pages": 300, "isbn": None, "authors": None,
        "cover_url": None, "description": None, "rating": 4.5})
    assert r.json()["ok"] is True, r.text
    new = r.json()["item_id"]
    row = db.execute("SELECT series_position, publish_year, page_count FROM items WHERE id = ?",
                     (new,)).fetchone()
    assert tuple(row) == (stored, 1999, 300)
    for page in (new, sibling):
        assert admin_client.get(f"/item/{page}").status_code == 200


# --- the list above ----------------------------------------------------------

def _readers(source: str) -> list[str]:
    """The functions in `source` that read a JSON body: `request.json()`, or
    the helper."""
    found = []
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for call in ast.walk(fn):
            if not isinstance(call, ast.Call):
                continue
            f = call.func
            if (isinstance(f, ast.Attribute) and f.attr == "json"
                    and isinstance(f.value, ast.Name) and f.value.id == "request") or (
                    isinstance(f, ast.Name) and f.id == "json_object") or (
                    isinstance(f, ast.Attribute) and f.attr == "json_object"):
                found.append(fn.name)
                break
    return found


def test_every_reader_of_a_json_body_is_listed():
    seen = {
        (path.stem, name)
        for path in pathlib.Path("app").rglob("*.py") if path.as_posix() != "app/json_body.py"
        for name in _readers(path.read_text())
    }
    assert seen == set(READERS), (
        "add a new reader to READERS, with its route and refusal; read the body "
        "with `json_body.json_object`")


def test_the_scan_sees_each_way_to_read_a_body():
    assert _readers(
        "async def a(request):\n    await request.json()\n"
        "async def b(request):\n    await json_object(request)\n"
        "async def c(request):\n    await json_body.json_object(request)\n"
        "async def d(resp):\n    resp.json()\n") == ["a", "b", "c"]
