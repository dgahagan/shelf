"""Text that used to stay English whatever language the reader chose.

A string with an Italian translation is read in Italian. One without is read
through a stub catalog, so no test here depends on a translator's words.
"""
import html
import importlib.util
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

import pytest

from app import i18n
from app.routers import music
from app.services import periodical_scan, provider_result
from tests.conftest import _insert_item, _insert_location
from tests.test_music_foundation import _SAMPLE_RELEASE
from tests.test_release_watch_ui import _card, _seed
from tests.test_share_links import _create_link

IT = {"Accept-Language": "it"}
BOARD_GAME = "Gioco da tavolo"
VINYL = "Vinile"


@pytest.fixture
def catalog(monkeypatch):
    """Replace every catalog with one that holds only the given words.

    A key is a message, or (context, message)."""
    def use(words):
        class Stub:
            def gettext(self, message):
                return words.get(message, message)

            def pgettext(self, context, message):
                return words.get((context, message), message)

            def ngettext(self, singular, plural, n):
                return singular if n == 1 else plural

        monkeypatch.setattr(i18n, "_catalog", lambda domain, lang: Stub())
    return use


def _between(page, start, end):
    """The part of the page from the first `start` to the next `end`."""
    assert start in page, start
    return page.split(start, 1)[1].split(end, 1)[0]


def _texts(fragment):
    """The page text of a fragment, one entry for each run between tags."""
    return [html.unescape(t).strip() for t in re.split(r"<[^>]*>", fragment) if t.strip()]


def _option(page, select, value):
    options = _between(page, select, "</select>")
    return re.search(rf'<option value="{value}"[^>]*>([^<]*)</option>', options)[1]


# --- media types --------------------------------------------------------------


def test_shelf_fill_types(admin_client):
    page = admin_client.get("/shelf-fill", headers=IT).text
    assert _option(page, 'id="shelf-fill-media-type"', "board_game") == BOARD_GAME


def test_a_tag_scope(admin_client, db):
    tag = db.execute("INSERT INTO tags (household_id, name) VALUES (1, 'heavy')").lastrowid
    db.commit()
    page = admin_client.get("/settings", headers=IT).text
    assert _option(page, f'id="tag-scope-{tag}"', "board_game") == BOARD_GAME


def test_stats_types(admin_client, db):
    _insert_item(db, title="Harbour Lights", isbn=None, media_type="board_game")
    db.commit()
    page = admin_client.get("/stats", headers=IT).text
    by_type = _between(page, "<!-- By Media Type -->", "<!-- By Location -->")
    recent = page.split("<!-- Recent Additions -->", 1)[1]
    assert BOARD_GAME in _texts(by_type) and "Board Game" not in _texts(by_type)
    assert f"· {BOARD_GAME}" in _texts(recent)


def test_music_types(admin_client, db, monkeypatch):
    unknown = dict(_SAMPLE_RELEASE, title="Unknown Disc", format_summary="MiniDisc",
                   media=[{"format": "MiniDisc", "tracks": []}])

    async def search(*args, **kwargs):
        return provider_result.found("musicbrainz", [dict(_SAMPLE_RELEASE), unknown])

    monkeypatch.setattr(music.musicbrainz, "search_releases", search)
    item = _insert_item(db, title="Held Record", isbn=None, media_type="vinyl", authors="A Band")
    db.commit()

    page = admin_client.get("/music", params={"q": "moon"}, headers=IT).text
    known, other = page.split("<article")[1:3]
    label = _between(known, 'text-shelf-muted mt-2">', "</p>")
    assert label.split("·")[0].strip() == VINYL
    assert '12" Vinyl' in html.unescape(label)  # the provider's own words
    assert _option(known, 'name="media_type"', "vinyl") == VINYL
    label = _between(other, 'text-shelf-muted mt-2">', "</p>")
    assert label.split("·")[0].strip() == "Scegli il formato"
    row = _between(page, f'href="/music/item/{item}"', "</a>")
    assert f"A Band · {VINYL}" in _texts(row)

    page = admin_client.get(f"/music/item/{item}", headers=IT).text
    kind = _between(page, '<p class="text-xs text-shelf-muted">', "</p>")
    assert _texts(kind)[0].split("·")[0].strip() == VINYL


def test_valuation_report_types(admin_client, db):
    _insert_item(db, title="Harbour Lights", isbn=None, media_type="board_game", owned=1)
    db.commit()
    page = admin_client.get("/api/valuation/report", headers=IT).text
    cells = _texts(_between(page, "<tbody", "</tbody>"))
    assert BOARD_GAME in cells and "Board Game" not in cells


def test_a_cover_review_card(admin_client, db):
    first = _insert_item(db, title="Harbour Lights", isbn=None, media_type="board_game")
    second = _insert_item(db, title="Second Game", isbn=None, media_type="board_game")
    db.execute("UPDATE items SET updated_at = '2026-01-02 00:00:00' WHERE id = ?", (first,))
    db.execute("UPDATE items SET updated_at = '2026-01-01 00:00:00' WHERE id = ?", (second,))
    db.commit()

    page = admin_client.get("/cover-review", headers=IT).text
    assert BOARD_GAME in _texts(_between(page, 'data-testid="cover-review-title"', "</div>"))
    card = admin_client.get(f"/api/covers/review/next?after={first}&pos=1&total=2", headers=IT).text
    assert "Second Game" in card
    assert BOARD_GAME in _texts(_between(card, 'data-testid="cover-review-title"', "</div>"))


def test_a_related_media_candidate(editor_client, db):
    item = _insert_item(db, title="Harbour Lights", isbn=None)
    _insert_item(db, title="Harbour Lights: The Game", isbn=None, media_type="board_game")
    db.commit()
    url = f"/api/related-media/items/{item}/search"
    assert BOARD_GAME in _texts(editor_client.get(url, params={"q": "Harbour"}, headers=IT).text)
    assert "Board Game" in _texts(editor_client.get(url, params={"q": "Harbour"}).text)


# --- the rest of the templates ------------------------------------------------


def test_the_boardgamegeek_card(admin_client, catalog):
    page = admin_client.get("/settings", headers=IT).text
    form = _between(page, 'id="bgg_api_token"', "</form>")
    assert "Salva" in _texts(form) and "Save" not in _texts(form)

    card = _between(admin_client.get("/settings").text, "<!-- BoardGameGeek", "LibraryThing</h2>")
    assert ('Register a free application at <a href="https://boardgamegeek.com/applications" target="_blank" '
            'rel="noopener noreferrer" class="text-shelf-accent">boardgamegeek.com/applications</a> and paste '
            "its token here. A GameUPC key is optional; without one, Shelf uses GameUPC's public test service."
            ) in card
    catalog({"BGG API token": "T-1", "Your BGG application token": "T-2", "Optional GameUPC key": "T-3"})
    card = _between(admin_client.get("/settings").text, "<!-- BoardGameGeek", "LibraryThing</h2>")
    assert "T-1" in _texts(card)
    assert 'placeholder="T-2"' in card and 'placeholder="T-3"' in card


def test_the_arrange_buttons(editor_client, db, catalog):
    shelf = _insert_location(db, "Shelf 1")
    item = _insert_item(db, title="On The Shelf", isbn=None, location_id=shelf)
    db.execute("INSERT INTO item_copies (item_id, copy_number, location_id, is_primary) VALUES (?, 1, ?, 1)",
               (item, shelf))
    db.commit()

    def buttons():
        page = editor_client.get(f"/locations/{shelf}/arrange").text
        return dict(re.findall(r'data-auto-order="(\w+)"[^>]*>([^<]*)<', page))

    english = {"title": "Title", "author": "Creator", "series": "Series", "release": "Release", "issue": "Issue"}
    assert buttons() == english
    # The plain "Release" is the button that gives up a gift claim.
    catalog({"Creator": "T-creator", "Issue": "T-issue", "Release": "T-give-up"})
    assert buttons() == english | {"author": "T-creator", "issue": "T-issue"}
    catalog({("sort order", "Release"): "T-date"})
    assert buttons()["release"] == "T-date"


@pytest.mark.parametrize("name", ["O'Brien", 'A "B"', "100% <b>"])
def test_a_delete_question_holds_the_name_as_typed(admin_client, db, name):
    tag = db.execute("INSERT INTO tags (household_id, name) VALUES (1, ?)", (name,)).lastrowid
    shelf = _insert_location(db, name)
    item = _insert_item(db, title=name, isbn=None)
    db.commit()

    def question(page, action, attribute):
        return html.unescape(re.search(rf'{action}"[^>]*?{attribute}="([^"]*)"', page)[1])

    page = admin_client.get("/settings").text
    assert question(page, f"/api/tags/{tag}/delete", "data-confirm") == (
        f"Delete tag '{name}' from every item, including items in Trash?")
    assert question(page, f"/api/locations/{shelf}/delete", "data-confirm") == f"Delete location '{name}'?"
    page = admin_client.get(f"/item/{item}").text
    assert question(page, f'hx-delete="/api/items/{item}', "hx-confirm") == f"Move '{name}' to Trash?"


def test_a_delete_question_is_translated(admin_client, db, catalog):
    _insert_location(db, 'A "B"')
    db.commit()
    catalog({"Delete location '%(name)s'?": "T: %(name)s"})
    assert 'data-confirm="T: A &#34;B&#34;"' in admin_client.get("/settings").text


def test_the_scope_of_a_share_link(admin_client, db):
    for scope in ("wishlist", "collection"):
        assert admin_client.post("/api/share", data={"scope": scope}, follow_redirects=False).status_code == 303
    page = admin_client.get("/settings", headers=IT).text
    badges = [_texts(row)[0] for row in page.split('data-testid="share-link-row">')[1:]]
    assert sorted(badges) == ["Collezione", "Lista desideri"]


def _share_names(client, token):
    """The names a visitor reads: the tab's title and the page's heading."""
    page = client.get(f"/share/{token}")
    assert page.status_code == 200
    return (html.unescape(_between(page.text, "<title>", "</title>")),
            html.unescape(_between(page.text, '<h1 class="text-2xl font-bold">', "</h1>")))


def test_a_share_link_with_no_label(admin_client, client, catalog):
    links = {scope: _create_link(admin_client, scope=scope, label="")["token"]
             for scope in ("wishlist", "collection")}
    client.cookies.clear()

    assert _share_names(client, links["wishlist"]) == ("Wishlist - Shelf", "Wishlist")
    assert _share_names(client, links["collection"]) == ("Library - Shelf", "Library")
    catalog({"Wishlist": "T-wishlist", "Library": "T-library"})
    assert _share_names(client, links["wishlist"]) == ("T-wishlist - Shelf", "T-wishlist")
    assert _share_names(client, links["collection"]) == ("T-library - Shelf", "T-library")


def test_a_share_label_is_shown_as_typed(admin_client, client, catalog):
    # The owner's own words, though the catalog knows them.
    token = _create_link(admin_client, label="Library")["token"]
    client.cookies.clear()
    catalog({"Wishlist": "T-wishlist", "Library": "T-library"})
    assert _share_names(client, token) == ("Library - Shelf", "Library")


def test_the_series_watch_button(editor_client, db, catalog):
    _seed(db)

    def label(name):
        card = _card(editor_client.get("/series").text, name)
        return _between(card, 'data-testid="watch-series"', "</button>").split(">", 1)[1]

    assert (label("Dune"), label("Expanse")) == ("Watching", "Watch for new volumes")
    # The plain "Watching" is the status of a film somebody is watching now.
    catalog({"Watching": "T-status", ("series watch", "Watching"): "T-on",
             "Watch for new volumes": "T-off"})
    assert (label("Dune"), label("Expanse")) == ("T-on", "T-off")


def test_the_pill_of_a_watched_series_for_a_viewer(viewer_client, db, catalog):
    _seed(db)
    catalog({"Watching": "T-status", ("series watch", "Watching"): "T-on"})
    assert _between(viewer_client.get("/series").text, 'data-testid="watching-pill">', "<") == "T-on"


def test_a_periodical_with_no_title(admin_client, monkeypatch, catalog):
    async def resolve(raw, client):
        return provider_result.no_match("issn")

    monkeypatch.setattr(periodical_scan, "resolve_barcode", resolve)

    def heading():
        card = admin_client.post("/api/scan", data={
            "isbn": "977016173700805", "media_type": "magazine", "mode": "add"}).text
        return _between(card, "data-scan-title>", "</h3>")

    assert heading() == "Publication title needed"
    catalog({"Publication title needed": "T-title"})
    assert heading() == "T-title"


# --- text built in Python -----------------------------------------------------


def test_stats_names_no_location_apart_from_a_shelf_called_unassigned(admin_client, db, catalog):
    shelf = _insert_location(db, "Unassigned")
    _insert_item(db, title="On the shelf", isbn=None, location_id=shelf)
    _insert_item(db, title="On the shelf too", isbn=None, location_id=shelf)
    _insert_item(db, title="Nowhere", isbn=None)
    db.commit()

    def rows():
        page = admin_client.get("/stats").text
        part = _between(page, "<!-- By Location -->", "<!-- Recent Additions -->")
        return re.findall(r"<span[^>]*>([^<]*)</span>\s*<span[^>]*>(\d+)</span>", part)

    assert rows() == [("Unassigned", "2"), ("Unassigned", "1")]
    # The plain "Unassigned" is the heading over books in no series.
    catalog({"Unassigned": "T-no-series"})
    assert rows() == [("Unassigned", "2"), ("Unassigned", "1")]
    catalog({("location", "Unassigned"): "T-no-place"})
    assert rows() == [("Unassigned", "2"), ("T-no-place", "1")]


def test_the_empty_stats_charts(admin_client, db, catalog):
    messages = {
        "read": "Mark books as read (with a finish date) to build this chart",
        "rating": "Rate items to build this chart",
        "growth": "No items yet",
        "authors": "No authors yet",
        "valuation": "Run a batch valuation to start tracking value over time",
    }
    # Two snapshots draw the chart, and a value of nothing leaves it empty.
    db.executemany("INSERT INTO valuation_history (total_value, priced_count) VALUES (?, ?)", [(0, 0), (0, 0)])
    db.commit()

    def charts():
        page = admin_client.get("/stats").text
        return {name: _texts(_between(page, f'data-testid="chart-{name}"', "</svg>"))[-1] for name in messages}

    assert charts() == messages
    catalog({message: f"T-{name}" for name, message in messages.items()})
    assert charts() == {name: f"T-{name}" for name in messages}


def test_the_wrap_up_period_list(admin_client, db, monkeypatch, catalog):
    from app.routers import pages
    monkeypatch.setattr(pages, "_today", lambda: date(2026, 3, 9))

    def options(**kwargs):
        page = admin_client.get("/stats/wrapup", **kwargs).text
        return _texts(_between(page, 'id="wrapup-period"', "</select>"))[1:]

    assert options() == ["2026 — whole year", "March 2026"]
    assert "marzo 2026" in options(headers=IT)
    catalog({"%(year)s — whole year": "T-%(year)s"})
    assert options() == ["T-2026", "March 2026"]


def test_the_duplicates_headings(admin_client, catalog):
    english = ["Same ISBN or barcode", "Same title and author", "Probably duplicates — check before merging."]

    def headings():
        lists = admin_client.get("/duplicates").text.split("<section data-dup-list=")[1:3]
        first, second = (_texts(_between(part, "<div>", "</div>")) for part in lists)
        return first + second

    assert headings() == english
    catalog({english[0]: "T-1", english[1]: "T-2", english[2]: "T-3"})
    assert headings() == ["T-1", "T-2", "T-3"]


# --- scripts ------------------------------------------------------------------


@pytest.mark.parametrize("script, messages", [
    ("scan.js", ["no location"]),
    ("components-settings.js", ["Library selection saved", "Save failed", "Moved {count} items to Trash",
                                "Cleanup failed", "Enter new password (min 8 characters):"]),
    ("romm-settings.js", ["Saving…", "Testing connection…", "{count} games"]),
    ("komga-settings.js", ["Saving…", "Testing connection…"]),
    ("kavita-settings.js", ["Saving…", "Testing connection…"]),
    ("intake.js", ["free · local"]),
    ("component-load-guard.js", ["This page did not load fully — reload it."]),
    ("wrapup.js", ["WRAP-UP", "Nothing finished", "{count} added to the library",
                   "Top author: {name} ({count})", "{period} wrap-up"]),
])
def test_a_script_message_is_extracted(script, messages):
    found = {m.id for m in _js_messages() if any(f"static/js/{script}" in f for f, _ in m.locations)}
    assert set(messages) <= found


@lru_cache(maxsize=1)
def _js_messages():
    path = Path(__file__).resolve().parent.parent / "scripts" / "i18n.py"
    spec = importlib.util.spec_from_file_location("i18n_script", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return list(script._extract("js"))
