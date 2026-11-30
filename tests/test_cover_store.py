"""SR-covers T2 — `covers.store_cover`, the one validated, atomic cover writer."""
import os
import stat

import pytest

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 2000
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 2000


def _covers():
    from app.services import covers
    return covers


def _leftovers(d):
    return sorted(p.name for p in d.iterdir()) if d.exists() else []


class TestAccept:
    @pytest.mark.parametrize("body", [JPEG, PNG])
    def test_writes_and_returns_the_relative_path(self, body):
        covers = _covers()
        assert covers.store_cover("7.jpg", body) == "covers/7.jpg"
        target = covers.COVERS_DIR / "7.jpg"
        assert target.read_bytes() == body
        assert stat.S_IMODE(target.stat().st_mode) == 0o644
        assert _leftovers(covers.COVERS_DIR) == ["7.jpg"]

    def test_preview_name_is_accepted(self):
        covers = _covers()
        assert covers.store_cover("preview_9780000000002.jpg", JPEG) == "covers/preview_9780000000002.jpg"


class TestRefuse:
    @pytest.mark.parametrize("body,kwargs", [
        (b"\xff\xd8\xff" + b"\x00" * 10, {}),                  # under the default floor
        (b"\xff\xd8\xff" + b"\x00" * 995, {"min_size": 1000}),  # 999 bytes, downloader floor
        (b"\xff\xd8\xff" + b"\x00" * (10 * 1024 * 1024), {}),   # over MAX_COVER_SIZE
        (b"<!doctype html>" * 100, {}),                          # not an image
    ])
    def test_bad_bytes_write_nothing(self, body, kwargs):
        covers = _covers()
        assert covers.store_cover("8.jpg", body, **kwargs) is None
        assert _leftovers(covers.COVERS_DIR) == []

    @pytest.mark.parametrize("name", [
        "../1.jpg", "1.jpg/../x.jpg", "abc.jpg", "preview_123.jpg", "1.png", "1.jpg.part", ".1.jpg", "",
    ])
    def test_bad_names_write_nothing(self, name, tmp_path):
        covers = _covers()
        assert covers.store_cover(name, JPEG) is None
        assert _leftovers(covers.COVERS_DIR) == []
        # Nothing escaped the directory either.
        assert not (covers.COVERS_DIR.parent / "1.jpg").exists()


class TestAtomic:
    def test_failed_replace_keeps_the_old_cover_and_no_temp_file(self, monkeypatch):
        covers = _covers()
        covers.store_cover("9.jpg", JPEG)

        def boom(*a, **k):
            raise OSError("disk full")

        monkeypatch.setattr(os, "replace", boom)
        with pytest.raises(OSError):
            covers.store_cover("9.jpg", PNG)
        assert (covers.COVERS_DIR / "9.jpg").read_bytes() == JPEG
        assert _leftovers(covers.COVERS_DIR) == ["9.jpg"]


class TestPromotePreview:
    def test_moves_the_preview_onto_the_item(self):
        covers = _covers()
        covers.store_cover("preview_9780000000002.jpg", JPEG)
        assert covers.promote_preview("9780000000002", 12) == "covers/12.jpg"
        assert (covers.COVERS_DIR / "12.jpg").read_bytes() == JPEG
        assert not (covers.COVERS_DIR / "preview_9780000000002.jpg").exists()

    def test_no_preview_returns_none(self):
        covers = _covers()
        assert covers.promote_preview("9780000000002", 12) is None
        assert not (covers.COVERS_DIR / "12.jpg").exists()


class TestWrappers:
    def test_save_uploaded_cover_refuses_bad_upload(self):
        covers = _covers()
        assert covers.save_uploaded_cover(3, b"not an image" * 50) is None
        assert _leftovers(covers.COVERS_DIR) == []

    def test_write_uploaded_cover_raises_on_refused_bytes(self):
        covers = _covers()
        with pytest.raises(ValueError):
            covers.write_uploaded_cover(3, b"not an image" * 50)
        assert _leftovers(covers.COVERS_DIR) == []
