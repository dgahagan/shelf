from pathlib import Path

import pytest

from app.database import get_db
from app.services import romm_sync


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
