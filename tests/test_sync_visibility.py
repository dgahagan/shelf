"""Instance syncs read as the library, not as the server admin who runs them.

A sync route is server-admin-gated, and the request carries that admin in
scope. A server admin who is only a *viewer* of the library would otherwise
open every connection with `sees_private = 0`, and the sync's reads through
`items_live` would miss the library's private rows: an adopt-by-ISBN would
insert a colliding twin, a cover would be skipped, a cleanup would leave an
excluded library's private row behind. Each sync entry point therefore runs
inside `household.user_scope(None)` (plan R7, T4).

Every test here goes through the route as `server_admin_viewer`, so it is the
route's own scope that is under test — removing any one wrapper reds the
test for that sync.
"""
import json
import struct
import zlib

import httpx
import respx

from app.services import komga_sync, romm_records, romm_sync
from tests.conftest import _insert_item
from tests.test_features_gate import SSE

ABS = "http://abs.example:13378"
ISBN = "9780000009982"


def _set_setting(db, key, value):
    db.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
    db.execute("COMMIT")


def _make_private(db, item_id):
    db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (item_id,))
    db.execute("COMMIT")


def _stream_done(resp) -> dict:
    """The `done` frame of an SSE sync response; fails on an `error` frame."""
    assert resp.status_code == 200, resp.text
    frames = [json.loads(line[len("data: "):]) for line in resp.text.splitlines()
              if line.startswith("data: ")]
    assert frames, resp.text
    assert frames[-1]["type"] == "done", frames[-1]
    return frames[-1]


def _png_bytes(w: int = 200, h: int = 300) -> bytes:
    """A real solid-colour PNG, built with the stdlib: Pillow is not a dependency."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    rows = b"".join(b"\x00" + bytes((120, 40, 40)) * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b""))


# --- Audiobookshelf ---------------------------------------------------------


@respx.mock
def test_abs_sync_by_viewer_admin_adopts_a_private_isbn_row(db, server_admin_viewer_client):
    _set_setting(db, "abs_url", ABS)
    _set_setting(db, "abs_token", "tok")
    existing = _insert_item(db, title="Private Audiobook", isbn=ISBN, media_type="audiobook")
    db.execute("COMMIT")
    _make_private(db, existing)

    respx.get(f"{ABS}/api/libraries").mock(return_value=httpx.Response(200, json={
        "libraries": [{"id": "lib_audio", "name": "Audiobooks", "mediaType": "book"}]}))
    respx.get(f"{ABS}/api/libraries/lib_audio/items").mock(return_value=httpx.Response(
        200, json={"results": [{
            "id": "li_1",
            "media": {"metadata": {"title": "Synced Audiobook", "isbn": ISBN},
                      "numAudioFiles": 1, "duration": 3600},
        }]}))
    respx.get(f"{ABS}/api/items/li_1/cover").mock(return_value=httpx.Response(404))

    resp = server_admin_viewer_client.post("/api/sync/audiobookshelf")

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"added": 0, "updated": 1, "unchanged": 0, "skipped": 0, "errors": 0}
    rows = db.execute("SELECT id, abs_id, visibility FROM items WHERE isbn = ?", (ISBN,)).fetchall()
    assert [dict(r) for r in rows] == [{"id": existing, "abs_id": "li_1", "visibility": "private"}]


@respx.mock
def test_abs_cleanup_by_viewer_admin_trashes_a_private_row(db, server_admin_viewer_client):
    _set_setting(db, "abs_url", ABS)
    _set_setting(db, "abs_token", "tok")
    _set_setting(db, "abs_excluded_libraries", json.dumps(["lib_junk"]))
    private = _insert_item(db, title="Private junk", isbn=None, media_type="ebook",
                           abs_id="li_j1", abs_library_id="lib_junk")
    db.execute("COMMIT")
    _make_private(db, private)
    respx.get(f"{ABS}/api/libraries/lib_junk/items").mock(return_value=httpx.Response(
        200, json={"results": [{"id": "li_j1", "media": {"metadata": {"title": "Private junk"}}}]}))

    resp = server_admin_viewer_client.post("/api/sync/audiobookshelf/libraries/cleanup")

    assert resp.json() == {"ok": True, "deleted": 1}
    assert db.execute("SELECT deleted_at FROM items WHERE id = ?",
                      (private,)).fetchone()["deleted_at"] is not None


# --- Komga ------------------------------------------------------------------


def test_komga_sync_by_viewer_admin_adopts_a_private_isbn_row(
        db, server_admin_viewer_client, monkeypatch):
    komga_sync.save_configuration(url="https://komga.example", api_key="secret")
    komga_sync.save_library_selection([{"id": "comics", "included": True, "kind": "comic"}])
    existing = _insert_item(db, title="Private Comic", isbn=ISBN, media_type="comic")
    db.execute("COMMIT")
    _make_private(db, existing)

    async def fake_libraries(client, url, key, configured=None):
        return [{"id": "comics", "name": "Comics", "kind": "comic", "explicit_kind": True}]

    async def fake_candidates(client, url, key, *, library_id, kind):
        return [{
            "komga_id": "book-1", "komga_library_id": "comics", "komga_series_id": None,
            "library_kind": "comic", "title": "Komga Comic", "isbn": ISBN,
        }]

    async def no_cover(*args, **kwargs):
        return False

    monkeypatch.setattr(komga_sync.komga_libraries, "fetch_libraries", fake_libraries)
    monkeypatch.setattr(komga_sync.komga_books, "fetch_library_candidates", fake_candidates)
    monkeypatch.setattr(komga_sync, "_ingest_cover", no_cover)

    done = _stream_done(server_admin_viewer_client.get("/api/komga/sync/stream", headers=SSE))

    assert done["errors"] == 0 and done["created"] == 0, done
    rows = db.execute("SELECT id FROM items WHERE isbn = ?", (ISBN,)).fetchall()
    assert [r["id"] for r in rows] == [existing]
    record = db.execute("SELECT item_id FROM komga_records WHERE komga_id = 'book-1'").fetchone()
    assert record is not None and record["item_id"] == existing


# --- RomM -------------------------------------------------------------------


@respx.mock
def test_romm_sync_by_viewer_admin_ingests_a_private_items_cover(
        db, server_admin_viewer_client, monkeypatch):
    """RomM adopts by RomM id only, through a physical join, so the adopt
    cannot miss. The one view read on its path is the cover ingest's: read as
    a viewer, it would skip a private linked item's cover without a word."""
    romm_sync.save_configuration(url="https://romm.example", token="rmm_secret")
    candidate = {
        "romm_id": "rom-1", "romm_platform_id": "1", "title": "Chrono Trigger",
        "platform": "snes", "platform_name": "SNES",
        "cover_url": "/assets/cover.png",
    }
    from app.database import get_db
    with get_db() as conn:
        item_id = romm_records.persist_candidate(conn, candidate)["item_id"]
    _make_private(db, item_id)

    async def fake_platforms(client, url, token):
        return [{"id": "1", "name": "SNES", "shelf_platform": "snes", "rom_count": 1}]

    async def fake_candidates(client, url, token, platform):
        yield candidate

    monkeypatch.setattr(romm_sync.romm_client, "fetch_platforms", fake_platforms)
    monkeypatch.setattr(romm_sync.romm_client, "iter_rom_candidates", fake_candidates)
    respx.get("https://romm.example/assets/cover.png").mock(
        return_value=httpx.Response(200, content=_png_bytes()))

    done = _stream_done(server_admin_viewer_client.get("/api/romm/sync/stream", headers=SSE))

    assert done["updated"] == 1 and done["errors"] == 0, done
    row = db.execute("SELECT cover_path, visibility FROM items WHERE id = ?", (item_id,)).fetchone()
    assert row["visibility"] == "private"
    assert row["cover_path"], "the private item's cover was skipped"
