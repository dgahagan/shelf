"""#299: a reviewed Book belongs to the original Shelf Fill scan."""

import json
import re
import sqlite3

import pytest

from app import features
from app.database import get_db
from app.routers import items_common, shelf_fill
from app.services import fill_sessions, item_write, locations, provider_result, retail_review, tags, upcitemdb

RETAIL = "2928377166533"
ISBN = "9780306406157"
FILL = "/api/shelf-fill"
PICK = FILL + "/book-pick"
REVIEW = "/api/books/retail/review"
SCAN = {"isbn": RETAIL, "media_type": "book", "platform": "Switch", "tags": "Signed"}


@pytest.fixture(autouse=True)
def providers(monkeypatch):
    async def miss(upc, client):
        assert upc == RETAIL
        return provider_result.no_match("upcitemdb")

    async def book(isbn, hc_token, client, **kwargs):
        assert isbn == ISBN
        metadata = {"title": "Provider title", "authors": "A. Author"}
        return metadata, "openlibrary", {}, provider_result.found("openlibrary", metadata)

    monkeypatch.setattr(upcitemdb, "lookup", miss)
    monkeypatch.setattr(items_common, "_lookup_metadata", book)


@pytest.fixture
def shelves(db):
    room = locations.create_location(db, "Study")
    shelf = locations.create_location(db, "Top", parent_id=room)
    other = locations.create_location(db, "Bottom", parent_id=room)
    db.commit()
    return shelf, other


@pytest.fixture
def session(editor_client, shelves):
    response = editor_client.post(FILL + "/sessions", data={"location_id": shelves[1], "tags": "Old"})
    assert response.status_code == 200
    return int(response.headers["HX-Redirect"].split("session=")[1])


def _headers(sid, n=2):
    if sid is None:
        return {}
    return {"X-Shelf-Fill-Session": str(sid), "X-Shelf-Fill-Key": f"key-{n:016d}"}


def _review(client, db, shelf, sid, entry=""):
    data = dict(SCAN, location_id=shelf, fill_entry=entry)
    card = client.post(FILL + "/scan", data=data, headers=_headers(sid, 1))
    assert card.status_code == 200 and 'data-scan-status="not_found"' in card.text
    [values] = re.findall(r"data-retail-open[^>]*hx-vals='([^']+)'", card.text)
    start = json.loads(values)
    assert start["step"] == "start" and start["ticket"]

    def review(stage, **fields):
        response = client.post(REVIEW, data={"ticket": start["ticket"], **fields})
        assert response.status_code == 200 and f'data-retail-step="{stage}"' in response.text
        return response.text

    review("search", **start)
    edit = review("edit", step="isbn", isbn=ISBN)
    assert "Provider title" in edit
    summary = review("confirm", step="check", isbn=ISBN, title="My edition", authors="A. Author")
    assert "My edition" in summary and "Top" in summary and "Signed" in summary
    [form] = re.findall(r"<form\b[^>]*data-retail-confirm.*?</form>", summary, re.S)
    assert f'hx-post="{PICK}"' in form
    payload = dict(re.findall(r'name="(\w+)" value="([^"]*)"', form))
    assert payload["confirm_book"] == "yes" and payload["ticket"] != start["ticket"]
    assert not db.execute("SELECT id FROM items WHERE isbn = ? OR upc = ?", (ISBN, RETAIL)).fetchall()
    return payload


def _book(db):
    [item] = db.execute("SELECT * FROM items WHERE isbn = ? OR upc = ?", (ISBN, RETAIL))
    [copy] = db.execute("SELECT * FROM item_copies WHERE item_id = ?", (item["id"],))
    assert copy["is_primary"] and item["location_id"] == copy["location_id"]
    return item, copy


def _entries(db, sid):
    return db.execute("SELECT * FROM fill_entries WHERE session_id = ?", (sid,)).fetchall()


@pytest.mark.parametrize("kind", ["plain", "session", "deferred"])
def test_confirm_places_once_with_scan_defaults(editor_client, editor_user, reader, db, shelves, session, kind):
    shelf, other = shelves
    shelf_fill._place_item(db, item_write.insert_item(db, title="First"), shelf)
    db.commit()
    sid = None if kind == "plain" else session
    entry = ""
    if kind == "deferred":
        response = editor_client.post(f"{FILL}/sessions/{sid}/defer", headers=_headers(sid, 0),
                                      data=dict(SCAN, location_id=shelf))
        assert response.status_code == 200
        [pending] = _entries(db, sid)
        assert pending["result"] == "deferred"
        entry = pending["id"]

    payload = _review(editor_client, db, shelf, sid, entry)
    response = editor_client.post(PICK, data=payload, headers=_headers(sid))
    assert response.status_code == 200 and 'data-testid="shelf-fill-position"' in response.text
    item, copy = _book(db)
    assert (item["title"], item["media_type"], item["owned"]) == ("My edition", "book", 1)
    assert (item["isbn"], item["upc"]) == (ISBN, RETAIL)
    assert (copy["location_id"], copy["position_order"]) == (shelf, 2)
    assert [tag["name"] for tag in tags.get_item_tags(db, item["id"])] == ["Signed"]
    if sid is None:
        assert _entries(db, session) == []
        return

    [claimed] = _entries(db, sid)
    assert (claimed["result"], claimed["item_id"], claimed["copy_id"]) == ("added", item["id"], copy["id"])
    assert (claimed["barcode"], claimed["scanned_by"]) == (RETAIL, editor_user["id"])
    assert claimed["request_key"] == _headers(sid, 0 if entry else 2)["X-Shelf-Fill-Key"]
    if entry:
        assert claimed["id"] == entry and claimed["resolved_at"] is not None
    resumed = db.execute("SELECT * FROM fill_sessions WHERE id = ?", (sid,)).fetchone()
    for row in (claimed, resumed):
        assert (row["location_id"], row["media_type"], row["platform"], row["tags"]) == (
            shelf, "book", "Switch", "Signed")

    # A repeated key or an already decided entry must not shelve the copy again.
    item_write.update_item_fields(db, item["id"], {"location_id": other})
    db.commit()
    replay = editor_client.post(PICK, data=payload, headers=_headers(sid))
    marker = "data-fill-decided" if entry else "data-shelf-fill-unplaced"
    assert replay.status_code == 200 and marker in replay.text
    assert _entries(db, sid) == [claimed]
    _, after = _book(db)
    assert (after["id"], after["location_id"], after["position_order"]) == (copy["id"], other, None)


def test_isbn_taken_after_review_does_not_move_or_claim(editor_client, reader, db, shelves, session):
    shelf, other = shelves
    payload = _review(editor_client, db, shelf, session)
    holder = item_write.insert_item(db, title="Already here", isbn=ISBN)
    shelf_fill._place_item(db, holder, other)
    db.commit()
    before = _book(db)
    response = editor_client.post(PICK, data=payload, headers=_headers(session))
    assert response.status_code == 200 and 'data-scan-status="duplicate"' in response.text
    assert response.context["stage"] == "conflict" and response.context["problem"] == "held"
    assert f"/item/{holder}" in response.text
    assert _book(db) == before and _entries(db, session) == []


@pytest.mark.parametrize("change", ["move", "revoke", "disable", "unreadable"])
def test_placement_rechecks_committed_filing(
        editor_client, editor_user, db, shelves, session, monkeypatch, change):
    shelf, other = shelves
    payload = _review(editor_client, db, shelf, session)
    place = shelf_fill._place_and_render
    claims = []

    def intervene(*args, **kwargs):
        with get_db() as rival:
            rival.execute("BEGIN IMMEDIATE")
            item, copy = _book(rival)
            assert (copy["location_id"], copy["position_order"]) == (shelf, None)
            [claim] = _entries(rival, session)
            assert (claim["result"], claim["item_id"], claim["copy_id"]) == ("added", item["id"], copy["id"])
            claims.append(claim)
            if change == "move":
                shelf_fill._place_item(rival, item["id"], other)
            elif change == "disable":
                features.set_feature_enabled(rival, "shelf_fill", False)
            else:
                updated = rival.execute("UPDATE household_members SET role = 'viewer' "
                                        "WHERE household_id = 1 AND user_id = ?", (editor_user["id"],))
                assert updated.rowcount == 1
        if change == "unreadable":
            def unavailable(*args):
                raise sqlite3.OperationalError("read failed")
            monkeypatch.setattr(retail_review, "authorised", unavailable)
        return place(*args, **kwargs)

    monkeypatch.setattr(shelf_fill, "_place_and_render", intervene)
    response = editor_client.post(PICK, data=payload, headers=_headers(session))
    assert response.status_code == 200 and 'data-scan-status="error"' in response.text
    assert "Filed, but Shelf Fill could not finish shelving it in order" in response.text
    assert 'data-scan-status="moved"' not in response.text
    assert not any(word in response.text for word in ("My edition", "Top", "Signed", "A. Author"))
    assert len(claims) == 1 and _entries(db, session) == claims
    _, copy = _book(db)
    assert copy["id"] == claims[0]["copy_id"]
    expected = (other, 1) if change == "move" else (shelf, None)
    assert (copy["location_id"], copy["position_order"]) == expected


def test_rival_resolves_the_put_aside_book_after_preflight(editor_client, db, shelves, session, monkeypatch):
    shelf, other = shelves
    response = editor_client.post(f"{FILL}/sessions/{session}/defer", headers=_headers(session, 0),
                                  data=dict(SCAN, location_id=shelf))
    assert response.status_code == 200
    [pending] = _entries(db, session)
    payload = _review(editor_client, db, shelf, session, pending["id"])
    original = shelf_fill._preflight

    def rival_first(*args, **kwargs):
        answer = original(*args, **kwargs)
        assert answer is None
        with get_db() as rival:
            rival.execute("BEGIN IMMEDIATE")
            winner = item_write.insert_item(rival, title="Other decision", isbn=ISBN)
            placed = shelf_fill._place_item(rival, winner, other)
            fill_sessions.resolve(rival, pending["id"], fill_sessions.get_session(rival, session),
                                  result="added", item_id=winner, copy_id=placed["copy_id"])
        return answer

    monkeypatch.setattr(shelf_fill, "_preflight", rival_first)
    response = editor_client.post(PICK, data=payload, headers=_headers(session))
    assert response.status_code == 200 and "Already decided" in response.text
    [entry] = _entries(db, session)
    winner, copy = _book(db)
    assert entry["item_id"] == winner["id"] and winner["title"] == "Other decision"
    assert (copy["location_id"], copy["position_order"]) == (other, 1)


@pytest.mark.parametrize("decision", ["recorded", "decided", "rival"])
def test_a_replay_cannot_send_session_details_after_revocation(
        editor_client, editor_user, db, shelves, session, monkeypatch, decision):
    shelf, _ = shelves
    entry = ""
    if decision == "decided":
        response = editor_client.post(f"{FILL}/sessions/{session}/defer", headers=_headers(session, 0),
                                      data=dict(SCAN, location_id=shelf))
        assert response.status_code == 200
        [pending] = _entries(db, session)
        entry = pending["id"]
    payload = _review(editor_client, db, shelf, session, entry)
    if decision != "rival":
        first = editor_client.post(PICK, data=payload, headers=_headers(session))
        assert 'data-testid="shelf-fill-position"' in first.text
    else:
        # A different request takes our key after the preflight, before filing.
        preflight = shelf_fill._preflight

        def taken(*args, **kwargs):
            assert preflight(*args, **kwargs) is None
            with get_db() as rival:
                rival.execute("BEGIN IMMEDIATE")
                item = item_write.insert_item(rival, title="My edition", isbn=ISBN)
                placed = shelf_fill._place_item(rival, item, shelf)
                fill_sessions.record(rival, fill_sessions.get_session(rival, session),
                                     key=_headers(session)["X-Shelf-Fill-Key"], barcode=RETAIL,
                                     location_id=shelf, result="added", item_id=item, copy_id=placed["copy_id"],
                                     media_type="book", platform="Switch", tags="Signed")

        monkeypatch.setattr(shelf_fill, "_preflight", taken)

    name = "_render_decided" if entry else "_render_recorded"
    render = getattr(shelf_fill, name)
    expected = []

    def revoke(*args, **kwargs):
        answer = render(*args, **kwargs)
        assert (b"data-fill-decided" if entry else b"My edition") in answer.body
        with get_db() as rival:
            assert rival.execute("UPDATE users SET token_version = token_version + 1 WHERE id = ?",
                                 (editor_user["id"],)).rowcount == 1
            expected.append(tuple(rival.iterdump()))
        return answer

    monkeypatch.setattr(shelf_fill, name, revoke)
    response = editor_client.post(PICK, data=payload, headers=_headers(session))
    assert response.status_code == 200 and "Scan the book again." in response.text
    assert not any(token in response.text for token in (
        RETAIL, "My edition", "A. Author", "Signed", "Top", "data-fill-decided", "hx-swap-oob"))
    assert expected == [tuple(db.iterdump())]
    assert len(_entries(db, session)) == 1
