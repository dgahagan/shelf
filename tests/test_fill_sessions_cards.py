"""Decide later on Shelf Fill's cards that ask (plan cataloging-sessions T9).

With a session, the not-found, older-barcode, pressing, film and board-game
cards offer **Decide later**, which posts the card's own scan (codex R8) and
swaps the card for the Put aside line (codex R14). A card that came back from
**Look up again** carries the entry on every form that continues it, Save
anyway included (codex R7), with the entry's own tags rather than the live
ones. Without a session every card is what the scan route rendered.
"""

import contextlib
import json
from html.parser import HTMLParser

import pytest

from app import household
from app.database import get_db
from app.routers import items, items_board_games, items_common, items_film_scan
from app.services import fill_sessions as fs
from app.services import locations as location_svc
from app.services import musicbrainz, provider_result
from tests.test_board_games import CASCADIA_EAN, board_game_stubs  # noqa: F401  (fixture)
from tests.test_scan_music import CODE, MBID, _release

SCAN = "/api/shelf-fill/scan"
ISBN = "9780306406157"
KIND = ("not_found", "legacy_ambiguous", "legacy_incomplete", "music_choice",
        "film_choice", "board_game_choice")


@contextlib.contextmanager
def _conn(user_id=None):
    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()


def _raw(sql, params=()):
    with household.household_scope(None), get_db() as db:
        return [dict(r) for r in db.execute(sql, params)]


@pytest.fixture
def shelf(db):
    sid = location_svc.create_location(db, "Shelf 9")
    db.commit()
    return sid


@pytest.fixture
def other_shelf(db):
    sid = location_svc.create_location(db, "Elsewhere")
    db.commit()
    return sid


@pytest.fixture
def session(editor_user, shelf):
    with _conn(editor_user["id"]) as db:
        return fs.create_session(db, name="Evening", location_id=shelf)


def _headers(sid, n):
    return {"X-Shelf-Fill-Session": str(sid), "X-Shelf-Fill-Key": f"key-{n:016d}"}


def _defer(user_id, sid, code, shelf, tags="kept"):
    with _conn(user_id) as db:
        return fs.defer(db, fs.get_session(db, sid), key="key-deferdeferdefer",
                        barcode=code, location_id=shelf, media_type="auto", tags=tags)


class _Controls(HTMLParser):
    """Every form (its action and hidden inputs) and every hx-vals control."""

    def __init__(self, text):
        super().__init__()
        self.forms, self.buttons, self._form = [], [], None
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self._form = {"action": a.get("hx-post"), "vals": a.get("hx-vals"), "inputs": []}
            self.forms.append(self._form)
        elif tag == "input" and self._form is not None and a.get("type") == "hidden":
            self._form["inputs"].append(a)
        elif tag == "button" and a.get("hx-post"):
            self.buttons.append(a)

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None


def _decide_later(text):
    return [b for b in _Controls(text).buttons if b.get("data-testid") == "fill-decide-later"]


def _fields(form):
    return {i["name"]: i.get("value", "") for i in form["inputs"]}


# ── The cards, from a stubbed scan funnel ───────────────────────────────────

def _card(kind):
    """A stand-in for `items.scan_isbn` answering with the card `kind`."""
    async def _scan_isbn(request, **form):
        templates = request.app.state.templates
        raw, loc = form["isbn"], form["location_id"]
        base = {"isbn": raw, "media_type": form["media_type"], "mode": "add",
                "location_id": loc, "platform": form["platform"], "tags": form["tags"]}
        if kind == "not_found":
            # The funnel names the type it detected, as `scan_isbn` does.
            return templates.TemplateResponse(request, "fragments/scan_result.html", {
                **base, "media_type": "book", "status": "not_found", "message": "Not found",
                "locations": items_common._manual_form_locations()})
        if kind == "legacy_ambiguous":
            return templates.TemplateResponse(request, "fragments/scan_result.html", {
                **base, "status": kind, "legacy_candidates": [
                    {"isbn13": "9780590353427", "isbn10": "0590353427", "title": "One"}]})
        if kind == "legacy_incomplete":
            return templates.TemplateResponse(request, "fragments/scan_result.html",
                                              {**base, "status": kind})
        if kind == "music_choice":
            return templates.TemplateResponse(request, "fragments/music_scan_choices.html", {
                "status": kind, "upc": raw, "releases": [_release()],
                "media_types": {MBID: "cd"}})
        if kind == "film_choice":
            return items_film_scan._choice_card(
                request, templates, upc_norm=raw, fallback_title="Heat",
                choices=[{"tmdb_id": 9, "title": "Heat", "kind": "movie"}],
                location_id=loc, mode="add", disc_format="bluray")
        return items_board_games._choice_card(
            request, templates, upc_raw=raw, location_id=loc, mode="add",
            candidates=[{"bgg_id": 2, "title": "Cascadia"}])
    return _scan_isbn


def _scan(client, shelf, headers=None, kind="not_found", code=ISBN, monkeypatch=None, **form):
    monkeypatch.setattr(items, "scan_isbn", _card(kind))
    data = {"isbn": code, "location_id": shelf, "media_type": "auto", "tags": "fresh", **form}
    return client.post(SCAN, data=data, headers=headers or {})


class TestDecideLaterIsOffered:
    @pytest.mark.parametrize("kind", KIND)
    def test_only_with_a_session(self, editor_client, shelf, session, monkeypatch, kind):
        bare = _scan(editor_client, shelf, kind=kind, monkeypatch=monkeypatch)
        assert _decide_later(bare.text) == []
        assert "fill_entry" not in bare.text
        resp = _scan(editor_client, shelf, _headers(session, 1), kind=kind, monkeypatch=monkeypatch)
        [button] = _decide_later(resp.text)
        assert button["hx-post"] == f"/api/shelf-fill/sessions/{session}/defer"
        assert button["hx-target"] == "closest .scan-result"
        # The card's own scan, never the live pickers (codex R8).
        assert json.loads(button["hx-vals"]) == {
            "isbn": ISBN, "location_id": str(shelf), "media_type": "auto",
            "platform": "", "tags": "fresh"}
        assert "hx-include" not in button
        assert "scan-result" in resp.text

    @pytest.mark.parametrize("kind", ("not_found", "board_game_choice"))
    def test_without_a_session_only_the_shelf_is_chosen_in_the_add_form(
            self, editor_client, shelf, monkeypatch, kind):
        captured = {}
        inner = _card(kind)

        async def _keep(request, **form):
            captured["body"] = (await inner(request, **form)).body
            return await inner(request, **form)
        monkeypatch.setattr(items, "scan_isbn", _keep)
        resp = editor_client.post(SCAN, data={"isbn": ISBN, "location_id": shelf,
                                              "media_type": "auto", "tags": "fresh"})
        want = captured["body"].decode()
        if kind == "not_found":
            blank = f'<option value="{shelf}">'
            assert want.count(blank) == 1
            want = want.replace(blank, f'<option value="{shelf}" selected>')
        assert resp.text == want

    @pytest.mark.parametrize("kind", KIND)
    def test_a_card_resolving_an_entry_does_not_offer_it_again(
            self, editor_client, editor_user, shelf, session, monkeypatch, kind):
        entry = _defer(editor_user["id"], session, ISBN, shelf)
        resp = _scan(editor_client, shelf, _headers(session, 1), kind=kind,
                     monkeypatch=monkeypatch, fill_entry=str(entry))
        assert _decide_later(resp.text) == []
        continuing = [f for f in _Controls(resp.text).forms if f["action"]]
        assert continuing
        for form in continuing:
            carried = _fields(form).get("fill_entry") or json.loads(form["vals"] or "{}").get("fill_entry")
            assert carried == str(entry), form["action"]


class TestDecideLaterPutsTheCardAside:
    def test_the_card_is_put_aside_on_its_own_shelf(
            self, editor_client, shelf, other_shelf, session, monkeypatch):
        resp = _scan(editor_client, other_shelf, _headers(session, 1), monkeypatch=monkeypatch)
        [button] = _decide_later(resp.text)
        put = editor_client.post(button["hx-post"], data=json.loads(button["hx-vals"]),
                                 headers=_headers(session, 2))
        assert 'data-scan-status="put_aside"' in put.text
        [entry] = _raw("SELECT * FROM fill_entries")
        assert (entry["result"], entry["barcode"], entry["location_id"], entry["tags"]) == (
            "deferred", ISBN, other_shelf, "fresh")
        assert _raw("SELECT id FROM items") == []


class TestTheContinuationResolvesTheEntry:
    def test_the_legacy_card_comes_back_to_shelf_fill_with_the_entry(
            self, editor_client, editor_user, shelf, session, monkeypatch):
        entry = _defer(editor_user["id"], session, ISBN, shelf)
        for kind in ("legacy_ambiguous", "legacy_incomplete"):
            resp = _scan(editor_client, shelf, _headers(session, 1), kind=kind,
                         monkeypatch=monkeypatch, fill_entry=str(entry))
            [form] = _Controls(resp.text).forms
            assert form["action"] == SCAN
            assert _fields(form)["fill_entry"] == str(entry)

    def test_save_anyway_resolves_the_entry_on_the_cards_shelf(
            self, editor_client, editor_user, shelf, other_shelf, session, monkeypatch):
        entry = _defer(editor_user["id"], session, ISBN, shelf)
        resp = _scan(editor_client, shelf, _headers(session, 1), monkeypatch=monkeypatch,
                     fill_entry=str(entry), tags="kept")
        [button] = [b for b in _Controls(resp.text).buttons
                    if b.get("data-testid") == "save-unresolved"]
        vals = json.loads(button["hx-vals"])
        # What htmx sends: the included live pickers, then hx-vals over them.
        live = {"location_id": str(other_shelf), "tags": "live"}
        editor_client.post(button["hx-post"], data={**live, **vals}, headers=_headers(session, 2))
        [row] = _raw("SELECT * FROM fill_entries")
        [item] = _raw("SELECT * FROM items")
        assert (row["id"], row["result"], row["item_id"]) == (entry, "added", item["id"])
        assert item["location_id"] == shelf
        assert sorted(_tags(item["id"])) == ["Unresolved", "kept"]

    def test_the_manual_form_carries_the_entry_and_preselects_the_shelf(
            self, editor_client, editor_user, shelf, session, monkeypatch):
        entry = _defer(editor_user["id"], session, ISBN, shelf)
        resp = _scan(editor_client, shelf, _headers(session, 1), monkeypatch=monkeypatch,
                     fill_entry=str(entry), tags="kept")
        manual = next(f for f in _Controls(resp.text).forms if f["action"] == "/api/items/manual")
        assert json.loads(manual["vals"]) == {"fill_entry": str(entry), "tags": "kept"}
        assert f'<option value="{shelf}" selected>' in resp.text

    def test_a_pressing_pick_resolves_the_entry_with_its_own_tags(
            self, editor_client, editor_user, shelf, session, monkeypatch):
        async def _lookup(release_id, client):
            return provider_result.found("musicbrainz", _release(release_id))

        async def _art(release_id, client):
            return provider_result.found("coverartarchive", [], status=404)
        monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)
        monkeypatch.setattr(musicbrainz, "cover_art", _art)
        entry = _defer(editor_user["id"], session, CODE, shelf)
        resp = _scan(editor_client, shelf, _headers(session, 1), kind="music_choice", code=CODE,
                     monkeypatch=monkeypatch, fill_entry=str(entry), tags="kept")
        [form] = _Controls(resp.text).forms
        assert form["action"] == "/api/shelf-fill/music-pick"
        fields = _fields(form)
        assert (fields["fill_entry"], fields["tags"]) == (str(entry), "kept")
        assert not any("tags-sync" in (i.get("class") or "") for i in form["inputs"])
        editor_client.post(form["action"], data=fields, headers=_headers(session, 2))
        [row] = _raw("SELECT * FROM fill_entries")
        assert (row["id"], row["result"]) == (entry, "added")
        assert _tags(row["item_id"]) == ["kept"]

    def test_a_board_game_pick_resolves_the_entry(
            self, editor_client, editor_user, shelf, session, monkeypatch,
            board_game_stubs):  # noqa: F811
        entry = _defer(editor_user["id"], session, CASCADIA_EAN, shelf)
        resp = _scan(editor_client, shelf, _headers(session, 1), kind="board_game_choice",
                     code=CASCADIA_EAN, monkeypatch=monkeypatch, fill_entry=str(entry),
                     tags="kept")
        [form] = _Controls(resp.text).forms
        fields = _fields(form)
        assert (fields["fill_entry"], fields["tags"], fields["location_id"]) == (
            str(entry), "kept", str(shelf))
        editor_client.post(form["action"], data=fields, headers=_headers(session, 2))
        [row] = _raw("SELECT * FROM fill_entries")
        assert (row["id"], row["result"]) == (entry, "added")


def _tags(item_id):
    return [r["name"] for r in _raw(
        "SELECT t.name FROM item_tags it JOIN tags t ON t.id = it.tag_id "
        "WHERE it.item_id = ? ORDER BY t.name", (item_id,))]


class TestThePickerRidesTheCard:
    """codex-B10: a card's filing controls carry the picker's type and
    platform at the scan, so the session resumes with them, never with the
    pressing's or the item's own medium."""

    @pytest.mark.parametrize("kind", ("not_found", "music_choice", "film_choice",
                                      "board_game_choice"))
    def test_every_filing_control_carries_the_scans_picker(
            self, editor_client, shelf, session, monkeypatch, kind):
        resp = _scan(editor_client, shelf, _headers(session, 1), kind=kind,
                     monkeypatch=monkeypatch, media_type="video_game", platform="PC")
        controls = _Controls(resp.text)
        if kind == "not_found":
            filing = [json.loads(b["hx-vals"]) for b in controls.buttons
                      if b.get("data-testid") == "save-unresolved"]
        else:
            filing = [_fields(f) for f in controls.forms if f["action"]]
        assert filing
        for fields in filing:
            assert (fields.get("fill_media_type"), fields.get("fill_platform")) == (
                "video_game", "PC")

    @pytest.mark.parametrize("in_session", (True, False))
    def test_every_film_form_carries_the_disc_format(
            self, editor_client, shelf, session, monkeypatch, in_session):
        resp = _scan(editor_client, shelf, _headers(session, 1) if in_session else None,
                     kind="film_choice", monkeypatch=monkeypatch)
        forms = [_fields(f) for f in _Controls(resp.text).forms if f["action"]]
        assert len(forms) == 2
        assert [f["disc_format"] for f in forms] == ["bluray", "bluray"]

    def test_without_a_session_no_picker_rides(self, editor_client, shelf, monkeypatch):
        resp = _scan(editor_client, shelf, kind="music_choice", monkeypatch=monkeypatch)
        assert "fill_media_type" not in resp.text

    def test_a_pressing_pick_resumes_with_the_scans_picker(
            self, editor_client, shelf, session, monkeypatch):
        async def _lookup(release_id, client):
            return provider_result.found("musicbrainz", _release(release_id))

        async def _art(release_id, client):
            return provider_result.found("coverartarchive", [], status=404)
        monkeypatch.setattr(musicbrainz, "lookup_release", _lookup)
        monkeypatch.setattr(musicbrainz, "cover_art", _art)
        resp = _scan(editor_client, shelf, _headers(session, 1), kind="music_choice", code=CODE,
                     monkeypatch=monkeypatch, media_type="vinyl", platform="", tags="fresh")
        [form] = _Controls(resp.text).forms
        editor_client.post(form["action"], data=_fields(form), headers=_headers(session, 2))
        [row] = _raw("SELECT * FROM fill_entries")
        [s] = _raw("SELECT media_type, platform FROM fill_sessions")
        [item] = _raw("SELECT media_type FROM items")
        assert (row["media_type"], s["media_type"], item["media_type"]) == ("vinyl", "vinyl", "cd")
