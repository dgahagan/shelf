"""Existing-item matches use the real client, editor gates and SQLite transaction."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from html import unescape
import json
from pathlib import Path
import re
import sqlite3
from threading import Event

import httpx
import pytest
import respx

from app import auth, features
from app.database import get_db
from app.services import lists, music_catalog, music_match
from tests.conftest import _insert_item, _insert_location


RID = "c0de0000-0000-4000-8000-000000000c01"
GROUP = "9e000000-0000-4000-8000-000000000c00"
ROOT = "https://musicbrainz.org/ws/2/release/"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def pressing():
    return json.loads((FIXTURES / f"musicbrainz_release_{RID}.json").read_text())


@pytest.fixture
def provider(pressing):
    with respx.mock(assert_all_called=False) as stub:
        stub.get(ROOT).respond(200, json={"releases": [pressing]})
        stub.get(ROOT + RID).respond(200, json=pressing)
        yield stub


@pytest.fixture
def item(db):
    item_id = _insert_item(db, title="My pressing", authors="Local artist", publisher="My label",
                           isbn=None, media_type="cd", publish_year=2001, notes="Signed", upc="5050505050531")
    db.commit()
    return item_id


def _url(item):
    return f"/api/music/items/{item}/match"


def _review_pressing(client, item, pressing):
    with respx.mock(assert_all_mocked=True, assert_all_called=True) as stub:
        stub.get(ROOT + RID).respond(200, json=pressing)
        page = client.post(_url(item), data={"release_id": RID})
    assert page.status_code == 200
    return page.text


def _preview(client, item):
    response = client.post(_url(item), data={"release_id": RID})
    assert response.status_code == 200
    assert "Lantern Song" in response.text and "TMS 303" in response.text
    assert "1999-03-08" in response.text and "CD · US" in response.text
    assert 'name="fields" value="title"' in response.text
    assert not re.search(r'<input[^>]+name="fields"[^>]*checked', response.text)
    return re.search(r'name="review" value="([^"]+)"', response.text)[1]


def _save(client, item, review, *fields):
    return client.post(_url(item) + "/save", data={"review": review, "fields": list(fields)},
                       follow_redirects=False)


def test_search_preview_then_selective_save(editor_client, db, item, provider):
    location = _insert_location(db, "Record shelf")
    db.execute("UPDATE items SET location_id=?, cover_path='covers/local.jpg' WHERE id=?", (location, item))
    db.execute("INSERT INTO lists (slug, name) VALUES ('favourites', 'Favourites')")
    lists.add(db, "favourites", item)
    music_catalog.add_identifier(db, item, "discogs_release_id", "93")
    db.execute("INSERT INTO item_copies (item_id, copy_number, copy_barcode) VALUES (?, 1, 'MY-COPY')", (item,))
    db.commit()
    before = dict(db.execute("SELECT * FROM items WHERE id=?", (item,)).fetchone())
    response = editor_client.post(_url(item), data={
        "q": "Copper", "artist": "Ferrymen", "barcode": "5050505050531", "catalog_number": "TMS 303",
    })
    assert RID in response.text and 'name="review"' not in response.text
    query = provider.calls[0].request.url.params["query"]
    assert all(key in query for key in ('release:"Copper"', 'artist:"Ferrymen"',
                                        'barcode:"5050505050531"', 'catno:"TMS 303"'))
    token = _preview(editor_client, item)
    assert music_catalog.get_release(db, item) is None
    assert dict(db.execute("SELECT * FROM items WHERE id=?", (item,)).fetchone()) == before
    response = _save(editor_client, item, token, "authors", "publish_year")
    assert response.status_code == 303 and response.headers["location"] == f"/music/item/{item}"
    assert len(provider.calls) == 2  # search and preview only, no Save lookup or cover fetch
    after = dict(db.execute("SELECT * FROM items WHERE id=?", (item,)).fetchone())
    assert after == {**before, "authors": "The Quiet Ferrymen", "publish_year": 1999,
                     "updated_at": after["updated_at"]}
    assert after["location_id"] == location and after["cover_path"] == "covers/local.jpg"
    assert lists.is_member(db, "favourites", item)
    release = music_catalog.get_release(db, item)
    assert release["musicbrainz_release_id"] == RID
    assert release["musicbrainz_release_group_id"] == GROUP
    assert release["media"][0]["tracks"][0]["title"] == "Lantern Song"
    assert [(r["identifier_type"], r["value"]) for r in release["identifiers"]] == [("discogs_release_id", "93")]
    assert db.execute("SELECT copy_barcode FROM item_copies WHERE item_id=?", (item,)).fetchone()[0] == "MY-COPY"
    page = editor_client.get(response.headers["location"])
    assert "Refresh metadata" in page.text and "Match MusicBrainz release" not in page.text
    assert _save(editor_client, item, token, "title").status_code == 409
    assert editor_client.post(_url(item), data={"release_id": RID}).status_code == 409
    assert len(provider.calls) == 2


def test_attach_only_leaves_all_local_values_intact(editor_client, db, item, provider, with_base_path):
    detail = editor_client.get(f"/item/{item}")
    assert f'href="{with_base_path}/music/item/{item}"' in detail.text
    page = editor_client.get(f"/music/item/{item}")
    assert f'action="{with_base_path}{_url(item)}"' in page.text
    before = tuple(db.execute("SELECT * FROM items WHERE id=?", (item,)).fetchone())
    token = _preview(editor_client, item)
    assert _save(editor_client, item, token).status_code == 303
    assert tuple(db.execute("SELECT * FROM items WHERE id=?", (item,)).fetchone()) == before
    assert music_catalog.get_release(db, item)["musicbrainz_release_id"] == RID


def test_review_is_bound_to_reviewer_item_and_fields(editor_client, admin_user, db, item, provider):
    other = _insert_item(db, isbn=None, media_type="cd")
    db.commit()
    token = _preview(editor_client, item)
    assert _save(editor_client, other, token).status_code == 409
    assert _save(editor_client, item, token + "tampered").status_code == 409
    assert _save(editor_client, item, token, "notes").status_code == 409
    editor_client.cookies.set("access_token", auth.create_token(admin_user["id"], "admin", "admin"))
    assert _save(editor_client, item, token).status_code == 409
    assert db.execute("SELECT count(*) FROM music_releases").fetchone()[0] == 0


def test_changing_discogs_choice_invalidates_review_even_without_a_release_row(editor_client, db, item, provider):
    token = _preview(editor_client, item)
    music_catalog.add_identifier(db, item, "discogs_release_id", "91")
    db.commit()
    assert _save(editor_client, item, token, "title").status_code == 409
    assert music_catalog.get_release(db, item) is None
    assert music_catalog.get_identifiers(db, item)[0]["value"] == "91"


@pytest.mark.parametrize("change", ["insert", "edit"])
def test_stale_media_without_release(editor_client, db, item, provider, change):
    def add_track(title):
        medium = db.execute("INSERT INTO music_media(item_id, position) VALUES (?, 1)", (item,)).lastrowid
        db.execute("INSERT INTO music_tracks(medium_id, position, title) VALUES (?, 1, ?)", (medium, title))
        db.commit()
        return medium

    if change == "edit":
        medium = add_track("Old track")
    assert music_catalog.get_release(db, item) is None
    token = _preview(editor_client, item)
    if change == "edit":
        db.execute("UPDATE music_tracks SET title='New local track' WHERE medium_id=?", (medium,))
        db.commit()
    else:
        medium = add_track("New local track")
    assert _save(editor_client, item, token, "title").status_code == 409
    tracks = db.execute("SELECT title FROM music_tracks WHERE medium_id=?", (medium,))
    assert [row[0] for row in tracks] == ["New local track"]
    assert music_catalog.get_release(db, item) is None
    assert db.execute("SELECT title FROM items WHERE id=?", (item,)).fetchone()[0] == "My pressing"


@pytest.mark.parametrize("change", ["item", "release", "track", "expired", "trashed", "feature"])
def test_stale_or_unavailable_review(editor_client, db, item, provider, change, monkeypatch):
    music_catalog.save_release(db, item, {"media": [{"tracks": [{"title": "Local"}]}]})
    db.commit()
    if change == "expired":
        monkeypatch.setattr(music_match, "REVIEW_SECONDS", -1)
    token = _preview(editor_client, item)
    if change == "item":
        db.execute("UPDATE items SET authors='New edit' WHERE id=?", (item,))
    elif change == "release":
        db.execute("UPDATE music_releases SET country='GB' WHERE item_id=?", (item,))
    elif change == "track":
        db.execute("UPDATE music_tracks SET title='Later'")
    elif change == "trashed":
        db.execute("UPDATE items SET deleted_at=CURRENT_TIMESTAMP WHERE id=?", (item,))
    elif change == "feature":
        features.set_feature_enabled(db, "music", False)
    db.commit()
    before = music_catalog.get_release(db, item)
    response = _save(editor_client, item, token, "title")
    assert response.status_code == {"trashed": 303, "feature": 403}.get(change, 409)
    assert music_catalog.get_release(db, item) == before
    assert db.execute("SELECT title FROM items WHERE id=?", (item,)).fetchone()[0] == "My pressing"


@pytest.mark.parametrize("trash", [False, True])
def test_release_taken_after_preview_is_not_restored_or_rebound(editor_client, db, item, provider, trash):
    token = _preview(editor_client, item)
    other = _insert_item(db, isbn=None, media_type="cd", title="Other pressing",
                         deleted_at="2026-01-01" if trash else None)
    music_catalog.save_release(db, other, {"musicbrainz_release_id": RID})
    db.commit()
    response = _save(editor_client, item, token, "title")
    assert response.status_code == 409 and "Other pressing" not in response.text
    assert music_catalog.get_release(db, item) is None
    assert bool(db.execute("SELECT deleted_at FROM items WHERE id=?", (other,)).fetchone()[0]) == trash
    again = editor_client.post(_url(item), data={"release_id": RID})
    assert 'role="alert"' in again.text and 'name="review"' not in again.text


@pytest.mark.parametrize("deleted_at", [None, "2026-01-01"], ids=["live", "trashed"])
def test_a_book_of_ours_does_not_hold_the_release(editor_client, db, item, provider, deleted_at):
    """A CD changed to a book keeps its release id until a music item takes it."""
    book = _insert_item(db, title="Now a book", isbn=None, deleted_at=deleted_at)
    db.execute("INSERT INTO music_releases (item_id, musicbrainz_release_id, label) VALUES (?, ?, 'Kept')",
               (book, RID))
    db.commit()

    assert _save(editor_client, item, _preview(editor_client, item)).status_code == 303

    assert {r["item_id"]: (r["musicbrainz_release_id"], r["label"] == "Kept")
            for r in db.execute("SELECT * FROM music_releases")} == {item: (RID, False), book: (None, True)}


def test_cannot_match_item_in_another_library(editor_client, db, item, provider):
    second = db.execute("INSERT INTO households (name) VALUES ('Other library')").lastrowid
    db.execute("UPDATE items SET household_id=? WHERE id=?", (second, item))
    db.commit()
    response = editor_client.post(_url(item), data={"release_id": RID}, follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, f"/music/item/{item}")
    assert "My pressing" not in response.text
    assert not provider.calls


def test_global_slot_in_another_library_discloses_no_details(editor_client, db, item, provider):
    second = db.execute("INSERT INTO households (name) VALUES ('Hidden library')").lastrowid
    holder = _insert_item(db, isbn=None, media_type="cd", title="Hidden title", household_id=second)
    music_catalog.save_release(db, holder, {"musicbrainz_release_id": RID})
    db.commit()
    page = editor_client.post(_url(item), data={"release_id": RID})
    assert 'role="alert"' in page.text and 'name="review"' not in page.text
    assert "Hidden title" not in page.text and "Hidden library" not in page.text
    assert music_catalog.get_release(db, item) is None


def test_catalogue_path_to_later_music_item(editor_client, db, item):
    db.executemany("INSERT INTO items(title, authors, media_type) VALUES (?, 'Earlier', 'cd')",
                   [(f"CD {i}",) for i in range(250)])
    db.commit()
    link = f'href="/music/item/{item}"'
    music = editor_client.get("/music")
    detail = editor_client.get(f"/item/{item}")
    assert music.status_code == detail.status_code == 200
    assert link not in music.text
    assert "My pressing" in detail.text and link in detail.text
    assert "Match MusicBrainz release" in editor_client.get(f"/music/item/{item}").text


def test_catalogue_link_requires_music_type_and_feature(editor_client, db, item):
    book = _insert_item(db, media_type="book")
    db.commit()
    assert f'href="/music/item/{book}"' not in editor_client.get(f"/item/{book}").text
    features.set_feature_enabled(db, "music", False)
    db.commit()
    assert f'href="/music/item/{item}"' not in editor_client.get(f"/item/{item}").text


def test_viewer_cannot_use_the_workflow(viewer_client, item, provider):
    assert f'href="/music/item/{item}"' not in viewer_client.get(f"/item/{item}").text
    assert "Match MusicBrainz release" not in viewer_client.get(f"/music/item/{item}").text
    assert viewer_client.post(_url(item), data={"q": "Test"}).status_code == 403
    assert viewer_client.post(_url(item), data={"release_id": RID}).status_code == 403
    assert _save(viewer_client, item, "invalid").status_code == 403
    assert not provider.calls


def test_csrf_and_invalid_id_refused_before_lookup(editor_client, item, provider):
    assert editor_client.post(_url(item), data={"release_id": "not-an-id"}).status_code == 400
    del editor_client.headers["X-CSRF-Token"]
    assert editor_client.post(_url(item), data={"release_id": RID}).status_code == 403
    assert _save(editor_client, item, "invalid").status_code == 403
    assert not provider.calls


@pytest.mark.parametrize("problem", ["wrong-id", "group-as-release", "vinyl", "oversize", "bad-track", "miss"])
def test_refuses_bad_preview_without_a_save_form(editor_client, db, item, pressing, problem):
    if problem == "wrong-id":
        pressing["id"] = RID[:-1] + "2"
    elif problem == "group-as-release":
        pressing["release-group"]["id"] = RID
    elif problem == "vinyl":
        pressing["media"][0]["format"] = '12" Vinyl'
    elif problem == "oversize":
        pressing["ignored"] = "a" * (1024 * 1024)
    elif problem == "bad-track":
        pressing["media"][0]["tracks"][0]["length"] = "too long"
    with respx.mock() as stub:
        stub.get(ROOT + RID).respond(404 if problem == "miss" else 200, json=pressing)
        page = editor_client.post(_url(item), data={"release_id": RID})
    assert 'role="alert"' in page.text and 'name="review"' not in page.text
    assert music_catalog.get_release(db, item) is None


@pytest.mark.parametrize("problem", [
    "media-object", "medium-entry", "missing-media", "tracks-object", "track-entry",
    "empty-tracks", "missing-tracks", "truncated", "release-total", "missing-disc", "boolean-total",
])
def test_malformed_listing_is_refused(editor_client, db, item, pressing, problem):
    music_catalog.save_release(db, item, {"media": [{"tracks": [{"title": "Original track"}]}]})
    db.commit()
    before = music_catalog.get_release(db, item)
    medium = pressing["media"][0]
    if problem == "media-object":
        pressing["media"] = {"format": "Vinyl", "position": 1, "tracks": []}
    elif problem == "medium-entry":
        pressing["media"].append(None)
    elif problem == "missing-media":
        del pressing["media"]
    elif problem == "tracks-object":
        medium["tracks"] = {"title": "Wrong container"}
    elif problem == "track-entry":
        medium["tracks"] = [None]
    elif problem == "empty-tracks":
        medium.update({"tracks": [], "track-count": 0})
    elif problem == "missing-tracks":
        del medium["tracks"]
    elif problem == "truncated":
        medium["track-count"] = 2
    elif problem == "release-total":
        pressing["track-count"] = 2
    elif problem == "missing-disc":
        pressing["media-count"] = 2
    else:
        pressing["track-count"] = True
    page = _review_pressing(editor_client, item, pressing)
    assert 'role="alert"' in page and 'name="review"' not in page
    assert music_catalog.get_release(db, item) == before
    assert before["media"][0]["tracks"][0]["title"] == "Original track"


_INCOMPLETE = {"empty-tracks", "missing-tracks", "truncated", "release-total", "missing-disc"}


@pytest.mark.parametrize("problem", [
    "media-object", "tracks-object", "track-entry", "boolean-total",
    *sorted(_INCOMPLETE),
])
def test_an_incomplete_listing_says_so(editor_client, item, pressing, problem):
    medium = pressing["media"][0]
    if problem == "media-object":
        pressing["media"] = {"format": "Vinyl", "position": 1, "tracks": []}
    elif problem == "tracks-object":
        medium["tracks"] = {"title": "Wrong container"}
    elif problem == "track-entry":
        medium["tracks"] = [None]
    elif problem == "boolean-total":
        pressing["track-count"] = True
    elif problem == "empty-tracks":
        # A real MusicBrainz shape: a disc entered with no track list.
        pressing["media"].append({"position": 2, "format": "CD", "track-count": 0, "tracks": []})
        pressing["media-count"] = 2
    elif problem == "missing-tracks":
        del medium["tracks"]
    elif problem == "truncated":
        medium["track-count"] = 2
    elif problem == "release-total":
        pressing["track-count"] = 2
    else:
        pressing["media-count"] = 2
    page = unescape(_review_pressing(editor_client, item, pressing))
    incomplete = "no complete track listing on MusicBrainz" in page
    invalid = "MusicBrainz returned invalid release details." in page
    assert (incomplete, invalid) == ((True, False) if problem in _INCOMPLETE else (False, True))


def test_search_hit_does_not_need_a_track_listing(editor_client, item, pressing):
    del pressing["media"][0]["tracks"]
    with respx.mock() as stub:
        stub.get(ROOT).respond(200, json={"releases": [pressing]})
        page = editor_client.post(_url(item), data={"q": "Copper"})
    assert page.status_code == 200 and f'name="release_id" value="{RID}"' in page.text
    assert 'name="review"' not in page.text


@pytest.mark.parametrize("bad_date", ["²²²²-04-03", "1999-02-29", "1999-13"])
def test_bad_date_declines_visibly(editor_client, item, pressing, bad_date):
    if bad_date == "1999-13":
        pressing["release-group"]["first-release-date"] = bad_date
    else:
        pressing["date"] = bad_date
    page = _review_pressing(editor_client, item, pressing)
    assert 'role="alert"' in page and 'name="review"' not in page


@pytest.mark.parametrize("release_date", ["2000", "2000-02", "2000-02-29"])
def test_review_keeps_date_precision(editor_client, db, item, pressing, release_date):
    pressing["date"] = release_date
    page = _review_pressing(editor_client, item, pressing)
    assert release_date in page
    token = re.search(r'name="review" value="([^"]+)"', page)[1]
    assert _save(editor_client, item, token, "publish_year").status_code == 303
    assert db.execute("SELECT publish_year FROM items WHERE id=?", (item,)).fetchone()[0] == 2000
    assert music_catalog.get_release(db, item)["release_date"] == release_date


@pytest.mark.parametrize("positions,expected", [
    ([2, 1], [(1, "Copper"), (2, "Amber")]),
    (["3", 3, "²"], [(3, "Amber"), (4, "Copper"), (5, "Bronze")]),
])
def test_medium_attribution_consistent(editor_client, db, item, pressing, positions, expected):
    pressing["track-count"] = len(positions)
    pressing["media"] = [
        {"position": n, "format": "CD", "track-count": 1, "tracks": [{"title": name}]}
        for n, name in zip(positions, ("Amber", "Copper", "Bronze"))
    ]
    page = _review_pressing(editor_client, item, pressing)
    shown = re.findall(r'<summary[^>]*>Medium (\d+) · CD · Track listing \(1\)</summary>.*?<li>1\. (\w+)</li>',
                       unescape(page), re.S)
    token = re.search(r'name="review" value="([^"]+)"', page)[1]
    assert _save(editor_client, item, token).status_code == 303
    saved = [(m["position"], m["tracks"][0]["title"]) for m in music_catalog.get_release(db, item)["media"]]
    assert [(int(n), name) for n, name in shown] == saved == expected


def test_mixed_pressing_needs_a_compatible_medium(editor_client, db, item, pressing):
    # Exact lookups may omit the aggregate counts entirely.
    del pressing["track-count"]
    pressing["media"][0]["format"] = "Vinyl"
    pressing["media"].append({"position": 2, "format": "Cassette", "tracks": [{"title": "Extra"}]})
    page = _review_pressing(editor_client, item, pressing)
    assert 'role="alert"' in page and 'name="review"' not in page
    pressing["media"][1]["format"] = "CD"
    page = _review_pressing(editor_client, item, pressing)
    token = re.search(r'name="review" value="([^"]+)"', page)[1]
    assert _save(editor_client, item, token).status_code == 303
    assert [m["format"] for m in music_catalog.get_media(db, item)] == ["Vinyl", "CD"]


def test_demotion_during_lookup_refuses_even_the_preview(editor_client, editor_user, db, item, pressing):
    def demote(request):
        from app.database import get_db
        with get_db() as other:
            other.execute("UPDATE household_members SET role='viewer' WHERE user_id=?", (editor_user["id"],))
        return httpx.Response(200, json=pressing)

    with respx.mock() as stub:
        stub.get(ROOT + RID).mock(side_effect=demote)
        response = editor_client.post(_url(item), data={"release_id": RID})
    assert response.status_code == 403 and "My pressing" not in response.text
    assert music_catalog.get_release(db, item) is None


@pytest.mark.parametrize("change", ["revoked", "role", "feature", "bound"])
def test_save_rechecks_after_waiting_for_sqlite_writer(
    editor_client, editor_user, db, item, provider, monkeypatch, change,
):
    from app.database import get_db
    from app.routers import music

    token = _preview(editor_client, item)
    waiting = Event()

    @contextmanager
    def observe_writer():
        with get_db() as conn:
            conn.set_trace_callback(lambda sql: waiting.set() if sql == "BEGIN IMMEDIATE" else None)
            yield conn

    monkeypatch.setattr(music, "get_db", observe_writer)
    db.execute("BEGIN IMMEDIATE")
    with ThreadPoolExecutor(max_workers=1) as pool:
        save = pool.submit(_save, editor_client, item, token, "title")
        try:
            assert waiting.wait(5)
            if change == "revoked":
                db.execute("UPDATE users SET token_version=token_version+1 WHERE id=?", (editor_user["id"],))
            elif change == "role":
                db.execute("UPDATE household_members SET role='viewer' WHERE user_id=?", (editor_user["id"],))
            elif change == "feature":
                features.set_feature_enabled(db, "music", False)
            else:
                music_catalog.save_release(db, item, {"musicbrainz_release_id": "already-bound"})
        finally:
            db.commit()
        assert save.result().status_code == (409 if change == "bound" else 403)
    assert db.execute("SELECT title FROM items WHERE id=?", (item,)).fetchone()[0] == "My pressing"
    assert (music_catalog.get_release(db, item) or {}).get("musicbrainz_release_id") == (
        "already-bound" if change == "bound" else None)


def test_track_failure_rolls_back_the_item_and_release(editor_client, db, item, provider):
    token = _preview(editor_client, item)
    db.execute("""CREATE TRIGGER refuse_track BEFORE INSERT ON music_tracks
                  BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
    db.commit()
    response = _save(editor_client, item, token, "title", "authors")
    assert response.status_code == 409
    assert tuple(db.execute("SELECT title, authors FROM items WHERE id=?", (item,)).fetchone()) == (
        "My pressing", "Local artist")
    assert music_catalog.get_release(db, item) is None
    assert db.execute("SELECT COUNT(*) FROM music_media").fetchone()[0] == 0


def test_search_quotes_a_title_that_holds_a_quote(editor_client, db, pressing):
    item = _insert_item(db, title='Say "Hi" \\ there', isbn=None, media_type="cd")
    db.commit()
    with respx.mock() as stub:
        route = stub.get(ROOT).respond(200, json={"releases": [pressing]})
        editor_client.post(_url(item), data={"q": 'Say "Hi" \\ there'})
    query = route.calls.last.request.url.params["query"]
    assert query == 'release:"Say \\"Hi\\" \\\\ there"'


def test_refresh_after_a_match_keeps_the_fields_the_editor_kept(editor_client, db, item, provider):
    review = _preview(editor_client, item)
    assert _save(editor_client, item, review).status_code == 303
    before = db.execute("SELECT title, authors, publisher, publish_year FROM items WHERE id=?",
                        (item,)).fetchone()
    assert tuple(before) == ("My pressing", "Local artist", "My label", 2001)
    resp = editor_client.post(f"/api/music/items/{item}/refresh", follow_redirects=False)
    assert resp.status_code == 303
    after = db.execute("SELECT title, authors, publisher, publish_year FROM items WHERE id=?",
                       (item,)).fetchone()
    assert tuple(after) == tuple(before)
    assert music_catalog.get_release(db, item)["media"][0]["tracks"][0]["title"] == "Lantern Song"



def test_review_offers_tick_all_and_save_and_refresh(editor_client, item, provider):
    page = editor_client.post(_url(item), data={"release_id": RID}).text
    assert len(re.findall(r'name="fields" value="', page)) > 1
    assert re.search(r'<button type="button" data-check-all="fields"[^>]*>\s*Tick all boxes</button>', page)
    assert re.search(r'<button type="submit" name="then" value="refresh"[^>]*>Save and refresh metadata</button>', page)


def test_save_and_refresh_saves_then_refreshes(editor_client, db, item, provider):
    review = _preview(editor_client, item)
    calls = len(provider.calls)
    response = editor_client.post(_url(item) + "/save", data={"review": review, "fields": ["authors"],
                                                              "then": "refresh"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == f"/music/item/{item}"
    assert [c.request.url.path for c in provider.calls[calls:]] == [f"/ws/2/release/{RID}"]
    assert db.execute("SELECT authors FROM items WHERE id=?", (item,)).fetchone()[0] == "The Quiet Ferrymen"
    release = music_catalog.get_release(db, item)
    assert release["musicbrainz_release_id"] == RID
    assert release["media"][0]["tracks"][0]["title"] == "Lantern Song"


def test_save_and_refresh_keeps_the_save_when_the_refresh_fails(editor_client, db, item, provider):
    review = _preview(editor_client, item)
    provider.get(ROOT + RID).respond(404)
    response = editor_client.post(_url(item) + "/save", data={"review": review, "fields": ["authors"],
                                                              "then": "refresh"}, follow_redirects=False)
    assert response.status_code == 502
    assert "MusicBrainz has no release with this id." in unescape(response.text)
    assert db.execute("SELECT authors FROM items WHERE id=?", (item,)).fetchone()[0] == "The Quiet Ferrymen"
    assert music_catalog.get_release(db, item)["musicbrainz_release_id"] == RID


# ── A refused match answers on the item's page ──────────────────────────────

STALE = "This review is no longer valid. Review the release again."
BOUND = "This item already has a MusicBrainz release."
HELD = "This release is already in a library or in Trash."
UNSAVED = "The release could not be saved. No changes were made."


def _stored(db):
    db.commit()
    return {table: [tuple(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY 1, 2")]
            for table in ("items", "music_releases", "music_media", "music_tracks", "music_identifiers")}


def _bind(db, item):
    music_catalog.save_release(db, item, {"musicbrainz_release_id": "already-bound"})
    db.commit()


def _hold(db, **fields):
    other = _insert_item(db, isbn=None, media_type="cd", title="Holder title", **fields)
    music_catalog.save_release(db, other, {"musicbrainz_release_id": RID})
    db.commit()


def _edit(db, item):
    db.execute("UPDATE items SET notes='Edited meanwhile' WHERE id=?", (item,))
    db.commit()


def _refuse_tracks(db, item):
    db.execute("""CREATE TRIGGER refuse_track BEFORE INSERT ON music_tracks
                  BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
    db.commit()


# What happens before the refused request, the request, and its answer.
REFUSED = {
    "match-bound": (_bind, lambda c, i, t: c.post(_url(i), data={"release_id": RID}), 409, BOUND),
    "match-nothing-to-search": (None, lambda c, i, t: c.post(_url(i), data={"q": "  "}), 400,
                                "Choose a release or enter a search term."),
    "match-bad-id": (None, lambda c, i, t: c.post(_url(i), data={"release_id": "nope"}), 400,
                     "Choose a release or enter a search term."),
    "save-bound": (_bind, lambda c, i, t: _save(c, i, t), 409, BOUND),
    "save-stale": (_edit, lambda c, i, t: _save(c, i, t, "title"), 409, STALE),
    "save-tampered": (None, lambda c, i, t: _save(c, i, t + "x"), 409, STALE),
    "save-unknown-field": (None, lambda c, i, t: _save(c, i, t, "notes"), 409, STALE),
    "save-held": (lambda db, i: _hold(db), lambda c, i, t: _save(c, i, t), 409, HELD),
    "save-held-in-trash": (lambda db, i: _hold(db, deleted_at="2026-01-01"),
                           lambda c, i, t: _save(c, i, t), 409, HELD),
    "save-failed": (_refuse_tracks, lambda c, i, t: _save(c, i, t, "title"), 409, UNSAVED),
}


def _refusal(response):
    """The sentence in the one refusal box, which names the item's own address."""
    (box,) = re.finditer(r'<div data-testid="music-refusal" data-page-address="([^"]*)" role="alert"[^>]*>'
                         r"(.*?)</div>", response.text, re.S)
    return box[1], unescape(box[2].strip())


def _probe_the_lock(client, monkeypatch):
    """What another writer finds when a page is drawn."""
    from app import config

    templates, seen = client.app.state.templates, []
    real = templates.TemplateResponse

    def probe(*args, **kwargs):
        with closing(sqlite3.connect(config.DATABASE_PATH, timeout=0)) as rival:
            try:
                rival.execute("BEGIN IMMEDIATE")
                rival.rollback()
                seen.append("free")
            except sqlite3.OperationalError:
                seen.append("locked")
        return real(*args, **kwargs)

    monkeypatch.setattr(templates, "TemplateResponse", probe)
    return seen


@pytest.mark.parametrize("case", REFUSED)
def test_a_refused_match_keeps_the_items_page(editor_client, db, item, provider, monkeypatch, case):
    before_it, send, status, sentence = REFUSED[case]
    token = _preview(editor_client, item)
    if before_it:
        before_it(db, item)
    stored, calls = _stored(db), len(provider.calls)
    seen = _probe_the_lock(editor_client, monkeypatch)

    response = send(editor_client, item, token)

    assert response.status_code == status
    assert _refusal(response) == (f"/music/item/{item}", sentence)
    assert "My pressing</h1>" in response.text and "Holder title" not in response.text
    assert 'name="review"' not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert _stored(db) == stored and len(provider.calls) == calls
    # The page is drawn after the write block: it reads what is committed (G112).
    assert seen == ["free"]


def test_a_release_of_another_format_is_refused_on_the_page(editor_client, db, item, provider, monkeypatch):
    """The preview refuses it too, so the reviewed release is changed here."""
    token = _preview(editor_client, item)
    real = music_match.reviewed_release
    monkeypatch.setattr(music_match, "reviewed_release", lambda *a: {
        **real(*a), "media": [{"position": 1, "format": "Cassette", "tracks": []}]})
    stored = _stored(db)

    response = _save(editor_client, item, token, "title")

    assert response.status_code == 409
    assert _refusal(response)[1] == "The release format does not match this item."
    assert _stored(db) == stored


def test_an_item_edited_during_the_lookup_makes_the_match_stale(editor_client, db, item, pressing):
    def edit(request):
        with get_db() as other:  # on the server's thread, so not `db`
            _edit(other, item)
        return httpx.Response(200, json=pressing)

    with respx.mock() as stub:
        stub.get(ROOT + RID).mock(side_effect=edit)
        response = editor_client.post(_url(item), data={"release_id": RID})
    assert response.status_code == 409
    assert _refusal(response) == (f"/music/item/{item}", STALE)


@pytest.mark.parametrize("change", ["deleted_at=CURRENT_TIMESTAMP", "media_type='book'"], ids=["trashed", "retyped"])
@pytest.mark.parametrize("action", ["match", "save"])
def test_a_match_on_an_item_that_is_gone_goes_to_its_page(editor_client, db, item, provider, change, action):
    token = _preview(editor_client, item)
    db.execute(f"UPDATE items SET {change} WHERE id=?", (item,))
    stored = _stored(db)
    response = (_save(editor_client, item, token, "title") if action == "save" else
                editor_client.post(_url(item), data={"release_id": RID}, follow_redirects=False))
    assert (response.status_code, response.headers["location"]) == (303, f"/music/item/{item}")
    assert "My pressing" not in response.text and _stored(db) == stored


def test_a_refused_save_names_nothing_of_another_librarys_holder(editor_client, db, item, provider):
    token = _preview(editor_client, item)
    second = db.execute("INSERT INTO households (name) VALUES ('Hidden library')").lastrowid
    _hold(db, household_id=second)
    response = _save(editor_client, item, token)
    assert (response.status_code, _refusal(response)[1]) == (409, HELD)
    assert "Holder title" not in response.text and "Hidden library" not in response.text
