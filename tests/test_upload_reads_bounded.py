"""G55: bound the upload read, then validate. Three routes used to call
`await upload.read()` with no argument, buffering the whole body before any
size ceiling was consulted. Each now reads `MAX + 1` so the existing `>`
check still fires."""
import io


def _spy(monkeypatch):
    from starlette.datastructures import UploadFile

    calls = []
    original_read = UploadFile.read

    async def spy_read(self, size=-1):
        calls.append(size)
        return await original_read(self, size)

    monkeypatch.setattr(UploadFile, "read", spy_read)
    return calls


def test_restore_read_is_called_with_ceiling_plus_one(admin_client, monkeypatch):
    from app.routers import settings

    calls = _spy(monkeypatch)
    admin_client.post(
        "/api/settings/restore",
        files={"file": ("backup.db", io.BytesIO(b"not a database"), "application/octet-stream")},
    )
    assert calls == [settings.MAX_RESTORE_SIZE + 1]


def test_intake_analyze_read_is_called_with_ceiling_plus_one(admin_client, monkeypatch):
    from app.services import vision

    async def fake_detect(images, settings):
        return []

    monkeypatch.setattr(vision, "detect_spines", fake_detect)
    calls = _spy(monkeypatch)
    admin_client.post(
        "/api/intake/analyze",
        files={"photos": ("shelf.jpg", b"\xff\xd8\xff\xe0" + b"x" * 64, "image/jpeg")},
    )
    assert calls == [vision.MAX_IMAGE_BYTES + 1]


def test_manual_add_cover_read_is_called_with_ceiling_plus_one(editor_client, monkeypatch):
    from app.services import covers

    calls = _spy(monkeypatch)
    editor_client.post(
        "/api/items/manual",
        data={"title": "Bounded Cover Read"},
        files={"cover": ("cover.jpg", b"\xff\xd8\xff\xe0" + b"x" * 200, "image/jpeg")},
    )
    assert covers.MAX_COVER_SIZE + 1 in calls
