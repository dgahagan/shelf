import json
import re
from contextlib import contextmanager
from html import unescape
from types import SimpleNamespace

import pytest

from app.database import get_db
from app.routers import music
from app.routers import settings as settings_router
from app.services import discogs, discogs_selection, music_catalog, provider_result
from tests.test_audits_routes import marked  # noqa: F401  (a fixture)


def _music_item(db, *, title="Kind of Blue", artist="Miles Davis", upc="123456789012"):
    cur = db.execute(
        "INSERT INTO items (title, authors, upc, media_type, owned, source) "
        "VALUES (?, ?, ?, 'vinyl', 1, 'musicbrainz')",
        (title, artist, upc),
    )
    item_id = cur.lastrowid
    music_catalog.save_release(
        db,
        item_id,
        {
            "title": title,
            "artist_credit": artist,
            "musicbrainz_release_id": f"mb-{item_id}",
            "musicbrainz_release_group_id": f"rg-{item_id}",
            "catalog_number": "CL 1355",
            "source": "musicbrainz",
            "media": [],
        },
    )
    # Request handlers use their own database connection. Commit seeded rows
    # before asking TestClient to read them.
    db.commit()
    return item_id


def _save_token(db):
    # Use the same sensitive-setting writer as the Settings route without
    # involving a second authenticated TestClient. admin_client/editor_client
    # share the underlying client fixture, so using both in one test would make
    # the last fixture to set access_token win.
    settings_router._upsert_setting(db, "discogs_token", "discogs-test-token")
    db.commit()


def test_music_item_lazy_loads_discogs_panel(admin_client, db):
    item_id = _music_item(db)

    response = admin_client.get(f"/music/item/{item_id}")

    assert response.status_code == 200
    assert f'hx-get="/api/music/items/{item_id}/discogs"' in response.text
    assert 'hx-trigger="load"' in response.text


def test_panel_without_token_does_not_call_discogs(admin_client, db, monkeypatch):
    item_id = _music_item(db)

    async def should_not_call(*args, **kwargs):
        raise AssertionError("Discogs must not be contacted for the idle panel")

    monkeypatch.setattr(discogs, "search_releases", should_not_call)
    monkeypatch.setattr(discogs, "lookup_release", should_not_call)

    response = admin_client.get(f"/api/music/items/{item_id}/discogs")

    assert response.status_code == 200
    assert "Configure a Discogs personal access token" in response.text
    assert "Search Discogs" not in response.text


def test_viewer_can_see_saved_release_id_without_spending_provider_credential(
    viewer_client, db, monkeypatch
):
    item_id = _music_item(db)
    discogs_selection.set_selected_release_id(db, item_id, 123456)
    db.commit()

    async def should_not_call(*args, **kwargs):
        raise AssertionError("Viewer rendering must not contact Discogs")

    monkeypatch.setattr(discogs, "lookup_release", should_not_call)

    response = viewer_client.get(f"/api/music/items/{item_id}/discogs")

    assert response.status_code == 200
    assert "Selected Discogs release" in response.text
    assert "#123456" in response.text
    assert "https://www.discogs.com/release/123456" in response.text
    assert "Search Discogs" not in response.text


def test_viewer_cannot_trigger_discogs_search_or_mutation(viewer_client, db):
    item_id = _music_item(db)

    search = viewer_client.get(f"/api/music/items/{item_id}/discogs?search=1")
    select = viewer_client.post(
        f"/api/music/items/{item_id}/discogs/select",
        data={"release_id": "123"},
        follow_redirects=False,
    )
    clear = viewer_client.post(
        f"/api/music/items/{item_id}/discogs/clear",
        follow_redirects=False,
    )

    assert search.status_code == 403
    assert select.status_code == 403
    assert clear.status_code == 403


def test_editor_search_renders_candidates_and_attribution(editor_client, db, monkeypatch):
    item_id = _music_item(db)
    _save_token(db)
    seen = {}

    async def fake_search(query, client, *, token, artist=None, barcode=None,
                          catalog_number=None, limit=20):
        seen.update(
            query=query,
            token=token,
            artist=artist,
            barcode=barcode,
            catalog_number=catalog_number,
            limit=limit,
        )
        return SimpleNamespace(
            found=True,
            payload=[{
                "discogs_release_id": 123456,
                "title": "Miles Davis - Kind of Blue",
                "release_date": "1959",
                "country": "US",
                "label": "Columbia",
                "catalog_number": "CL 1355",
                "barcodes": ["123456789012"],
                "format_summary": "Vinyl · LP",
                "discogs_url": "https://www.discogs.com/release/123456",
            }],
        )

    monkeypatch.setattr(discogs, "search_releases", fake_search)

    response = editor_client.get(f"/api/music/items/{item_id}/discogs?search=1")

    assert response.status_code == 200
    assert seen == {
        "query": "Kind of Blue",
        "token": "discogs-test-token",
        "artist": "Miles Davis",
        "barcode": "123456789012",
        "catalog_number": "CL 1355",
        "limit": 20,
    }
    assert "Miles Davis - Kind of Blue" in response.text
    assert "Use this pressing" in response.text
    assert "Data provided by Discogs" in response.text
    assert discogs_selection.get_selected_release_id(db, item_id) is None


def test_selection_validates_concrete_release_then_persists_only_its_id(
    editor_client, db, monkeypatch
):
    item_id = _music_item(db)
    music_catalog.add_identifier(db, item_id, "matrix_runout", "XSM47326-1A")
    _save_token(db)

    async def fake_lookup(release_id, client, *, token):
        assert str(release_id) == "123456"
        assert token == "discogs-test-token"
        return SimpleNamespace(
            found=True,
            payload={
                "discogs_release_id": 123456,
                "title": "Kind of Blue",
                "identifiers": [
                    {"identifier_type": "matrix_runout", "value": "API VALUE"}
                ],
            },
        )

    monkeypatch.setattr(discogs, "lookup_release", fake_lookup)

    response = editor_client.post(
        f"/api/music/items/{item_id}/discogs/select",
        data={"release_id": "123456"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/music/item/{item_id}"
    assert discogs_selection.get_selected_release_id(db, item_id) == 123456
    rows = db.execute(
        "SELECT identifier_type, value FROM music_identifiers "
        "WHERE item_id = ? ORDER BY identifier_type, value",
        (item_id,),
    ).fetchall()
    assert [(row["identifier_type"], row["value"]) for row in rows] == [
        ("discogs_release_id", "123456"),
        ("matrix_runout", "XSM47326-1A"),
    ]


def test_fresh_details_are_displayed_but_not_persisted(editor_client, db, monkeypatch):
    item_id = _music_item(db)
    discogs_selection.set_selected_release_id(db, item_id, 123456)
    _save_token(db)
    before_release = dict(db.execute(
        "SELECT * FROM music_releases WHERE item_id = ?", (item_id,)
    ).fetchone())

    async def fake_lookup(release_id, client, *, token):
        return SimpleNamespace(
            found=True,
            payload={
                "discogs_release_id": 123456,
                "title": "Discogs-only display title",
                "artist_credit": "Miles Davis",
                "release_date": "1959-08-17",
                "country": "US",
                "label": "Columbia",
                "catalog_number": "CL 1355",
                "format_summary": "Vinyl · LP · Album",
                "identifiers": [
                    {"identifier_type": "matrix_runout", "value": "XSM47326-1A"}
                ],
            },
        )

    monkeypatch.setattr(discogs, "lookup_release", fake_lookup)

    response = editor_client.get(
        f"/api/music/items/{item_id}/discogs?details=1"
    )

    assert response.status_code == 200
    assert "Discogs-only display title" in response.text
    assert "matrix runout: XSM47326-1A" in response.text
    assert "Data provided by Discogs" in response.text
    after_release = dict(db.execute(
        "SELECT * FROM music_releases WHERE item_id = ?", (item_id,)
    ).fetchone())
    assert after_release == before_release
    identifiers = db.execute(
        "SELECT identifier_type, value FROM music_identifiers WHERE item_id = ?",
        (item_id,),
    ).fetchall()
    assert [(row["identifier_type"], row["value"]) for row in identifiers] == [
        ("discogs_release_id", "123456")
    ]


def test_clear_removes_only_discogs_selection(editor_client, db):
    item_id = _music_item(db)
    music_catalog.add_identifier(db, item_id, "barcode", "123456789012")
    discogs_selection.set_selected_release_id(db, item_id, 123456)
    db.commit()

    response = editor_client.post(
        f"/api/music/items/{item_id}/discogs/clear",
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert discogs_selection.get_selected_release_id(db, item_id) is None
    assert db.execute(
        "SELECT value FROM music_identifiers "
        "WHERE item_id = ? AND identifier_type = 'barcode'",
        (item_id,),
    ).fetchone()["value"] == "123456789012"


# ── Refusals ────────────────────────────────────────────────────────────────

NOT_CONFIGURED = "Discogs is not configured. Add a token in Settings → Integrations."
LOOKUPS = [
    (provider_result.rate_limited("discogs"), "Discogs is rate-limiting requests. Try again shortly."),
    (provider_result.transport_failed("discogs"), "Discogs could not be reached."),
    (provider_result.rejected("discogs", status=401), "Discogs rejected the request. Check the configured token."),
    (provider_result.no_match("discogs"), "No matching Discogs releases were found."),
    (provider_result.no_credential("discogs"), "Discogs lookup failed."),
]
each_lookup = pytest.mark.parametrize("result,sentence", LOOKUPS, ids=lambda v: getattr(v, "outcome", ""))


def _discogs_answers(monkeypatch, result):
    async def answer(*args, **kwargs):
        return result

    monkeypatch.setattr(discogs, "lookup_release", answer)
    monkeypatch.setattr(discogs, "search_releases", answer)


def _choose(client, item_id, release_id="123"):
    return client.post(f"/api/music/items/{item_id}/discogs/select",
                       data={"release_id": release_id}, follow_redirects=False)


def _clear(client, item_id):
    return client.post(f"/api/music/items/{item_id}/discogs/clear", follow_redirects=False)


def _refusal(response, item_id):
    """The sentence in the item page's one refusal box."""
    (box,) = re.finditer(r'<div data-testid="music-refusal" data-page-address="([^"]*)" role="alert"[^>]*>'
                         r"(.*?)</div>", response.text, re.S)
    assert box[1] == f"/music/item/{item_id}" and "Kind of Blue</h1>" in response.text
    return unescape(box[2].strip())


def _identifiers(db):
    db.commit()
    return [tuple(r) for r in db.execute("SELECT * FROM music_identifiers ORDER BY 1")]


@each_lookup
def test_a_choice_discogs_does_not_confirm_says_why_on_the_page(editor_client, db, monkeypatch, result, sentence):
    item_id = _music_item(db)
    _save_token(db)
    discogs_selection.set_selected_release_id(db, item_id, 99)
    before = _identifiers(db)
    _discogs_answers(monkeypatch, result)

    response = _choose(editor_client, item_id)

    assert (response.status_code, _refusal(response, item_id)) == (502, sentence)
    assert _identifiers(db) == before


@pytest.mark.parametrize("case,status,sentence", [
    ("no-token", 400, "Discogs is not configured"),
    ("not-a-number", 400, "Invalid Discogs release id"),
    ("zero", 400, "Invalid Discogs release id"),
    ("no-concrete-release", 502, "Discogs did not return a concrete release"),
    ("no-release-row", 404, "Music release not found"),
])
def test_a_refused_choice_keeps_the_items_page(editor_client, db, monkeypatch, case, status, sentence):
    item_id = _music_item(db)
    if case != "no-token":
        _save_token(db)
    if case == "no-release-row":
        db.execute("DELETE FROM music_releases WHERE item_id = ?", (item_id,))
    before = _identifiers(db)
    _discogs_answers(monkeypatch, provider_result.found("discogs", {}))

    response = _choose(editor_client, item_id, {"not-a-number": "abc", "zero": "0"}.get(case, "123"))

    assert (response.status_code, _refusal(response, item_id)) == (status, sentence)
    assert _identifiers(db) == before


@pytest.mark.parametrize("act", [_choose, _clear], ids=["choose", "clear"])
@pytest.mark.parametrize("change", ["deleted_at = CURRENT_TIMESTAMP", "media_type = 'book'"], ids=["trashed", "retyped"])
def test_a_choice_for_an_item_that_is_gone_goes_to_its_page(editor_client, db, act, change):
    item_id = _music_item(db)
    _save_token(db)
    discogs_selection.set_selected_release_id(db, item_id, 99)
    db.execute(f"UPDATE items SET {change} WHERE id = ?", (item_id,))
    before = _identifiers(db)

    response = act(editor_client, item_id)

    assert (response.status_code, response.headers["location"]) == (303, f"/music/item/{item_id}")
    assert "Kind of Blue" not in response.text and _identifiers(db) == before


# What another request does to the item while Shelf asks Discogs.
MEANWHILE = {
    "trashed": "UPDATE items SET deleted_at = CURRENT_TIMESTAMP WHERE id = ?",
    "retyped": "UPDATE items SET media_type = 'book' WHERE id = ?",
    "purged": "DELETE FROM items WHERE id = ?",
    "release-removed": "DELETE FROM music_releases WHERE item_id = ?",
    "release-changed": "UPDATE music_releases SET musicbrainz_release_id = 'mb-other' WHERE item_id = ?",
}


@pytest.mark.parametrize("case,status,sentence", [
    ("trashed", 303, None),
    ("retyped", 303, None),
    ("purged", 303, None),
    ("release-removed", 404, "Music release not found"),
    ("release-changed", 409, "The release could not be saved. No changes were made."),
])
def test_a_choice_overtaken_during_the_lookup_writes_nothing(editor_client, db, monkeypatch, case, status, sentence):
    item_id = _music_item(db)
    _save_token(db)
    discogs_selection.set_selected_release_id(db, item_id, 99)
    db.commit()
    left = []

    async def overtaken(*args, **kwargs):
        with get_db() as other:  # on the server's thread, so not `db`
            other.execute(MEANWHILE[case], (item_id,))
            left.extend(tuple(r) for r in other.execute("SELECT * FROM music_identifiers ORDER BY 1"))
        return provider_result.found("discogs", {"discogs_release_id": 123})

    monkeypatch.setattr(discogs, "lookup_release", overtaken)

    response = _choose(editor_client, item_id)

    assert response.status_code == status
    if sentence:
        assert _refusal(response, item_id) == sentence
    else:
        assert response.headers["location"] == f"/music/item/{item_id}"
    assert _identifiers(db) == left
    assert bool(left) == (case != "purged")


@pytest.mark.parametrize("act", [_choose, _clear], ids=["choose", "clear"])
def test_the_last_check_and_the_write_are_one_step(editor_client, db, monkeypatch, act):
    """G18: with the write lock taken first, no change fits between the two."""
    item_id = _music_item(db)
    _save_token(db)
    _discogs_answers(monkeypatch, provider_result.found("discogs", {"discogs_release_id": 123}))
    opened = []

    @contextmanager
    def traced():
        with get_db() as conn:
            opened.append([])
            conn.set_trace_callback(opened[-1].append)
            yield conn

    monkeypatch.setattr(music, "get_db", traced)
    assert act(editor_client, item_id).status_code == 303
    assert opened[-1][0] == "BEGIN IMMEDIATE"
    assert any("DELETE FROM music_identifiers" in sql for sql in opened[-1])


def test_a_refused_panel_says_why_in_a_toast(viewer_client, db):
    item_id = _music_item(db)
    for path, status, sentence in (
        (f"/api/music/items/{item_id}/discogs?search=1", 403, "Editor role required"),
        ("/api/music/items/999/discogs", 404, "Music release not found"),
    ):
        response = viewer_client.get(path)
        assert (response.status_code, response.text) == (status, sentence)
        assert json.loads(response.headers["hx-trigger"]) == {
            "showToast": {"message": sentence, "type": "error"}}


@each_lookup
def test_the_discogs_sentences_are_translated(editor_client, db, monkeypatch, marked, result, sentence):  # noqa: F811
    item_id = _music_item(db)
    _save_token(db)
    _discogs_answers(monkeypatch, result)
    assert _refusal(_choose(editor_client, item_id), item_id) == "¤" + sentence
    panel = editor_client.get(f"/api/music/items/{item_id}/discogs?search=1")
    assert panel.status_code == 200 and "¤" + sentence in unescape(panel.text)


def test_the_missing_token_sentence_is_translated(editor_client, db, marked):  # noqa: F811
    item_id = _music_item(db)
    panel = editor_client.get(f"/api/music/items/{item_id}/discogs?search=1")
    assert panel.status_code == 200 and "¤" + NOT_CONFIGURED in unescape(panel.text)


def test_a_changed_pressing_says_saved_on_the_next_page(editor_client, db):
    item_id = _music_item(db)
    resp = editor_client.post(f"/api/music/items/{item_id}/discogs/clear",
                              headers={"Accept": "text/html"}, follow_redirects=False)
    assert resp.status_code == 303 and resp.cookies.get("shelf_next_page_says") == "Saved"
