"""Cover Review: a failed fetch re-reads the item through the queue predicate.

Each write verb captures its seek key, awaits the fetch, and on failure shows a
card. The await is a window in which another editor may cover the item. If the
item left the queue in that window, the card must be the NEXT item, not the one
that is no longer waiting.

The stub is the rival writer. It writes through its own `get_db()` connection:
the `db` fixture's connection belongs to the test thread, and the route's await
runs on another (sqlite3 refuses a cross-thread connection). Pattern from
`tests/test_scan_upc_enrichment.py`'s race-during-lookup tests.

G14: `app.main` is never imported at module scope. G48: seeds are committed
before the request. G31: the "left" tests went red with `card_or_next` swapped
back to the by-id read.
"""
from json import loads as json_loads
from unittest.mock import AsyncMock

import pytest

from tests.conftest import _insert_item

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200


def _two(db):
    first = _insert_item(db, title="Aaa First", isbn=None, cover_path=None)
    second = _insert_item(db, title="Bbb Second", isbn=None, cover_path=None)
    db.execute("UPDATE items SET updated_at = '2020-01-02' WHERE id = ?", (first,))
    db.execute("UPDATE items SET updated_at = '2020-01-01' WHERE id = ?", (second,))
    db.commit()  # G48
    return first, second


def _rival_covers(item_id):
    """Another editor covers the item, committed, during the verb's await."""
    from app.database import get_db
    with get_db() as rival:
        rival.execute(
            "UPDATE items SET cover_path = ? WHERE id = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (f"covers/{item_id}-rival.jpg", item_id),
        )


def _stub(monkeypatch, verb, item_id, *, race):
    """Make the verb's fetch fail. With `race`, the rival writes first."""
    from app.services import covers, manual_cover

    if verb == "select":
        async def fake_download(iid, url, client):
            if race:
                _rival_covers(item_id)
            return None
        monkeypatch.setattr(covers, "_download_to_item", fake_download)
    elif verb == "upload":
        def fake_save(iid, content):
            if race:
                _rival_covers(item_id)
            return None
        monkeypatch.setattr(covers, "save_uploaded_cover", fake_save)
    else:
        async def fake_url(iid, url):
            if race:
                _rival_covers(item_id)
            return None
        monkeypatch.setattr(manual_cover, "download", fake_url)


def _post(client, verb, item_id):
    base = f"/api/covers/review/{item_id}"
    if verb == "select":
        return client.post(f"{base}/cover-select", data={
            "url": "https://covers.openlibrary.org/b/id/1-L.jpg",
            "query": "my search", "pos": "1", "total": "2"})
    if verb == "upload":
        # A non-empty `cover`: an empty one never reaches save_uploaded_cover.
        return client.post(f"{base}/cover-upload",
                           data={"pos": "1", "total": "2"},
                           files={"cover": ("c.png", _PNG, "image/png")})
    return client.post(f"{base}/cover-url", data={
        "url": "https://example.com/c.jpg", "pos": "1", "total": "2"})


def _assert_error_toast(r):
    assert r.status_code == 200, "G145: htmx never swaps a 4xx body"
    assert "HX-Redirect" not in r.headers
    assert json_loads(r.headers["HX-Trigger"])["showToast"]["type"] == "error"


VERBS = ["select", "upload", "url"]


@pytest.mark.parametrize("verb", VERBS)
def test_an_item_covered_during_a_failed_fetch_advances_to_the_next(
    admin_client, db, monkeypatch, verb
):
    first, second = _two(db)
    _stub(monkeypatch, verb, first, race=True)

    r = _post(admin_client, verb, first)

    _assert_error_toast(r)
    assert f'data-item-id="{second}"' in r.text
    assert f'data-item-id="{first}"' not in r.text
    assert "2 of 2" in r.text
    # The rival's cover stands: the failed verb wrote nothing.
    assert db.execute(
        "SELECT cover_path FROM items_live WHERE id = ?", (first,)
    ).fetchone()["cover_path"] == f"covers/{first}-rival.jpg"


@pytest.mark.parametrize("verb", VERBS)
def test_a_failed_fetch_with_no_rival_stays_on_the_same_item(
    admin_client, db, monkeypatch, verb
):
    first, second = _two(db)
    _stub(monkeypatch, verb, first, race=False)

    r = _post(admin_client, verb, first)

    _assert_error_toast(r)
    assert f'data-item-id="{first}"' in r.text
    assert f'data-item-id="{second}"' not in r.text
    assert "1 of 2" in r.text


def _spy_render(monkeypatch):
    from app.routers import cover_review_actions
    calls = []
    real = cover_review_actions.render_card

    def spy(request, db, item, pos, total, **extra):
        calls.append({"id": item["id"] if item else None, "pos": pos, **extra})
        return real(request, db, item, pos, total, **extra)

    monkeypatch.setattr(cover_review_actions, "render_card", spy)
    return calls


def test_a_failed_select_that_stays_keeps_the_failed_url_and_query(
    admin_client, db, monkeypatch
):
    first, _ = _two(db)
    _stub(monkeypatch, "select", first, race=False)
    calls = _spy_render(monkeypatch)

    _post(admin_client, "select", first)

    assert calls == [{
        "id": first, "pos": 1,
        "failed_url": "https://covers.openlibrary.org/b/id/1-L.jpg",
        "query": "my search",
    }]


def test_a_failed_select_that_advances_carries_no_failed_url(
    admin_client, db, monkeypatch
):
    """The failed URL and the query belong to the item that left, not the next."""
    first, second = _two(db)
    _stub(monkeypatch, "select", first, race=True)
    calls = _spy_render(monkeypatch)

    _post(admin_client, "select", first)

    assert calls == [{"id": second, "pos": 2}]


def test_a_failed_fetch_on_the_last_item_lands_on_the_terminal_state(
    admin_client, db, monkeypatch
):
    """The rival covered the only waiting item: the seek is spent."""
    only = _insert_item(db, title="Only One", isbn=None, cover_path=None)
    db.commit()
    monkeypatch.setattr(
        "app.services.manual_cover.download",
        AsyncMock(side_effect=lambda iid, url: _rival_covers(only)),
    )

    r = admin_client.post(f"/api/covers/review/{only}/cover-url", data={
        "url": "https://example.com/c.jpg", "pos": "1", "total": "1"})

    _assert_error_toast(r)
    assert f'data-item-id="{only}"' not in r.text
    # The terminal state itself, not merely "no stale card": an empty 200 would
    # pass the line above and remove the swap root in the browser (codex-D3).
    assert '<div id="cover-review">' in r.text
    assert 'data-testid="cover-review-empty"' in r.text


def _fetch_spy(monkeypatch, verb):
    """Record every cover fetch the verb starts; each one fails."""
    from app.services import covers, manual_cover
    calls = []
    if verb == "select":
        async def fake_download(iid, url, client):
            calls.append(iid)
        monkeypatch.setattr(covers, "_download_to_item", fake_download)
    elif verb == "upload":
        def fake_save(iid, content):
            calls.append(iid)
        monkeypatch.setattr(covers, "save_uploaded_cover", fake_save)
    else:
        async def fake_url(iid, url):
            calls.append(iid)
        monkeypatch.setattr(manual_cover, "download", fake_url)
    return calls


def _trash(item_id):
    from app.database import get_db
    with get_db() as rival:  # G223: a rival connection, never the db fixture
        rival.execute(
            "UPDATE items SET deleted_at = datetime('now') WHERE id = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)", (item_id,))


def _assert_gone_refusal(r):
    """G145: a 404 keeps its status, so the refusal must ride on a toast."""
    assert r.status_code == 404
    assert "HX-Redirect" not in r.headers
    assert json_loads(r.headers["HX-Trigger"])["showToast"]["type"] == "error"


@pytest.mark.parametrize("verb", VERBS)
def test_an_item_trashed_before_the_action_is_refused_visibly(admin_client, db, monkeypatch, verb):
    first, _ = _two(db)
    _trash(first)
    fetches = _fetch_spy(monkeypatch, verb)

    r = _post(admin_client, verb, first)

    _assert_gone_refusal(r)
    assert fetches == []


@pytest.mark.parametrize("verb", VERBS)
def test_an_item_trashed_while_its_key_is_read_is_refused_not_advanced(admin_client, db, monkeypatch, verb):
    """The ordering-key read is the existence check (codex-D2).

    A rival trashes the item right before the verb reads its seek key. With a
    separate existence check first, the verb went on with `key=None`, and the
    failed fetch's advance fell back to the queue head. Now the key read alone
    decides: no key, no cover work, a visible refusal.
    """
    from app.routers import cover_review_actions
    first, _ = _two(db)
    fetches = _fetch_spy(monkeypatch, verb)
    real_seek_key = cover_review_actions.seek_key

    def trash_then_read(conn, item_id):
        _trash(item_id)
        return real_seek_key(conn, item_id)

    monkeypatch.setattr(cover_review_actions, "seek_key", trash_then_read)

    r = _post(admin_client, verb, first)

    _assert_gone_refusal(r)
    assert fetches == []
