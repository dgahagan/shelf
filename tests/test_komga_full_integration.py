from pathlib import Path

import httpx
import pytest

import app.config
from app.database import get_db
from app.services import covers, outbound, komga_records, komga_sync
from tests.test_outbound_capped import CHUNK, Body


def test_komga_settings_encrypt_api_key_and_round_trip(db):
    komga_sync.save_configuration(
        url="http://komga:25600/",
        public_url="https://komga.example/",
        api_key="super-secret-key",
    )

    with get_db() as conn:
        raw = conn.execute(
            "SELECT value FROM settings WHERE key = 'komga_api_key'"
        ).fetchone()["value"]
    assert raw != "super-secret-key"
    assert raw.startswith("gAAAAA")

    config = komga_sync.configuration()
    assert config["url"] == "http://komga:25600"
    assert config["public_url"] == "https://komga.example"
    assert config["api_key"] == "super-secret-key"
    assert config["api_key_saved"] is True


def test_komga_library_selection_round_trips_included_and_kind(db):
    komga_sync.save_library_selection([
        {"id": "comics", "included": True, "kind": "comic"},
        {"id": "manga", "included": False, "kind": "manga"},
    ])

    config = komga_sync.configuration()
    assert config["kinds"] == {"comics": "comic", "manga": "manga"}
    assert config["excluded"] == {"manga"}


@pytest.mark.asyncio
async def test_full_sync_honours_exclusions_and_persists_candidates(db, monkeypatch):
    komga_sync.save_configuration(url="https://komga.example", api_key="secret")
    komga_sync.save_library_selection([
        {"id": "comics", "included": True, "kind": "comic"},
        {"id": "manga", "included": False, "kind": "manga"},
    ])

    async def fake_libraries(client, url, key, configured=None):
        assert configured == {"comics": "comic", "manga": "manga"}
        return [
            {"id": "comics", "name": "Comics", "kind": "comic", "explicit_kind": True},
            {"id": "manga", "name": "Manga", "kind": "manga", "explicit_kind": True},
        ]

    async def fake_candidates(client, url, key, *, library_id, kind):
        assert library_id == "comics"
        assert kind == "comic"
        return [{
            "komga_id": "book-1",
            "komga_library_id": "comics",
            "komga_series_id": "series-1",
            "library_kind": "comic",
            "title": "Example Comic",
            "authors": "Example Author",
            "isbn": None,
            "series_name": "Example Series",
            "series_position": 1.0,
            "publish_year": 2024,
            "description": "Description",
            "page_count": 24,
        }]

    async def no_cover(*args, **kwargs):
        return False

    monkeypatch.setattr(komga_sync.komga_libraries, "fetch_libraries", fake_libraries)
    monkeypatch.setattr(komga_sync.komga_books, "fetch_library_candidates", fake_candidates)
    monkeypatch.setattr(komga_sync, "_ingest_cover", no_cover)

    progress = []

    async def callback(current, total, title, status):
        progress.append((current, total, title, status))

    stats = await komga_sync.sync(on_progress=callback)

    assert stats == {"created": 1, "adopted": 0, "updated": 0, "skipped": 0, "in_trash": 0, "errors": 0}
    assert progress == [(1, 1, "Example Comic", "created")]
    row = db.execute("SELECT media_type, source, location_id FROM items").fetchone()
    assert dict(row) == {"media_type": "comic", "source": "komga", "location_id": None}


def test_item_action_uses_browser_url_and_stable_komga_identity(db):
    komga_sync.save_configuration(
        url="http://komga:25600", public_url="https://komga.example", api_key="secret"
    )
    with get_db() as conn:
        from app.services import komga_records
        result = komga_records.persist_candidate(conn, {
            "komga_id": "book-123",
            "komga_library_id": "lib",
            "library_kind": "manga",
            "title": "Example Manga",
        })

    assert komga_sync.item_action(result["item_id"]) == "https://komga.example/book/book-123"


async def test_komga_sync_keeps_a_chosen_cover_without_a_request(db):
    import httpx
    from tests.conftest import _insert_item

    with get_db() as conn:
        item_id = _insert_item(conn, title="Saga", media_type="comic")
        # Not covers/<id>.jpg, the path a download would write.
        chosen = f"covers/{item_id}-mine.jpg"
        conn.execute("UPDATE items SET cover_path = ? WHERE id = ?", (chosen, item_id))
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=b"\xff\xd8\xff\xe0" + b"\x00" * 2000)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        done = await komga_sync._ingest_cover(
            client, "https://komga.example", "tok", item_id, "book-1"
        )
    assert done is False
    assert seen == []
    with get_db() as conn:
        row = conn.execute("SELECT cover_path FROM items WHERE id = ?", (item_id,)).fetchone()
    assert row["cover_path"] == chosen


def test_komga_router_is_registered_explicitly_on_app():
    from app.main import app

    paths = {route.path for route in app.routes}
    assert "/api/komga/status" in paths
    assert "/api/komga/items/{item_id}/action" in paths


def test_komga_item_script_is_loaded_only_from_item_detail_template():
    template = Path("app/templates/item_detail.html").read_text()
    components = Path("static/js/components.js").read_text()

    assert '<script src="{{ base_path }}/static/js/komga-item.js"></script>' in template
    assert "komga-item.js" not in components
    assert "document.createElement('script')" not in components


# --- item_urls: several links in one read -------------------------------------


def _komga_seed(n, *, private=()):
    """Commit `n` Komga items, each with one holding; return their item ids."""
    ids = []
    with get_db() as conn:
        for k in range(n):
            ids.append(komga_records.persist_candidate(conn, {
                "komga_id": f"book-{k}",
                "komga_library_id": "lib",
                "library_kind": "comic",
                "title": f"Comic {k}",
            })["item_id"])
        for item_id in private:
            conn.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (ids[item_id],))
    return ids


def _komga_set(**values):
    with get_db() as conn:
        for key, value in values.items():
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value)
            )


def test_item_urls_equals_item_action_for_each_item(db):
    komga_sync.save_configuration(url="http://komga:1", public_url="", api_key="s")
    first, second = _komga_seed(2)
    urls = komga_sync.item_urls(db, [first, second])
    assert urls == {
        first: komga_sync.item_action(first),
        second: komga_sync.item_action(second),
    }
    assert urls[first] != urls[second]


def test_item_urls_prefers_the_public_address(db):
    komga_sync.save_configuration(url="http://komga:1", public_url="https://komga.example", api_key="s")
    (item,) = _komga_seed(1)
    assert komga_sync.item_urls(db, [item])[item].startswith("https://komga.example/")


def test_item_urls_is_empty_with_no_address_or_no_ids(db):
    (item,) = _komga_seed(1)
    assert komga_sync.item_urls(db, [item]) == {}
    komga_sync.save_configuration(url="http://komga:1", public_url="", api_key="s")
    assert komga_sync.item_urls(db, []) == {}
    assert komga_sync.item_action(item) is not None


@pytest.mark.parametrize("bad", ["https://[bad", "https://h:bad", "bad-root", "https://:8080"])
@pytest.mark.parametrize("key", ["komga_url", "komga_public_url"])
def test_item_urls_gives_no_link_for_a_malformed_saved_address(db, bad, key):
    komga_sync.save_configuration(url="http://komga:1", public_url="https://komga.example", api_key="s")
    (item,) = _komga_seed(1)
    _komga_set(**{key: bad})
    with get_db() as conn:
        assert komga_sync.item_urls(conn, [item]) == {}
    assert komga_sync.item_action(item) is None


def test_item_urls_hides_a_private_item_from_a_viewer(db):
    from app import household
    from tests.conftest import _create_user

    komga_sync.save_configuration(url="http://komga:1", public_url="", api_key="s")
    shown, hidden = _komga_seed(2, private=(1,))
    viewer = _create_user("v", "password123", "V", "viewer")
    owner = _create_user("o", "password123", "O", "admin")
    with household.household_scope(1), household.user_scope(viewer["id"]), get_db() as conn:
        assert set(komga_sync.item_urls(conn, [shown, hidden])) == {shown}
    with household.household_scope(1), household.user_scope(owner["id"]), get_db() as conn:
        assert set(komga_sync.item_urls(conn, [shown, hidden])) == {shown, hidden}


def test_item_urls_statement_count_does_not_grow_with_the_items(db):
    komga_sync.save_configuration(url="http://komga:1", public_url="", api_key="s")
    ids = _komga_seed(12)

    def count(item_ids):
        seen = []
        with get_db() as conn:
            conn.set_trace_callback(seen.append)
            komga_sync.item_urls(conn, item_ids)
            conn.set_trace_callback(None)
        return len(seen)

    assert count(ids[:2]) == count(ids)


async def _komga_download(handler):
    """One `_ingest_cover` against `handler`; returns (stored?, the item's cover_path)."""
    from tests.conftest import _insert_item

    with get_db() as conn:
        item_id = _insert_item(conn, title="Saga", media_type="comic")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        done = await komga_sync._ingest_cover(client, "https://komga.example", "tok", item_id, "book-1")
    with get_db() as conn:
        row = conn.execute("SELECT cover_path FROM items WHERE id = ?", (item_id,)).fetchone()
    return done, row["cover_path"]


async def test_komga_cover_over_the_cap_is_not_read_to_the_end(db):
    body = Body(2 * covers.MAX_COVER_SIZE)
    done, cover_path = await _komga_download(lambda r: httpx.Response(200, stream=body))
    assert body.pulled < body.total // CHUNK
    assert done is False
    assert cover_path is None


async def test_komga_cover_with_a_content_length_over_the_cap_is_not_read(db):
    body = Body(2 * covers.MAX_COVER_SIZE)
    headers = {"content-length": str(body.total)}
    done, cover_path = await _komga_download(
        lambda r: httpx.Response(200, headers=headers, stream=body)
    )
    assert body.pulled == 0
    assert done is False
    assert cover_path is None


async def test_komga_normal_cover_is_stored(db):
    image = b"\xff\xd8\xff\xe0" + b"\x00" * 2000
    done, cover_path = await _komga_download(lambda r: httpx.Response(200, content=image))
    assert done is True
    assert (app.config.COVERS_DIR / Path(cover_path).name).read_bytes() == image


async def test_komga_cover_503_is_asked_once(db, monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(outbound, "_sleep", no_sleep)
    asked = []

    def handler(request):
        asked.append(str(request.url))
        return httpx.Response(503)

    done, _ = await _komga_download(handler)
    assert done is False
    assert len(asked) == 1
