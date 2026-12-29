from pathlib import Path

import httpx
import pytest

import app.config
from app.database import get_db
from app.services import covers, outbound, romm_records, romm_sync
from tests.test_outbound_capped import CHUNK, Body


def test_romm_settings_encrypt_token_and_round_trip(db):
    romm_sync.save_configuration(
        url="http://romm:8080/",
        public_url="https://romm.example/",
        token="rmm_secret",
    )
    with get_db() as conn:
        raw = conn.execute("SELECT value FROM settings WHERE key = 'romm_token'").fetchone()["value"]
    assert raw != "rmm_secret"
    assert raw.startswith("gAAAAA")
    config = romm_sync.configuration()
    assert config["url"] == "http://romm:8080"
    assert config["public_url"] == "https://romm.example"
    assert config["token"] == "rmm_secret"
    assert config["token_saved"] is True


def test_romm_platform_selection_round_trips(db):
    romm_sync.save_platform_selection([
        {"id": "snes", "included": True},
        {"id": "ps1", "included": False},
    ])
    assert romm_sync.configuration()["excluded"] == {"ps1"}


@pytest.mark.asyncio
async def test_full_sync_honours_platform_exclusions_and_keeps_game_digital(db, monkeypatch):
    romm_sync.save_configuration(url="https://romm.example", token="rmm_secret")
    romm_sync.save_platform_selection([
        {"id": "1", "included": True},
        {"id": "2", "included": False},
    ])

    async def fake_platforms(client, url, token):
        return [
            {"id": "1", "name": "SNES", "shelf_platform": "snes", "rom_count": 1},
            {"id": "2", "name": "PlayStation", "shelf_platform": "ps1", "rom_count": 1},
        ]

    async def fake_candidates(client, url, token, platform):
        assert platform["id"] == "1"
        yield {
            "romm_id": "rom-1",
            "romm_platform_id": "1",
            "title": "Chrono Trigger",
            "platform": "snes",
            "platform_name": "SNES",
            "publisher": "Square",
            "publish_year": 1995,
            "description": "RPG",
            "cover_url": None,
            "source": "romm",
        }

    async def no_cover(*args, **kwargs):
        return False

    monkeypatch.setattr(romm_sync.romm_client, "fetch_platforms", fake_platforms)
    monkeypatch.setattr(romm_sync.romm_client, "iter_rom_candidates", fake_candidates)
    monkeypatch.setattr(romm_sync, "_ingest_cover", no_cover)

    progress = []

    async def callback(current, total, title, status):
        progress.append((current, total, title, status))

    stats = await romm_sync.sync(on_progress=callback)
    assert stats == {"created": 1, "updated": 0, "skipped": 0, "in_trash": 0, "errors": 0}
    assert progress == [(1, 1, "Chrono Trigger", "created")]
    row = db.execute("SELECT media_type, source, location_id FROM items").fetchone()
    assert dict(row) == {"media_type": "video_game", "source": "romm", "location_id": None}


def test_item_action_uses_public_romm_root_and_stable_identity(db):
    romm_sync.save_configuration(
        url="http://romm:8080", public_url="https://romm.example", token="rmm_secret"
    )
    with get_db() as conn:
        from app.services import romm_records
        result = romm_records.persist_candidate(conn, {
            "romm_id": "rom-123",
            "romm_platform_id": "1",
            "title": "Chrono Trigger",
            "platform": "snes",
            "platform_name": "SNES",
        })
    assert romm_sync.item_action(result["item_id"]) == "https://romm.example/rom/rom-123"


def test_romm_cover_target_never_leaves_configured_server():
    assert romm_sync._cover_target("https://romm.example", "/assets/cover.jpg") == "https://romm.example/assets/cover.jpg"
    assert romm_sync._cover_target("https://romm.example", "https://evil.example/cover.jpg") is None


@pytest.mark.parametrize("raw", [
    "https://romm.example:443/assets/cover.jpg",
    "assets/cover.jpg",
])
def test_romm_cover_target_keeps_the_servers_own_origin(raw):
    got = romm_sync._cover_target("https://romm.example", raw)
    assert got is not None and got.endswith("/assets/cover.jpg")


@pytest.mark.parametrize("raw", [
    "https://romm.example:8443/cover.jpg",
    "http://romm.example/cover.jpg",
    "https://other.example/cover.jpg",
    "//evil.example/x",
    "http://[::1",
])
def test_romm_cover_target_refuses_another_origin(raw):
    assert romm_sync._cover_target("https://romm.example", raw) is None


@pytest.mark.parametrize("raw", [
    "https://romm.example:8443/cover.jpg",
    "http://romm.example/cover.jpg",
])
async def test_romm_cover_on_another_port_or_scheme_gets_no_request(db, raw):
    import httpx
    from tests.conftest import _insert_item

    with get_db() as conn:
        item_id = _insert_item(conn, title="Chrono Trigger", media_type="game")
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=b"x")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        done = await romm_sync._ingest_cover(client, "https://romm.example", "tok", item_id, raw)
    assert done is False
    assert seen == []


async def test_romm_sync_keeps_a_chosen_cover_without_a_request(db):
    import httpx
    from tests.conftest import _insert_item

    with get_db() as conn:
        item_id = _insert_item(conn, title="Chrono Trigger", media_type="video_game")
        # Not covers/<id>.jpg, the path a download would write.
        chosen = f"covers/{item_id}-mine.jpg"
        conn.execute("UPDATE items SET cover_path = ? WHERE id = ?", (chosen, item_id))
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=b"\xff\xd8\xff\xe0" + b"\x00" * 2000)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        done = await romm_sync._ingest_cover(
            client, "https://romm.example", "tok", item_id, "https://romm.example/cover.jpg"
        )
    assert done is False
    assert seen == []
    with get_db() as conn:
        row = conn.execute("SELECT cover_path FROM items WHERE id = ?", (item_id,)).fetchone()
    assert row["cover_path"] == chosen


def test_romm_router_is_registered_explicitly_on_app():
    from app.main import app

    paths = {route.path for route in app.routes}
    assert "/api/romm/status" in paths
    assert "/api/romm/items/{item_id}/action" in paths


def test_romm_item_script_is_loaded_only_from_item_detail_template():
    template = Path("app/templates/item_detail.html").read_text()
    components = Path("static/js/components.js").read_text()

    assert '<script src="{{ base_path }}/static/js/romm-item.js"></script>' in template
    assert "romm-item.js" not in components
    assert "document.createElement('script')" not in components


# --- item_urls: several links in one read -------------------------------------


def _romm_seed(n, *, private=()):
    """Commit `n` RomM items, each with one holding; return their item ids."""
    ids = []
    with get_db() as conn:
        for k in range(n):
            ids.append(romm_records.persist_candidate(conn, {
                "romm_id": f"rom-{k}",
                "romm_platform_id": "1",
                "title": f"Game {k}",
                "platform": "snes",
                "platform_name": "SNES",
            })["item_id"])
        for item_id in private:
            conn.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (ids[item_id],))
    return ids


def _romm_set(**values):
    with get_db() as conn:
        for key, value in values.items():
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value)
            )


def test_item_urls_equals_item_action_for_each_item(db):
    romm_sync.save_configuration(url="http://romm:1", public_url="", token="s")
    first, second = _romm_seed(2)
    urls = romm_sync.item_urls(db, [first, second])
    assert urls == {
        first: romm_sync.item_action(first),
        second: romm_sync.item_action(second),
    }
    assert urls[first] != urls[second]


def test_item_urls_prefers_the_public_address(db):
    romm_sync.save_configuration(url="http://romm:1", public_url="https://romm.example", token="s")
    (item,) = _romm_seed(1)
    assert romm_sync.item_urls(db, [item])[item].startswith("https://romm.example/")


def test_item_urls_is_empty_with_no_address_or_no_ids(db):
    (item,) = _romm_seed(1)
    assert romm_sync.item_urls(db, [item]) == {}
    romm_sync.save_configuration(url="http://romm:1", public_url="", token="s")
    assert romm_sync.item_urls(db, []) == {}
    assert romm_sync.item_action(item) is not None


@pytest.mark.parametrize("bad", ["https://[bad", "https://h:bad", "bad-root", "https://:8080"])
@pytest.mark.parametrize("key", ["romm_url", "romm_public_url"])
def test_item_urls_gives_no_link_for_a_malformed_saved_address(db, bad, key):
    romm_sync.save_configuration(url="http://romm:1", public_url="https://romm.example", token="s")
    (item,) = _romm_seed(1)
    _romm_set(**{key: bad})
    with get_db() as conn:
        assert romm_sync.item_urls(conn, [item]) == {}
    assert romm_sync.item_action(item) is None


def test_item_urls_hides_a_private_item_from_a_viewer(db):
    from app import household
    from tests.conftest import _create_user

    romm_sync.save_configuration(url="http://romm:1", public_url="", token="s")
    shown, hidden = _romm_seed(2, private=(1,))
    viewer = _create_user("v", "password123", "V", "viewer")
    owner = _create_user("o", "password123", "O", "admin")
    with household.household_scope(1), household.user_scope(viewer["id"]), get_db() as conn:
        assert set(romm_sync.item_urls(conn, [shown, hidden])) == {shown}
    with household.household_scope(1), household.user_scope(owner["id"]), get_db() as conn:
        assert set(romm_sync.item_urls(conn, [shown, hidden])) == {shown, hidden}


def test_item_urls_statement_count_does_not_grow_with_the_items(db):
    romm_sync.save_configuration(url="http://romm:1", public_url="", token="s")
    ids = _romm_seed(12)

    def count(item_ids):
        seen = []
        with get_db() as conn:
            conn.set_trace_callback(seen.append)
            romm_sync.item_urls(conn, item_ids)
            conn.set_trace_callback(None)
        return len(seen)

    assert count(ids[:2]) == count(ids)


async def _romm_download(handler):
    """One `_ingest_cover` against `handler`; returns (stored?, the item's cover_path)."""
    from tests.conftest import _insert_item

    with get_db() as conn:
        item_id = _insert_item(conn, title="Chrono Trigger", media_type="video_game")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        done = await romm_sync._ingest_cover(client, "https://romm.example", "tok", item_id, "/assets/cover.jpg")
    with get_db() as conn:
        row = conn.execute("SELECT cover_path FROM items WHERE id = ?", (item_id,)).fetchone()
    return done, row["cover_path"]


async def test_romm_cover_over_the_cap_is_not_read_to_the_end(db):
    body = Body(2 * covers.MAX_COVER_SIZE)
    done, cover_path = await _romm_download(lambda r: httpx.Response(200, stream=body))
    assert body.pulled < body.total // CHUNK
    assert done is False
    assert cover_path is None


async def test_romm_cover_with_a_content_length_over_the_cap_is_not_read(db):
    body = Body(2 * covers.MAX_COVER_SIZE)
    headers = {"content-length": str(body.total)}
    done, cover_path = await _romm_download(
        lambda r: httpx.Response(200, headers=headers, stream=body)
    )
    assert body.pulled == 0
    assert done is False
    assert cover_path is None


async def test_romm_normal_cover_is_stored(db):
    image = b"\xff\xd8\xff\xe0" + b"\x00" * 2000
    done, cover_path = await _romm_download(lambda r: httpx.Response(200, content=image))
    assert done is True
    assert (app.config.COVERS_DIR / Path(cover_path).name).read_bytes() == image


async def test_romm_cover_503_is_asked_once(db, monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(outbound, "_sleep", no_sleep)
    asked = []

    def handler(request):
        asked.append(str(request.url))
        return httpx.Response(503)

    done, _ = await _romm_download(handler)
    assert done is False
    assert len(asked) == 1
