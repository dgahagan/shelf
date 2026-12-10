"""Manual add's remote cover fallback honours SHELF_DISABLE_COVER_ENRICH.

The E2E server sets the flag, and the suite makes no live third-party call
(CLAUDE.md, Testing conventions). CSV import and intake already gate their
enrichment on it; this pins the same gate on /api/items/manual, whose
Amazon/Open Library fallback once outlasted a 5 s E2E wait late in a serial run.
"""

from unittest.mock import AsyncMock, patch


def _post(client, isbn):
    return client.post("/api/items/manual",
                       data={"isbn": isbn, "media_type": "book", "unresolved": "1"})


def test_flag_set_skips_the_remote_cover_fetch(editor_client, monkeypatch):
    monkeypatch.setenv("SHELF_DISABLE_COVER_ENRICH", "1")
    fetch = AsyncMock(return_value=None)
    with patch("app.routers.items.covers.download_cover", new=fetch):
        resp = _post(editor_client, "9780306406157")
    assert resp.status_code == 200
    assert 'data-scan-status="added"' in resp.text
    fetch.assert_not_awaited()


def test_flag_unset_still_fetches_the_cover(editor_client, monkeypatch):
    monkeypatch.delenv("SHELF_DISABLE_COVER_ENRICH", raising=False)
    fetch = AsyncMock(return_value=None)
    with patch("app.routers.items.covers.download_cover", new=fetch):
        resp = _post(editor_client, "9780306406157")
    assert resp.status_code == 200
    fetch.assert_awaited_once()
