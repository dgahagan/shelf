"""Browse's Status filter: Unread (#367).

`unread` is the one choice there that is no stored status. It finds what has no
status and what is marked Want to read, on the types that carry a status.
"""

import html as html_lib
import re

import pytest

from app import household
from app.config import MEDIA_TYPES, status_labels
from app.database import get_db
from app.services import item_write, trip
from tests.conftest import _create_reader, _create_user, _insert_item, _insert_location, signed_in
from tests.test_api_v1_items import _bearer

ROUTES = ("/browse", "/api/search")
NO_STATUS_TYPES = ("magazine", "vinyl", "cassette", "cd", "digital_music")
STATUS_TYPES = ("book", "audiobook", "ebook", "comic", "manga", "dvd", "video_game", "board_game", "puzzle")


def _item(db, title, **fields):
    return _insert_item(db, title=title, **{"isbn": None, **fields})


def _titles(client, query):
    """The titles found, from the results alone."""
    body = client.get(f"/api/search?{query}").text
    return set(re.findall(r"Unr [\w ]+?(?=[<\"&])", html_lib.unescape(body)))


def _options(client, route, query=""):
    """{value: (word, count or None, selected)} of the Status select."""
    page = client.get(f"{route}?{query}")
    assert page.status_code == 200
    page = re.sub(r"<noscript>.*?</noscript>", "", page.text, flags=re.S)
    (select,) = re.findall(r'<select id="reading-status-filter".*?</select>', page, re.S)
    out = {}
    for value, attrs, text in re.findall(r'<option value="([^"]*)"([^>]*)>(.*?)</option>', select, re.S):
        word, count = re.fullmatch(r"(.*?)(?: \((\d+)\))?", " ".join(text.split())).groups()
        out[value] = (word, int(count) if count else None, "selected" in attrs)
    return out


@pytest.fixture
def shelf(db, reader):
    here = _insert_location(db, "Living Room")
    _item(db, "Unr Plain", location_id=here)
    _item(db, "Unr Wanted", reading_status="want_to_read")
    _item(db, "Unr Wished", owned=0, wishlisted=True, location_id=here)
    for status in ("reading", "paused", "dnf", "read"):
        _item(db, f"Unr Has {status}", reading_status=status, location_id=here)
    _item(db, "Unr Film", media_type="dvd")
    _item(db, "Unr Album", media_type="cd")
    _item(db, "Unr Wanted Album", media_type="cd", reading_status="want_to_read")
    db.commit()  # G48
    return here


def test_it_finds_no_status_and_want_to_read(admin_client, shelf):
    assert _titles(admin_client, "reading_status=unread") == {
        "Unr Plain", "Unr Wanted", "Unr Wished", "Unr Film"}


def test_it_works_with_the_other_filters(admin_client, shelf):
    both = f"reading_status=unread&owned=1&location_filter={shelf}"
    assert _titles(admin_client, both) == {"Unr Plain"}
    assert _titles(admin_client, "reading_status=unread&media_type_filter=dvd") == {"Unr Film"}
    assert _titles(admin_client, "reading_status=unread&q=wanted") == {"Unr Wanted"}
    assert _titles(admin_client, "reading_status=unread&media_types_filter=dvd,cd") == {"Unr Film"}


@pytest.mark.parametrize("media_type", sorted(MEDIA_TYPES))
def test_only_types_with_a_status_can_be_unread(admin_client, db, media_type):
    assert set(MEDIA_TYPES) == {*STATUS_TYPES, *NO_STATUS_TYPES}
    _item(db, "Unr One", media_type=media_type)
    db.commit()
    expected = {"Unr One"} if media_type in STATUS_TYPES else set()
    assert _titles(admin_client, "reading_status=unread") == expected
    assert _options(admin_client, "/browse")["unread"][1] == (1 if expected else None)


@pytest.mark.parametrize("route", ROUTES)
def test_its_count_takes_in_want_to_read_and_is_what_it_finds(admin_client, shelf, route):
    options = _options(admin_client, route)
    assert options["unread"][1] == 4
    # Also the album somebody marked: Want to is about the status alone.
    assert options["want_to_read"][1] == 2
    assert {v: options[v][1] for v in ("reading", "paused", "dnf", "read")} == {
        "reading": 1, "paused": 1, "dnf": 1, "read": 1}
    # The other filters narrow it; the status chosen now does not.
    query = f"location_filter={shelf}&owned=1&reading_status=read"
    assert _options(admin_client, route, query)["unread"][1] == 1


def test_an_empty_status_from_an_old_library_is_no_status(admin_client, db, reader):
    item = _item(db, "Unr Old", owned=1)
    db.execute("INSERT INTO user_item_state (user_id, item_id, reading_status) VALUES (?, ?, '')",
               (reader["id"], item))
    db.commit()
    assert _titles(admin_client, "reading_status=unread") == {"Unr Old"}
    options = _options(admin_client, "/browse")
    assert options["unread"][1] == 1
    assert options[""] == ("All Statuses", None, True)
    # The trip list has the same rule.
    with household.user_scope(reader["id"]), get_db() as scoped:
        found = trip.suggestions(scoped, lending=True, series=False)
    assert [r["title"] for r in found["other"]["rows"]] == ["Unr Old"]


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("query, word", [
    ("", "Not started"),
    ("media_type_filter=book", "Unread"),
    ("media_type_filter=audiobook", "Unread"),
    ("media_type_filter=dvd", "Unwatched"),
    ("media_type_filter=video_game", "Unplayed"),
    ("media_type_filter=board_game", "Unplayed"),
    ("media_type_filter=puzzle", "Not started"),
    ("media_types_filter=dvd", "Unwatched"),
    ("media_types_filter=book,dvd", "Not started"),
])
def test_its_word_follows_the_type(admin_client, route, query, word):
    options = _options(admin_client, route, f"{query}&reading_status=unread")
    assert list(options) == ["", "unread", "want_to_read", "reading", "paused", "dnf", "read"]
    assert options["unread"] == (word, None, True)


def test_no_form_offers_it_and_no_write_takes_it(admin_client, db):
    item = _item(db, "Unr Plain")
    db.commit()
    for labels in (status_labels(t) for t in (None, *MEDIA_TYPES)):
        assert "unread" not in dict(labels.options())
        assert labels.label("unread") == ""
    for path in ("/scan", f"/item/{item}/edit"):
        assert 'value="unread"' not in admin_client.get(path).text
    bulk = re.search(r'x-model="bulkStatusVal".*?</select>', admin_client.get("/browse").text, re.S).group(0)
    assert "unread" not in bulk
    with pytest.raises(item_write.InvalidReadingStatus), get_db() as conn:
        item_write.update_item_fields(conn, item, {"reading_status": "unread"})


def test_each_person_has_their_own_unread(client):
    owner = _create_user("olive", "password123", "Olive", "admin")
    mia = _create_reader("Mia", guardians=(owner["id"],))
    with get_db() as db:
        _item(db, "Unr Read by Olive", reading_status="read", state_user=owner["id"])
        _item(db, "Unr Read by Mia", reading_status="read", state_user=mia)
    signed_in(client, owner)
    assert _titles(client, "reading_status=unread") == {"Unr Read by Mia"}
    client.cookies.set("shelf_reading_as", str(mia))
    assert _titles(client, "reading_status=unread") == {"Unr Read by Olive"}
    assert _options(client, "/browse")["unread"][1] == 1


def test_surprise_me_picks_an_unread_one(admin_client, db, reader):
    wanted = _item(db, "Unr Plain")
    for n in range(5):
        _item(db, f"Unr Done {n}", reading_status="read")
        _item(db, f"Unr Album {n}", media_type="cd")
    db.commit()
    for _ in range(5):
        pick = admin_client.get("/api/browse/random?reading_status=unread")
        assert pick.headers["HX-Redirect"] == f"/item/{wanted}"


def test_a_saved_search_keeps_it(admin_client, shelf):
    saved = admin_client.post("/api/saved-searches", data={
        "household_id": "1", "name": "To read", "reading_status": "unread", "owned": "1"})
    href = html_lib.unescape(re.search(r'href="(/browse\?[^"]*unread[^"]*)"', saved.text).group(1))
    options = _options(admin_client, *href.split("?"))
    assert options["unread"][2]
    assert _titles(admin_client, href.split("?")[1]) == {"Unr Plain", "Unr Wanted", "Unr Film"}


@pytest.mark.parametrize("route", ROUTES)
def test_a_status_this_shelf_does_not_know_finds_nothing(admin_client, shelf, route):
    """What an older Shelf does with a saved search that names `unread`."""
    options = _options(admin_client, route, "reading_status=someday")
    assert options["someday"] == ("someday", 0, True)
    assert options["unread"][1] == 4
    assert _titles(admin_client, "reading_status=someday") == set()


def test_the_api_takes_it(client, db, viewer_user):
    headers = _bearer(db, viewer_user)
    _item(db, "Unr Plain")
    _item(db, "Unr Wanted", reading_status="want_to_read", state_user=viewer_user["id"])
    _item(db, "Unr Done", reading_status="read", state_user=viewer_user["id"])
    _item(db, "Unr Album", media_type="cd")
    db.commit()
    body = client.get("/api/v1/items?reading_status=unread", headers=headers).json()
    assert {i["title"]: i["reading_status"] for i in body["items"]} == {
        "Unr Plain": None, "Unr Wanted": "want_to_read"}
    schema = client.get("/api/v1/openapi.json", headers=headers).json()
    (param,) = [p for p in schema["paths"]["/api/v1/items"]["get"]["parameters"] if p["name"] == "reading_status"]
    assert "unread" in param["description"]

