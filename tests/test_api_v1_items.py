"""`GET /api/v1/items`: the paginated, filtered item list for scripts.

Read with a bearer token (no cookie) unless a test says otherwise. Filters
come from the Browse registry, so the parity loop below compares every
conditioned filter against `/api/search` over the same query string.
"""

import re

import pytest

from app.browse_filters import FILTERS
from app.services import api_tokens, locations
from tests.conftest import _insert_borrower, _insert_item, _insert_location
from tests.test_features_gate import assert_json_403, off

ITEMS = "/api/v1/items"


def _bearer(db, user):
    created = api_tokens.create(db, user["id"], "script", household_id=1)
    db.execute("COMMIT")
    return {"Authorization": f"Bearer {created['token']}"}


@pytest.fixture
def token(client, viewer_user, db):
    headers = _bearer(db, viewer_user)
    client.cookies.clear()
    return headers


@pytest.fixture
def library(viewer_user, db):
    """Every conditioned filter selects a non-empty strict subset of this.

    The reading status is the bearer token's owner's (`viewer_user`): `/api/v1`
    answers with the token owner's values, whoever the lowest-id user is."""
    from app.services.item_write import update_item_fields

    loc_a = _insert_location(db, "Shelf A")
    loc_b = _insert_location(db, "Shelf B")
    signed = _insert_item(db, "Signed Copy", isbn="9780000050014", location_id=loc_a,
                          reading_status="read", language="eng", rating=8,
                          created_at="2026-01-01 10:00:00", state_user=viewer_user["id"])
    dvd = _insert_item(db, "DVD One", isbn="9780000020017", media_type="dvd",
                       location_id=loc_b, source="other", disc_format="bluray,uhd", digitization="done",
                       created_at="2026-01-02 10:00:00")
    wish = _insert_item(db, "Wishlist Book", isbn="9780000030016", owned=0, wishlisted=True,
                        created_at="2026-01-03 10:00:00")
    neither = _insert_item(db, "Neither Book", isbn="9780000060013", owned=0, media_type="puzzle", piece_count=500,
                           created_at="2026-01-04 10:00:00")
    game = _insert_item(db, "Board Game", isbn="9780000080011", media_type="board_game",
                        min_players=2, max_players=4, duration_mins=45,
                        created_at="2026-01-05 10:00:00")
    deu = _insert_item(db, "Deutsches Buch", isbn="9780000040015", language="deu",
                       created_at="2026-01-06 10:00:00")
    tag_id = db.execute("INSERT INTO tags (name) VALUES ('signed')").lastrowid
    db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (signed, tag_id))
    borrower = _insert_borrower(db, "Pat")
    db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (signed, borrower))
    db.execute("INSERT INTO borrowings (item_id, lender, borrowed_on) VALUES (?, 'City library', '2026-01-03')", (wish,))
    update_item_fields(db, signed, {"authors": "Ann Author"})
    db.execute("INSERT INTO romm_records (romm_id, item_id, platform_id) VALUES (?, ?, ?)",
               ("api-parity-record", dvd, "api-parity-platform"))
    db.commit()
    author_id = db.execute("SELECT id FROM authors WHERE name = 'Ann Author'").fetchone()["id"]
    return {
        "ids": [signed, dvd, wish, neither, game, deu],
        "signed": signed, "dvd": dvd, "wish": wish, "neither": neither,
        "game": game, "deu": deu, "loc_a": loc_a, "author_id": author_id,
    }


def _samples(lib) -> dict[str, str]:
    return {
        "q": "Signed",
        "media_type_filter": "dvd",
        "media_types_filter": "dvd,board_game",
        "source_filter": "other",
        "romm_platform": "api-parity-platform",
        "location_filter": str(lib["loc_a"]),
        "reading_status": "read",
        "rating": "4",
        "owned": "0",
        "lent_out": "1",
        "borrowed": "1",
        "tag": "signed",
        "author_filter": str(lib["author_id"]),
        "language": "deu",
        "players": "3",
        "play_time": "medium",
        "pieces": "medium",
        "disc_format": "uhd",
        "digitization": "done",
    }


def _conditioned():
    return [f.name for f in FILTERS if f.condition is not None]


def _html_ids(html: str) -> list[int]:
    seen: list[int] = []
    for m in re.finditer(r'data-item-id="(\d+)"', html):
        if int(m.group(1)) not in seen:
            seen.append(int(m.group(1)))
    return seen


def _ids(resp) -> list[int]:
    assert resp.status_code == 200, resp.text
    return [item["id"] for item in resp.json()["items"]]


# --- auth, gate, headers -----------------------------------------------------

def test_a_token_lists_items_without_a_cookie(client, token, library):
    resp = client.get(ITEMS, headers=token)
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == len(library["ids"])
    assert set(_ids(resp)) == set(library["ids"])
    assert resp.headers["cache-control"] == "no-store"


def test_no_credential_is_a_v1_401(client, viewer_user):
    client.cookies.clear()
    resp = client.get(ITEMS, follow_redirects=False)
    assert resp.status_code == 401
    assert resp.json()["error"] == "unauthorized"
    assert "location" not in resp.headers


def test_a_session_cookie_also_reads_it(viewer_client, library):
    assert viewer_client.get(ITEMS).status_code == 200


def test_api_off_is_feature_disabled(client, token):
    off("api")
    assert_json_403(client.get(ITEMS, headers=token), "api", "API tokens")


def test_head_answers_200_with_no_body(client, token, library):
    resp = client.head(ITEMS, headers=token)
    assert resp.status_code == 200
    assert resp.content == b""


# --- pagination ---------------------------------------------------------------

def test_pagination_across_a_boundary(client, token, library):
    first = client.get(ITEMS, params={"per_page": 4}, headers=token).json()
    second = client.get(ITEMS, params={"per_page": 4, "page": 2}, headers=token).json()
    assert (first["total"], first["page"], first["per_page"], first["has_more"]) == (6, 1, 4, True)
    assert (second["page"], second["has_more"]) == (2, False)
    assert len(first["items"]) == 4 and len(second["items"]) == 2
    ids = [i["id"] for i in first["items"] + second["items"]]
    assert sorted(ids) == sorted(library["ids"])


def test_a_page_past_the_end_is_an_empty_list(client, token, library):
    resp = client.get(ITEMS, params={"page": 50}, headers=token)
    assert resp.status_code == 200
    assert resp.json()["items"] == []
    assert resp.json()["total"] == 6
    assert resp.json()["has_more"] is False


def test_default_sort_is_newest_first(client, token, library):
    assert _ids(client.get(ITEMS, headers=token))[0] == library["deu"]


# --- filters: one loop over the registry ---------------------------------------

def test_every_conditioned_filter_has_a_sample(library):
    assert set(_samples(library)) == set(_conditioned())


@pytest.mark.parametrize("name", _conditioned())
def test_each_filter_matches_browse(client, token, viewer_user, library, name):
    from app.auth import create_token

    value = _samples(library)[name]
    api_ids = _ids(client.get(ITEMS, params={name: value, "per_page": 200}, headers=token))
    assert api_ids, f"{name}={value} selects nothing"
    assert len(api_ids) < len(library["ids"]), f"{name}={value} selects everything"

    session = create_token(viewer_user["id"], viewer_user["username"],
                           viewer_user["role"], viewer_user["display_name"])
    client.cookies.set("access_token", session)
    html = client.get("/api/search", params={name: value, "per_page": 200}).text
    client.cookies.clear()
    assert api_ids == _html_ids(html)


def test_digitization_todo_lists_what_is_left(client, token, db, library):
    left = _insert_item(db, "Unmarked CD", isbn="9780000090010", media_type="cd")
    db.commit()
    resp = client.get(ITEMS, params={"digitization": "todo"}, headers=token)
    assert _ids(resp) == [left]


def test_include_sublocations_matches_browse(client, token, viewer_user, db, library):
    from tests.conftest import signed_in

    child = locations.create_location(db, "Box", parent_id=library["loc_a"])
    boxed = _insert_item(db, "Boxed Book", isbn="9780000070012", location_id=child)
    db.commit()
    exact = {"location_filter": str(library["loc_a"])}
    below = {**exact, "include_sublocations": "1"}
    assert _ids(client.get(ITEMS, params=exact, headers=token)) == [library["signed"]]
    api = _ids(client.get(ITEMS, params=below, headers=token))
    assert set(api) == {library["signed"], boxed}
    alone = client.get(ITEMS, params={"include_sublocations": "1"}, headers=token)
    assert set(_ids(alone)) == {*library["ids"], boxed}

    signed_in(client, viewer_user)
    html = client.get("/api/search", params=below)
    assert html.status_code == 200
    assert _html_ids(html.text) == api


def test_language_finds_every_spelling_and_returns_the_stored_code(client, token, db, library):
    gle = _insert_item(db, "Leabhar", isbn="9780000040022", language="gle")
    db.commit()
    for asked in ("ga", "gle"):
        items = client.get(ITEMS, params={"language": asked}, headers=token).json()["items"]
        assert [(i["id"], i["language"]) for i in items] == [(gle, "gle")]


def test_owned_0_is_exactly_the_wishlist(client, token, library):
    ids = _ids(client.get(ITEMS, params={"owned": "0"}, headers=token))
    assert ids == [library["wish"]]
    assert library["neither"] not in ids


def test_a_trashed_item_is_absent(client, token, db, library):
    from app.services.item_write import trash_item

    assert trash_item(db, library["dvd"])
    db.commit()
    resp = client.get(ITEMS, headers=token)
    assert library["dvd"] not in _ids(resp)
    assert resp.json()["total"] == 5


# --- strict parameters ---------------------------------------------------------

@pytest.mark.parametrize("query, param", [
    ("colour=red", "colour"),
    ("view=list", "view"),
    ("tag=a&tag=b", "tag"),
    ("sort=shoe_size", "sort"),
    ("page=0", "page"),
    ("page=abc", "page"),
    ("page=-1", "page"),
    ("per_page=201", "per_page"),
    ("per_page=0", "per_page"),
])
def test_bad_parameters_are_422(client, token, query, param):
    resp = client.get(f"{ITEMS}?{query}", headers=token)
    assert resp.status_code == 422
    body = resp.json()
    assert body["error"] == "invalid_parameter"
    assert body["parameter"] == param
    assert body["ok"] is False
    assert resp.headers["cache-control"] == "no-store"


def test_every_sort_key_is_accepted(client, token, library):
    from app.services.browse_query import SORT_OPTIONS

    for key in SORT_OPTIONS:
        assert client.get(ITEMS, params={"sort": key}, headers=token).status_code == 200


# --- the item model --------------------------------------------------------------

def _one(client, token, item_id):
    items = client.get(ITEMS, params={"per_page": 200}, headers=token).json()["items"]
    return next(i for i in items if i["id"] == item_id)


def test_item_fields(client, token, library):
    item = _one(client, token, library["signed"])
    assert item["title"] == "Signed Copy"
    assert item["authors"] == "Ann Author"
    assert item["media_type"] == "book"
    assert item["owned"] is True and item["wishlisted"] is False
    assert item["reading_status"] == "read"
    assert item["location"] == {"id": library["loc_a"], "name": "Shelf A"}
    assert item["tags"] == ["signed"]
    for internal in ("deleted_at", "source", "notes", "cover_path", "abs_id"):
        assert internal not in item
    assert _one(client, token, library["wish"])["wishlisted"] is True
    assert _one(client, token, library["dvd"])["location"]["name"] == "Shelf B"


def test_rating_is_the_token_owners_own(client, token, library, db, editor_user):
    assert _one(client, token, library["signed"])["rating"] == 8
    assert _one(client, token, library["dvd"])["rating"] is None
    other = _bearer(db, editor_user)
    client.cookies.clear()
    assert _one(client, other, library["signed"])["rating"] is None


def test_sort_by_rating_is_accepted(client, token, library):
    resp = client.get(ITEMS, params={"sort": "rating", "per_page": 200}, headers=token)
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["items"]) == 6


def test_sort_by_series(client, token, library, db):
    def place(key, name, position):
        db.execute("UPDATE items SET series_name = ?, series_position = ? WHERE id = ?",
                   (name, position, library[key]))

    place("signed", "Saga", 2)
    place("dvd", "Saga", 1)
    # Text an old row can hold: it sorts with the items that have no number.
    place("wish", "Saga", "two")
    place("neither", "Saga", None)
    place("game", "Arc", 5)
    db.commit()

    resp = client.get(ITEMS, params={"sort": "series"}, headers=token)
    assert resp.status_code == 200, resp.text
    # "Neither Book" before "Wishlist Book" by title; "deu" has no series.
    assert _ids(resp) == [library[k] for k in
                          ("game", "dvd", "signed", "neither", "wish", "deu")]


def test_value_is_null_with_valuation_off_and_honours_a_manual_value(client, token, db, library):
    db.execute("UPDATE items SET estimated_value = 10, manual_value = 25 WHERE id = ?",
               (library["signed"],))
    db.commit()
    off("valuation")
    assert _one(client, token, library["signed"])["value"] is None

    from tests.test_features_gate import _set
    _set("valuation", True)
    value = _one(client, token, library["signed"])["value"]
    assert value["estimated"] == 10 and value["manual"] == 25
    assert value["effective"] == 25
    assert isinstance(value["currency"], str) and value["currency"]


def test_cover_url_points_at_v1(client, token, db, library, monkeypatch):
    db.execute("UPDATE items SET cover_path = 'covers/abc.jpg' WHERE id = ?", (library["signed"],))
    db.commit()
    assert _one(client, token, library["signed"])["cover_url"] == \
        f"/api/v1/items/{library['signed']}/cover"
    assert _one(client, token, library["dvd"])["cover_url"] is None

    import app.config
    monkeypatch.setattr(app.config, "BASE_PATH", "/ingress/test")
    assert _one(client, token, library["signed"])["cover_url"] == \
        f"/ingress/test/api/v1/items/{library['signed']}/cover"


# --- detail and cover (T5) -------------------------------------------------------

JPEG = b"\xff\xd8\xff\xe0" + b"\x02" * 3000


def _detail(client, token, item_id):
    return client.get(f"{ITEMS}/{item_id}", headers=token)


def test_detail_carries_copies_tags_and_extended_fields(client, token, db, library):
    from app.services import item_copies

    db.execute("UPDATE items SET description = 'A signed first.', page_count = 320 WHERE id = ?",
               (library["signed"],))
    db.commit()
    item_copies.add_copy(db, library["signed"], {"location_id": library["loc_a"]})
    db.commit()
    resp = _detail(client, token, library["signed"])
    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "Signed Copy"
    assert body["tags"] == ["signed"]
    assert body["description"] == "A signed first." and body["page_count"] == 320
    numbers = [c["copy_number"] for c in body["copies"]]
    assert numbers == sorted(numbers) and numbers
    assert any(c["location"] == {"id": library["loc_a"], "name": "Shelf A"} for c in body["copies"])
    assert resp.headers["cache-control"] == "no-store"
    for internal in ("notes", "provenance", "acquisition_price", "copy_barcode"):
        assert all(internal not in c for c in body["copies"])


def test_detail_gives_the_disc_formats_of_a_film_only(client, token, db):
    combo = _insert_item(db, title="Combo", isbn=None, media_type="dvd", disc_format="bluray,uhd")
    plain = _insert_item(db, title="Plain", isbn=None, media_type="dvd")
    # A dormant value: the type changed after the format was set.
    album = _insert_item(db, title="Album", isbn=None, media_type="cd")
    db.execute("UPDATE items SET disc_format = 'dvd' WHERE id = ?", (album,))
    db.commit()
    got = {i: client.get(f"{ITEMS}/{i}", headers=token).json()["disc_formats"]
           for i in (combo, plain, album)}
    assert got == {combo: ["bluray", "uhd"], plain: [], album: []}


def test_detail_gives_the_digitization_pair_of_an_owned_disc_only(client, token, db):
    from tests.test_features_gate import _set

    def seed(title, **kw):
        return _insert_item(db, title=title, isbn=None, media_type="cd", **kw)

    done = seed("Done", digitization="verified", digitization_note="disc 2 is scratched")
    bare = seed("Bare")
    wish = seed("Wish", digitization="done", owned=0, wishlisted=True)
    book = _insert_item(db, title="Book", isbn=None)
    db.execute("UPDATE items SET digitization = 'done', digitization_note = 'n' WHERE id = ?",
               (book,))
    db.commit()

    def pairs():
        out = {}
        for i in (done, bare, wish, book):
            body = client.get(f"{ITEMS}/{i}", headers=token).json()
            out[i] = (body["digitization"], body["digitization_note"])
        return out

    assert pairs() == {done: ("verified", "disc 2 is scratched"), bare: (None, None),
                       wish: (None, None), book: (None, None)}
    off("digitization")
    assert pairs() == {i: (None, None) for i in (done, bare, wish, book)}
    _set("digitization", True)
    assert pairs()[done] == ("verified", "disc 2 is scratched")


def test_detail_404s_for_unknown_and_trashed(client, token, db, library):
    from app.services.item_write import trash_item

    resp = _detail(client, token, 999_999)
    assert resp.status_code == 404
    assert resp.json() == {"error": "not_found", "ok": False, "message": "No such item"}
    assert trash_item(db, library["dvd"])
    db.commit()
    assert _detail(client, token, library["dvd"]).status_code == 404


def test_a_trashed_copy_is_absent(client, token, db, library):
    from app.services import item_copies

    first_id = item_copies.add_copy(db, library["dvd"])
    second_id = item_copies.add_copy(db, library["dvd"])
    db.commit()
    item_copies.trash_copy(db, second_id)
    db.commit()
    ids = [c["id"] for c in _detail(client, token, library["dvd"]).json()["copies"]]
    assert first_id in ids and second_id not in ids


def _with_cover(db, item_id):
    from app.services import covers

    covers.set_item_cover(db, item_id, covers.store_cover(f"{item_id}.jpg", JPEG), touch=False)
    db.commit()


def test_a_token_reads_the_cover_bytes(client, token, db, library):
    _with_cover(db, library["signed"])
    url = _one(client, token, library["signed"])["cover_url"]
    resp = client.get(url, headers=token)
    assert resp.status_code == 200
    assert resp.content == JPEG
    assert resp.headers["content-type"] == "image/jpeg"
    assert resp.headers["cache-control"] == "no-store"
    assert client.head(url, headers=token).status_code == 200


@pytest.mark.parametrize("cover_path", [None, "covers/missing.jpg", "../secret", "covers/../x.jpg"])
def test_the_cover_route_404s_without_a_servable_file(client, token, db, library, cover_path):
    db.execute("UPDATE items SET cover_path = ? WHERE id = ?", (cover_path, library["dvd"]))
    db.commit()
    resp = client.get(f"{ITEMS}/{library['dvd']}/cover", headers=token)
    assert resp.status_code == 404
    assert resp.json()["error"] == "not_found"


def test_a_trashed_items_cover_is_404(client, token, db, library):
    from app.services.item_write import trash_item

    _with_cover(db, library["signed"])
    assert trash_item(db, library["signed"])
    db.commit()
    assert client.get(f"{ITEMS}/{library['signed']}/cover", headers=token).status_code == 404


def test_a_token_still_cannot_read_the_covers_mount(client, token, db, library):
    """The bearer is read on /api/v1 only (G117): /covers/ answers as anonymous."""
    _with_cover(db, library["signed"])
    resp = client.get(f"/covers/{library['signed']}.jpg", headers=token, follow_redirects=False)
    assert (resp.status_code, resp.headers.get("location")) == (303, "/login")
    assert not resp.content.startswith(b"\xff\xd8\xff")


def test_detail_and_cover_are_gated_by_api(client, token, library):
    off("api")
    assert_json_403(_detail(client, token, library["signed"]), "api", "API tokens")
    assert_json_403(client.get(f"{ITEMS}/{library['signed']}/cover", headers=token),
                    "api", "API tokens")


def test_detail_head_is_200(client, token, library):
    assert client.head(f"{ITEMS}/{library['signed']}", headers=token).status_code == 200


def test_the_cover_path_resolves_to_the_cover_handler():
    """G119: the two-segment item path cannot swallow `/cover`."""
    from starlette.routing import Match

    from app.main import app

    scope = {"type": "http", "path": "/api/v1/items/5/cover", "method": "GET"}
    first = next(r for r in app.router.routes if r.matches(scope)[0] == Match.FULL)
    assert first.name == "get_item_cover"


# --- stored values that are not the column's type (test-drive Observation 1) --------

def test_a_date_string_in_publish_year_is_read_as_its_year(client, token, db, library):
    """A real library stored publish_year as '2025-10-09' for 164 of 663 items;
    the model refused the row and the whole page answered 500."""
    db.execute("UPDATE items SET publish_year = '2025-10-09' WHERE id = ?", (library["signed"],))
    db.execute("UPDATE items SET publish_year = 'c. unknown' WHERE id = ?", (library["dvd"],))
    db.commit()
    resp = client.get(ITEMS, params={"per_page": 200}, headers=token)
    assert resp.status_code == 200
    by_id = {i["id"]: i for i in resp.json()["items"]}
    assert by_id[library["signed"]]["publish_year"] == 2025
    assert by_id[library["dvd"]]["publish_year"] is None
    detail = _detail(client, token, library["signed"])
    assert detail.status_code == 200
    assert detail.json()["publish_year"] == 2025


def test_an_unparseable_number_or_a_numeric_text_never_500s(client, token, db, library):
    db.execute(
        "UPDATE items SET page_count = 'about 300', series_position = 'two', "
        "estimated_value = 'n/a', isbn = 9780000050014, series_name = 'S' WHERE id = ?",
        (library["signed"],),
    )
    db.commit()
    item = _one(client, token, library["signed"])
    assert item["isbn"] == "9780000050014"
    assert item["series_position"] is None
    assert item["value"]["estimated"] is None
    detail = _detail(client, token, library["signed"])
    assert detail.status_code == 200
    assert detail.json()["page_count"] is None


@pytest.mark.parametrize("stored, year", [
    (1999, 1999), ("1999", 1999), ("2025-10-09", 2025), (" 2001 ", 2001),
    ("19999", None), ("0000-01-01", None), ("c1999", None), ("", None), (None, None),
])
def test_year_derivation(stored, year):
    from app.routers.api_v1 import _year
    assert _year(stored) == year


# --- A token reads the library it was made in (Households 2a, T13) -----------

def test_a_token_reads_only_the_library_it_was_made_in(two_households):
    """One user in libraries 1 and 2 mints a token in each; each token reads
    its own library's items and nothing of the other's, whatever the cookie
    says later. Removing the user from library 2 makes that token a 401 on
    the next request, and leaves the other working."""
    from app.database import get_db
    from app.household import LIBRARY_COOKIE
    from tests.conftest import signed_in

    client, user = two_households["client"], two_households["h1_admin"]
    with get_db() as db:
        db.execute("INSERT INTO household_members (household_id, user_id, role) "
                   "VALUES (2, ?, 'member')", (user["id"],))
    signed_in(client, user)
    client.cookies.delete(LIBRARY_COOKIE)
    one = client.post("/api/tokens", data={"name": "one"}).json()
    client.cookies.set(LIBRARY_COOKIE, "2")
    two = client.post("/api/tokens", data={"name": "two"}).json()
    assert one["ok"] and two["ok"]

    listed = {t["name"]: t for t in client.get("/api/tokens").json()["tokens"]}
    assert listed["one"]["household_id"] == 1 and listed["one"]["household_name"]
    assert (listed["two"]["household_id"], listed["two"]["household_name"]) == (2, "Second")
    client.cookies.clear()

    def read(token):
        return client.get(ITEMS, params={"per_page": 200},
                          headers={"Authorization": f"Bearer {token}"})

    r1, r2 = read(one["token"]), read(two["token"])
    assert r1.status_code == 200 and r2.status_code == 200
    assert "MARKH1ITEM" in r1.text and "MARKH2ITEM" not in r1.text
    assert "MARKH2ITEM" in r2.text and "MARKH1ITEM" not in r2.text

    with get_db() as db:
        db.execute("DELETE FROM household_members WHERE household_id = 2 AND user_id = ?",
                   (user["id"],))
    assert read(two["token"]).status_code == 401
    still = read(one["token"])
    assert still.status_code == 200 and "MARKH1ITEM" in still.text
