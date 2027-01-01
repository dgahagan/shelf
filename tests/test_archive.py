"""Tests for the portable library archive (app/services/archive*.py,
app/routers/archive.py) — exporter, and the reader's security rail."""
import logging
import io
import json
import os
import re
import shutil
import sqlite3
import time
import zipfile
from datetime import date, timedelta

import pytest

from app import config
from app import version
from app.database import get_db
from app.services import archive_export
from app.services import archive_format
from app.services import archive as archive_svc
from app.services import archive_reader
from app.services import archive_tmp
from app.services import item_copies
from app.services import item_write
from app.services import lists
from app.services.archive import (
    ArchiveError,
    apply_plan,
    build_archive,
    merge_archive,
    plan_archive,
    read_archive,
)
from tests.conftest import (
    _add_member,
    _create_user,
    _insert_borrower,
    _insert_item,
    _insert_location,
    signed_in,
)

# Hostile fixtures are built in-test with zipfile — no binary blobs checked in.
# Deliberately pinned to version 1, not archive_svc.FORMAT_VERSION: these
# hand-built fixtures carry no `deleted_at` on their items/copies, so they
# are the v1 (pre-Trash) coverage on purpose (G78) — a real v2 export is
# exercised instead through build_archive() in the tests that need it.
_MANIFEST = json.dumps({"format": "shelf-archive", "version": 1,
                        "exported_at": "2026-08-18T00:00:00Z",
                        "app_version": None, "counts": {}})
_LIBRARY = json.dumps({"items": []})
_JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200


def _write_zip(path, entries, *, manifest=_MANIFEST, library=_LIBRARY):
    """Build a zip at `path`. `entries` is a list of (name, bytes); manifest
    and library are added unless explicitly passed as None."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        if manifest is not None:
            zf.writestr("manifest.json", manifest)
        if library is not None:
            zf.writestr("library.json", library)
        for name, data in entries:
            zf.writestr(name, data)
    return path


def _seed_full_library(db):
    """Seed one item exercising every derived/joined field the exporter
    touches: location, tags, cover, series, reads, checkouts,
    valuation_history."""
    loc_id = _insert_location(db, name="Living Room")
    borrower_id = _insert_borrower(db, name="Alex")

    item_id = _insert_item(
        db,
        title="Dune",
        subtitle="",
        authors="Frank Herbert",
        isbn="9780441013593",
        isbn10="0441013597",
        media_type="book",
        publisher="Ace",
        series_name="Dune Saga",
        series_position=1,
        location_id=loc_id,
        abs_id="abs-123",
        abs_library_id="lib-456",
        notes="A note",
    )

    db.execute("INSERT INTO tags (name) VALUES ('sci-fi')")
    tag_id = db.execute("SELECT id FROM tags WHERE name = 'sci-fi'").fetchone()["id"]
    db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item_id, tag_id))

    # Mirrors what app.services.item_copies.sync_primary_location creates for
    # any item inserted through the real write funnel with a location_id set
    # — _insert_item here is a raw INSERT that bypasses the funnel, so this
    # keeps the fixture's item_copies state consistent with production rather
    # than leaving it artificially copy-less.
    item_copies.insert_copy(db, {
        "item_id": item_id, "copy_number": 1, "location_id": loc_id, "is_primary": 1,
    })

    config.COVERS_DIR.mkdir(parents=True, exist_ok=True)
    cover_path = config.COVERS_DIR / f"{item_id}.jpg"
    # Must clear covers.MIN_COVER_SIZE — the reader validates cover bytes the
    # same way the upload path does, so a toy 20-byte "jpeg" would be dropped.
    cover_path.write_bytes(_JPEG)
    db.execute("UPDATE items SET cover_path = ? WHERE id = ?", (f"covers/{item_id}.jpg", item_id))

    db.execute(
        "INSERT INTO series_meta (name, description, source, complete) VALUES (?, ?, ?, ?)",
        ("Dune Saga", "Epic sci-fi series", "manual", 0),
    )

    # A closed read with no summary behind it: the import fits reads to the
    # summary, and a NULL summary keeps closed reads as history. A read names
    # a user, so a test with none seeds none.
    db.execute(
        "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
        "SELECT MIN(id), ?, ?, ?, 'finished' FROM users HAVING MIN(id) IS NOT NULL",
        (item_id, "2026-01-01", "2026-01-20"),
    )

    db.execute(
        "INSERT INTO checkouts (item_id, borrower_id, due_date, notes) VALUES (?, ?, ?, ?)",
        (item_id, borrower_id, "2026-02-01", "lent to Alex"),
    )

    db.execute(
        "INSERT INTO valuation_history (total_value, priced_count) VALUES (?, ?)",
        (42.50, 1),
    )
    db.execute("COMMIT")
    return item_id


def _load_zip(content: bytes):
    zf = zipfile.ZipFile(io.BytesIO(content))
    manifest = json.loads(zf.read("manifest.json"))
    library = json.loads(zf.read("library.json"))
    return zf, manifest, library


class TestBuildArchive:
    def test_contract_shape(self, reader, db):
        # The archive carries the exporting user's reads (Households 2b,
        # D10), so the export runs as the user the seed's read names.
        _seed_full_library(db)
        path = build_archive(db)
        assert path.exists()
        assert path.name.startswith("shelf_archive_") and path.name.endswith(".zip")
        assert path.parent == config.DATA_DIR

        with zipfile.ZipFile(path) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            library = json.loads(zf.read("library.json"))
            names = zf.namelist()

        # Manifest shape
        assert manifest["format"] == "shelf-archive"
        assert manifest["version"] == archive_svc.FORMAT_VERSION
        assert manifest["app_version"] == version.current().label
        assert re.fullmatch(r"\d+\.\d+\.\d+\+source", manifest["app_version"])
        assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", manifest["exported_at"])
        assert manifest["counts"]["items"] == 1
        assert manifest["counts"]["covers"] == 1
        assert manifest["counts"]["series"] == 1

        # Items: name-refs, archive-local id, dropped columns
        assert len(library["items"]) == 1
        item = library["items"][0]
        assert item["id"] == 1  # archive-local, not the real db id
        assert item["title"] == "Dune"
        assert item["location"] == "Living Room"
        assert item["deleted_at"] is None
        assert item["tags"] == ["sci-fi"]
        assert item["cover"] == "covers/1.jpg"
        assert item["copies"] == [{
            "copy_number": 1, "location": "Living Room", "is_primary": 1,
            "position_order": None, "condition": None, "acquired_date": None,
            "acquisition_source": None, "acquisition_price": None,
            "provenance": None, "notes": None, "copy_barcode": None,
            "left_on": None, "left_reason": None, "left_note": None,
            "deleted_at": None,
        }]
        for forbidden in ("abs_id", "abs_library_id", "location_id", "cover_path"):
            assert forbidden not in item

        # Cover file present under covers/<archive-local id>.jpg
        assert "covers/1.jpg" in names

        # locations/tags/borrowers by name
        assert library["locations"] == [{"name": "Living Room", "label": "Living Room",
                                         "parent": None, "sort_order": 0}]
        # `media_type` rides on every tag, null for a global one — absent
        # and null are deliberately one answer here (the scope is advisory).
        assert library["tags"] == [{"name": "sci-fi", "media_type": None}]
        assert library["borrowers"] == [{"name": "Alex"}]

        # series
        assert library["series"][0]["name"] == "Dune Saga"
        assert library["series"][0]["description"] == "Epic sci-fi series"

        # reads / checkouts reference the archive-local item id
        assert library["reads"][0]["item_id"] == item["id"]
        assert library["reads"][0]["outcome"] == "finished"
        assert "reading_log" not in library
        assert library["checkouts"][0]["item_id"] == item["id"]
        assert library["checkouts"][0]["borrower"] == "Alex"

        # valuation_history
        assert library["valuation_history"][0]["total_value"] == 42.50

        # No excluded tables anywhere in the archive
        combined = json.dumps(manifest) + json.dumps(library)
        for excluded in ("share_links", "scan_log", "log_entries"):
            assert excluded not in combined
        assert "users" not in library
        assert "settings" not in library
        # "username"/"password" would only appear if users data leaked in
        assert "password" not in combined

    def test_cover_missing_file_exports_cleanly(self, db):
        item_id = _insert_item(db, title="Ghost Cover", isbn="9780000000996")
        db.execute(
            "UPDATE items SET cover_path = ? WHERE id = ?",
            (f"covers/{item_id}.jpg", item_id),
        )
        db.execute("COMMIT")
        # Deliberately do NOT write the file to disk.

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            library = json.loads(zf.read("library.json"))
            names = zf.namelist()

        assert manifest["counts"]["covers"] == 0
        assert "cover" not in library["items"][0]
        assert not any(n.startswith("covers/") for n in names)

    def test_empty_library(self, db):
        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            library = json.loads(zf.read("library.json"))
        assert manifest["counts"]["items"] == 0
        assert manifest["counts"]["covers"] == 0
        assert library["items"] == []

    def test_each_build_gets_its_own_file(self, db):
        # A second build never touches the first's file (per-request temp
        # files): the first still holds its own one-item library.
        _insert_item(db, title="First", isbn="9780000000026")
        db.execute("COMMIT")
        path1 = build_archive(db)

        _insert_item(db, title="Second", isbn="9780000000002")
        db.execute("COMMIT")
        path2 = build_archive(db)

        assert path1 != path2
        for path, n in ((path1, 1), (path2, 2)):
            with zipfile.ZipFile(path) as zf:
                library = json.loads(zf.read("library.json"))
            assert len(library["items"]) == n

    def test_item_with_two_copies_exports_both(self, db):
        """A merged item legitimately has copies in two rooms — the export
        must not collapse to the single legacy `location` name."""
        item_id = _insert_item(db, title="Foundation", isbn="9780553293357")
        loc_a = _insert_location(db, name="Living Room")
        loc_b = _insert_location(db, name="Office")
        item_copies.insert_copy(db, {
            "item_id": item_id, "copy_number": 1, "location_id": loc_a,
            "is_primary": 1, "position_order": 3, "condition": "Good",
            "acquired_date": "2020-01-01", "acquisition_source": "Gift",
            "acquisition_price": 12.5, "provenance": "From Grandma",
            "notes": "First copy", "copy_barcode": "ASSET-001",
        })
        item_copies.insert_copy(db, {
            "item_id": item_id, "copy_number": 2, "location_id": loc_b,
            "is_primary": 0, "position_order": 1, "condition": "Fair",
            "acquired_date": "2021-06-15", "acquisition_source": "Used bookstore",
            "acquisition_price": 4.0, "provenance": None,
            "notes": "Second copy", "copy_barcode": "ASSET-002",
        })
        db.execute("COMMIT")

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            library = json.loads(zf.read("library.json"))

        copies = library["items"][0]["copies"]
        assert [c["copy_number"] for c in copies] == [1, 2]
        assert copies[0] == {
            "copy_number": 1, "location": "Living Room", "is_primary": 1,
            "position_order": 3, "condition": "Good",
            "acquired_date": "2020-01-01", "acquisition_source": "Gift",
            "acquisition_price": 12.5, "provenance": "From Grandma",
            "notes": "First copy", "copy_barcode": "ASSET-001",
            "left_on": None, "left_reason": None, "left_note": None,
            "deleted_at": None,
        }
        assert copies[1] == {
            "copy_number": 2, "location": "Office", "is_primary": 0,
            "position_order": 1, "condition": "Fair",
            "acquired_date": "2021-06-15", "acquisition_source": "Used bookstore",
            "acquisition_price": 4.0, "provenance": None,
            "notes": "Second copy", "copy_barcode": "ASSET-002",
            "left_on": None, "left_reason": None, "left_note": None,
            "deleted_at": None,
        }

    def test_a_copys_missing_mark_is_not_exported(self, db):
        """Audits and missing marks are history, not catalogue: a restored
        copy is not missing until the next audit says so."""
        item_id = _insert_item(db, title="Lost Book", isbn="9780553293364")
        loc = _insert_location(db, name="Den")
        copy_id = item_copies.insert_copy(db, {
            "item_id": item_id, "copy_number": 1, "location_id": loc, "is_primary": 1,
        })
        assert item_copies.mark_missing(db, copy_id)
        db.execute("COMMIT")

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            library = json.loads(zf.read("library.json"))
        copies = library["items"][0]["copies"]
        assert len(copies) == 1
        assert "missing_since" not in copies[0]

    def test_item_with_no_copies_exports_empty_list(self, db):
        """Absence of the `copies` key is what T8's back-compat branch must
        detect (every archive taken before this ships) — an item that was
        exported by this code but simply owns no copies must be
        distinguishable from that: `[]`, not a missing key."""
        _insert_item(db, title="No Copies", isbn="9780000000132")
        db.execute("COMMIT")

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            library = json.loads(zf.read("library.json"))

        item = library["items"][0]
        assert "copies" in item
        assert item["copies"] == []

    def test_copies_query_runs_once_not_per_item(self, db, monkeypatch):
        """`_copies_by_item` is one grouped query for the whole export — an
        N+1 over item_copies would call it once per item instead of once
        for the entire run, however many items are exported."""
        for i in range(3):
            item_id = _insert_item(db, title=f"Book {i}", isbn=f"97800000001{i:02d}")
            item_copies.insert_copy(db, {"item_id": item_id, "copy_number": 1})
        db.execute("COMMIT")

        calls = []
        original = archive_export._copies_by_item

        def spy(db_arg):
            calls.append(db_arg)
            return original(db_arg)

        monkeypatch.setattr(archive_export, "_copies_by_item", spy)
        build_archive(db)
        assert len(calls) == 1


class TestTheVersionThatWroteIt:
    @pytest.mark.parametrize("build, expected", [
        (version.Build("9.8.7", True, ()), "9.8.7"),
        (version.Build("9.8.7", False, ()), "9.8.7+source"),
        (version.Build(None, False, ()), None),
    ])
    def test_the_manifest_names_it_and_the_archive_still_imports(
        self, db, monkeypatch, build, expected
    ):
        monkeypatch.setattr(version, "_build", build)
        path = build_archive(db)
        manifest = json.loads(zipfile.ZipFile(path).read("manifest.json"))
        assert manifest["app_version"] == expected
        with read_archive(path) as archive:
            assert archive.manifest["app_version"] == expected


class TestBuildArchiveCarriesTrash:
    """FORMAT_VERSION 2 — the export reads the physical items/item_copies
    tables so a trashed row is carried instead of silently omitted
    (design plan-soft-delete-export)."""

    def test_trashed_item_exports_with_deleted_at_and_its_children(self, reader, db):
        """`_build_items`'s id_map is built from every row it reads, live or
        trashed, so a trashed item's tags, reads, checkout and copies
        follow it into the archive with no edit of their own."""
        item_id = _seed_full_library(db)
        assert item_write.trash_item(db, item_id) is True

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            library = json.loads(zf.read("library.json"))

        assert len(library["items"]) == 1
        item = library["items"][0]
        assert item["deleted_at"] is not None
        assert item["tags"] == ["sci-fi"]
        assert item["copies"]
        assert library["reads"][0]["item_id"] == item["id"]
        assert library["checkouts"][0]["item_id"] == item["id"]

    def test_live_item_exports_deleted_at_none(self, db):
        _insert_item(db, title="Still Here", isbn="9780000000149")
        db.execute("COMMIT")

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            library = json.loads(zf.read("library.json"))

        assert library["items"][0]["deleted_at"] is None

    def test_a_trashed_primary_copy_exports_demoted_with_its_deleted_at(self, db):
        """Trashing a primary copy with a survivor demotes it and promotes
        the survivor (`item_copies.trash_copy`'s own stamp-and-demote
        invariant, G107) — both states must round-trip into the archive
        exactly as stored."""
        item_id = _insert_item(db, title="Two Copies", isbn="9780000000156")
        primary_id = item_copies.insert_copy(
            db, {"item_id": item_id, "copy_number": 1, "is_primary": 1}
        )
        item_copies.insert_copy(db, {"item_id": item_id, "copy_number": 2})
        assert item_copies.trash_copy(db, primary_id) is not None
        db.execute("COMMIT")

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            library = json.loads(zf.read("library.json"))

        copies = {c["copy_number"]: c for c in library["items"][0]["copies"]}
        assert copies[1]["deleted_at"] is not None
        assert copies[1]["is_primary"] == 0
        assert copies[2]["deleted_at"] is None
        assert copies[2]["is_primary"] == 1


class TestExportArchiveEndpoint:
    def test_admin_gets_zip(self, admin_client, db):
        _seed_full_library(db)
        resp = admin_client.get("/api/export/archive")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/zip"
        assert re.search(r'filename="?shelf_archive_\d{8}\.zip"?', resp.headers["content-disposition"])

        zf, manifest, library = _load_zip(resp.content)
        assert manifest["format"] == "shelf-archive"
        assert len(library["items"]) == 1

    def test_editor_forbidden(self, editor_client, db):
        _seed_full_library(db)
        resp = editor_client.get("/api/export/archive")
        assert resp.status_code == 403

    def test_viewer_forbidden(self, viewer_client, db):
        _seed_full_library(db)
        resp = viewer_client.get("/api/export/archive")
        assert resp.status_code == 403


class TestReaderLayoutGuards:
    """Zip-slip and layout: the reader allowlists an exact layout, so every
    traversal shape fails without being enumerated."""

    @pytest.mark.parametrize("bad_name", [
        "../escape.json",
        "covers/../../etc/passwd",
        "/etc/passwd",
        "covers//nested.jpg",
        "covers/sub/dir.jpg",
        "covers/../x.jpg",
        "C:/Windows/system.ini",
        "notes.txt",
        "covers/.hidden",
    ])
    def test_rejects_unexpected_entry_names(self, tmp_path, bad_name):
        p = _write_zip(tmp_path / "a.zip", [(bad_name, _JPEG)])
        with pytest.raises(ArchiveError):
            read_archive(p)

    def test_rejects_backslash_separator(self, tmp_path):
        # zipfile normalizes "\" in writestr names, so forge the entry.
        p = tmp_path / "a.zip"
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", _MANIFEST)
            zf.writestr("library.json", _LIBRARY)
            info = zipfile.ZipInfo("covers/x.jpg")
            zf.writestr(info, _JPEG)
            zf.filelist[-1].filename = "covers\\..\\..\\x.jpg"
        with pytest.raises(ArchiveError):
            read_archive(p)

    def test_rejects_symlink_entry(self, tmp_path):
        p = tmp_path / "a.zip"
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", _MANIFEST)
            zf.writestr("library.json", _LIBRARY)
            info = zipfile.ZipInfo("covers/link.jpg")
            info.external_attr = (0o120777 << 16)  # S_IFLNK
            zf.writestr(info, "/etc/passwd")
        with pytest.raises(ArchiveError, match="symlink"):
            read_archive(p)

    def test_rejects_duplicate_entries(self, tmp_path):
        p = tmp_path / "a.zip"
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", _MANIFEST)
            zf.writestr("library.json", _LIBRARY)
            zf.writestr("covers/1.jpg", _JPEG)
            zf.writestr("covers/1.jpg", b"\xff\xd8\xffdifferent")
        with pytest.raises(ArchiveError, match="duplicate"):
            read_archive(p)

    def test_rejects_entry_count_bomb(self, tmp_path, monkeypatch):
        monkeypatch.setattr(archive_reader, "MAX_ENTRIES", 3)
        p = _write_zip(tmp_path / "a.zip",
                       [(f"covers/{i}.jpg", _JPEG) for i in range(5)])
        with pytest.raises(ArchiveError, match="too many entries"):
            read_archive(p)

    def test_rejects_missing_manifest(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip", [], manifest=None)
        with pytest.raises(ArchiveError, match="manifest.json"):
            read_archive(p)

    def test_rejects_missing_library(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip", [], library=None)
        with pytest.raises(ArchiveError, match="library.json"):
            read_archive(p)

    def test_rejects_non_zip_bytes(self, tmp_path):
        p = tmp_path / "a.zip"
        p.write_bytes(b"this is definitely not a zip file")
        with pytest.raises(ArchiveError, match="not a zip"):
            read_archive(p)

    def test_rejects_missing_file(self, tmp_path):
        with pytest.raises(ArchiveError):
            read_archive(tmp_path / "nope.zip")


class TestReaderManifestGate:
    def test_rejects_foreign_format(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip", [],
                       manifest=json.dumps({"format": "other-app", "version": 1}))
        with pytest.raises(ArchiveError, match="not a Shelf portable archive"):
            read_archive(p)

    def test_rejects_future_version(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip", [],
                       manifest=json.dumps({
                           "format": "shelf-archive",
                           "version": archive_svc.FORMAT_VERSION + 1,
                       }))
        with pytest.raises(ArchiveError, match="newer version of Shelf"):
            read_archive(p)

    @pytest.mark.parametrize("version", [0, -1, "1", 1.0, None, True])
    def test_rejects_bogus_version(self, tmp_path, version):
        p = _write_zip(tmp_path / "a.zip", [],
                       manifest=json.dumps({"format": "shelf-archive", "version": version}))
        with pytest.raises(ArchiveError, match="unrecognized format version"):
            read_archive(p)

    def test_rejects_unparseable_manifest(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip", [], manifest="{not json")
        with pytest.raises(ArchiveError, match="not valid JSON"):
            read_archive(p)

    def test_rejects_non_object_manifest(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip", [], manifest="[1, 2, 3]")
        with pytest.raises(ArchiveError, match="wrong shape"):
            read_archive(p)


class TestReaderSizeGuards:
    def test_rejects_oversized_library_json(self, tmp_path, monkeypatch):
        p = _write_zip(tmp_path / "a.zip", [],
                       library=json.dumps({"items": [{"title": "x" * 5000}]}))
        with read_archive(p) as reader:   # manifest read under the real cap
            monkeypatch.setattr(archive_reader, "MAX_JSON_SIZE", 1024)
            with pytest.raises(ArchiveError, match="too large"):
                reader.library

    def test_rejects_declared_total_over_budget(self, tmp_path, monkeypatch):
        # A header claiming a huge uncompressed size is refused up front,
        # before a single byte is decompressed.
        monkeypatch.setattr(archive_reader, "MAX_TOTAL_UNCOMPRESSED", 10_000)
        p = tmp_path / "a.zip"
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", _MANIFEST)
            zf.writestr("library.json", _LIBRARY)
            zf.writestr("covers/1.jpg", _JPEG)
            zf.filelist[-1].file_size = 1024 * 1024 * 1024  # the lie: over the patched cap, under the real one
        with pytest.raises(ArchiveError, match="too large when uncompressed"):
            read_archive(p)

    def test_oversized_cover_rejected_on_actual_read(self, tmp_path):
        # Honest header, ruinous ratio: 10 MB of zeros deflates to nothing.
        # The cap has to bite on bytes pulled out of the decompressor.
        bomb = b"\xff\xd8\xff\xe0" + b"\0" * (archive_svc.MAX_COVER_SIZE + 1024)
        p = _write_zip(tmp_path / "a.zip", [("covers/1.jpg", bomb)])
        assert p.stat().st_size < 100_000  # it really is a compression bomb
        with read_archive(p) as reader:
            assert reader.read_cover("covers/1.jpg") is None

    def test_read_budget_spans_entries(self, tmp_path):
        # White-box: the cumulative read budget sits *behind* the declared-size
        # check, so an honest zip can never reach it. Drive it directly to
        # prove the backstop works if a header ever understates a size.
        blob = _JPEG + b"\0" * 900
        p = _write_zip(tmp_path / "a.zip",
                       [(f"covers/{i}.jpg", blob) for i in range(4)])
        with read_archive(p) as reader:
            reader._budget = 2 * len(blob)
            results = [reader.read_cover(f"covers/{i}.jpg") for i in range(4)]
        assert results[0] is not None
        assert results[-1] is None


class TestReaderCoverAccessor:
    def test_valid_cover_returns_bytes(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip", [("covers/1.jpg", _JPEG)])
        with read_archive(p) as reader:
            assert reader.cover_names == {"covers/1.jpg"}
            assert reader.read_cover("covers/1.jpg") == _JPEG

    def test_non_image_cover_rejected(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip",
                       [("covers/1.jpg", b"<?php system($_GET['c']); ?>" + b"x" * 200)])
        with read_archive(p) as reader:
            assert reader.read_cover("covers/1.jpg") is None

    def test_undersized_cover_rejected(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip", [("covers/1.jpg", b"\xff\xd8\xff")])
        with read_archive(p) as reader:
            assert reader.read_cover("covers/1.jpg") is None

    def test_a_rejected_cover_logs_nothing_the_db_handler_would_write(self, tmp_path, caplog):
        # read_cover runs inside the import's write transaction; an INFO+
        # record reaches SQLiteHandler, which blocks ~5 s on that lock (G3).
        bomb = b"\xff\xd8\xff\xe0" + b"\0" * (archive_svc.MAX_COVER_SIZE + 1024)
        p = _write_zip(tmp_path / "a.zip", [("covers/1.jpg", b"not an image" * 40),
                                            ("covers/2.jpg", bomb)])
        caplog.set_level(logging.DEBUG)
        with read_archive(p) as reader:
            assert reader.read_cover("covers/1.jpg") is None
            assert reader.read_cover("covers/2.jpg") is None
        assert [r.getMessage() for r in caplog.records if r.levelno >= logging.INFO] == []
        assert len([r for r in caplog.records if "cover entry" in r.getMessage()]) == 2

    def test_absent_cover_returns_none(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip", [("covers/1.jpg", _JPEG)])
        with read_archive(p) as reader:
            assert reader.read_cover("covers/999.jpg") is None
            # A traversal string never resolves to an entry either.
            assert reader.read_cover("../../etc/passwd") is None


class TestReaderLibraryShape:
    def test_missing_keys_default_to_empty_lists(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip", [], library=json.dumps({"items": []}))
        with read_archive(p) as reader:
            assert reader.library["checkouts"] == []
            assert reader.library["series"] == []

    def test_rejects_wrong_typed_key(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip", [], library=json.dumps({"items": {"a": 1}}))
        with read_archive(p) as reader:
            with pytest.raises(ArchiveError, match="wrong shape"):
                reader.library

    def test_unknown_keys_are_preserved(self, tmp_path):
        p = _write_zip(tmp_path / "a.zip", [],
                       library=json.dumps({"items": [], "item_links": [{"a": 1}]}))
        with read_archive(p) as reader:
            assert reader.library["item_links"] == [{"a": 1}]


class TestReaderSelfCompatibility:
    def test_reader_accepts_exporter_output(self, db):
        item_id = _seed_full_library(db)
        path = build_archive(db)
        with read_archive(path) as reader:
            assert reader.manifest["format"] == "shelf-archive"
            assert reader.manifest["version"] == archive_svc.FORMAT_VERSION
            lib = reader.library
            assert len(lib["items"]) == 1
            cover_name = lib["items"][0]["cover"]
            assert cover_name in reader.cover_names
            assert reader.read_cover(cover_name) == (
                config.COVERS_DIR / f"{item_id}.jpg"
            ).read_bytes()


# ---------------------------------------------------------------------------
# T3 — merge importer
# ---------------------------------------------------------------------------

def _wipe_library(db):
    """Simulate moving to a fresh instance: clear every archive-covered
    table and the covers dir. users/settings/scan_log/etc. are out of scope
    for the archive format and are left alone."""
    for table in ("item_tags", "checkouts", "user_reads", "valuation_history",
                  "items", "tags", "locations", "borrowers", "series_meta"):
        db.execute(f"DELETE FROM {table}")
    db.execute("COMMIT")
    if config.COVERS_DIR.exists():
        shutil.rmtree(config.COVERS_DIR)
    config.COVERS_DIR.mkdir(parents=True, exist_ok=True)


def _item_key(item: dict):
    """Dedupe key mirroring the importer's own: (isbn, media_type), or
    casefolded (title, authors, media_type) when ISBN-less."""
    isbn = (item.get("isbn") or "").strip()
    if isbn:
        return ("isbn", isbn, item.get("media_type"))
    return (
        "ta",
        (item.get("title") or "").casefold(),
        (item.get("authors") or "").casefold(),
        item.get("media_type"),
    )


def _normalize_library(library: dict) -> dict:
    """Make two library.json payloads comparable across an export -> import
    -> export round trip: archive-local ids are reassigned per run, so items
    are keyed by their dedupe identity instead, and reads/checkouts
    reference that same key rather than a raw id. `cover` collapses to a
    presence flag — the round-trip test checks cover *bytes* separately.

    Items compare as a sorted LIST, not a dict keyed by identity: two items
    can legitimately share a dedupe key (same title + author, no ISBN), and
    keying them into a dict would silently collapse both sides — hiding
    exactly the item-loss this round trip exists to catch."""
    id_to_key = {it["id"]: _item_key(it) for it in library["items"]}
    items_norm = []
    for it in library["items"]:
        d = dict(it)
        d.pop("id", None)
        d["cover"] = bool(d.get("cover"))
        items_norm.append(d)
    items_norm.sort(key=lambda d: json.dumps(d, sort_keys=True, default=str))

    def remap(rows):
        out = []
        for r in rows:
            d = dict(r)
            d["item_id"] = id_to_key.get(d["item_id"])
            out.append(d)
        out.sort(key=lambda d: json.dumps(d, sort_keys=True, default=str))
        return out

    return {
        "items": items_norm,
        "locations": sorted(library["locations"], key=lambda x: x["name"].casefold()),
        "tags": sorted(library["tags"], key=lambda x: x["name"].casefold()),
        "borrowers": sorted(library["borrowers"], key=lambda x: x["name"].casefold()),
        "series": sorted(library["series"], key=lambda x: x["name"].casefold()),
        "reads": remap(library["reads"]),
        "checkouts": remap(library["checkouts"]),
        "valuation_history": sorted(
            library["valuation_history"], key=lambda x: json.dumps(x, sort_keys=True, default=str)
        ),
    }


class TestRoundTripFreshInstance:
    """The feature's definition of done: export a seeded library, wipe every
    library table + the covers dir (a fresh instance), import the archive,
    export again — the two library.json payloads must be semantically
    identical (ids normalized) and the covers byte-identical."""

    def test_round_trip(self, db):
        _seed_full_library(db)
        original_path = build_archive(db)
        with zipfile.ZipFile(original_path) as zf:
            original_library = json.loads(zf.read("library.json"))
            original_covers = {n: zf.read(n) for n in zf.namelist() if n.startswith("covers/")}

        _wipe_library(db)

        with read_archive(original_path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")

        assert report["imported"] == len(original_library["items"])
        assert report["errors"] == []
        assert report["covers_installed"] == len(original_covers)

        reimport_path = build_archive(db)
        with zipfile.ZipFile(reimport_path) as zf:
            new_library = json.loads(zf.read("library.json"))
            new_covers = {n: zf.read(n) for n in zf.namelist() if n.startswith("covers/")}

        assert len(new_library["items"]) == len(original_library["items"])
        assert _normalize_library(original_library) == _normalize_library(new_library)
        assert sorted(original_covers.values()) == sorted(new_covers.values())

    def test_round_trip_with_language(self, db):
        """Language column survives export→import→export round trip."""
        loc_id = _insert_location(db, name="Shelf")
        item_id = _insert_item(
            db,
            title="Dune",
            authors="Frank Herbert",
            isbn="9780441013593",
            isbn10="0441013597",
            media_type="book",
            location_id=loc_id,
        )
        # Seed the item with language='de' (German)
        db.execute("UPDATE items SET language = ? WHERE id = ?", ("de", item_id))
        db.execute("COMMIT")

        original_path = build_archive(db)
        with zipfile.ZipFile(original_path) as zf:
            original_library = json.loads(zf.read("library.json"))

        # Verify language is in the export
        assert original_library["items"][0]["language"] == "de"

        _wipe_library(db)

        with read_archive(original_path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")

        assert report["imported"] == 1
        assert report["errors"] == []

        # Verify the imported item has language='de' (query by title, not id, since id changed)
        imported_item = db.execute("SELECT language FROM items WHERE title = 'Dune'").fetchone()
        assert imported_item is not None
        assert imported_item["language"] == "de"

        # Export again and verify language survived the round trip
        reimport_path = build_archive(db)
        with zipfile.ZipFile(reimport_path) as zf:
            new_library = json.loads(zf.read("library.json"))

        assert new_library["items"][0]["language"] == "de"


class TestRoundTripDuplicateDedupeKeys:
    """Regression: a library holding two genuinely distinct items under one
    dedupe key must survive a fresh-instance restore intact.

    Found against a real 665-item library, 74% of it ISBN-less — where
    (title, authors) is the primary dedupe path and repeats are ordinary.
    Before the fix the importer matched an archive item against a row it had
    itself inserted moments earlier in the same run, so the second copy was
    skipped and silently lost.
    """

    def _seed_pair(self, db):
        # Same title + authors + media_type, no ISBN: one dedupe key, two rows.
        _insert_item(db, title="Automate the Boring Stuff",
                     authors="Al Sweigart", media_type="ebook", isbn=None)
        _insert_item(db, title="automate the boring stuff",  # casefold collision too
                     authors="al sweigart", media_type="ebook", isbn=None)
        # The ISBN path can't collide: items has UNIQUE(isbn, media_type), so
        # a duplicate pair is unrepresentable there. This is the only path
        # where one dedupe key can cover two rows.
        db.execute("COMMIT")

    def test_round_trip_preserves_a_cover_review_dismissal(self, db):
        """A "Not available" verdict survives export -> wipe -> import.

        `_ITEM_COLUMNS` is a whitelist, so a column absent from it is silently
        dropped on export and reset on import — which would resurrect every
        item the user had dismissed, the exact non-convergence the column
        exists to end.
        """
        item_id = _insert_item(db, title="Obscure Self-Published Thing",
                               media_type="book")
        db.execute("UPDATE items SET cover_review_dismissed = 1 WHERE id = ?",
                   (item_id,))
        db.execute("COMMIT")

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            library = json.loads(zf.read("library.json"))
        assert library["items"][0]["cover_review_dismissed"] == 1

        _wipe_library(db)

        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")
        assert report["errors"] == []

        restored = db.execute(
            "SELECT cover_review_dismissed FROM items "
            "WHERE title = 'Obscure Self-Published Thing'"
        ).fetchone()
        assert restored["cover_review_dismissed"] == 1

    def test_round_trip_preserves_board_game_columns(self, db):
        """BGG id, player range, minimum age and the original title survive
        export -> wipe -> import.

        The same whitelist trap as the dismissal column above: a column added
        by a migration but missing from `_ITEM_COLUMNS` exports as nothing and
        restores as NULL, with no error to say so.
        """
        _insert_item(db, title="Catan", media_type="board_game", isbn=None,
                     upc="4002051693602", bgg_id=13, min_players=3,
                     max_players=4, min_age=10, original_title="CATAN")
        db.execute("COMMIT")

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            exported = json.loads(zf.read("library.json"))["items"][0]
        assert (exported["bgg_id"], exported["min_players"], exported["max_players"],
                exported["min_age"], exported["original_title"]) == (13, 3, 4, 10, "CATAN")

        _wipe_library(db)

        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")
        assert report["errors"] == []

        restored = db.execute(
            "SELECT bgg_id, min_players, max_players, min_age, original_title FROM items "
            "WHERE title = 'Catan'"
        ).fetchone()
        assert tuple(restored) == (13, 3, 4, 10, "CATAN")

    def test_round_trip_preserves_the_series_label(self, db):
        """#206: the typed series number survives export -> wipe -> import."""
        _insert_item(db, title="Tenth of Three", media_type="book",
                     series_name="S", series_position=3.1, series_label="3.10")
        db.execute("COMMIT")

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            exported = json.loads(zf.read("library.json"))["items"][0]
        assert (exported["series_position"], exported["series_label"]) == (3.1, "3.10")

        _wipe_library(db)
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")
        assert report["errors"] == []

        restored = db.execute(
            "SELECT series_position, series_label FROM items WHERE title = 'Tenth of Three'"
        ).fetchone()
        assert tuple(restored) == (3.1, "3.10")

    def test_an_archive_predating_the_series_label_still_imports(self, db):
        """An archive written before migration 64 has no series_label key (G87)."""
        _insert_item(db, title="Before The Label", media_type="book",
                     series_name="S", series_position=2.5)
        db.execute("COMMIT")
        path = build_archive(db)

        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            blobs = {n: zf.read(n) for n in names}
        library = json.loads(blobs["library.json"])
        for item in library["items"]:
            item.pop("series_label", None)
        blobs["library.json"] = json.dumps(library).encode()
        with zipfile.ZipFile(path, "w") as zf:
            for n in names:
                zf.writestr(n, blobs[n])

        _wipe_library(db)
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")

        assert report["errors"] == []
        assert report["imported"] == 1
        restored = db.execute(
            "SELECT series_position, series_label FROM items WHERE title = 'Before The Label'"
        ).fetchone()
        assert tuple(restored) == (2.5, None)

    def test_an_archive_predating_the_dismissal_column_still_imports(self, db):
        """Every archive written before migration 32 lacks the key entirely.

        The import builds its field dict from `_ITEM_COLUMNS` with `.get()`, so
        an absent key becomes an explicit NULL — and the column is NOT NULL, so
        without coercion the whole import dies on an IntegrityError rather than
        on anything the user could act on. This is the regression pin for that.
        """
        _insert_item(db, title="Written Before The Column", media_type="book")
        db.execute("COMMIT")
        path = build_archive(db)

        # Rewrite library.json exactly as an older Shelf would have emitted it:
        # with no cover_review_dismissed key on any item.
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            blobs = {n: zf.read(n) for n in names}
        library = json.loads(blobs["library.json"])
        for item in library["items"]:
            item.pop("cover_review_dismissed", None)
        assert "cover_review_dismissed" not in library["items"][0]
        blobs["library.json"] = json.dumps(library).encode()
        with zipfile.ZipFile(path, "w") as zf:
            for n in names:
                zf.writestr(n, blobs[n])

        _wipe_library(db)

        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")

        assert report["errors"] == []
        assert report["imported"] == 1
        restored = db.execute(
            "SELECT cover_review_dismissed FROM items "
            "WHERE title = 'Written Before The Column'"
        ).fetchone()
        assert restored["cover_review_dismissed"] == 0

    def test_duplicates_survive_fresh_instance_restore(self, db):
        self._seed_pair(db)
        original_path = build_archive(db)
        with zipfile.ZipFile(original_path) as zf:
            original_library = json.loads(zf.read("library.json"))
        assert len(original_library["items"]) == 2

        _wipe_library(db)

        with read_archive(original_path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")

        assert report["imported"] == 2, report
        assert report["skipped"] == 0, report
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 2

        reimport_path = build_archive(db)
        with zipfile.ZipFile(reimport_path) as zf:
            new_library = json.loads(zf.read("library.json"))
        assert len(new_library["items"]) == 2
        assert _normalize_library(original_library) == _normalize_library(new_library)

    def test_still_dedupes_against_rows_that_predate_the_import(self, db):
        """The bound is 'created by this import', not 'dedupe is off' — a
        second import of the same archive must still skip everything."""
        self._seed_pair(db)
        path = build_archive(db)

        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        # No COMMIT: everything was skipped, so no write transaction is open.

        assert report["imported"] == 0, report
        assert report["skipped"] == 2, report
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 2


class TestArchiveBackwardsCompatibilityLanguage:
    """Archives created before language support must import cleanly with
    language ending up NULL."""

    def test_import_archive_without_language_key(self, db, tmp_path):
        """An archive missing the language key on items imports clean,
        resulting in NULL language values."""
        library = {
            "items": [{
                "id": 1, "title": "Dune", "authors": "Frank Herbert",
                "isbn": "9780441013593", "media_type": "book",
                # Note: no "language" key here
            }],
        }
        p = _write_zip(tmp_path / "no_language.zip", [], library=json.dumps(library))

        with read_archive(p) as reader:
            report = merge_archive(db, reader, mode="skip")

        assert report["imported"] == 1
        assert report["errors"] == []

        # Verify the imported item has language=NULL
        item = db.execute("SELECT language FROM items WHERE title = 'Dune'").fetchone()
        assert item["language"] is None


class TestMergeSkipModeNonEmptyLibrary:
    def test_dupe_skipped_history_and_cover_untouched(self, reader, db, tmp_path):
        existing_id = _insert_item(db, title="Dune", authors="Frank Herbert", isbn="9780441013593")
        db.execute("INSERT INTO user_reads (item_id, outcome, user_id) VALUES (?, ?, (SELECT MIN(id) FROM users))",
                   (existing_id, "finished"))
        borrower_id = _insert_borrower(db, name="Alex")
        db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (existing_id, borrower_id))
        config.COVERS_DIR.mkdir(parents=True, exist_ok=True)
        cover_path = config.COVERS_DIR / f"{existing_id}.jpg"
        cover_path.write_bytes(_JPEG)
        db.execute("UPDATE items SET cover_path = ? WHERE id = ?", (f"covers/{existing_id}.jpg", existing_id))
        db.execute("COMMIT")

        reads_count = db.execute("SELECT COUNT(*) c FROM user_reads").fetchone()["c"]
        assert reads_count == 1
        checkouts_count = db.execute("SELECT COUNT(*) c FROM checkouts").fetchone()["c"]
        original_cover_bytes = cover_path.read_bytes()

        library = {
            "items": [{
                "id": 1, "title": "Dune (would-be update)", "authors": "Frank Herbert",
                "isbn": "9780441013593", "media_type": "book", "cover": "covers/1.jpg",
                "notes": "should never land",
            }],
        }
        p = _write_zip(tmp_path / "a.zip", [("covers/1.jpg", b"\xff\xd8\xff\xe0" + b"1" * 300)],
                       library=json.dumps(library))

        with read_archive(p) as reader:
            report = merge_archive(db, reader, mode="skip")

        assert report == {
            "imported": 0, "restored": 0, "trashed": 0, "updated": 0, "skipped": 1, "errors": [],
            "set_aside": [], "set_aside_count": 0,
            "covers_installed": 0, "format": "shelf-archive",
        }
        row = db.execute("SELECT title, notes, cover_path FROM items WHERE id = ?", (existing_id,)).fetchone()
        assert row["title"] == "Dune"
        assert row["notes"] is None
        assert row["cover_path"] == f"covers/{existing_id}.jpg"
        assert cover_path.read_bytes() == original_cover_bytes
        assert db.execute("SELECT COUNT(*) c FROM user_reads").fetchone()["c"] == reads_count
        assert db.execute("SELECT COUNT(*) c FROM checkouts").fetchone()["c"] == checkouts_count
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 1


class TestMergeUpdateModeNonEmptyLibrary:
    def test_metadata_refreshed_and_cover_installed_when_local_absent(self, db, tmp_path):
        existing_id = _insert_item(db, title="Dune", authors="Frank Herbert", isbn="9780441013593")
        db.execute("COMMIT")

        library = {
            "items": [{
                "id": 1, "title": "Dune", "authors": "Frank Herbert", "isbn": "9780441013593",
                "media_type": "book", "publisher": "Ace", "page_count": 412,
                "cover": "covers/1.jpg", "location": "Living Room", "tags": ["sci-fi"],
            }],
        }
        p = _write_zip(tmp_path / "a.zip", [("covers/1.jpg", _JPEG)], library=json.dumps(library))

        with read_archive(p) as reader:
            report = merge_archive(db, reader, mode="update")

        assert report["imported"] == 0
        assert report["updated"] == 1
        assert report["covers_installed"] == 1
        row = db.execute(
            "SELECT items.publisher, items.page_count, items.cover_path, locations.name AS location_name "
            "FROM items LEFT JOIN locations ON locations.id = items.location_id WHERE items.id = ?",
            (existing_id,),
        ).fetchone()
        assert row["publisher"] == "Ace"
        assert row["page_count"] == 412
        assert row["cover_path"] == f"covers/{existing_id}.jpg"
        assert row["location_name"] == "Living Room"
        assert (config.COVERS_DIR / f"{existing_id}.jpg").read_bytes() == _JPEG
        tags = [r["name"] for r in db.execute(
            "SELECT tags.name FROM item_tags JOIN tags ON tags.id = item_tags.tag_id WHERE item_id = ?",
            (existing_id,),
        ).fetchall()]
        assert tags == ["sci-fi"]

    def _seed_local_cover(self, db, tmp_path):
        """An updated item that already has a hand-picked cover on disk, plus
        an archive offering a different one for it."""
        existing_id = _insert_item(db, title="Dune", isbn="9780441013593")
        config.COVERS_DIR.mkdir(parents=True, exist_ok=True)
        local_cover = config.COVERS_DIR / f"{existing_id}.jpg"
        old_bytes = b"\xff\xd8\xff\xe0" + b"OLD" * 100
        local_cover.write_bytes(old_bytes)
        db.execute("UPDATE items SET cover_path = ? WHERE id = ?",
                   (f"covers/{existing_id}.jpg", existing_id))
        db.execute("COMMIT")

        new_bytes = b"\xff\xd8\xff\xe0" + b"NEW" * 100
        library = {"items": [{"id": 1, "title": "Dune", "isbn": "9780441013593",
                              "media_type": "book", "cover": "covers/1.jpg"}]}
        p = _write_zip(tmp_path / "a.zip", [("covers/1.jpg", new_bytes)],
                       library=json.dumps(library))
        return local_cover, old_bytes, new_bytes, p

    def test_existing_cover_is_preserved_by_default(self, db, tmp_path):
        """0.7.0 behavior change: update mode used to overwrite the local
        cover file unconditionally, which destroyed hand-picked covers with
        no way back. Filling a gap is safe; overwriting is not, so it moved
        behind an opt-in."""
        local_cover, old_bytes, _new, p = self._seed_local_cover(db, tmp_path)

        with read_archive(p) as reader:
            report = merge_archive(db, reader, mode="update")

        assert report["updated"] == 1
        assert report["covers_installed"] == 0
        assert local_cover.read_bytes() == old_bytes

    def test_existing_cover_replaced_only_with_replace_covers(self, db, tmp_path):
        local_cover, _old, new_bytes, p = self._seed_local_cover(db, tmp_path)

        with read_archive(p) as reader:
            report = merge_archive(db, reader, mode="update", replace_covers=True)

        assert report["updated"] == 1
        # merge_archive folds replacements into covers_installed to keep the
        # v1 report shape; apply_plan reports them separately.
        assert report["covers_installed"] == 1
        assert local_cover.read_bytes() == new_bytes


class TestMergeIsbnLessDedupe:
    def test_title_authors_fallback_dedupe(self, db, tmp_path):
        _insert_item(db, title="Local Zine", authors="Some Author", isbn=None, media_type="comic")
        db.execute("COMMIT")

        library = {"items": [{"id": 1, "title": "Local Zine", "authors": "Some Author",
                               "media_type": "comic", "notes": "matched by title+authors"}]}
        p = _write_zip(tmp_path / "a.zip", [], library=json.dumps(library))

        with read_archive(p) as reader:
            report = merge_archive(db, reader, mode="skip")

        assert report["skipped"] == 1
        assert report["imported"] == 0
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 1
        # Confirms the match, not a coincidence: local row is untouched.
        assert db.execute("SELECT notes FROM items").fetchone()["notes"] is None

    def test_title_authors_mismatch_creates_new_item(self, db, tmp_path):
        _insert_item(db, title="Local Zine", authors="Some Author", isbn=None, media_type="comic")
        db.execute("COMMIT")

        library = {"items": [{"id": 1, "title": "Local Zine", "authors": "Different Author",
                               "media_type": "comic"}]}
        p = _write_zip(tmp_path / "a.zip", [], library=json.dumps(library))

        with read_archive(p) as reader:
            report = merge_archive(db, reader, mode="skip")

        assert report["imported"] == 1
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 2


class TestMergeCaseInsensitiveNameReuse:
    def test_reuses_existing_location_tag_series_borrower(self, db, tmp_path):
        loc_id = _insert_location(db, name="Living Room")
        db.execute("INSERT INTO tags (name) VALUES ('Sci-Fi')")
        tag_id = db.execute("SELECT id FROM tags WHERE name = 'Sci-Fi'").fetchone()["id"]
        borrower_id = _insert_borrower(db, name="Alex")
        db.execute(
            "INSERT INTO series_meta (name, description) VALUES (?, ?)",
            ("Dune Saga", "Local synopsis, must not be overwritten"),
        )
        db.execute("COMMIT")

        library = {
            "items": [{
                "id": 1, "title": "Dune Messiah", "isbn": "9780441172696", "media_type": "book",
                "location": "living room", "tags": ["sci-fi"], "series_name": "dune saga",
            }],
            "locations": [{"name": "LIVING ROOM", "sort_order": 0}],
            "tags": [{"name": "SCI-FI"}],
            "borrowers": [{"name": "ALEX"}],
            "series": [{"name": "DUNE SAGA", "description": "Should be ignored"}],
            "checkouts": [{"item_id": 1, "borrower": "alex", "notes": "lent it out"}],
        }
        p = _write_zip(tmp_path / "a.zip", [], library=json.dumps(library))

        with read_archive(p) as reader:
            report = merge_archive(db, reader, mode="skip")

        assert report["imported"] == 1
        assert db.execute("SELECT COUNT(*) c FROM locations").fetchone()["c"] == 1
        assert db.execute("SELECT COUNT(*) c FROM tags").fetchone()["c"] == 1
        assert db.execute("SELECT COUNT(*) c FROM borrowers").fetchone()["c"] == 1
        assert db.execute("SELECT COUNT(*) c FROM series_meta").fetchone()["c"] == 1
        assert db.execute(
            "SELECT description FROM series_meta WHERE name = 'Dune Saga'"
        ).fetchone()["description"] == "Local synopsis, must not be overwritten"

        new_item = db.execute("SELECT id, location_id FROM items WHERE title = 'Dune Messiah'").fetchone()
        assert new_item["location_id"] == loc_id
        item_tag = db.execute(
            "SELECT tag_id FROM item_tags WHERE item_id = ?", (new_item["id"],)
        ).fetchone()
        assert item_tag["tag_id"] == tag_id
        checkout = db.execute(
            "SELECT borrower_id FROM checkouts WHERE item_id = ?", (new_item["id"],)
        ).fetchone()
        assert checkout["borrower_id"] == borrower_id


class TestMergeReportCounts:
    def test_counts_match_actions(self, db, tmp_path):
        _insert_item(db, title="Skip Me", isbn="9780000000125")
        db.execute("COMMIT")

        library = {
            "items": [
                {"id": 1, "title": "Skip Me", "isbn": "9780000000125", "media_type": "book"},
                {"id": 2, "title": "Brand New", "isbn": "9780000000309", "media_type": "book"},
                {"id": 3, "title": "", "isbn": "9780000000040", "media_type": "book"},
            ],
        }
        p = _write_zip(tmp_path / "a.zip", [], library=json.dumps(library))

        with read_archive(p) as reader:
            report = merge_archive(db, reader, mode="skip")

        assert report == {
            "imported": 1, "restored": 0, "trashed": 0, "updated": 0, "skipped": 1,
            "errors": ["Archive item 3: missing title"],
            "set_aside": [], "set_aside_count": 0,
            "covers_installed": 0, "format": "shelf-archive",
        }

    def test_valuation_history_skipped_into_non_empty_table_and_noted(self, db, tmp_path):
        db.execute("INSERT INTO valuation_history (total_value, priced_count) VALUES (10, 1)")
        db.execute("COMMIT")

        library = {"items": [], "valuation_history": [{"total_value": 99, "priced_count": 5}]}
        p = _write_zip(tmp_path / "a.zip", [], library=json.dumps(library))

        with read_archive(p) as reader:
            report = merge_archive(db, reader, mode="skip")

        assert db.execute("SELECT COUNT(*) c FROM valuation_history").fetchone()["c"] == 1
        assert any("The valuation history was not imported" in e for e in report["errors"])


class TestNoNetworkOnImport:
    """Unit tests are offline by construction — the importer must never open
    an HTTP client, since covers come from the zip only."""

    def test_merge_never_constructs_http_client(self, db, monkeypatch):
        import httpx

        def _boom(*a, **k):
            raise AssertionError("an HTTP client was constructed during import")

        monkeypatch.setattr(httpx, "AsyncClient", _boom)
        monkeypatch.setattr(httpx, "Client", _boom)

        _seed_full_library(db)
        path = build_archive(db)
        _wipe_library(db)

        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")

        assert report["imported"] == 1
        assert report["covers_installed"] == 1


class TestImportArchiveEndpoint:
    def test_admin_can_import(self, admin_client, db):
        _seed_full_library(db)
        export_resp = admin_client.get("/api/export/archive")
        assert export_resp.status_code == 200

        _wipe_library(db)  # simulate a fresh instance

        import_resp = admin_client.post(
            "/api/import/archive",
            files={"file": ("shelf_archive.zip", io.BytesIO(export_resp.content), "application/zip")},
            data={"mode": "skip"},
        )
        assert import_resp.status_code == 200
        report = import_resp.json()
        assert report["imported"] == 1
        assert report["covers_installed"] == 1
        assert report["format"] == "shelf-archive"

    def test_editor_forbidden(self, editor_client):
        resp = editor_client.post(
            "/api/import/archive",
            files={"file": ("a.zip", io.BytesIO(b"not a zip"), "application/zip")},
            data={"mode": "skip"},
        )
        assert resp.status_code == 403

    def test_viewer_forbidden(self, viewer_client):
        resp = viewer_client.post(
            "/api/import/archive",
            files={"file": ("a.zip", io.BytesIO(b"not a zip"), "application/zip")},
            data={"mode": "skip"},
        )
        assert resp.status_code == 403

    def test_non_zip_upload_returns_archive_error_message_not_500(self, admin_client):
        resp = admin_client.post(
            "/api/import/archive",
            files={"file": ("a.zip", io.BytesIO(b"this is definitely not a zip file"), "application/zip")},
            data={"mode": "skip"},
        )
        assert resp.status_code != 500
        body = resp.json()
        assert "error" in body
        assert "not a zip" in body["error"]

    def test_no_file_uploaded(self, admin_client):
        resp = admin_client.post("/api/import/archive", data={"mode": "skip"})
        assert resp.status_code != 500
        assert "error" in resp.json()


# ---------------------------------------------------------------------------
# Import planner — pure classification (.devdocs/archive/completed/plan-import-preview-plan-apply.md)
# ---------------------------------------------------------------------------

_LIBRARY_TABLES = (
    "items", "item_tags", "locations", "tags", "borrowers", "series_meta",
    "user_reads", "checkouts", "valuation_history",
)


def _library_snapshot(db) -> dict:
    """Every row of every archive-covered table, plus the covers dir listing —
    the evidence that planning changed nothing at all."""
    snap = {}
    for table in _LIBRARY_TABLES:
        rows = db.execute(f"SELECT * FROM {table}").fetchall()
        snap[table] = sorted(tuple(r) for r in rows)
    covers = []
    if config.COVERS_DIR.exists():
        covers = sorted((p.name, p.read_bytes()) for p in config.COVERS_DIR.iterdir() if p.is_file())
    snap["__covers__"] = covers
    return snap


def _plan(db, tmp_path, library, entries=(), *, mode="skip", name="a.zip"):
    p = _write_zip(tmp_path / name, list(entries), library=json.dumps(library))
    with read_archive(p) as reader:
        return plan_archive(db, reader, mode=mode)


def _by_ref(plan) -> dict:
    return {rec["ref"]: rec for rec in plan["items"]}


class TestPlanPurity:
    """plan_archive writes nothing — no rows, no get-or-create side effects,
    no cover files. This is the property the whole preview flow rests on."""

    def test_planning_a_populated_db_changes_nothing(self, db, tmp_path):
        _seed_full_library(db)
        before = _library_snapshot(db)

        library = {
            "items": [
                # a match (skipped/updated), a create, and an errored item
                {"id": 1, "title": "Dune", "authors": "Frank Herbert",
                 "isbn": "9780441013593", "media_type": "book", "cover": "covers/1.jpg",
                 "location": "Brand New Room", "tags": ["brand-new-tag"]},
                {"id": 2, "title": "Brand New", "isbn": "9780000000309",
                 "media_type": "book", "cover": "covers/2.jpg",
                 "location": "Another New Room", "tags": ["another-tag"]},
                {"id": 3, "title": "  ", "isbn": "9780000000040", "media_type": "book"},
            ],
            "locations": [{"name": "Unreferenced Room", "sort_order": 3}],
            "tags": [{"name": "unreferenced-tag"}],
            "borrowers": [{"name": "Brand New Borrower"}],
            "series": [{"name": "Brand New Series", "description": "x"}],
            "reads": [{"item_id": 2, "outcome": "finished"}],
            "checkouts": [{"item_id": 2, "borrower": "Brand New Borrower"}],
            "valuation_history": [{"total_value": 99, "priced_count": 5}],
        }
        entries = [("covers/1.jpg", _JPEG), ("covers/2.jpg", _JPEG)]

        for mode in ("skip", "update"):
            _plan(db, tmp_path, library, entries, mode=mode, name=f"{mode}.zip")
            assert _library_snapshot(db) == before, f"plan_archive wrote something in {mode} mode"

    def test_plan_never_constructs_http_client(self, db, tmp_path, monkeypatch):
        import httpx

        def _boom(*a, **k):
            raise AssertionError("an HTTP client was constructed during planning")

        monkeypatch.setattr(httpx, "AsyncClient", _boom)
        monkeypatch.setattr(httpx, "Client", _boom)

        _seed_full_library(db)
        path = build_archive(db)
        with read_archive(path) as reader:
            plan = plan_archive(db, reader, mode="update")
        assert plan["summary"]["items_total"] == 1


class TestPlanVerdicts:
    def test_isbn_match_skip_mode(self, db, tmp_path):
        item_id = _insert_item(db, title="Dune", isbn="9780441013593")
        db.execute("COMMIT")
        library = {"items": [{"id": 1, "title": "Dune", "isbn": "9780441013593",
                              "media_type": "book"}]}
        plan = _plan(db, tmp_path, library, mode="skip")
        assert plan["mode"] == "skip"
        assert plan["items"] == [{"ref": 1, "title": "Dune", "verdict": "skip",
                                  "basis": "isbn", "cover": "none", "deleted": False,
                                  "pos": 0, "twin": item_id, "aside": None}]
        assert plan["summary"]["by_basis"] == {"isbn": 1, "upc": 0, "title_authors": 0}

    def test_isbn_match_update_mode(self, db, tmp_path):
        _insert_item(db, title="Dune", isbn="9780441013593")
        db.execute("COMMIT")
        library = {"items": [{"id": 1, "title": "Dune", "isbn": "9780441013593",
                              "media_type": "book"}]}
        plan = _plan(db, tmp_path, library, mode="update")
        assert plan["mode"] == "update"
        assert _by_ref(plan)[1]["verdict"] == "update"
        assert _by_ref(plan)[1]["basis"] == "isbn"

    def test_title_authors_match_both_modes(self, db, tmp_path):
        _insert_item(db, title="Local Zine", authors="Some Author", isbn=None,
                     media_type="comic")
        db.execute("COMMIT")
        # Casefold collision: the fuzzy path is NOCASE, like the merge's.
        library = {"items": [{"id": 1, "title": "local zine", "authors": "SOME AUTHOR",
                              "media_type": "comic"}]}

        skip_plan = _plan(db, tmp_path, library, mode="skip", name="s.zip")
        assert _by_ref(skip_plan)[1]["verdict"] == "skip"
        assert _by_ref(skip_plan)[1]["basis"] == "title_authors"

        update_plan = _plan(db, tmp_path, library, mode="update", name="u.zip")
        assert _by_ref(update_plan)[1]["verdict"] == "update"
        assert _by_ref(update_plan)[1]["basis"] == "title_authors"

    def test_no_match_is_a_create_with_no_basis(self, db, tmp_path):
        _insert_item(db, title="Local Zine", authors="Some Author", isbn=None,
                     media_type="comic")
        db.execute("COMMIT")
        library = {"items": [
            {"id": 1, "title": "Local Zine", "authors": "Different Author",
             "media_type": "comic"},                                  # fuzzy miss
            {"id": 2, "title": "Local Zine", "authors": "Some Author",
             "media_type": "ebook"},                                  # media_type differs
            {"id": 3, "title": "Elsewhere", "isbn": "9780000000309",
             "media_type": "book"},                                   # isbn miss
        ]}
        plan = _plan(db, tmp_path, library, mode="update")
        assert [r["verdict"] for r in plan["items"]] == ["create"] * 3
        assert [r["basis"] for r in plan["items"]] == [None] * 3
        assert plan["summary"]["by_basis"] == {"isbn": 0, "upc": 0, "title_authors": 0}

    def test_mixed_matrix_counts(self, db, tmp_path):
        _insert_item(db, title="By Isbn", isbn="9780000000125")
        _insert_item(db, title="By Title", authors="A", isbn=None, media_type="book")
        db.execute("COMMIT")
        library = {"items": [
            {"id": 1, "title": "By Isbn", "isbn": "9780000000125", "media_type": "book"},
            {"id": 2, "title": "By Title", "authors": "A", "media_type": "book"},
            {"id": 3, "title": "New One", "isbn": "9780000000996", "media_type": "book"},
        ]}
        for mode, verdict in (("skip", "skip"), ("update", "update")):
            plan = _plan(db, tmp_path, library, mode=mode, name=f"{mode}.zip")
            s = plan["summary"]
            assert s["create"] == 1
            assert s[verdict] == 2
            assert s["by_basis"] == {"isbn": 1, "upc": 0, "title_authors": 1}


class TestUpdateKeepsThePhotoIntakeSource:
    """The cover job reads `source` to keep a refused printed ISBN off a
    photographed book, so Archive Update must not write another one over it."""

    REFUSED = "9780441172719"

    def _update(self, db, tmp_path, incoming, **record):
        library = {"items": [{"id": 1, "title": "Dune", "authors": "Frank Herbert",
                              "media_type": "book", **incoming, **record}]}
        plan, report = _plan_and_apply(db, _zip_for(tmp_path, library), mode="update")
        db.commit()
        assert [(r["verdict"], r["basis"]) for r in plan["items"]] == [("update", "title_authors")]
        return report

    @pytest.mark.parametrize("incoming", [{"source": "manual"}, {}], ids=["manual", "omitted"])
    async def test_a_refused_isbn_stays_out_after_two_updates(
            self, incoming, db, tmp_path, monkeypatch):
        from app.routers import items_common

        item_id = _insert_item(db, title="Dune", authors="Frank Herbert", isbn=None,
                               source="photo_intake")
        db.commit()
        for publisher in ("Ace", "Chilton"):
            self._update(db, tmp_path, incoming, publisher=publisher)
            row = db.execute("SELECT source, publisher FROM items WHERE id = ?",
                             (item_id,)).fetchone()
            assert tuple(row) == ("photo_intake", publisher)

        downloads = []

        async def _search(title, author, client, **_):
            return [{"title": "Dune", "authors": "Frank Herbert", "isbn": self.REFUSED,
                     "cover_url": None}]

        async def _download(item_id, isbn, cover_url, cover_id, client, **kwargs):
            downloads.append(isbn)

        monkeypatch.setattr(items_common.openlibrary, "search_by_title_author", _search)
        monkeypatch.setattr(items_common.covers, "download_cover", _download)
        await items_common.resolve_missing_cover(item_id, None)

        row = db.execute("SELECT isbn, isbn10 FROM items WHERE id = ?", (item_id,)).fetchone()
        assert tuple(row) == (None, None)
        assert downloads == []

    @pytest.mark.parametrize("media,extra", [("book", {}), ("dvd", {"disc_format": "4k"})])
    def test_both_returns_withhold_it_and_only_for_a_photo(self, media, extra):
        """An ordinary book returns early, a disc does not. The write and the
        second-import projection both ask this one function (G269)."""
        from app.services.archive_match import withheld_columns

        def withheld(source):
            row = {"isbn": None, "upc": None, "disc_format": None, "digitization": None,
                   "digitization_note": None, "source": source}
            record = {"isbn": None, "upc": None, "media_type": media, "source": "manual", **extra}
            return withheld_columns(row, record, {"source": "manual", **extra}, 1)

        assert "source" in withheld("photo_intake")
        assert "source" not in withheld("csv")

    def test_the_second_import_projection_knows_the_source(self):
        from app.services import archive_pairs, title_pairs

        item = title_pairs.Item(1, title_pairs.says({"source": "photo_intake"}))
        assert archive_pairs._stored(item)["source"] == "photo_intake"

    def test_another_source_is_still_updated(self, db, tmp_path):
        item_id = _insert_item(db, title="Dune", authors="Frank Herbert", isbn=None, source="csv")
        db.commit()
        self._update(db, tmp_path, {"source": "manual"})
        assert db.execute("SELECT source FROM items WHERE id = ?",
                          (item_id,)).fetchone()["source"] == "manual"


class TestUpdateKeepsThePlayerLimitsInOrder:
    """An archive record may bring one limit alone. One that would leave
    "5 to 4 players" is left out, and the rest of the record is written."""

    @pytest.mark.parametrize("stored, record, expected", [
        pytest.param((5, None), {"max_players": 4}, (5, None), id="maximum too low"),
        pytest.param((5, None), {"max_players": 6}, (5, 6), id="maximum fits"),
        pytest.param((2, 4), {"min_players": 5}, (2, 4), id="replaced minimum too high"),
        pytest.param((2, 4), {"min_players": 3}, (3, 4), id="replaced minimum fits"),
        pytest.param((2, 4), {"min_players": 5, "max_players": 6}, (5, 6), id="whole pair"),
        pytest.param((2, 4), {"min_players": 6, "max_players": 5}, (2, 4), id="inverted pair"),
        # The column stores a number written as text as that number.
        pytest.param((5, None), {"max_players": "4"}, (5, None), id="text 4"),
        pytest.param((5, None), {"max_players": "4.0"}, (5, None), id="text 4.0"),
        pytest.param((5, None), {"max_players": "4e0"}, (5, None), id="text 4e0"),
        pytest.param((5, None), {"max_players": "6"}, (5, 6), id="text 6"),
        pytest.param((5, None), {"max_players": " "}, (5, None), id="no value"),
    ])
    def test_a_limit_that_would_invert_the_pair_is_left_out(
            self, db, tmp_path, stored, record, expected):
        item_id = _insert_item(db, title="Catan", isbn=None, upc="4002051693602",
                               media_type="board_game", min_players=stored[0],
                               max_players=stored[1])
        db.commit()
        library = {"items": [{"id": 1, "title": "Catan", "upc": "4002051693602",
                              "media_type": "board_game", "publisher": "KOSMOS", **record}]}
        plan, report = _plan_and_apply(db, _zip_for(tmp_path, library), mode="update")
        db.commit()
        assert [r["verdict"] for r in plan["items"]] == ["update"]
        assert (report["updated"], report["errors"]) == (1, [])
        row = db.execute("SELECT min_players, max_players, publisher FROM items WHERE id = ?",
                         (item_id,)).fetchone()
        assert tuple(row) == (*expected, "KOSMOS")


class TestPlanCoverActions:
    def test_create_with_cover_installs(self, db, tmp_path):
        library = {"items": [{"id": 1, "title": "New", "isbn": "9780000000125",
                              "media_type": "book", "cover": "covers/1.jpg"}]}
        plan = _plan(db, tmp_path, library, [("covers/1.jpg", _JPEG)])
        assert _by_ref(plan)[1]["cover"] == "install"
        assert plan["summary"]["covers_install"] == 1
        assert plan["summary"]["covers_replace"] == 0

    def test_no_cover_entry_is_none(self, db, tmp_path):
        library = {"items": [{"id": 1, "title": "New", "isbn": "9780000000125",
                              "media_type": "book"}]}
        plan = _plan(db, tmp_path, library)
        assert _by_ref(plan)[1]["cover"] == "none"
        assert plan["summary"]["covers_install"] == 0

    def test_cover_declared_but_absent_from_zip_is_none(self, db, tmp_path):
        library = {"items": [{"id": 1, "title": "New", "isbn": "9780000000125",
                              "media_type": "book", "cover": "covers/1.jpg"}]}
        plan = _plan(db, tmp_path, library)  # no cover entries written
        assert _by_ref(plan)[1]["cover"] == "none"

    def test_matched_item_without_local_cover_installs(self, db, tmp_path):
        _insert_item(db, title="Dune", isbn="9780441013593")
        db.execute("COMMIT")
        library = {"items": [{"id": 1, "title": "Dune", "isbn": "9780441013593",
                              "media_type": "book", "cover": "covers/1.jpg"}]}
        plan = _plan(db, tmp_path, library, [("covers/1.jpg", _JPEG)], mode="update")
        assert _by_ref(plan)[1]["cover"] == "install"
        assert plan["summary"]["covers_install"] == 1
        assert plan["summary"]["covers_replace"] == 0

    def test_matched_item_with_local_cover_is_a_replace(self, db, tmp_path):
        existing_id = _insert_item(db, title="Dune", isbn="9780441013593")
        config.COVERS_DIR.mkdir(parents=True, exist_ok=True)
        (config.COVERS_DIR / f"{existing_id}.jpg").write_bytes(_JPEG)
        db.execute("UPDATE items SET cover_path = ? WHERE id = ?",
                   (f"covers/{existing_id}.jpg", existing_id))
        db.execute("COMMIT")
        library = {"items": [{"id": 1, "title": "Dune", "isbn": "9780441013593",
                              "media_type": "book", "cover": "covers/1.jpg"}]}
        plan = _plan(db, tmp_path, library, [("covers/1.jpg", _JPEG)], mode="update")
        assert _by_ref(plan)[1]["cover"] == "replace"
        assert plan["summary"]["covers_install"] == 0
        assert plan["summary"]["covers_replace"] == 1

    def test_skipped_item_does_no_cover_work(self, db, tmp_path):
        """A skip is a skip: the merge touches no cover on a skipped item,
        whether or not one is already on disk."""
        _insert_item(db, title="Dune", isbn="9780441013593")
        db.execute("COMMIT")
        library = {"items": [{"id": 1, "title": "Dune", "isbn": "9780441013593",
                              "media_type": "book", "cover": "covers/1.jpg"}]}
        plan = _plan(db, tmp_path, library, [("covers/1.jpg", _JPEG)], mode="skip")
        assert _by_ref(plan)[1]["cover"] == "none"
        assert plan["summary"]["covers_install"] == 0
        assert plan["summary"]["covers_replace"] == 0


class TestPlanWouldCreate:
    def test_existing_names_are_not_listed_case_insensitively(self, db, tmp_path):
        _insert_location(db, name="Living Room")
        db.execute("INSERT INTO tags (name) VALUES ('Sci-Fi')")
        _insert_borrower(db, name="Alex")
        db.execute("INSERT INTO series_meta (name) VALUES ('Dune Saga')")
        db.execute("COMMIT")

        library = {
            "items": [{"id": 1, "title": "Dune Messiah", "isbn": "9780441172696",
                       "media_type": "book", "location": "living room",
                       "tags": ["sci-fi", "Owned"]}],
            "locations": [{"name": "LIVING ROOM", "sort_order": 0}, {"name": "Attic"}],
            "tags": [{"name": "SCI-FI"}],
            "borrowers": [{"name": "ALEX"}, {"name": "Sam"}],
            "series": [{"name": "DUNE SAGA"}, {"name": "Foundation"}],
        }
        plan = _plan(db, tmp_path, library)
        wc = plan["summary"]["would_create"]
        assert wc["locations"] == ["Attic"]
        assert wc["tags"] == ["Owned"]
        assert wc["borrowers"] == ["Sam"]
        assert wc["series"] == ["Foundation"]

    def test_skipped_items_contribute_no_names(self, db, tmp_path):
        """Names ride in on items the import actually creates or updates —
        a skipped item's location/tags are never touched by the merge."""
        _insert_item(db, title="Dune", isbn="9780441013593")
        db.execute("COMMIT")
        library = {"items": [{"id": 1, "title": "Dune", "isbn": "9780441013593",
                              "media_type": "book", "location": "Skip Room",
                              "tags": ["skip-tag"]}]}
        plan = _plan(db, tmp_path, library, mode="skip")
        assert plan["summary"]["would_create"]["locations"] == []
        assert plan["summary"]["would_create"]["tags"] == []

    def test_names_are_deduped_across_items(self, db, tmp_path):
        library = {"items": [
            {"id": 1, "title": "One", "isbn": "9780000000125", "media_type": "book",
             "location": "Attic", "tags": ["shared"]},
            {"id": 2, "title": "Two", "isbn": "9780000000217", "media_type": "book",
             "location": "ATTIC", "tags": ["SHARED"]},
        ]}
        plan = _plan(db, tmp_path, library)
        assert plan["summary"]["would_create"]["locations"] == ["Attic"]
        assert plan["summary"]["would_create"]["tags"] == ["shared"]


class TestPlanDuplicateDedupeKeys:
    """The a92b8e7 invariant, at plan time: two archive items sharing one
    dedupe key are two independent creates, not a create plus a skip."""

    def test_duplicate_key_items_are_two_creates(self, db, tmp_path):
        library = {"items": [
            {"id": 1, "title": "Automate the Boring Stuff", "authors": "Al Sweigart",
             "media_type": "ebook"},
            {"id": 2, "title": "automate the boring stuff", "authors": "al sweigart",
             "media_type": "ebook"},
        ]}
        plan = _plan(db, tmp_path, library)
        assert [r["verdict"] for r in plan["items"]] == ["create", "create"]
        assert plan["summary"]["create"] == 2
        assert plan["summary"]["skip"] == 0

    def test_one_pre_existing_row_is_one_of_the_two(self, db, tmp_path):
        """Two records and one item: the second item is missing here."""
        _insert_item(db, title="Automate the Boring Stuff", authors="Al Sweigart",
                     isbn=None, media_type="ebook")
        db.execute("COMMIT")
        library = {"items": [
            {"id": 1, "title": "Automate the Boring Stuff", "authors": "Al Sweigart",
             "media_type": "ebook"},
            {"id": 2, "title": "Automate the Boring Stuff", "authors": "Al Sweigart",
             "media_type": "ebook"},
        ]}
        plan = _plan(db, tmp_path, library)
        assert [r["verdict"] for r in plan["items"]] == ["skip", "create"]


class TestPlanSummary:
    def test_counts_reconcile_with_item_records(self, db, tmp_path):
        _insert_item(db, title="Skip Me", isbn="9780000000125")
        db.execute("COMMIT")
        library = {"items": [
            {"id": 1, "title": "Skip Me", "isbn": "9780000000125", "media_type": "book"},
            {"id": 2, "title": "Brand New", "isbn": "9780000000309", "media_type": "book"},
            {"id": 3, "title": "", "isbn": "9780000000040", "media_type": "book"},
        ]}
        plan = _plan(db, tmp_path, library)
        s = plan["summary"]
        assert s["items_total"] == len(plan["items"]) == 2
        assert s["create"] + s["skip"] + s["update"] == s["items_total"]
        assert s["create"] == 1 and s["skip"] == 1 and s["update"] == 0
        assert s["errors"] == ["Archive item 3: missing title"]
        assert sum(s["by_basis"].values()) == s["skip"] + s["update"]

    def test_reading_log_and_checkouts_count_created_items_only(self, db, tmp_path):
        _insert_item(db, title="Skip Me", isbn="9780000000125")
        db.execute("COMMIT")
        library = {
            "items": [
                {"id": 1, "title": "Skip Me", "isbn": "9780000000125", "media_type": "book"},
                {"id": 2, "title": "Brand New", "isbn": "9780000000309", "media_type": "book"},
            ],
            "reading_log": [
                {"item_id": 1, "status": "read"},      # attaches to a skip — lands nowhere
                {"item_id": 2, "status": "read"},
                {"item_id": 2, "status": "reading"},
                {"item_id": 99, "status": "read"},     # dangling ref
            ],
            "checkouts": [
                {"item_id": 1, "borrower": "Alex"},
                {"item_id": 2, "borrower": "Sam"},
            ],
        }
        plan = _plan(db, tmp_path, library)
        assert plan["summary"]["reading_log"] == 2
        assert plan["summary"]["checkouts"] == 1
        # Only the borrower on a checkout that actually lands is a would-create.
        assert plan["summary"]["would_create"]["borrowers"] == ["Sam"]

    def test_valuation_history_mergeability(self, db, tmp_path):
        library = {"items": [], "valuation_history": [{"total_value": 99, "priced_count": 5},
                                                      {"total_value": 12, "priced_count": 1}]}
        plan = _plan(db, tmp_path, library, name="empty.zip")
        assert plan["summary"]["valuation_history"] == {"rows": 2, "mergeable": True}

        db.execute("INSERT INTO valuation_history (total_value, priced_count) VALUES (10, 1)")
        db.execute("COMMIT")
        plan = _plan(db, tmp_path, library, name="full.zip")
        assert plan["summary"]["valuation_history"] == {"rows": 2, "mergeable": False}

    def test_errors_are_capped(self, db, tmp_path):
        library = {"items": [{"id": i, "title": "", "media_type": "book"} for i in range(30)]}
        plan = _plan(db, tmp_path, library)
        assert len(plan["summary"]["errors"]) == 20
        assert plan["items"] == []
        assert plan["summary"]["items_total"] == 0

    def test_unknown_mode_falls_back_to_skip(self, db, tmp_path):
        _insert_item(db, title="Dune", isbn="9780441013593")
        db.execute("COMMIT")
        library = {"items": [{"id": 1, "title": "Dune", "isbn": "9780441013593",
                              "media_type": "book"}]}
        plan = _plan(db, tmp_path, library, mode="destroy-everything")
        assert plan["mode"] == "skip"
        assert _by_ref(plan)[1]["verdict"] == "skip"

    def test_plan_matches_what_the_merge_then_does(self, db, tmp_path):
        """The plan is only worth showing if apply agrees with it. Plan a
        mixed archive, run the merge, and check the verdict counts line up."""
        _insert_item(db, title="Skip Me", isbn="9780000000125")
        db.execute("COMMIT")
        library = {
            "items": [
                {"id": 1, "title": "Skip Me", "isbn": "9780000000125", "media_type": "book"},
                {"id": 2, "title": "Brand New", "isbn": "9780000000309",
                 "media_type": "book", "cover": "covers/2.jpg"},
                {"id": 3, "title": "Also New", "isbn": "9780000000507", "media_type": "book"},
            ],
        }
        p = _write_zip(tmp_path / "a.zip", [("covers/2.jpg", _JPEG)],
                       library=json.dumps(library))
        with read_archive(p) as reader:
            plan = plan_archive(db, reader, mode="skip")
        with read_archive(p) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")

        assert report["imported"] == plan["summary"]["create"]
        assert report["skipped"] == plan["summary"]["skip"]
        assert report["updated"] == plan["summary"]["update"]
        assert report["covers_installed"] == plan["summary"]["covers_install"]


# ---------------------------------------------------------------------------
# Selective apply — plan/apply with selection and drift handling
# ---------------------------------------------------------------------------

def _plan_and_apply(db, path, *, mode="skip", selection=None, mutate=None):
    """Plan an archive, optionally mutate the DB in between (drift), then
    apply the plan. Two reader instances, as the real two-request flow uses."""
    with read_archive(path) as reader:
        plan = plan_archive(db, reader, mode=mode)
    if mutate is not None:
        mutate(db)
    with read_archive(path) as reader:
        report = apply_plan(db, reader, plan, selection)
    return plan, report


def _zip_for(tmp_path, library, entries=(), name="a.zip"):
    return _write_zip(tmp_path / name, list(entries), library=json.dumps(library))


class TestApplyPlanReportShape:
    def test_report_is_the_v1_report_plus_the_new_keys(self, db, tmp_path):
        library = {"items": [{"id": 1, "title": "New", "isbn": "9780000000125",
                              "media_type": "book"}]}
        _plan, report = _plan_and_apply(db, _zip_for(tmp_path, library))
        assert report == {
            "imported": 1, "restored": 0, "trashed": 0, "updated": 0, "skipped": 0, "errors": [],
            "error_count": 0, "set_aside": [], "set_aside_count": 0,
            "covers_installed": 0, "format": "shelf-archive",
            "covers_replaced": 0, "drifted": 0,
            "deselected": {"creates": 0, "updates": 0, "covers": 0,
                           "reading_log": 0, "checkouts": 0, "valuation_history": 0},
        }

    def test_apply_uses_the_plans_mode_not_a_caller_supplied_one(self, db, tmp_path):
        """You apply what you reviewed: an update-mode plan updates even
        though apply_plan is never told a mode."""
        existing_id = _insert_item(db, title="Dune", isbn="9780441013593")
        db.execute("COMMIT")
        library = {"items": [{"id": 1, "title": "Dune", "isbn": "9780441013593",
                              "media_type": "book", "publisher": "Ace"}]}
        _plan, report = _plan_and_apply(db, _zip_for(tmp_path, library), mode="update")
        assert report["updated"] == 1
        assert db.execute("SELECT publisher FROM items WHERE id = ?",
                          (existing_id,)).fetchone()["publisher"] == "Ace"


class TestApplyPlanValuePreclean:
    """The archive import's own value-stage boundary (#54 T6): an ISBN is a
    provider value pulled straight from the exporting instance's own
    items.isbn, so a bad one is pre-cleaned and dropped, never refused — a
    "recovery" that silently drops a whole row over one bad field is exactly
    the trap G27 warns an archive restore must not fall into. media_type and
    platform stay refused per row, unchanged from before this task."""

    def test_bad_isbn_is_dropped_but_the_row_is_still_created(self, db, tmp_path):
        library = {"items": [{"id": 1, "title": "ASIN Book", "isbn": "B00EXAMPLE",
                              "media_type": "book"}]}
        _plan, report = _plan_and_apply(db, _zip_for(tmp_path, library))

        assert report["imported"] == 1
        assert any("ASIN Book" in e and "B00EXAMPLE" in e for e in report["errors"])
        row = db.execute(
            "SELECT isbn, isbn10 FROM items WHERE title = ?", ("ASIN Book",)
        ).fetchone()
        assert row["isbn"] is None
        assert row["isbn10"] is None

    def test_a_valid_isbn_still_imports_normally_with_no_error(self, db, tmp_path):
        library = {"items": [{"id": 1, "title": "Real Book", "isbn": "9780441013593",
                              "media_type": "book"}]}
        _plan, report = _plan_and_apply(db, _zip_for(tmp_path, library))

        assert report["imported"] == 1
        assert report["errors"] == []
        row = db.execute(
            "SELECT isbn, isbn10 FROM items WHERE title = ?", ("Real Book",)
        ).fetchone()
        assert row["isbn"] == "9780441013593"
        assert row["isbn10"] == "0441013597"

    def test_unknown_media_type_is_refused_per_row(self, db, tmp_path):
        library = {"items": [{"id": 1, "title": "Widget", "media_type": "widget"}]}
        _plan, report = _plan_and_apply(db, _zip_for(tmp_path, library))

        assert report["imported"] == 0
        assert any("Widget" in e for e in report["errors"])
        assert db.execute(
            "SELECT COUNT(*) AS c FROM items WHERE title = 'Widget'"
        ).fetchone()["c"] == 0

    def test_unknown_platform_is_refused_per_row(self, db, tmp_path):
        library = {"items": [{"id": 1, "title": "Odd Game", "media_type": "video_game",
                              "platform": "not-a-real-platform"}]}
        _plan, report = _plan_and_apply(db, _zip_for(tmp_path, library))

        assert report["imported"] == 0
        assert any("Odd Game" in e for e in report["errors"])
        assert db.execute(
            "SELECT COUNT(*) AS c FROM items WHERE title = 'Odd Game'"
        ).fetchone()["c"] == 0


class TestApplyPlanSelection:
    def _mixed_library(self):
        return {
            "items": [
                {"id": 1, "title": "Already Here", "isbn": "9780000000125",
                 "media_type": "book", "publisher": "Updated Press"},
                {"id": 2, "title": "Brand New", "isbn": "9780000000309",
                 "media_type": "book", "cover": "covers/2.jpg"},
            ],
            "reads": [{"item_id": 2, "outcome": "finished", "ended_at": "2020-01-01"},
                      {"item_id": 2, "outcome": "finished"}],
            "checkouts": [{"item_id": 2, "borrower": "Sam"}],
            "valuation_history": [{"total_value": 99, "priced_count": 5}],
        }

    def _seed_match(self, db):
        item_id = _insert_item(db, title="Already Here", isbn="9780000000125")
        db.execute("COMMIT")
        return item_id

    def test_everything_selected_is_the_full_merge(self, reader, db, tmp_path):
        # `reader` before `db`: the reads land on the importer, and an
        # import with no user in scope refuses them (diff review gemini m3).
        self._seed_match(db)
        path = _zip_for(tmp_path, self._mixed_library(), [("covers/2.jpg", _JPEG)])
        _plan, report = _plan_and_apply(db, path, mode="update")
        db.execute("COMMIT")

        assert report["imported"] == 1 and report["updated"] == 1
        assert report["covers_installed"] == 1
        assert report["deselected"] == {"creates": 0, "updates": 0, "covers": 0,
                                        "reading_log": 0, "checkouts": 0,
                                        "valuation_history": 0}
        assert db.execute("SELECT COUNT(*) c FROM user_reads").fetchone()["c"] == 2
        assert db.execute("SELECT COUNT(*) c FROM checkouts").fetchone()["c"] == 1
        assert db.execute("SELECT COUNT(*) c FROM valuation_history").fetchone()["c"] == 1

    def test_reads_deselected_leave_items_but_no_archived_reads(self, db, tmp_path):
        self._seed_match(db)
        path = _zip_for(tmp_path, self._mixed_library(), [("covers/2.jpg", _JPEG)])
        _plan, report = _plan_and_apply(db, path, mode="update",
                                        selection={"reading_log": False})
        db.execute("COMMIT")

        assert report["imported"] == 1
        assert report["deselected"]["reading_log"] == 2
        assert db.execute("SELECT COUNT(*) c FROM user_reads").fetchone()["c"] == 0
        assert db.execute(
            "SELECT COUNT(*) c FROM items WHERE title = 'Brand New'"
        ).fetchone()["c"] == 1

    def test_creates_deselected_applies_updates_only(self, db, tmp_path):
        existing_id = self._seed_match(db)
        path = _zip_for(tmp_path, self._mixed_library(), [("covers/2.jpg", _JPEG)])
        _plan, report = _plan_and_apply(db, path, mode="update",
                                        selection={"include_creates": False})
        db.execute("COMMIT")

        assert report["imported"] == 0
        assert report["updated"] == 1
        assert report["deselected"]["creates"] == 1
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 1
        assert db.execute("SELECT publisher FROM items WHERE id = ?",
                          (existing_id,)).fetchone()["publisher"] == "Updated Press"
        # reads/checkouts hang off created items, so nothing lands and
        # nothing is blamed on their own toggles.
        assert report["deselected"]["reading_log"] == 0
        assert db.execute("SELECT COUNT(*) c FROM user_reads").fetchone()["c"] == 0

    def test_updates_deselected_applies_creates_only(self, db, tmp_path):
        existing_id = self._seed_match(db)
        path = _zip_for(tmp_path, self._mixed_library(), [("covers/2.jpg", _JPEG)])
        _plan, report = _plan_and_apply(db, path, mode="update",
                                        selection={"include_updates": False})
        db.execute("COMMIT")

        assert report["imported"] == 1
        assert report["updated"] == 0
        assert report["deselected"]["updates"] == 1
        assert db.execute("SELECT publisher FROM items WHERE id = ?",
                          (existing_id,)).fetchone()["publisher"] is None

    def test_covers_deselected_installs_none(self, db, tmp_path):
        self._seed_match(db)
        path = _zip_for(tmp_path, self._mixed_library(), [("covers/2.jpg", _JPEG)])
        _plan, report = _plan_and_apply(db, path, mode="update",
                                        selection={"covers": False})
        db.execute("COMMIT")

        assert report["imported"] == 1
        assert report["covers_installed"] == 0
        assert report["deselected"]["covers"] == 1
        new_id = db.execute("SELECT id FROM items WHERE title = 'Brand New'").fetchone()["id"]
        assert not (config.COVERS_DIR / f"{new_id}.jpg").exists()
        assert db.execute("SELECT cover_path FROM items WHERE id = ?",
                          (new_id,)).fetchone()["cover_path"] is None

    def test_checkouts_deselected(self, db, tmp_path):
        self._seed_match(db)
        path = _zip_for(tmp_path, self._mixed_library(), [("covers/2.jpg", _JPEG)])
        _plan, report = _plan_and_apply(db, path, mode="update",
                                        selection={"checkouts": False})
        db.execute("COMMIT")
        assert report["deselected"]["checkouts"] == 1
        assert db.execute("SELECT COUNT(*) c FROM checkouts").fetchone()["c"] == 0

    def test_valuation_history_deselected(self, db, tmp_path):
        self._seed_match(db)
        path = _zip_for(tmp_path, self._mixed_library(), [("covers/2.jpg", _JPEG)])
        _plan, report = _plan_and_apply(db, path, mode="update",
                                        selection={"valuation_history": False})
        db.execute("COMMIT")
        assert report["deselected"]["valuation_history"] == 1
        assert db.execute("SELECT COUNT(*) c FROM valuation_history").fetchone()["c"] == 0

    def test_nothing_selected_writes_nothing_at_all(self, db, tmp_path):
        """The strongest selection case: with every toggle off, apply must
        leave the database exactly as it found it — including the
        get-or-create side effects for locations/tags/borrowers/series."""
        self._seed_match(db)
        library = self._mixed_library()
        library["locations"] = [{"name": "Attic", "sort_order": 0}]
        library["tags"] = [{"name": "unloved"}]
        library["borrowers"] = [{"name": "Sam"}]
        library["series"] = [{"name": "Foundation"}]
        path = _zip_for(tmp_path, library, [("covers/2.jpg", _JPEG)])
        before = _library_snapshot(db)

        _plan, report = _plan_and_apply(db, path, mode="update", selection={
            "include_creates": False, "include_updates": False, "covers": False,
            "reading_log": False, "checkouts": False, "valuation_history": False,
        })

        assert _library_snapshot(db) == before
        assert report["deselected"]["creates"] == 1
        assert report["deselected"]["updates"] == 1
        assert report["deselected"]["valuation_history"] == 1


class TestApplyPlanCoverSemantics:
    def test_gap_is_filled_but_existing_cover_is_kept(self, db, tmp_path):
        gap_id = _insert_item(db, title="No Cover", isbn="9780000000125")
        kept_id = _insert_item(db, title="Has Cover", isbn="9780000000217")
        config.COVERS_DIR.mkdir(parents=True, exist_ok=True)
        old_bytes = b"\xff\xd8\xff\xe0" + b"OLD" * 100
        (config.COVERS_DIR / f"{kept_id}.jpg").write_bytes(old_bytes)
        db.execute("UPDATE items SET cover_path = ? WHERE id = ?",
                   (f"covers/{kept_id}.jpg", kept_id))
        db.execute("COMMIT")

        library = {"items": [
            {"id": 1, "title": "No Cover", "isbn": "9780000000125",
             "media_type": "book", "cover": "covers/1.jpg"},
            {"id": 2, "title": "Has Cover", "isbn": "9780000000217",
             "media_type": "book", "cover": "covers/2.jpg"},
        ]}
        new_bytes = b"\xff\xd8\xff\xe0" + b"NEW" * 100
        path = _zip_for(tmp_path, library, [("covers/1.jpg", _JPEG),
                                            ("covers/2.jpg", new_bytes)])
        _plan, report = _plan_and_apply(db, path, mode="update")
        db.execute("COMMIT")

        assert report["covers_installed"] == 1
        assert report["covers_replaced"] == 0
        assert (config.COVERS_DIR / f"{gap_id}.jpg").read_bytes() == _JPEG
        assert (config.COVERS_DIR / f"{kept_id}.jpg").read_bytes() == old_bytes

    def test_replace_covers_opt_in_counts_separately(self, db, tmp_path):
        kept_id = _insert_item(db, title="Has Cover", isbn="9780000000217")
        config.COVERS_DIR.mkdir(parents=True, exist_ok=True)
        (config.COVERS_DIR / f"{kept_id}.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"OLD" * 100)
        db.execute("UPDATE items SET cover_path = ? WHERE id = ?",
                   (f"covers/{kept_id}.jpg", kept_id))
        db.execute("COMMIT")

        new_bytes = b"\xff\xd8\xff\xe0" + b"NEW" * 100
        library = {"items": [{"id": 2, "title": "Has Cover", "isbn": "9780000000217",
                              "media_type": "book", "cover": "covers/2.jpg"}]}
        path = _zip_for(tmp_path, library, [("covers/2.jpg", new_bytes)])
        _plan, report = _plan_and_apply(db, path, mode="update",
                                        selection={"replace_covers": True})
        db.execute("COMMIT")

        assert report["covers_installed"] == 0
        assert report["covers_replaced"] == 1
        assert (config.COVERS_DIR / f"{kept_id}.jpg").read_bytes() == new_bytes

    def test_plan_cover_counts_predict_the_apply(self, db, tmp_path):
        kept_id = _insert_item(db, title="Has Cover", isbn="9780000000217")
        config.COVERS_DIR.mkdir(parents=True, exist_ok=True)
        (config.COVERS_DIR / f"{kept_id}.jpg").write_bytes(_JPEG)
        db.execute("UPDATE items SET cover_path = ? WHERE id = ?",
                   (f"covers/{kept_id}.jpg", kept_id))
        db.execute("COMMIT")

        library = {"items": [
            {"id": 1, "title": "Brand New", "isbn": "9780000000125",
             "media_type": "book", "cover": "covers/1.jpg"},
            {"id": 2, "title": "Has Cover", "isbn": "9780000000217",
             "media_type": "book", "cover": "covers/2.jpg"},
        ]}
        path = _zip_for(tmp_path, library, [("covers/1.jpg", _JPEG),
                                            ("covers/2.jpg", _JPEG)])
        plan, report = _plan_and_apply(db, path, mode="update",
                                       selection={"replace_covers": True})
        db.execute("COMMIT")
        assert report["covers_installed"] == plan["summary"]["covers_install"] == 1
        assert report["covers_replaced"] == plan["summary"]["covers_replace"] == 1


class TestApplyPlanDrift:
    def test_item_that_appeared_between_plan_and_apply_is_skipped(self, db, tmp_path):
        library = {"items": [
            {"id": 1, "title": "Raced", "isbn": "9780000000125", "media_type": "book"},
            {"id": 2, "title": "Untouched", "isbn": "9780000000217", "media_type": "book"},
        ]}
        path = _zip_for(tmp_path, library)

        def race(db):
            _insert_item(db, title="Raced", isbn="9780000000125")
            db.execute("COMMIT")

        _plan, report = _plan_and_apply(db, path, mode="skip", mutate=race)
        db.execute("COMMIT")

        # Item 1 was planned "create" but now matches a row — refuse to act
        # on the stale verdict rather than quietly doing something else.
        assert report["drifted"] == 1
        assert report["imported"] == 1
        assert report["skipped"] == 0
        titles = {r["title"] for r in db.execute("SELECT title FROM items").fetchall()}
        assert titles == {"Raced", "Untouched"}
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 2

    def test_item_that_disappeared_between_plan_and_apply_is_drift(self, db, tmp_path):
        existing_id = _insert_item(db, title="Vanishing", isbn="9780000000125")
        db.execute("COMMIT")
        library = {"items": [{"id": 1, "title": "Vanishing", "isbn": "9780000000125",
                              "media_type": "book"}]}
        path = _zip_for(tmp_path, library)

        def vanish(db):
            db.execute("DELETE FROM items WHERE id = ?", (existing_id,))
            db.execute("COMMIT")

        _plan, report = _plan_and_apply(db, path, mode="skip", mutate=vanish)

        # Planned "skip", but the row it would have skipped is gone. Creating
        # it now would exceed what the user reviewed.
        assert report["drifted"] == 1
        assert report["imported"] == 0
        assert report["skipped"] == 0
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 0

    def test_drift_is_not_counted_as_deselection(self, db, tmp_path):
        library = {"items": [{"id": 1, "title": "Raced", "isbn": "9780000000125",
                              "media_type": "book"}]}
        path = _zip_for(tmp_path, library)

        def race(db):
            _insert_item(db, title="Raced", isbn="9780000000125")
            db.execute("COMMIT")

        _plan, report = _plan_and_apply(db, path, mode="skip", mutate=race)
        assert report["drifted"] == 1
        assert all(v == 0 for v in report["deselected"].values())

    def test_duplicate_dedupe_keys_survive_plan_and_apply(self, db, tmp_path):
        """The a92b8e7 invariant through the split: an archive holding two
        rows under one dedupe key restores as two rows, and neither is
        mistaken for drift when the first insert lands."""
        _insert_item(db, title="Automate the Boring Stuff", authors="Al Sweigart",
                     isbn=None, media_type="ebook")
        _insert_item(db, title="automate the boring stuff", authors="al sweigart",
                     isbn=None, media_type="ebook")
        db.execute("COMMIT")
        path = build_archive(db)
        _wipe_library(db)

        with read_archive(path) as reader:
            plan = plan_archive(db, reader, mode="skip")
        with read_archive(path) as reader:
            report = apply_plan(db, reader, plan)
        db.execute("COMMIT")

        assert plan["summary"]["create"] == 2
        assert report["imported"] == 2, report
        assert report["drifted"] == 0, report
        assert db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 2

    def test_full_library_round_trips_through_plan_and_apply(self, db, tmp_path):
        _seed_full_library(db)
        original_path = build_archive(db)
        with zipfile.ZipFile(original_path) as zf:
            original_library = json.loads(zf.read("library.json"))
            original_covers = {n: zf.read(n) for n in zf.namelist() if n.startswith("covers/")}

        _wipe_library(db)

        with read_archive(original_path) as reader:
            plan = plan_archive(db, reader, mode="skip")
        with read_archive(original_path) as reader:
            report = apply_plan(db, reader, plan)
        db.execute("COMMIT")

        assert report["imported"] == len(original_library["items"])
        assert report["errors"] == []
        assert report["covers_installed"] == len(original_covers)
        assert report["drifted"] == 0

        reimport_path = build_archive(db)
        with zipfile.ZipFile(reimport_path) as zf:
            new_library = json.loads(zf.read("library.json"))
        assert _normalize_library(original_library) == _normalize_library(new_library)


# ---------------------------------------------------------------------------
# T4 — /plan and /apply endpoints; legacy endpoint recomposed
# ---------------------------------------------------------------------------

def _staging_dir():
    """DATA_DIR / import_staging, resolved at call time — same trap the
    module docstring in app/services/import_staging.py documents."""
    return config.DATA_DIR / "import_staging"


def _staged_files():
    d = _staging_dir()
    if not d.exists():
        return []
    return sorted(p.name for p in d.iterdir() if p.is_file())


class TestPlanApplyEndpointAuth:
    def test_editor_forbidden_on_plan(self, editor_client):
        resp = editor_client.post(
            "/api/import/archive/plan",
            files={"file": ("a.zip", io.BytesIO(b"not a zip"), "application/zip")},
            data={"mode": "skip"},
        )
        assert resp.status_code == 403

    def test_viewer_forbidden_on_plan(self, viewer_client):
        resp = viewer_client.post(
            "/api/import/archive/plan",
            files={"file": ("a.zip", io.BytesIO(b"not a zip"), "application/zip")},
            data={"mode": "skip"},
        )
        assert resp.status_code == 403

    def test_editor_forbidden_on_apply(self, editor_client):
        resp = editor_client.post(
            "/api/import/archive/apply",
            data={"upload_id": "whatever", "mode": "skip"},
        )
        assert resp.status_code == 403

    def test_viewer_forbidden_on_apply(self, viewer_client):
        resp = viewer_client.post(
            "/api/import/archive/apply",
            data={"upload_id": "whatever", "mode": "skip"},
        )
        assert resp.status_code == 403


class TestPlanEndpoint:
    def test_plan_writes_nothing_but_stages_zip_and_plan(self, admin_client, db):
        _seed_full_library(db)
        export_resp = admin_client.get("/api/export/archive")
        before = _library_snapshot(db)

        resp = admin_client.post(
            "/api/import/archive/plan",
            files={"file": ("a.zip", io.BytesIO(export_resp.content), "application/zip")},
            data={"mode": "skip"},
        )
        assert resp.status_code == 200
        body = resp.json()
        upload_id = body["upload_id"]
        assert isinstance(upload_id, str) and upload_id
        assert body["plan"]["summary"]["items_total"] == 1

        # Purity holds through the endpoint too — the plan call is a read.
        assert _library_snapshot(db) == before

        assert _staged_files() == sorted([f"{upload_id}.zip", f"{upload_id}.plan.json"])

    def test_invalid_upload_stages_nothing_and_refuses(self, admin_client):
        resp = admin_client.post(
            "/api/import/archive/plan",
            files={"file": ("a.zip", io.BytesIO(b"this is definitely not a zip file"), "application/zip")},
            data={"mode": "skip"},
        )
        assert resp.status_code != 500
        body = resp.json()
        assert "error" in body
        assert "not a zip" in body["error"]
        # The refusal shape is the extended one, zeroed.
        assert body["covers_replaced"] == 0
        assert body["drifted"] == 0
        assert body["deselected"] == {"creates": 0, "updates": 0, "covers": 0,
                                      "reading_log": 0, "checkouts": 0,
                                      "valuation_history": 0}
        assert _staged_files() == []

    def test_no_file_uploaded_stages_nothing(self, admin_client):
        resp = admin_client.post("/api/import/archive/plan", data={"mode": "skip"})
        assert resp.status_code != 500
        assert "error" in resp.json()
        assert _staged_files() == []

    def test_second_plan_evicts_the_first_staged_upload(self, admin_client, db):
        _seed_full_library(db)
        export_resp = admin_client.get("/api/export/archive")

        resp1 = admin_client.post(
            "/api/import/archive/plan",
            files={"file": ("a.zip", io.BytesIO(export_resp.content), "application/zip")},
            data={"mode": "skip"},
        )
        upload_id_1 = resp1.json()["upload_id"]

        resp2 = admin_client.post(
            "/api/import/archive/plan",
            files={"file": ("a.zip", io.BytesIO(export_resp.content), "application/zip")},
            data={"mode": "skip"},
        )
        upload_id_2 = resp2.json()["upload_id"]
        assert upload_id_1 != upload_id_2
        assert _staged_files() == sorted([f"{upload_id_2}.zip", f"{upload_id_2}.plan.json"])

        # The first upload_id no longer applies — its files are gone.
        apply_resp = admin_client.post(
            "/api/import/archive/apply",
            data={"upload_id": upload_id_1, "mode": "skip"},
        )
        assert apply_resp.json()["error"] == "Preview expired — upload the archive again."


class TestUnreadableJsonInAnArchive:
    """Python's parser raises RecursionError for deep nesting and a plain
    ValueError for a number of more than 4,300 digits."""

    @pytest.fixture(params=["nested", "long-number"])
    def unreadable(self, request):
        return {"nested": "[" * 100_000, "long-number": '{"n": ' + "9" * 5000 + "}"}[request.param]

    @pytest.fixture(params=["manifest.json", "library.json"])
    def member(self, request):
        return request.param

    @staticmethod
    def _with(zip_bytes, member, text):
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as src, zipfile.ZipFile(out, "w") as dst:
            for name in src.namelist():
                dst.writestr(name, text if name == member else src.read(name))
        return out.getvalue()

    @pytest.mark.parametrize("path", ["/api/import/archive", "/api/import/archive/plan"])
    def test_an_upload_is_refused(self, admin_client, db, path, member, unreadable):
        _seed_full_library(db)
        good = admin_client.get("/api/export/archive").content
        before = _library_snapshot(db)

        resp = admin_client.post(
            path, files={"file": ("a.zip", io.BytesIO(self._with(good, member, unreadable)),
                                  "application/zip")}, data={"mode": "update"})

        assert resp.json()["error"] == f"{member} inside the archive is not valid JSON."
        assert _library_snapshot(db) == before
        assert _staged_files() == []

    def test_apply_refuses_it_too(self, admin_client, db, member, unreadable):
        _seed_full_library(db)
        good = admin_client.get("/api/export/archive").content
        before = _library_snapshot(db)
        upload_id = TestApplyEndpoint()._plan_via_endpoint(admin_client, good, mode="update")
        (_staging_dir() / f"{upload_id}.zip").write_bytes(self._with(good, member, unreadable))

        resp = admin_client.post("/api/import/archive/apply",
                                 data={"upload_id": upload_id, "mode": "update"})

        assert resp.json()["error"] == f"{member} inside the archive is not valid JSON."
        assert _library_snapshot(db) == before


class TestApplyEndpoint:
    def _plan_via_endpoint(self, admin_client, zip_bytes, mode="skip"):
        resp = admin_client.post(
            "/api/import/archive/plan",
            files={"file": ("a.zip", io.BytesIO(zip_bytes), "application/zip")},
            data={"mode": mode},
        )
        assert resp.status_code == 200
        return resp.json()["upload_id"]

    def test_apply_honors_selection_reading_log_deselected(self, admin_client, db):
        _seed_full_library(db)
        export_resp = admin_client.get("/api/export/archive")
        _wipe_library(db)

        upload_id = self._plan_via_endpoint(admin_client, export_resp.content)

        apply_resp = admin_client.post(
            "/api/import/archive/apply",
            data={"upload_id": upload_id, "mode": "skip", "reading_log": "false"},
        )
        assert apply_resp.status_code == 200
        report = apply_resp.json()
        assert report["imported"] == 1
        assert report["deselected"]["reading_log"] == 1

        with get_db() as check_db:
            assert check_db.execute("SELECT COUNT(*) c FROM items").fetchone()["c"] == 1
            assert check_db.execute("SELECT COUNT(*) c FROM user_reads").fetchone()["c"] == 0

        # The staged pair is consumed on a successful apply too.
        assert _staged_files() == []

    def test_unknown_upload_id_refuses_and_applies_nothing(self, admin_client, db):
        before = _library_snapshot(db)
        resp = admin_client.post(
            "/api/import/archive/apply",
            data={"upload_id": "does-not-exist-at-all", "mode": "skip"},
        )
        assert resp.json()["error"] == "Preview expired — upload the archive again."
        assert _library_snapshot(db) == before

    def test_malformed_upload_id_refuses(self, admin_client):
        resp = admin_client.post(
            "/api/import/archive/apply",
            data={"upload_id": "../../etc/passwd", "mode": "skip"},
        )
        assert resp.json()["error"] == "Preview expired — upload the archive again."

    def test_missing_upload_id_refuses(self, admin_client):
        resp = admin_client.post("/api/import/archive/apply", data={"mode": "skip"})
        assert resp.json()["error"] == "Preview expired — upload the archive again."

    def test_expired_upload_id_refuses(self, admin_client, db):
        _seed_full_library(db)
        export_resp = admin_client.get("/api/export/archive")
        upload_id = self._plan_via_endpoint(admin_client, export_resp.content)

        old_time = time.time() - (31 * 60)  # past the 30-minute TTL
        for f in _staging_dir().iterdir():
            os.utime(f, (old_time, old_time))

        resp = admin_client.post(
            "/api/import/archive/apply",
            data={"upload_id": upload_id, "mode": "skip"},
        )
        assert resp.json()["error"] == "Preview expired — upload the archive again."

    def test_apply_consumes_staged_files_even_when_it_errors(self, admin_client, db, monkeypatch):
        import app.routers.archive as archive_router

        _seed_full_library(db)
        export_resp = admin_client.get("/api/export/archive")
        upload_id = self._plan_via_endpoint(admin_client, export_resp.content)

        def _boom(*a, **k):
            raise ArchiveError("synthetic apply failure")

        monkeypatch.setattr(archive_router, "apply_plan", _boom)

        resp = admin_client.post(
            "/api/import/archive/apply",
            data={"upload_id": upload_id, "mode": "skip"},
        )
        assert resp.json()["error"] == "synthetic apply failure"
        assert _staged_files() == []

    def test_stale_mode_disagreeing_with_plan_is_refused(self, admin_client, db):
        _seed_full_library(db)
        export_resp = admin_client.get("/api/export/archive")
        # Plan under "skip"...
        upload_id = self._plan_via_endpoint(admin_client, export_resp.content, mode="skip")

        # ...then submit apply claiming "update" — a stale/tampered form.
        resp = admin_client.post(
            "/api/import/archive/apply",
            data={"upload_id": upload_id, "mode": "update"},
        )
        body = resp.json()
        assert "error" in body
        assert body["imported"] == 0 and body["updated"] == 0
        # Nothing was consumed — the same upload_id still works once the
        # form's mode is corrected.
        assert _staged_files() == sorted([f"{upload_id}.zip", f"{upload_id}.plan.json"])

        retry = admin_client.post(
            "/api/import/archive/apply",
            data={"upload_id": upload_id, "mode": "skip"},
        )
        assert retry.status_code == 200
        assert "error" not in retry.json()


_EXPIRED = "Preview expired — upload the archive again."


def _archive_holding(title, isbn):
    """A real archive of exactly one item, built in a fresh scratch library
    (id 3 or above) that no test user belongs to, so libraries 1 and 2
    start empty."""
    from app import household
    with household.household_scope(None), get_db() as db:
        scratch = db.execute(
            "INSERT INTO households (id, name) "
            "SELECT MAX(MAX(id) + 1, 3), 'Scratch' FROM households RETURNING id"
        ).fetchone()[0]
    with household.household_scope(scratch), get_db() as db:
        _insert_item(db, title=title, isbn=isbn, household_id=scratch)
        path = build_archive(db)
    try:
        return path.read_bytes()
    finally:
        path.unlink(missing_ok=True)


def _titles_in(household_id):
    from app import household
    with household.household_scope(household_id), get_db() as db:
        return sorted(r[0] for r in db.execute("SELECT title FROM items_live"))


def _second_client():
    """Another signed-out TestClient on the same app, CSRF pre-seeded as the
    `client` fixture's (whose env it relies on)."""
    from fastapi.testclient import TestClient
    from app.main import app
    from tests.conftest import _TEST_CSRF_TOKEN
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("csrf_token", _TEST_CSRF_TOKEN)
    c.headers.update({"X-CSRF-Token": _TEST_CSRF_TOKEN})
    return c


def _preview(c, zip_bytes):
    resp = c.post(
        "/api/import/archive/plan",
        files={"file": ("a.zip", io.BytesIO(zip_bytes), "application/zip")},
        data={"mode": "skip"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["upload_id"]


def _switch(c, household_id):
    resp = c.post(f"/api/libraries/{household_id}/switch", follow_redirects=False)
    assert resp.status_code == 303


class TestPreviewBoundToLibraryAndUser:
    """A staged preview applies only in the library it was made in, by the
    person who made it (design § Preview staging bound to library and
    user). Any other pair is told the preview expired, before anything is
    written or consumed."""

    def test_a_switch_between_preview_and_apply_is_refused_as_expired(self, client, admin_user):
        from tests.test_library_switch import _second_library
        _second_library((admin_user, "owner"))
        signed_in(client, admin_user)
        archive = _archive_holding("Bound Book", "9780441013593")

        upload_id = _preview(client, archive)
        pair = sorted([f"{upload_id}.zip", f"{upload_id}.plan.json"])

        _switch(client, 2)
        refused = client.post("/api/import/archive/apply",
                              data={"upload_id": upload_id, "mode": "skip"}).json()
        assert refused["error"] == _EXPIRED
        assert _titles_in(2) == []
        assert _staged_files() == pair

        _switch(client, 1)
        applied = client.post("/api/import/archive/apply",
                              data={"upload_id": upload_id, "mode": "skip"}).json()
        assert "error" not in applied
        assert applied["imported"] > 0
        assert _titles_in(1) == ["Bound Book"]
        assert _staged_files() == []

    def test_another_owner_of_the_library_is_refused_as_expired(self, client, admin_user):
        signed_in(client, admin_user)
        upload_id = _preview(client, _archive_holding("Mine", "9780441013593"))
        pair = sorted([f"{upload_id}.zip", f"{upload_id}.plan.json"])

        other = _create_user("owner2", "password123", "Owner Two", "admin")
        with get_db() as db:
            _add_member(db, other["id"], role="owner")
        c2 = signed_in(_second_client(), other)

        refused = c2.post("/api/import/archive/apply",
                          data={"upload_id": upload_id, "mode": "skip"}).json()
        assert refused["error"] == _EXPIRED
        assert _titles_in(1) == []
        assert _staged_files() == pair

    def test_two_libraries_preview_and_apply_at_once(self, client, admin_user):
        from tests.test_library_switch import _second_library
        bee = _create_user("bee", "password123", "Bee", "viewer")
        _second_library((bee, "owner"))
        signed_in(client, admin_user)
        c2 = signed_in(_second_client(), bee)
        _switch(c2, 2)

        id_a = _preview(client, _archive_holding("Alpha", "9780441013593"))
        id_b = _preview(c2, _archive_holding("Beta", "9780316769488"))

        report_a = client.post("/api/import/archive/apply",
                               data={"upload_id": id_a, "mode": "skip"}).json()
        report_b = c2.post("/api/import/archive/apply",
                           data={"upload_id": id_b, "mode": "skip"}).json()
        assert "error" not in report_a and "error" not in report_b
        assert _titles_in(1) == ["Alpha"]
        assert _titles_in(2) == ["Beta"]
        assert _staged_files() == []


class TestLegacyEndpointReplaceCovers:
    """0.7.0 behavior change rides the legacy one-shot endpoint too: covers
    on matched items are preserved by default, replaced only with the new
    opt-in — matches TestMergeUpdateModeNonEmptyLibrary's service-level
    coverage, exercised here through the router."""

    def _seed_matched_item_with_cover(self, db, tmp_path):
        existing_id = _insert_item(db, title="Dune", isbn="9780441013593")
        config.COVERS_DIR.mkdir(parents=True, exist_ok=True)
        old_bytes = b"\xff\xd8\xff\xe0" + b"OLD" * 100
        (config.COVERS_DIR / f"{existing_id}.jpg").write_bytes(old_bytes)
        db.execute("UPDATE items SET cover_path = ? WHERE id = ?",
                   (f"covers/{existing_id}.jpg", existing_id))
        db.execute("COMMIT")

        new_bytes = b"\xff\xd8\xff\xe0" + b"NEW" * 100
        library = {"items": [{"id": 1, "title": "Dune", "isbn": "9780441013593",
                              "media_type": "book", "cover": "covers/1.jpg"}]}
        p = _write_zip(tmp_path / "a.zip", [("covers/1.jpg", new_bytes)],
                       library=json.dumps(library))
        return existing_id, old_bytes, new_bytes, p

    def test_existing_cover_kept_by_default(self, admin_client, db, tmp_path):
        existing_id, old_bytes, _new, p = self._seed_matched_item_with_cover(db, tmp_path)

        resp = admin_client.post(
            "/api/import/archive",
            files={"file": ("a.zip", io.BytesIO(p.read_bytes()), "application/zip")},
            data={"mode": "update"},
        )
        assert resp.status_code == 200
        report = resp.json()
        assert report["updated"] == 1
        assert report["covers_installed"] == 0

        with get_db() as check_db:
            row = check_db.execute(
                "SELECT cover_path FROM items WHERE id = ?", (existing_id,)
            ).fetchone()
            assert row["cover_path"] == f"covers/{existing_id}.jpg"
        assert (config.COVERS_DIR / f"{existing_id}.jpg").read_bytes() == old_bytes

    def test_existing_cover_replaced_when_opted_in(self, admin_client, db, tmp_path):
        existing_id, _old, new_bytes, p = self._seed_matched_item_with_cover(db, tmp_path)

        resp = admin_client.post(
            "/api/import/archive",
            files={"file": ("a.zip", io.BytesIO(p.read_bytes()), "application/zip")},
            data={"mode": "update", "replace_covers": "true"},
        )
        assert resp.status_code == 200
        report = resp.json()
        assert report["updated"] == 1
        assert report["covers_installed"] == 1
        assert (config.COVERS_DIR / f"{existing_id}.jpg").read_bytes() == new_bytes



class TestPlanAndApplyAgreeOnABadIsbn:
    def test_bad_isbn_row_matching_an_isbnless_row_plans_and_applies_as_update(self, db, tmp_path):
        """plan_archive and apply_plan pre-clean the ISBN the same way, so a
        row whose ISBN fails the check digit dedupes by title in *both*
        stages — otherwise plan says `create`, apply says `update`, and the
        row lands in `drifted` instead of being applied."""
        existing_id = _insert_item(db, title="Dune", authors="Frank Herbert", isbn=None)
        db.execute("COMMIT")
        library = {"items": [{"id": 1, "title": "Dune", "authors": "Frank Herbert",
                              "isbn": "B00EXAMPLE", "media_type": "book",
                              "publisher": "Ace"}]}
        plan, report = _plan_and_apply(db, _zip_for(tmp_path, library), mode="update")
        assert plan["items"][0]["verdict"] == "update"
        assert report["drifted"] == 0
        assert report["updated"] == 1
        row = db.execute("SELECT isbn, publisher FROM items WHERE id = ?", (existing_id,)).fetchone()
        assert row["isbn"] is None
        assert row["publisher"] == "Ace"
        assert any("B00EXAMPLE" in e for e in report["errors"])


class TestARefusedIsbnMatchesItsOwnItem:
    """An item can hold ISBN text the validator refuses. Its archive record
    matches it by title and that text; a match by the text alone, or by the
    title beside different text, is no match."""

    BAD, OTHER_BAD = "9780441013590", "9780441013591"

    def _record(self, **fields):
        return {"title": "Dune", "authors": "Frank Herbert", "media_type": "book", **fields}

    def _seed(self, db, **fields):
        item = _insert_item(db, **{**self._record(isbn=None), **fields})
        db.execute("COMMIT")
        return item

    def _run(self, db, tmp_path, *records, mode="update"):
        library = {"items": [{"id": n, **r} for n, r in enumerate(records, 1)]}
        plan, report = _plan_and_apply(db, _zip_for(tmp_path, library), mode=mode)
        assert report["drifted"] == 0, report
        return [(r["verdict"], r["basis"]) for r in plan["items"]], report

    @staticmethod
    def _column(db, column):
        return [r[0] for r in db.execute(f"SELECT {column} FROM items ORDER BY id")]

    @pytest.mark.parametrize("stored", [BAD, f" {BAD} "], ids=["plain", "padded"])
    @pytest.mark.parametrize("mode", ["skip", "update"])
    def test_the_librarys_own_archive_creates_and_loses_nothing(self, db, mode, stored):
        self._seed(db, isbn=stored, isbn10="0441013590")
        plan, report = _plan_and_apply(db, build_archive(db), mode=mode)
        assert [(r["verdict"], r["basis"]) for r in plan["items"]] == [(mode, "title_authors")]
        assert plan["summary"]["create"] == 0
        assert (report["imported"], report["drifted"], report["errors"]) == (0, 0, [])
        assert report["updated" if mode == "update" else "skipped"] == 1
        assert [tuple(r) for r in db.execute("SELECT isbn, isbn10 FROM items")] == [
            (stored, "0441013590")]

    def test_an_empty_library_gets_the_book_and_a_report(self, db):
        self._seed(db, isbn=self.BAD)
        path = build_archive(db)
        _wipe_library(db)
        plan, report = _plan_and_apply(db, path)
        assert plan["summary"]["create"] == report["imported"] == 1
        assert self._column(db, "isbn") == [None]
        assert len(report["errors"]) == 1 and self.BAD in report["errors"][0]

    @pytest.mark.parametrize("refused_first", [True, False])
    def test_twins_each_match_themselves(self, db, tmp_path, refused_first):
        texts = [self.BAD, None] if refused_first else [None, self.BAD]
        for text in texts:
            self._seed(db, isbn=text, publisher="Old")
        # The refused record comes first, so a wrong match cannot be put right
        # by the record after it.
        verdicts, report = self._run(
            db, tmp_path,
            self._record(isbn=self.BAD, publisher="Refused"),
            self._record(isbn=None, publisher="None"))
        assert verdicts == [("update", "title_authors")] * 2
        assert report["updated"] == 2 and report["errors"] == [], report
        assert self._column(db, "isbn") == texts
        assert self._column(db, "publisher") == ["Refused" if t else "None" for t in texts]

    def test_other_refused_text_on_the_same_title_is_another_book(self, db, tmp_path):
        self._seed(db, isbn=self.BAD)
        verdicts, report = self._run(db, tmp_path, self._record(isbn=self.OTHER_BAD))
        assert verdicts == [("create", None)] and report["imported"] == 1

    @pytest.mark.parametrize("field", [{"title": "Dune Messiah"}, {"authors": "Someone Else"},
                                       {"media_type": "audiobook"}],
                             ids=["title", "authors", "media-type"])
    def test_the_text_alone_is_no_match(self, db, tmp_path, field):
        self._seed(db, isbn=self.BAD)
        verdicts, _report = self._run(db, tmp_path, self._record(isbn=self.BAD, **field))
        assert verdicts == [("create", None)]

    def test_a_barcode_match_that_holds_the_text_loses_nothing(self, db, tmp_path):
        self._seed(db, isbn=self.BAD, title="Renamed", upc="0012569803121")
        verdicts, report = self._run(
            db, tmp_path, self._record(isbn=self.BAD, upc="0012569803121"))
        assert verdicts == [("update", "upc")]
        assert report["errors"] == [] and self._column(db, "isbn") == [self.BAD]

    def test_a_barcode_match_that_holds_other_text_is_reported(self, db, tmp_path):
        self._seed(db, isbn=self.OTHER_BAD, upc="0012569803121")
        _verdicts, report = self._run(
            db, tmp_path, self._record(isbn=self.BAD, upc="0012569803121"))
        assert len(report["errors"]) == 1 and self.BAD in report["errors"][0]
        assert self._column(db, "isbn") == [self.OTHER_BAD]

    def test_two_records_with_two_refused_texts_make_two_books(self, db, tmp_path):
        _verdicts, report = self._run(
            db, tmp_path, self._record(isbn=self.BAD), self._record(isbn=self.OTHER_BAD))
        assert report["imported"] == 2 and len(report["errors"]) == 2
        assert self._column(db, "isbn") == [None, None]


class TestArchiveAsin:
    """The ASIN is an edition identifier: exported, pre-cleaned in both
    stages (G72), absent in archives that predate it (G87)."""

    @staticmethod
    def _import(db, path):
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")
        return report

    def test_round_trip_preserves_asin(self, db):
        _insert_item(db, title="Project Hail Mary", media_type="audiobook",
                     authors="Andy Weir", asin="B08G9PRS1K")
        db.execute("COMMIT")
        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            exported = json.loads(zf.read("library.json"))
        assert exported["items"][0]["asin"] == "B08G9PRS1K"

        _wipe_library(db)
        report = self._import(db, path)
        assert report["errors"] == []
        row = db.execute("SELECT asin FROM items WHERE title = ?",
                         ("Project Hail Mary",)).fetchone()
        assert row["asin"] == "B08G9PRS1K"

    def test_archive_without_asin_key_imports_with_null(self, db, tmp_path):
        library = json.dumps({"items": [{"id": 1, "title": "Old Export",
                                         "media_type": "audiobook"}]})
        path = _write_zip(tmp_path / "old.zip", [], manifest=_MANIFEST,
                          library=library)
        report = self._import(db, path)
        assert report["errors"] == []
        assert report["imported"] == 1
        row = db.execute("SELECT asin FROM items WHERE title = 'Old Export'").fetchone()
        assert row["asin"] is None

    def test_an_archive_without_visibility_imports_every_item_as_household(
            self, db, tmp_path):
        """A v1/v2 archive carries no `visibility` key, and an absent key is
        not a claim that the item is private (G87). Format 3 carries it;
        its pins are in tests/test_archive_fidelity.py."""
        library = json.dumps({"items": [{"id": 1, "title": "Pre-1b Export", "media_type": "book"}]})
        path = _write_zip(tmp_path / "pre1b.zip", [], manifest=_MANIFEST, library=library)
        assert self._import(db, path)["errors"] == []
        row = db.execute("SELECT visibility FROM items WHERE title = 'Pre-1b Export'").fetchone()
        assert row["visibility"] == "household"

    def test_absent_key_does_not_erase_an_existing_asin_on_update(self, db, tmp_path):
        item_id = _insert_item(db, title="Kept", media_type="audiobook",
                               authors="A", isbn=None, asin="B08G9PRS1K")
        db.execute("COMMIT")
        library = {"items": [{"id": 1, "title": "Kept", "authors": "A",
                              "media_type": "audiobook", "publisher": "P"}]}
        _plan, report = _plan_and_apply(db, _zip_for(tmp_path, library), mode="update")
        assert report["updated"] == 1
        row = db.execute("SELECT asin FROM items WHERE id = ?", (item_id,)).fetchone()
        assert row["asin"] == "B08G9PRS1K"

    def test_junk_asin_is_dropped_and_reported_once(self, db, tmp_path):
        library = json.dumps({"items": [{"id": 1, "title": "Junky",
                                         "media_type": "audiobook",
                                         "asin": "junk"}]})
        path = _write_zip(tmp_path / "junk.zip", [], library=library)
        report = self._import(db, path)
        assert report["imported"] == 1
        assert len(report["errors"]) == 1
        assert "'junk'" in report["errors"][0] and "ASIN" in report["errors"][0]
        row = db.execute("SELECT asin FROM items WHERE title = 'Junky'").fetchone()
        assert row["asin"] is None

    def test_bad_asin_plans_and_applies_the_same_verdict(self, db, tmp_path):
        existing_id = _insert_item(db, title="Dune", authors="Frank Herbert",
                                   isbn=None, media_type="audiobook")
        db.execute("COMMIT")
        library = {"items": [{"id": 1, "title": "Dune", "authors": "Frank Herbert",
                              "media_type": "audiobook", "asin": "junk",
                              "publisher": "Macmillan"}]}
        plan, report = _plan_and_apply(db, _zip_for(tmp_path, library), mode="update")
        assert plan["items"][0]["verdict"] == "update"
        assert report["drifted"] == 0
        assert report["updated"] == 1
        row = db.execute("SELECT asin, publisher FROM items WHERE id = ?",
                         (existing_id,)).fetchone()
        assert row["asin"] is None
        assert row["publisher"] == "Macmillan"
        assert any("'junk'" in e for e in report["errors"])

    def test_good_asin_is_upper_cased_on_import(self, db, tmp_path):
        library = {"items": [{"id": 1, "title": "Lower", "media_type": "audiobook",
                              "asin": " b08g9prs1k "}]}
        _plan, report = _plan_and_apply(db, _zip_for(tmp_path, library))
        assert report["errors"] == []
        row = db.execute("SELECT asin FROM items WHERE title = 'Lower'").fetchone()
        assert row["asin"] == "B08G9PRS1K"


class TestArchiveCopiesImport:
    """The import half of issue #116. Four rules, plus the one that matters
    most for an untrusted input: a rejected item leaves nothing behind."""

    @staticmethod
    def _archive(tmp_path, items, name="copies.zip"):
        """Hand-build an archive rather than deleting keys from a fresh
        export — the no-`copies`-key case has to be built, not derived, or
        the test is only asserting that a deletion worked."""
        return _write_zip(
            tmp_path / name, [],
            library=json.dumps({"items": items}),
        )

    @staticmethod
    def _import(db, path, mode="skip"):
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode=mode)
        try:
            db.execute("COMMIT")
        except sqlite3.OperationalError as e:
            # "no transaction is active" is the *expected* state when every
            # item in the archive was rejected before its first write — which
            # is exactly what the rejection tests below assert. Anything else
            # is a real failure and still raises.
            if "no transaction is active" not in str(e):
                raise
        return report

    @staticmethod
    def _copies(db, title):
        return db.execute(
            "SELECT c.copy_number, c.is_primary, c.position_order, c.condition, "
            "c.acquisition_price, c.copy_barcode, l.name AS location "
            "FROM item_copies c JOIN items i ON i.id = c.item_id "
            "LEFT JOIN locations l ON l.id = c.location_id "
            "WHERE i.title = ? ORDER BY c.copy_number",
            (title,),
        ).fetchall()

    def test_a_round_trip_preserves_every_copy_and_its_detail(self, db):
        item_id = _insert_item(db, title="Foundation", isbn="9780553293357")
        office = _insert_location(db, name="Office")
        loft = _insert_location(db, name="Loft")
        item_copies.insert_copy(db, {
            "item_id": item_id, "copy_number": 1, "location_id": office,
            "is_primary": 1, "position_order": 3, "condition": "Good",
            "acquired_date": "2020-01-01", "acquisition_source": "Gift",
            "acquisition_price": 12.5, "provenance": "From Grandma",
            "notes": "First", "copy_barcode": "ASSET-001",
        })
        item_copies.insert_copy(db, {
            "item_id": item_id, "copy_number": 2, "location_id": loft,
            "is_primary": 0, "position_order": 1, "condition": "Fair",
            "acquisition_price": 4.0, "notes": "Second",
            "copy_barcode": "ASSET-002",
        })
        db.execute("COMMIT")
        path = build_archive(db)

        _wipe_library(db)
        report = self._import(db, path)

        assert report["errors"] == []
        rows = [dict(r) for r in self._copies(db, "Foundation")]
        assert [r["copy_number"] for r in rows] == [1, 2]
        assert [r["location"] for r in rows] == ["Office", "Loft"]
        assert [r["is_primary"] for r in rows] == [1, 0]
        assert [r["position_order"] for r in rows] == [3, 1]
        assert [r["condition"] for r in rows] == ["Good", "Fair"]
        assert [r["acquisition_price"] for r in rows] == [12.5, 4.0]
        assert [r["copy_barcode"] for r in rows] == ["ASSET-001", "ASSET-002"]

    def test_an_archive_with_no_copies_key_imports_as_one_primary_copy(
        self, db, tmp_path
    ):
        """Every archive taken before this ships. The branch must be reached
        by the key's absence, never by an empty list."""
        path = self._archive(tmp_path, [{
            "id": 1, "title": "Old Export", "media_type": "book",
            "owned": 1, "source": "manual", "location": "Shelf A",
        }])

        report = self._import(db, path)

        assert report["imported"] == 1
        assert report["errors"] == []
        rows = [dict(r) for r in self._copies(db, "Old Export")]
        assert len(rows) == 1
        assert rows[0]["copy_number"] == 1
        assert rows[0]["is_primary"] == 1
        assert rows[0]["location"] == "Shelf A"

    def test_a_matched_existing_item_keeps_its_own_copies(self, db, tmp_path):
        """G27's precedent: the archive already matches-and-skips dependent
        rows for existing items, because attaching them would duplicate on
        every repeat import. Copies are the same argument."""
        here = _insert_location(db, name="Here")
        item_id = _insert_item(db, title="Local", isbn="9780553293357",
                               location_id=here)
        item_copies.insert_copy(db, {
            "item_id": item_id, "copy_number": 1, "location_id": here,
            "is_primary": 1, "condition": "Mine",
        })
        db.execute("COMMIT")

        path = self._archive(tmp_path, [{
            "id": 1, "title": "Local", "isbn": "9780553293357",
            "media_type": "book", "owned": 1, "source": "manual",
            "location": "Elsewhere",
            "copies": [
                {"copy_number": 1, "location": "Elsewhere", "is_primary": 1,
                 "condition": "Theirs"},
                {"copy_number": 2, "location": "Elsewhere", "is_primary": 0},
            ],
        }])
        report = self._import(db, path, mode="update")

        assert report["updated"] == 1
        rows = [dict(r) for r in self._copies(db, "Local")]
        assert len(rows) == 1
        assert rows[0]["condition"] == "Mine"
        # The copy must not have MOVED either. The archive's own `location`
        # used to reach update_item_fields, which routes a location change
        # into sync_primary_location and dragged the local primary to the
        # archive's shelf — a silent relocation on every re-import (B1).
        assert rows[0]["location"] == "Here"
        seam = db.execute(
            "SELECT l.name AS location FROM items i "
            "LEFT JOIN locations l ON l.id = i.location_id WHERE i.id = ?",
            (item_id,),
        ).fetchone()
        assert seam["location"] == "Here"
        # And the archive's location is not created as a side effect.
        assert db.execute(
            "SELECT COUNT(*) AS n FROM locations WHERE name = 'Elsewhere'"
        ).fetchone()["n"] == 0

    def test_a_colliding_copy_barcode_is_imported_without_it_and_reported(
        self, db, tmp_path
    ):
        """`copy_barcode` is UNIQUE collection-wide. Losing the barcode is a
        far smaller loss than losing the copy."""
        here = _insert_location(db, name="Here")
        holder = _insert_item(db, title="Barcode Holder", isbn="9780441013593",
                              location_id=here)
        item_copies.insert_copy(db, {
            "item_id": holder, "copy_number": 1, "location_id": here,
            "is_primary": 1, "copy_barcode": "ASSET-001",
        })
        db.execute("COMMIT")

        path = self._archive(tmp_path, [{
            "id": 1, "title": "Newcomer", "media_type": "book", "owned": 1,
            "source": "manual", "location": "Shelf A",
            "copies": [{"copy_number": 1, "location": "Shelf A",
                        "is_primary": 1, "copy_barcode": "ASSET-001"}],
        }])
        report = self._import(db, path)

        assert report["imported"] == 1
        rows = [dict(r) for r in self._copies(db, "Newcomer")]
        assert len(rows) == 1
        assert rows[0]["copy_barcode"] is None
        assert len(report["errors"]) == 1
        assert "ASSET-001" in report["errors"][0]
        assert str(holder) in report["errors"][0]

    def test_two_primary_entries_import_without_raising(self, db, tmp_path):
        """`idx_item_copies_one_primary` is a partial unique index. An archive
        is untrusted input and must not be able to raise IntegrityError out of
        an import — the first entry in copy_number order wins."""
        path = self._archive(tmp_path, [{
            "id": 1, "title": "Two Primaries", "media_type": "book",
            "owned": 1, "source": "manual", "location": "Shelf A",
            "copies": [
                {"copy_number": 2, "location": "Shelf B", "is_primary": 1},
                {"copy_number": 1, "location": "Shelf A", "is_primary": 1},
            ],
        }])
        report = self._import(db, path)

        assert report["imported"] == 1
        assert report["errors"] == []
        rows = [dict(r) for r in self._copies(db, "Two Primaries")]
        assert [(r["copy_number"], r["is_primary"]) for r in rows] == [(1, 1), (2, 0)]

    def test_no_primary_entry_still_yields_exactly_one(self, db, tmp_path):
        path = self._archive(tmp_path, [{
            "id": 1, "title": "No Primary", "media_type": "book",
            "owned": 1, "source": "manual", "location": "Shelf A",
            "copies": [
                {"copy_number": 1, "location": "Shelf A", "is_primary": 0},
                {"copy_number": 2, "location": "Shelf B", "is_primary": 0},
            ],
        }])
        report = self._import(db, path)

        assert report["errors"] == []
        rows = [dict(r) for r in self._copies(db, "No Primary")]
        assert [(r["copy_number"], r["is_primary"]) for r in rows] == [(1, 1), (2, 0)]

    def test_a_valid_non_first_primary_is_preserved(self, db, tmp_path):
        """Exactly one primary is not a malformed array, so it must survive as
        given. Forcing it onto copy 1 moved the physical primary away from the
        shelf `items.location_id` still named, so the item page and the item
        seam disagreed the moment the import succeeded — the very reader
        disagreement #116 exists to remove (B2)."""
        path = self._archive(tmp_path, [{
            "id": 1, "title": "Second Is Primary", "media_type": "book",
            "owned": 1, "source": "manual", "location": "Shelf B",
            "copies": [
                {"copy_number": 1, "location": "Shelf A", "is_primary": 0,
                 "condition": "Spare"},
                {"copy_number": 2, "location": "Shelf B", "is_primary": 1,
                 "condition": "Reading"},
            ],
        }])

        report = self._import(db, path)

        assert report["imported"] == 1
        assert report["errors"] == []
        rows = [dict(r) for r in self._copies(db, "Second Is Primary")]
        assert [(r["copy_number"], r["is_primary"], r["location"]) for r in rows] == [
            (1, 0, "Shelf A"), (2, 1, "Shelf B"),
        ]
        assert [r["condition"] for r in rows] == ["Spare", "Reading"]
        seam = db.execute(
            "SELECT l.name AS location FROM items i "
            "LEFT JOIN locations l ON l.id = i.location_id "
            "WHERE i.title = 'Second Is Primary'"
        ).fetchone()
        assert seam["location"] == "Shelf B"

    def test_an_explicit_empty_copies_array_imports_no_copy(self, db, tmp_path):
        """A located item with zero copy rows is real — an upgraded database's
        wishlist item, the state G86 names — and the archive can say so. The
        empty array used to collapse onto the missing-key branch, so
        insert_item's placeholder primary survived and the round trip was not
        exact (B3). The item keeps its location; only the copy goes."""
        path = self._archive(tmp_path, [{
            "id": 1, "title": "Wanted", "media_type": "book",
            "owned": 0, "source": "manual", "location": "Wishlist Shelf",
            "copies": [],
        }])

        report = self._import(db, path)

        assert report["imported"] == 1
        assert report["errors"] == []
        assert self._copies(db, "Wanted") == []
        seam = db.execute(
            "SELECT l.name AS location FROM items i "
            "LEFT JOIN locations l ON l.id = i.location_id "
            "WHERE i.title = 'Wanted'"
        ).fetchone()
        assert seam["location"] == "Wishlist Shelf"

    @pytest.mark.parametrize("owned,copies,expected", [
        (0, None, []),
        (0, [], []),
        (1, None, [(1, 1, None, None)]),
        (1, [], []),
        (0, [{"copy_number": 3, "location": "Shelf A", "is_primary": 1,
              "position_order": 2, "copy_barcode": "ASSET-009"}],
         [(3, 1, 2, "ASSET-009")]),
    ], ids=["unowned-no-key", "unowned-empty", "owned-no-key", "owned-empty", "unowned-array"])
    def test_a_located_item_gets_the_copies_its_archive_implies(
        self, db, tmp_path, owned, copies, expected
    ):
        """No `copies` key means one copy for an owned item and none for an
        unowned one. A stated array is taken as it is, whoever owns the item."""
        item = {"id": 1, "title": "Located", "media_type": "book", "owned": owned,
                "source": "manual", "location": "Shelf A"}
        if copies is not None:
            item["copies"] = copies
        report = self._import(db, self._archive(tmp_path, [item]))

        assert (report["imported"], report["errors"]) == (1, [])
        rows = self._copies(db, "Located")
        assert [(r["copy_number"], r["is_primary"], r["position_order"], r["copy_barcode"])
                for r in rows] == expected
        assert all(r["location"] == "Shelf A" for r in rows)
        assert _seam_of(db, "Located") == (owned, "Shelf A")

    def test_a_located_zero_copy_item_survives_its_own_round_trip(self, db, tmp_path):
        """The export half of B3: what `_build_items` writes for a located
        item with no copies must import back to the same thing."""
        _insert_item(db, title="Round Trip Wishlist", owned=0, wishlisted=True,
                     location_id=_insert_location(db, name="Wishlist Shelf"))
        db.execute("DELETE FROM item_copies")
        db.execute("COMMIT")

        with zipfile.ZipFile(build_archive(db)) as zf:
            exported = json.loads(zf.read("library.json"))
        item = next(i for i in exported["items"] if i["title"] == "Round Trip Wishlist")
        assert item["copies"] == []

        db.execute("DELETE FROM items")
        db.execute("COMMIT")
        report = self._import(db, self._archive(tmp_path, [item], name="rt.zip"))

        assert report["imported"] == 1
        assert self._copies(db, "Round Trip Wishlist") == []

    @pytest.mark.parametrize("bad_copies, fragment", [
        ([{"copy_number": 1, "location": "Shelf A"},
          {"copy_number": 1, "location": "Shelf B"}], "two of its copies have the number 1"),
        ([{"copy_number": 1, "location": "Shelf A", "acquisition_price": -5}],
         "below zero"),
        # B4: every value that later reaches `.strip()` or a TEXT column. Each
        # of these used to pass validation, so the item, its primary copy and
        # its location were already committed when the resolver raised
        # AttributeError — a half-import reported as zero imported.
        ([{"copy_number": 1, "location": {}}], "location"),
        ([{"copy_number": 1, "location": "Shelf A", "copy_barcode": ["A"]}],
         "copy_barcode"),
        ([{"copy_number": 1, "location": "Shelf A", "condition": 7}],
         "condition"),
        ([{"copy_number": 1, "location": "Shelf A", "notes": {"a": 1}}],
         "notes"),
        ([{"copy_number": 1, "location": "Shelf A", "position_order": "third"}],
         "position_order"),
    ], ids=["duplicate-copy-number", "negative-price", "location-not-a-string",
            "barcode-not-a-string", "condition-not-a-string",
            "notes-not-a-string", "position-not-an-integer"])
    def test_a_rejected_item_leaves_nothing_behind(
        self, db, tmp_path, bad_copies, fragment
    ):
        """The whole reason validation runs before the first write.
        `apply_plan` catches a per-item exception into `errors` and returns
        normally, so `get_db()` commits everything written up to the raise.
        The item, its tags, its copies and the location it alone would have
        created must all be absent."""
        path = self._archive(tmp_path, [{
            "id": 1, "title": "Malformed", "media_type": "book", "owned": 1,
            "source": "manual", "location": "Only For This Item",
            "tags": ["only-for-this-item"],
            "copies": bad_copies,
        }], name=f"bad-{fragment.split()[0]}.zip")

        report = self._import(db, path)

        assert report["imported"] == 0
        assert len(report["errors"]) == 1
        assert fragment in report["errors"][0]

        assert db.execute(
            "SELECT COUNT(*) AS n FROM items WHERE title = 'Malformed'"
        ).fetchone()["n"] == 0
        assert db.execute("SELECT COUNT(*) AS n FROM item_copies").fetchone()["n"] == 0
        assert db.execute("SELECT COUNT(*) AS n FROM item_tags").fetchone()["n"] == 0
        assert db.execute(
            "SELECT COUNT(*) AS n FROM locations WHERE name = 'Only For This Item'"
        ).fetchone()["n"] == 0
        assert db.execute(
            "SELECT COUNT(*) AS n FROM tags WHERE name = 'only-for-this-item'"
        ).fetchone()["n"] == 0


def _one_item_archive(tmp_path, item, *, name="wl.zip"):
    """A minimal archive carrying exactly one item dict, verbatim.

    The item is written as given — no normalisation — so a test can put an
    absent key, a present null or an outright invalid value into the file and
    see what the importer makes of it.
    """
    library = json.dumps({"locations": [], "tags": [], "borrowers": [],
                          "series": [], "items": [item]})
    return _write_zip(tmp_path / name, [], library=library)


class TestWishlistMembershipRoundTrip:
    """`wishlisted` travels in the archive as its own boolean (#125)."""

    def test_a_wishlist_item_exports_true_and_imports_as_a_member(self, db):
        _insert_item(db, title="Wanted Book", isbn="9780000000019", owned=0, wishlisted=True)
        db.execute("COMMIT")

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            library = json.loads(zf.read("library.json"))
        assert library["items"][0]["wishlisted"] is True

        _wipe_library(db)
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")
        assert report["errors"] == []

        row = db.execute(
            "SELECT id, owned FROM items WHERE title = 'Wanted Book'"
        ).fetchone()
        assert row["owned"] == 0
        assert lists.is_member(db, lists.WISHLIST, row["id"])

    def test_an_owned_item_exports_false(self, db):
        _insert_item(db, title="Owned Book", isbn="9780000000033", owned=1)
        db.execute("COMMIT")
        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            library = json.loads(zf.read("library.json"))
        assert library["items"][0]["wishlisted"] is False

    def test_a_matched_item_is_overwritten_in_both_directions(self, db):
        """G27: an overwrite, not an undo — membership follows `owned`
        exactly as `owned` itself always overwrites."""
        owned_id = _insert_item(db, title="Flip Me", isbn="9780000000040", owned=1)
        db.execute("COMMIT")

        path = _one_item_archive(
            config.DATA_DIR,
            {"id": 1, "title": "Flip Me", "isbn": "9780000000040",
             "media_type": "book", "owned": 0, "wishlisted": True},
        )
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="update")
        db.execute("COMMIT")
        assert report["errors"] == []

        row = db.execute("SELECT owned FROM items WHERE id = ?", (owned_id,)).fetchone()
        assert row["owned"] == 0
        assert lists.is_member(db, lists.WISHLIST, owned_id)

        back = _one_item_archive(
            config.DATA_DIR,
            {"id": 1, "title": "Flip Me", "isbn": "9780000000040",
             "media_type": "book", "owned": 1, "wishlisted": False},
            name="back.zip",
        )
        with read_archive(back) as reader:
            report = merge_archive(db, reader, mode="update")
        db.execute("COMMIT")
        assert report["errors"] == []
        assert not lists.is_member(db, lists.WISHLIST, owned_id)


class TestWishlistedKeyPresence:
    """G87: an absent key and a present-but-invalid one are different answers.

    A missing `wishlisted` means "this archive predates the key — derive it
    from owned". A present one belongs to the boolean contract. Collapsing
    the two is the bug this file already shipped once, on `copies` (#116),
    and one test covering "absent or empty" would pass under that bug.
    """

    @pytest.mark.parametrize("owned,expect_member", [(0, True), (1, False)])
    def test_an_absent_key_is_derived_from_owned(self, db, owned, expect_member):
        path = _one_item_archive(
            config.DATA_DIR,
            {"id": 1, "title": "Legacy Row", "media_type": "book", "owned": owned},
            name=f"legacy-{owned}.zip",
        )
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")
        assert report["errors"] == []

        row = db.execute("SELECT id FROM items WHERE title = 'Legacy Row'").fetchone()
        assert lists.is_member(db, lists.WISHLIST, row["id"]) is expect_member

    @pytest.mark.parametrize("bad", [None, "false", "true", [], {}, 2, "yes"])
    def test_a_present_invalid_value_is_an_item_error(self, db, bad):
        """Each of these would be silently truth-coerced by `bool(...)`:
        `"false"` and `{}` to True, `[]` and `None` to False."""
        before = db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"]
        path = _one_item_archive(
            config.DATA_DIR,
            {"id": 1, "title": "Bad Wishlisted", "media_type": "book",
             "owned": 0, "wishlisted": bad},
            name=f"bad-{type(bad).__name__}-{bad!r}.zip".replace("/", "_"),
        )
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.commit()

        assert report["errors"], f"{bad!r} was accepted silently"
        assert db.execute(
            "SELECT COUNT(*) AS c FROM items"
        ).fetchone()["c"] == before


class TestArchiveRefusesTheContradiction:
    """G85: apply_plan catches per-item exceptions and carries on inside one
    transaction, so a refusal raised *after* a write would leave the record
    half-imported while the report said it failed. The funnel refuses before
    writing; this is the pin that fails if that ordering is ever undone.
    """

    def test_owned_and_wishlisted_leaves_nothing_behind(self, db):
        loc_before = db.execute("SELECT COUNT(*) AS c FROM locations").fetchone()["c"]
        path = _one_item_archive(
            config.DATA_DIR,
            {"id": 1, "title": "Contradiction", "media_type": "book",
             "owned": 1, "wishlisted": True,
             "location": "Nowhere Shelf", "tags": ["sci-fi"]},
            name="contradiction.zip",
        )
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.commit()

        assert report["errors"], "the contradiction was imported silently"
        assert db.execute(
            "SELECT COUNT(*) AS c FROM items WHERE title = 'Contradiction'"
        ).fetchone()["c"] == 0
        assert db.execute("SELECT COUNT(*) AS c FROM item_copies").fetchone()["c"] == 0
        assert db.execute("SELECT COUNT(*) AS c FROM list_items").fetchone()["c"] == 0
        assert db.execute("SELECT COUNT(*) AS c FROM item_tags").fetchone()["c"] == 0
        # The get-or-create caches run before the item write, so the location
        # may exist; what must not exist is a half-written *item*.
        assert db.execute(
            "SELECT COUNT(*) AS c FROM locations"
        ).fetchone()["c"] >= loc_before


class TestWishlistRoundTripFidelity:
    def test_round_trip_preserves_wishlist_membership(self, db):
        """Full-fidelity re-export comparison with a wishlist item present.

        `_seed_full_library`'s item is owned, so the existing round trip only
        ever compares `wishlisted: false`. Seeding the wishlist case into that
        shared helper would change the item count for seventeen call sites
        (one asserts `len(items) == 1`), so it gets its own seed here instead.
        """
        # isbn10 is seeded explicitly for the same reason _seed_full_library
        # does it: a raw seed leaves it NULL, while the importer derives the
        # canonical pair — an unrelated difference that would otherwise show
        # up in this comparison and read as a wishlist defect.
        _insert_item(db, title="Wanted Book", isbn="9780000000019",
                     isbn10="0000000019", owned=0, wishlisted=True)
        _insert_item(db, title="Owned Book", isbn="9780000000033",
                     isbn10="0000000035", owned=1)
        db.execute("COMMIT")

        original_path = build_archive(db)
        with zipfile.ZipFile(original_path) as zf:
            original_library = json.loads(zf.read("library.json"))
        by_title = {i["title"]: i for i in original_library["items"]}
        assert by_title["Wanted Book"]["wishlisted"] is True
        assert by_title["Owned Book"]["wishlisted"] is False

        _wipe_library(db)
        with read_archive(original_path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")
        assert report["errors"] == []

        reimport_path = build_archive(db)
        with zipfile.ZipFile(reimport_path) as zf:
            new_library = json.loads(zf.read("library.json"))
        assert _normalize_library(original_library) == _normalize_library(new_library)

        restored = db.execute(
            "SELECT id FROM items WHERE title = 'Wanted Book'"
        ).fetchone()
        assert lists.is_member(db, lists.WISHLIST, restored["id"])


def _rewrite_library(path, mutate):
    """Rewrite an archive's library.json through `mutate`, in place.

    The pattern `test_an_archive_predating_the_dismissal_column_still_imports`
    uses, factored out so the kids_book and scope tests can each hand-build
    the shape an older Shelf would have written.
    """
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        blobs = {n: zf.read(n) for n in names}
    library = json.loads(blobs["library.json"])
    mutate(library)
    blobs["library.json"] = json.dumps(library).encode()
    with zipfile.ZipFile(path, "w") as zf:
        for n in names:
            zf.writestr(n, blobs[n])
    return path


class TestTagScopeRoundTrip:
    def test_a_scoped_tag_survives_export_and_import(self, db):
        item_id = _insert_item(db, title="Scoped", isbn=None, media_type="book")
        db.execute("INSERT INTO tags (name, media_type) VALUES ('Cookbook', 'book')")
        tag_id = db.execute("SELECT id FROM tags WHERE name = 'Cookbook'").fetchone()["id"]
        db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item_id, tag_id))
        db.execute("COMMIT")
        path = build_archive(db)
        _wipe_library(db)

        with read_archive(path) as reader:
            merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")

        assert db.execute(
            "SELECT media_type FROM tags WHERE name = 'Cookbook'"
        ).fetchone()["media_type"] == "book"

    def test_an_existing_tags_scope_is_not_overwritten(self, db):
        """`_get_or_create_by_name` never touches an existing row's other
        columns, and the archive's scope must not be an exception."""
        item_id = _insert_item(db, title="Scoped", isbn=None, media_type="book")
        db.execute("INSERT INTO tags (name, media_type) VALUES ('Cookbook', 'book')")
        tag_id = db.execute("SELECT id FROM tags WHERE name = 'Cookbook'").fetchone()["id"]
        db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item_id, tag_id))
        db.execute("COMMIT")
        path = build_archive(db)

        # The local tag is global; the archive says `book`. Local wins.
        db.execute("UPDATE tags SET media_type = NULL WHERE id = ?", (tag_id,))
        db.execute("COMMIT")

        with read_archive(path) as reader:
            merge_archive(db, reader, mode="update")
        db.execute("COMMIT")

        assert db.execute(
            "SELECT media_type FROM tags WHERE name = 'Cookbook'"
        ).fetchone()["media_type"] is None

    def test_an_archive_without_the_scope_key_still_imports(self, db):
        """Every archive written before this release lacks it entirely."""
        item_id = _insert_item(db, title="Old Archive", isbn=None, media_type="book")
        db.execute("INSERT INTO tags (name) VALUES ('sci-fi')")
        tag_id = db.execute("SELECT id FROM tags WHERE name = 'sci-fi'").fetchone()["id"]
        db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item_id, tag_id))
        db.execute("COMMIT")
        path = build_archive(db)

        def strip_scope(library):
            for tag in library["tags"]:
                tag.pop("media_type", None)
            assert "media_type" not in library["tags"][0]

        _rewrite_library(path, strip_scope)
        _wipe_library(db)

        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")

        assert report["errors"] == []
        row = db.execute("SELECT media_type FROM tags WHERE name = 'sci-fi'").fetchone()
        assert row is not None and row["media_type"] is None

    def test_an_unknown_scope_value_imports_as_global(self, db):
        item_id = _insert_item(db, title="Odd Scope", isbn=None, media_type="book")
        db.execute("INSERT INTO tags (name) VALUES ('sci-fi')")
        tag_id = db.execute("SELECT id FROM tags WHERE name = 'sci-fi'").fetchone()["id"]
        db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item_id, tag_id))
        db.execute("COMMIT")
        path = build_archive(db)

        def bad_scope(library):
            for tag in library["tags"]:
                tag["media_type"] = "not_a_media_type"

        _rewrite_library(path, bad_scope)
        _wipe_library(db)

        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")

        assert report["errors"] == []
        assert db.execute(
            "SELECT media_type FROM tags WHERE name = 'sci-fi'"
        ).fetchone()["media_type"] is None


class TestTheRetiredKidsBookAliasInAnArchive:
    """An archive written by an older Shelf can still say `kids_book`."""

    def _aged(self, db, *, media_type="kids_book", tags=None, **kw):
        """Build an archive, then rewrite one item to the retired type."""
        _insert_item(db, title="The Kids Book", media_type="book", **kw)
        if tags:
            item_id = db.execute(
                "SELECT id FROM items WHERE title = 'The Kids Book'"
            ).fetchone()["id"]
            for name in tags:
                db.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (name,))
                tid = db.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()["id"]
                db.execute(
                    "INSERT OR IGNORE INTO item_tags (item_id, tag_id) VALUES (?, ?)",
                    (item_id, tid),
                )
        db.execute("COMMIT")
        path = build_archive(db)

        def age(library):
            for item in library["items"]:
                if item["title"] == "The Kids Book":
                    item["media_type"] = media_type

        _rewrite_library(path, age)
        return path

    def test_it_is_planned_and_applied_as_book_plus_kids(self, db):
        path = self._aged(db, isbn="9789000040018")
        _wipe_library(db)

        with read_archive(path) as reader:
            plan = plan_archive(db, reader, mode="skip")
            verdicts = {r["title"]: r["verdict"] for r in plan["items"]}
            assert verdicts["The Kids Book"] == "create"
            apply_plan(db, reader, plan)
        db.execute("COMMIT")

        row = db.execute(
            "SELECT id, media_type FROM items WHERE title = 'The Kids Book'"
        ).fetchone()
        assert row["media_type"] == "book"
        names = {
            r["name"] for r in db.execute(
                "SELECT t.name FROM tags t JOIN item_tags it ON it.tag_id = t.id "
                "WHERE it.item_id = ?", (row["id"],)
            )
        }
        assert "Kids" in names

    def test_an_item_already_tagged_kids_gets_one_association(self, db):
        """The create path inserts associations; two spellings of one tag
        would collide on the primary key and leave a half-written record."""
        path = self._aged(db, isbn="9789000040025", tags=["kids"])
        _wipe_library(db)

        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")

        assert report["errors"] == []
        item_id = db.execute(
            "SELECT id FROM items WHERE title = 'The Kids Book'"
        ).fetchone()["id"]
        assert db.execute(
            "SELECT COUNT(*) AS c FROM item_tags WHERE item_id = ?", (item_id,)
        ).fetchone()["c"] == 1

    def _twin_archive(self, db, *, isbn=None, upc=None):
        """An archive holding `kids_book` X *and* `book` X — the shape an
        older Shelf could legitimately have written."""
        _insert_item(db, title="The Book", isbn=isbn, upc=upc, media_type="book")
        _insert_item(db, title="The Kids Book", isbn=None, upc=None, media_type="book")
        db.execute("COMMIT")
        path = build_archive(db)

        def age(library):
            for item in library["items"]:
                if item["title"] == "The Kids Book":
                    item["media_type"] = "kids_book"
                    item["isbn"] = isbn
                    item["upc"] = upc

        _rewrite_library(path, age)
        return path

    @pytest.mark.parametrize(
        "kwargs", [{"isbn": "9789000040032"}, {"upc": "0012345678905"}]
    )
    def test_an_intra_archive_twin_is_refused_in_plan_and_apply(self, db, kwargs):
        """Canonicalised, both members occupy one identity slot. The dedupe
        lookup is bounded to pre-import rows, so the second insert would
        raise — after the location get-or-create had already written."""
        path = self._twin_archive(db, **kwargs)
        _wipe_library(db)

        with read_archive(path) as reader:
            plan = plan_archive(db, reader, mode="skip")
            planned_titles = {r["title"] for r in plan["items"]}
            assert "The Kids Book" not in planned_titles
            assert "The Book" in planned_titles
            assert any("The Kids Book" in e for e in plan["summary"]["errors"])

            report = apply_plan(db, reader, plan)
        db.execute("COMMIT")

        assert any("The Kids Book" in e for e in report["errors"])
        # Assert on the database, not the response: nothing of the refused
        # record may be left behind.
        assert db.execute(
            "SELECT COUNT(*) AS c FROM items WHERE title = 'The Kids Book'"
        ).fetchone()["c"] == 0
        assert db.execute(
            "SELECT COUNT(*) AS c FROM items WHERE title = 'The Book'"
        ).fetchone()["c"] == 1

    def test_a_string_id_pair_is_refused_without_taking_down_the_plan(
        self, db, tmp_path
    ):
        """A hand-made archive numbers its items however it likes — `_ref_key`
        says so. The collision pre-scan must key on that, not on `int()`,
        which raises outside the per-item `try` and turns one bad record into
        a failed import."""
        library = {"items": [
            {"id": "kid-1", "title": "The Kids Book",
             "isbn": "9789000041008", "media_type": "kids_book"},
            {"id": "book-1", "title": "The Book",
             "isbn": "9789000041008", "media_type": "book"},
        ]}
        path = _zip_for(tmp_path, library)

        with read_archive(path) as reader:
            plan = plan_archive(db, reader, mode="skip")
            assert {r["title"] for r in plan["items"]} == {"The Book"}
            assert any("The Kids Book" in e for e in plan["summary"]["errors"])
            report = apply_plan(db, reader, plan)
        db.execute("COMMIT")

        assert any("The Kids Book" in e for e in report["errors"])
        assert db.execute(
            "SELECT COUNT(*) AS c FROM items WHERE title = 'The Book'"
        ).fetchone()["c"] == 1
        assert db.execute(
            "SELECT COUNT(*) AS c FROM items WHERE title = 'The Kids Book'"
        ).fetchone()["c"] == 0

    def test_string_ids_with_no_collision_still_import(self, db, tmp_path):
        """Nothing about the pre-scan may narrow what a string-id archive can
        do: with no aliased pair it refuses nothing at all, and both rows land.

        Ids are keyed as pairing keys them (`archive_plan._ref_key`), so a
        string id imports with `errors` empty.
        """
        library = {"items": [
            {"id": "a", "title": "One", "isbn": "9789000041008",
             "media_type": "book"},
            {"id": "b", "title": "Two", "isbn": "9789000041015",
             "media_type": "kids_book"},
        ]}
        with read_archive(_zip_for(tmp_path, library)) as reader:
            plan = plan_archive(db, reader, mode="skip")
            assert {r["title"] for r in plan["items"]} == {"One", "Two"}
            assert plan["summary"]["errors"] == []
            report = apply_plan(db, reader, plan)
        db.execute("COMMIT")
        assert report["errors"] == []

        # Both landed, and the aliased one still became a book with the tag.
        assert db.execute(
            "SELECT COUNT(*) AS c FROM items"
        ).fetchone()["c"] == 2
        assert db.execute(
            "SELECT media_type FROM items WHERE title = 'Two'"
        ).fetchone()["media_type"] == "book"

    def test_a_float_id_is_not_the_same_slot_as_the_int_beside_it(
        self, db, tmp_path
    ):
        """`int(1.0) == int(1)`, so keying the refusal by `int()` would refuse
        the keeper along with the aliased member and import nothing."""
        library = {"items": [
            {"id": 1.0, "title": "The Kids Book",
             "isbn": "9789000041008", "media_type": "kids_book"},
            {"id": 1, "title": "The Book",
             "isbn": "9789000041008", "media_type": "book"},
        ]}
        with read_archive(_zip_for(tmp_path, library)) as reader:
            plan = plan_archive(db, reader, mode="skip")
            assert {r["title"] for r in plan["items"]} == {"The Book"}
            apply_plan(db, reader, plan)
        db.execute("COMMIT")

        assert db.execute(
            "SELECT COUNT(*) AS c FROM items WHERE title = 'The Book'"
        ).fetchone()["c"] == 1

    def test_a_plain_duplicate_pair_is_left_alone(self, db):
        """Two `book` rows sharing an identity are not this plan's doing, and
        the archive is a faithful copy rather than a de-duplicator."""
        _insert_item(db, title="First", isbn="9789000040049", media_type="book")
        db.execute("COMMIT")
        path = build_archive(db)

        def twin(library):
            clone = dict(library["items"][0])
            clone["id"] = 9999
            clone["title"] = "Second"
            library["items"].append(clone)

        _rewrite_library(path, twin)
        _wipe_library(db)

        with read_archive(path) as reader:
            plan = plan_archive(db, reader, mode="skip")

        titles = {r["title"] for r in plan["items"]}
        assert {"First", "Second"} <= titles

    def test_plan_and_apply_classify_an_aliased_item_identically(self, db):
        """The parity contract: the archive has no pydantic model for this,
        so plan and apply must read the media type through one helper.

        With a matching `book` row already present, a plan that classified on
        the *raw* `kids_book` finds no match and says `create`, while apply
        canonicalises first and finds one — the two stages then disagree
        about the same item, which is the drift the shared helper prevents.
        """
        isbn = "9789000040056"
        path = self._aged(db, isbn=isbn)
        _wipe_library(db)
        # The row the archive's item canonicalises onto, already here.
        _insert_item(db, title="The Book", isbn=isbn, media_type="book")
        db.execute("COMMIT")

        with read_archive(path) as reader:
            plan = plan_archive(db, reader, mode="skip")
            verdicts = {r["title"]: r["verdict"] for r in plan["items"]}
            assert verdicts["The Kids Book"] == "skip", (
                "the plan must see the existing book row — it can only do "
                "that if it canonicalised the archive's media type first"
            )
            report = apply_plan(db, reader, plan)
        # db.commit(), not COMMIT: a skip-only apply writes nothing, so there
        # may be no transaction open to commit.
        db.commit()

        assert report["errors"] == []
        assert db.execute(
            "SELECT COUNT(*) AS c FROM items WHERE isbn = ?", (isbn,)
        ).fetchone()["c"] == 1, "no second row may be created"


# ---------------------------------------------------------------------------
# plan-soft-delete-export T5 — a record in its source's Trash lands in Trash
# ---------------------------------------------------------------------------

_ITEM_GONE_AT = "2026-01-02 03:04:05"
_COPY_GONE_AT = "2026-01-01 01:01:01"
_KEPT_COPY_GONE_AT = "2026-02-02 02:02:02"


def _seed_library_with_trash(db):
    """A trashed item with tags, a read, an open loan and two copies —
    one of them individually trashed before the item was — plus a live item
    with one trashed copy. Every stamp is explicit so the round trip can
    compare them exactly."""
    from app.services import tags as tags_svc

    loc = _insert_location(db, name="Den")
    bea = _insert_borrower(db, name="Bea")
    gone = _insert_item(db, title="Gone", isbn="9780441013593",
                        isbn10="0441013597", location_id=loc)
    item_copies.add_copy(db, gone)
    second = item_copies.add_copy(db, gone)
    tags_svc.attach_tags(db, gone, ["Signed"])
    db.execute("INSERT INTO user_reads (item_id, outcome, user_id) "
               "SELECT ?, 'finished', MIN(id) FROM users HAVING MIN(id) IS NOT NULL", (gone,))
    db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (gone, bea))

    kept = _insert_item(db, title="Kept", isbn="9780000000125",
                        isbn10="0000000124", location_id=loc)
    item_copies.add_copy(db, kept)
    kept_second = item_copies.add_copy(db, kept)

    item_copies.trash_copy(db, second, at=_COPY_GONE_AT)
    item_copies.trash_copy(db, kept_second, at=_KEPT_COPY_GONE_AT)
    item_write.trash_item(db, gone, at=_ITEM_GONE_AT)
    db.execute("COMMIT")


def _import_into_fresh(db, path, mode="skip"):
    _wipe_library(db)
    db.execute("DELETE FROM item_copies")
    db.execute("COMMIT")
    with read_archive(path) as reader:
        report = merge_archive(db, reader, mode=mode)
    db.execute("COMMIT")
    return report


class TestTrashRoundTripsIntoAFreshInstall:
    def test_trash_arrives_as_trash_with_its_own_dates(self, reader, db):
        from app.services import trash

        _seed_library_with_trash(db)
        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            original = json.loads(zf.read("library.json"))

        report = _import_into_fresh(db, path)

        assert report["errors"] == []
        assert (report["imported"], report["trashed"], report["restored"]) == (1, 1, 0)

        listing = trash.listing(db, expired_only=False, days=30)
        assert [(r["title"], r["deleted_at"]) for r in listing["items"]] == [
            ("Gone", _ITEM_GONE_AT)]
        copies = {(g["item_title"], c["deleted_at"])
                  for g in listing["copy_groups"] for c in g["copies"]}
        assert copies == {("Gone", _COPY_GONE_AT), ("Kept", _KEPT_COPY_GONE_AT)}

        # The views hide them.
        assert [r["title"] for r in db.execute(
            "SELECT title FROM items_live")] == ["Kept"]
        gone_id = listing["items"][0]["id"]
        assert db.execute(
            "SELECT COUNT(*) AS n FROM copies_live WHERE item_id = ?", (gone_id,)
        ).fetchone()["n"] == 0
        # Newly created, so its history came with it.
        for table in ("user_reads", "checkouts"):
            assert db.execute(
                f"SELECT COUNT(*) AS n FROM {table} WHERE item_id = ?", (gone_id,)
            ).fetchone()["n"] == 1

        # Export again: the same library, Trash and all. `updated_at` moves on
        # a trashed item — trash_item stamps it, as a restore does.
        with zipfile.ZipFile(build_archive(db)) as zf:
            again = json.loads(zf.read("library.json"))
        for lib in (original, again):
            for it in lib["items"]:
                it.pop("updated_at")
        assert _normalize_library(original) == _normalize_library(again)

    def test_a_trashed_copy_marked_primary_imports_non_primary(self, db, tmp_path):
        path = _write_zip(tmp_path / "p.zip", [], library=json.dumps({"items": [{
            "id": 1, "title": "Hand Built", "media_type": "book", "owned": 1,
            "copies": [
                {"copy_number": 1, "is_primary": True,
                 "deleted_at": "2026-01-01 00:00:00"},
                {"copy_number": 2, "is_primary": False},
            ],
        }]}))
        with read_archive(path) as reader:
            report = merge_archive(db, reader)
        db.execute("COMMIT")

        assert report["errors"] == []
        rows = {r["copy_number"]: r for r in db.execute(
            "SELECT copy_number, is_primary, deleted_at FROM item_copies")}
        assert rows[1]["is_primary"] == 0
        assert rows[1]["deleted_at"] == "2026-01-01 00:00:00"
        assert rows[2]["is_primary"] == 1 and rows[2]["deleted_at"] is None

    def test_an_item_whose_copies_are_all_trashed_has_no_live_copy(self, db, tmp_path):
        path = _write_zip(tmp_path / "a.zip", [], library=json.dumps({"items": [{
            "id": 1, "title": "Emptied", "media_type": "book", "owned": 1,
            "location": "Den",
            "copies": [{"copy_number": 1, "is_primary": False,
                        "deleted_at": "2026-01-01 00:00:00"}],
        }]}))
        with read_archive(path) as reader:
            report = merge_archive(db, reader)
        db.execute("COMMIT")

        assert report["errors"] == []
        assert db.execute("SELECT COUNT(*) AS n FROM copies_live").fetchone()["n"] == 0
        assert db.execute(
            "SELECT COUNT(*) AS n FROM item_copies WHERE deleted_at IS NOT NULL"
        ).fetchone()["n"] == 1

    @pytest.mark.parametrize("stamp", [
        "yesterday", "2026-13-40 00:00:00", "2999-01-01 00:00:00", 12345, "",
    ], ids=["words", "impossible-date", "future", "number", "empty"])
    def test_an_untrustworthy_date_trashes_as_of_now(self, db, tmp_path, stamp):
        path = _write_zip(tmp_path / "d.zip", [], library=json.dumps({"items": [{
            "id": 1, "title": "Odd Date", "media_type": "book", "owned": 1,
            "deleted_at": stamp,
        }]}))
        with read_archive(path) as reader:
            report = merge_archive(db, reader)
        db.execute("COMMIT")

        assert report["trashed"] == 1
        assert len(report["errors"]) == 1 and "as of now" in report["errors"][0]
        stored = db.execute(
            "SELECT deleted_at FROM items WHERE title = 'Odd Date'"
        ).fetchone()["deleted_at"]
        assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", stored)
        assert stored != stamp

    def test_a_v1_archive_imports_every_row_live(self, db, tmp_path):
        """The module `_MANIFEST` is version 1 and its rows carry no
        `deleted_at` key at all (G87)."""
        path = _write_zip(tmp_path / "v1.zip", [], library=json.dumps({"items": [
            {"id": 1, "title": "Old One", "media_type": "book", "owned": 1},
            {"id": 2, "title": "Old Two", "media_type": "book", "owned": 1},
        ]}))
        with read_archive(path) as reader:
            report = merge_archive(db, reader)
        db.execute("COMMIT")

        assert (report["imported"], report["trashed"]) == (2, 0)
        assert db.execute(
            "SELECT COUNT(*) AS n FROM items WHERE deleted_at IS NOT NULL"
        ).fetchone()["n"] == 0

    def test_a_trash_carrying_archive_is_refused_by_a_v1_reader(self, db, monkeypatch):
        _seed_library_with_trash(db)
        path = build_archive(db)
        monkeypatch.setattr(archive_format, "FORMAT_VERSION", 1)
        with pytest.raises(ArchiveError, match="newer version of Shelf"):
            read_archive(path)

    def test_a_rejected_deleted_record_leaves_nothing_behind(self, db, tmp_path):
        """The G85 pin's shape, for a record that would have gone to Trash."""
        path = _write_zip(tmp_path / "r.zip", [], library=json.dumps({"items": [{
            "id": 1, "title": "Malformed", "media_type": "book", "owned": 1,
            "location": "Only For This Item", "tags": ["only-for-this-item"],
            "deleted_at": "2026-01-01 00:00:00",
            "copies": [{"copy_number": 1, "deleted_at": "2026-01-01 00:00:00"},
                       {"copy_number": 1}],
        }]}))
        with read_archive(path) as reader:
            report = merge_archive(db, reader)

        assert report["trashed"] == 0 and len(report["errors"]) == 1
        for sql in (
            "SELECT COUNT(*) AS n FROM items",
            "SELECT COUNT(*) AS n FROM item_copies",
            "SELECT COUNT(*) AS n FROM item_tags",
            "SELECT COUNT(*) AS n FROM locations WHERE name = 'Only For This Item'",
        ):
            assert db.execute(sql).fetchone()["n"] == 0, sql

    def test_a_deleted_record_with_a_live_twin_in_update_mode_stays_live(
        self, db, tmp_path
    ):
        """The safety property: an import never trashes a live row."""
        live = _insert_item(db, title="Kept", isbn="9780000000125")
        db.execute("COMMIT")
        path = _write_zip(tmp_path / "u.zip", [], library=json.dumps({"items": [{
            "id": 1, "title": "Kept", "isbn": "9780000000125", "media_type": "book",
            "owned": 1, "publisher": "New", "deleted_at": "2026-01-01 00:00:00",
        }]}))
        with read_archive(path) as reader:
            report = merge_archive(db, reader, mode="update")
        db.execute("COMMIT")

        assert report["updated"] == 1 and report["trashed"] == 0
        assert db.execute(
            "SELECT deleted_at FROM items WHERE id = ?", (live,)
        ).fetchone()["deleted_at"] is None


class TestArchiveUploadReadsAreBounded:
    """G55: bound the read before validating. Archive import endpoints used to
    call `await upload.read()` with no argument, buffering the entire upload
    before the size ceiling was consulted."""

    def test_import_archive_read_is_called_with_ceiling_plus_one(self, admin_client, tmp_path, monkeypatch):
        from starlette.datastructures import UploadFile

        from app.services.archive import MAX_IMPORT_UPLOAD_SIZE

        calls = []
        original_read = UploadFile.read

        async def spy_read(self, size=-1):
            calls.append(size)
            return await original_read(self, size)

        monkeypatch.setattr(UploadFile, "read", spy_read)

        # Create a minimal valid zip archive
        p = _write_zip(tmp_path / "test.zip", [])
        archive_bytes = p.read_bytes()

        result = admin_client.post(
            "/api/import/archive",
            files={"file": ("test.zip", io.BytesIO(archive_bytes), "application/zip")},
            data={"mode": "skip"},
        )

        assert result.status_code == 200
        assert calls == [MAX_IMPORT_UPLOAD_SIZE + 1]

    def test_plan_archive_import_read_is_called_with_ceiling_plus_one(self, admin_client, tmp_path, monkeypatch):
        from starlette.datastructures import UploadFile

        from app.services.archive import MAX_IMPORT_UPLOAD_SIZE

        calls = []
        original_read = UploadFile.read

        async def spy_read(self, size=-1):
            calls.append(size)
            return await original_read(self, size)

        monkeypatch.setattr(UploadFile, "read", spy_read)

        # Create a minimal valid zip archive
        p = _write_zip(tmp_path / "test.zip", [])
        archive_bytes = p.read_bytes()

        result = admin_client.post(
            "/api/import/archive/plan",
            files={"file": ("test.zip", io.BytesIO(archive_bytes), "application/zip")},
            data={"mode": "skip"},
        )

        assert result.status_code == 200
        assert calls == [MAX_IMPORT_UPLOAD_SIZE + 1]


class TestReleaseRadarStaysOut:
    """Release watches and upcoming releases are user-owned state the portable
    archive does not carry (G147; docs/upgrading-and-backups.md names the gap)."""

    def test_neither_table_appears_in_the_archive(self, db):
        db.execute("INSERT INTO release_watches (series_name) VALUES ('Dune')")
        watch_id = db.execute("SELECT id FROM release_watches").fetchone()[0]
        db.execute(
            "INSERT INTO upcoming_releases (watch_id, hc_book_id, title)"
            " VALUES (?, 1, 'Dune Messiah Unreleased')",
            (watch_id,),
        )
        db.execute("COMMIT")
        with zipfile.ZipFile(build_archive(db)) as zf:
            raw = b"".join(zf.read(n) for n in zf.namelist()).decode(errors="replace")
        assert "release_watches" not in raw
        assert "upcoming_releases" not in raw
        assert "Dune Messiah Unreleased" not in raw


class TestApiTokensStayOut:
    """API tokens are credentials bound to this server; the portable archive
    neither exports nor imports them (G147)."""

    def _token(self, db):
        user_id = db.execute(
            "INSERT INTO users (username, password, display_name, role)"
            " VALUES ('tok', 'x', 'Tok', 'admin')"
        ).lastrowid
        from tests.conftest import _add_member
        _add_member(db, user_id)
        db.execute(
            "INSERT INTO api_tokens (user_id, name, token_hash, prefix)"
            " VALUES (?, 'Archive Probe Token', 'hash-probe-1', 'shf_probe')",
            (user_id,),
        )
        db.execute("COMMIT")

    def test_table_absent_from_the_archive(self, db):
        self._token(db)
        with zipfile.ZipFile(build_archive(db)) as zf:
            raw = b"".join(zf.read(n) for n in zf.namelist()).decode(errors="replace")
        assert "api_tokens" not in raw
        assert "Archive Probe Token" not in raw
        assert "hash-probe-1" not in raw

    def test_a_token_survives_an_import_untouched(self, db):
        self._token(db)
        before = [tuple(r) for r in db.execute("SELECT * FROM api_tokens")]
        with read_archive(build_archive(db)) as reader:
            merge_archive(db, reader, mode="skip")
        after = [tuple(r) for r in db.execute("SELECT * FROM api_tokens")]
        assert before and after == before


class TestUserIdentitiesStayOut:
    """External identity links are bound to this server's users; the portable
    archive neither exports nor imports them (G147)."""

    def _link(self, db):
        user_id = db.execute(
            "INSERT INTO users (username, password, display_name, role)"
            " VALUES ('idl', 'x', 'Idl', 'admin')"
        ).lastrowid
        from tests.conftest import _add_member
        _add_member(db, user_id)
        db.execute(
            "INSERT INTO user_identities (user_id, issuer, subject)"
            " VALUES (?, 'https://idp.archive-probe.example', 'archive-probe-subject-1')",
            (user_id,),
        )
        db.execute("COMMIT")

    def test_table_absent_from_the_archive(self, db):
        self._link(db)
        with zipfile.ZipFile(build_archive(db)) as zf:
            raw = b"".join(zf.read(n) for n in zf.namelist()).decode(errors="replace")
        assert "user_identities" not in raw
        assert "idp.archive-probe.example" not in raw
        assert "archive-probe-subject-1" not in raw

    def test_a_link_survives_an_import_untouched(self, db):
        self._link(db)
        before = [tuple(r) for r in db.execute("SELECT * FROM user_identities")]
        with read_archive(build_archive(db)) as reader:
            merge_archive(db, reader, mode="skip")
        after = [tuple(r) for r in db.execute("SELECT * FROM user_identities")]
        assert before and after == before


class TestMembershipAndInvitesStayOut:
    """Memberships and invites are instance data, like users and API tokens:
    the portable archive neither exports nor imports them (D18, G147)."""

    def _seed(self, db):
        user_id = db.execute(
            "INSERT INTO users (username, password, display_name, role)"
            " VALUES ('memb', 'x', 'Memb', 'admin')"
        ).lastrowid
        from tests.conftest import _add_member
        _add_member(db, user_id)
        db.execute(
            "INSERT INTO household_invites (household_id, token_hash, role, label, expires_at)"
            " VALUES (1, 'invite-hash-probe-1', 'member', 'Archive Probe Invite',"
            " datetime('now', '+7 days'))"
        )
        db.execute("COMMIT")

    def test_tables_absent_from_the_archive(self, db):
        self._seed(db)
        with zipfile.ZipFile(build_archive(db)) as zf:
            raw = b"".join(zf.read(n) for n in zf.namelist()).decode(errors="replace")
        assert "household_invites" not in raw
        assert "household_members" not in raw
        assert "Archive Probe Invite" not in raw
        assert "invite-hash-probe-1" not in raw

    def test_both_survive_an_import_untouched(self, db):
        self._seed(db)
        tables = ("household_members", "household_invites")
        before = {t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY 1, 2")]
                  for t in tables}
        with read_archive(build_archive(db)) as reader:
            merge_archive(db, reader, mode="skip")
        after = {t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY 1, 2")]
                 for t in tables}
        assert all(before[t] for t in tables) and after == before


class TestPriceHistoryStaysOut:
    """Price-alert history is an observation cache for one feature, not part
    of the catalog: the portable archive neither exports nor imports it, and
    FORMAT_VERSION stays put (design: plan-price-alerts, Archive and CSV)."""

    def _seed_priced(self, db):
        item_id = _insert_item(db, title="Dune", isbn="9780441013593", owned=0, wishlisted=True)
        db.execute("INSERT INTO price_history (item_id, price) VALUES (?, 12.99)", (item_id,))
        db.execute("INSERT INTO price_history (item_id, price) VALUES (?, NULL)", (item_id,))
        db.execute("COMMIT")
        return item_id

    def test_export_has_no_price_history(self, db):
        self._seed_priced(db)
        with zipfile.ZipFile(build_archive(db)) as zf:
            raw = zf.read("library.json").decode()
        library = json.loads(raw)
        assert "price_history" not in library
        assert "price_history" not in raw
        assert "12.99" not in raw

    def test_import_ignores_a_price_history_key(self, db, tmp_path):
        self._seed_priced(db)
        exported = build_archive(db)
        with zipfile.ZipFile(exported) as zf:
            entries = {n: zf.read(n) for n in zf.namelist()}
        library = json.loads(entries["library.json"])
        library["price_history"] = [{"item_id": 1, "price": 1.0, "observed_at": "2026-01-01"}]
        entries["library.json"] = json.dumps(library).encode()
        doctored = tmp_path / "doctored.zip"
        with zipfile.ZipFile(doctored, "w") as zf:
            for name, data in entries.items():
                zf.writestr(name, data)

        _wipe_library(db)
        db.execute("DELETE FROM price_history")
        db.execute("COMMIT")

        with read_archive(doctored) as reader:
            report = merge_archive(db, reader, mode="skip")
        db.execute("COMMIT")

        assert report["errors"] == []
        assert report["imported"] == 1
        assert db.execute("SELECT COUNT(*) FROM price_history").fetchone()[0] == 0


def _tmp_zips(prefix):
    """Archive temp files left at the top of DATA_DIR with this prefix."""
    return sorted(p.name for p in config.DATA_DIR.glob(f"{prefix}*.zip"))


def _age_file(path, seconds):
    then = time.time() - seconds
    os.utime(path, (then, then))


class TestArchiveTempFilesDoNotOutliveTheRequest:
    """Each archive request owns its temp file and removes it (T1)."""

    def test_a_failed_build_leaves_no_file(self, db, monkeypatch):
        _seed_full_library(db)
        real = zipfile.ZipFile.writestr

        def boom(self, name, *args, **kwargs):
            if name == "library.json":
                raise RuntimeError("disk full")
            return real(self, name, *args, **kwargs)

        monkeypatch.setattr(zipfile.ZipFile, "writestr", boom)
        with pytest.raises(RuntimeError, match="disk full"):
            build_archive(db)
        assert _tmp_zips("shelf_archive_") == []

    def test_export_leaves_no_file(self, admin_client, db):
        _seed_full_library(db)
        resp = admin_client.get("/api/export/archive")
        assert resp.status_code == 200
        assert _tmp_zips("shelf_archive_") == []

    @pytest.mark.parametrize("route", ["/api/import/archive", "/api/import/archive/plan"])
    def test_import_and_plan_leave_no_file(self, admin_client, db, route):
        _seed_full_library(db)
        archive = admin_client.get("/api/export/archive").content
        for body in (archive, b"not a zip"):
            resp = admin_client.post(
                route,
                files={"file": ("a.zip", io.BytesIO(body), "application/zip")},
                data={"mode": "skip"},
            )
            assert resp.status_code == 200
            assert _tmp_zips("shelf_import_") == [], body[:9]
        # The bad upload was refused, not silently accepted.
        assert resp.json()["error"]

    def test_plan_sweeps_an_old_stray_and_keeps_a_fresh_one(self, admin_client):
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        stale = config.DATA_DIR / "shelf_import_stale.zip"
        fresh = config.DATA_DIR / "shelf_import_fresh.zip"
        stale.write_bytes(b"x")
        fresh.write_bytes(b"x")
        _age_file(stale, archive_tmp.STRAY_MAX_AGE_SECONDS + 60)
        admin_client.post(
            "/api/import/archive/plan",
            files={"file": ("a.zip", io.BytesIO(b"not a zip"), "application/zip")},
            data={"mode": "skip"},
        )
        assert not stale.exists()
        assert fresh.exists()

    def test_export_sweeps_strays_and_is_not_cached(self, admin_client, db):
        _seed_full_library(db)
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        stale = config.DATA_DIR / "shelf_archive_stale.zip"
        stale.write_bytes(b"x")
        _age_file(stale, archive_tmp.STRAY_MAX_AGE_SECONDS + 60)
        resp = admin_client.get("/api/export/archive")
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "no-store"
        assert not stale.exists()

    def test_a_refused_range_leaves_no_file(self, admin_client, db):
        # A 416 skips a BackgroundTask, so the export unlinks in a finally
        # around the send instead (G199). Nothing waits for the sweep.
        _seed_full_library(db)
        resp = admin_client.get("/api/export/archive", headers={"Range": "bytes=999999999-"})
        assert resp.status_code == 416
        assert _tmp_zips("shelf_archive_") == []


# ---------------------------------------------------------------------------
# The manifest names the source library (additive; still version 3)
# ---------------------------------------------------------------------------

def _manifest_of(path):
    with zipfile.ZipFile(path) as zf:
        return json.loads(zf.read("manifest.json"))


class TestManifestNamesLibrary:
    def test_export_writes_the_scopes_library_name(self, db):
        name = db.execute("SELECT name FROM households WHERE id = 1").fetchone()["name"]
        manifest = _manifest_of(build_archive(db))
        assert manifest["library"] == name
        assert manifest["version"] == 3

    def test_second_library_export_carries_its_own_name(self):
        from app import household
        from app.database import get_db
        with household.household_scope(None), get_db() as conn:
            conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        with household.household_scope(2), get_db() as conn:
            assert _manifest_of(build_archive(conn))["library"] == "Second"

    def test_no_scope_omits_the_key(self):
        from app import household
        from app.database import get_db
        with household.household_scope(None), get_db() as conn:
            manifest = _manifest_of(build_archive(conn))
        assert "library" not in manifest

    def test_plan_returns_source_library_outside_the_plan(self, admin_client, db):
        from app.services import import_staging
        name = db.execute("SELECT name FROM households WHERE id = 1").fetchone()["name"]
        zpath = build_archive(db)
        resp = admin_client.post(
            "/api/import/archive/plan",
            files={"file": ("a.zip", io.BytesIO(zpath.read_bytes()), "application/zip")},
            data={"mode": "skip"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["source_library"] == name
        uid = db.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()["id"]
        saved = import_staging.load_plan(body["upload_id"], 1, uid)
        assert saved is not None and "source_library" not in saved

    def test_plan_on_an_archive_without_the_key_is_none(self, admin_client, tmp_path):
        manifest = json.dumps({"format": "shelf-archive", "version": 3,
                               "exported_at": "2026-08-18T00:00:00Z",
                               "app_version": None, "counts": {}})
        zpath = _write_zip(tmp_path / "v3.zip", [], manifest=manifest)
        resp = admin_client.post(
            "/api/import/archive/plan",
            files={"file": ("a.zip", io.BytesIO(zpath.read_bytes()), "application/zip")},
            data={"mode": "skip"},
        )
        assert resp.status_code == 200
        assert resp.json()["source_library"] is None

    def test_a_v3_reader_ignores_the_key_on_import(self, db):
        # Export a library whose manifest names it, empty that library, then
        # import the archive back: every item lands, so the reader neither
        # refuses nor skips anything for the added `library` key.
        from app import household
        from app.database import get_db
        _seed_full_library(db)
        db.commit()
        zpath = build_archive(db)
        manifest = _manifest_of(zpath)
        assert "library" in manifest and manifest["version"] == 3
        exported = manifest["counts"]["items"]
        assert exported >= 1
        with household.household_scope(None), get_db() as conn:
            for table in ("checkouts", "user_reads", "item_tags", "item_copies",
                          "valuation_history", "items", "locations", "tags",
                          "borrowers", "series_meta"):
                conn.execute(f"DELETE FROM {table}")
        with read_archive(zpath) as reader, get_db() as conn:
            report = merge_archive(conn, reader, mode="skip")
        assert report["errors"] == [], report
        assert report["imported"] == exported, report
        with get_db() as conn:
            row = conn.execute(
                "SELECT authors, isbn FROM items_live WHERE title = 'Dune'").fetchone()
        assert row is not None
        assert (row["authors"], row["isbn"]) == ("Frank Herbert", "9780441013593")


# ---------------------------------------------------------------------------
# Reading life, part 3a (T8): the archive carries reads (design § 6, R7)
# ---------------------------------------------------------------------------

def _reads_of(db, item_id):
    """Every read of the item, physical, oldest row first."""
    return [tuple(r) for r in db.execute(
        "SELECT started_at, ended_at, outcome, created_at FROM user_reads "
        "WHERE item_id = ? ORDER BY id", (item_id,))]


def _only_item(db, title):
    return db.execute("SELECT id FROM items WHERE title = ?", (title,)).fetchone()["id"]


def _apply(db, tmp_path, library, **kw):
    _plan, report = _plan_and_apply(db, _zip_for(tmp_path, library), **kw)
    db.execute("COMMIT")
    return report


class TestArchiveCarriesReads:
    def test_reads_round_trip_exactly_onto_a_created_item(self, reader, db):
        """A finished read, a DNF with the day it stopped, an undated read
        and the open read leave and come back as they were, outcome, dates
        and `created_at` included."""
        item = _insert_item(db, title="Round", isbn="9780000000125")
        db.execute(
            "INSERT INTO user_item_state (user_id, item_id, reading_status, date_started) "
            "VALUES (?, ?, 'reading', '2024-06-01')", (reader["id"], item))
        seeded = [
            ("2019-01-01", "2019-02-01", "finished", "2019-02-01 09:00:00"),
            ("2020-01-01", "2020-03-01", "dnf", "2020-03-01 09:00:00"),
            (None, None, "finished", "2018-05-05 00:00:00"),
            ("2024-06-01", None, None, "2024-06-01 09:00:00"),
        ]
        for started, ended, outcome, created in seeded:
            db.execute(
                "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)", (reader["id"], item, started, ended, outcome, created))
        db.execute("COMMIT")

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            library = json.loads(zf.read("library.json"))
            manifest = json.loads(zf.read("manifest.json"))
        assert "reading_log" not in library and "reading_log" not in manifest["counts"]
        assert manifest["counts"]["reads"] == 4
        assert [(r["started_at"], r["ended_at"], r["outcome"], r["created_at"])
                for r in library["reads"]] == seeded

        _wipe_library(db)
        with read_archive(path) as ar:
            report = merge_archive(db, ar, mode="skip")
        db.execute("COMMIT")
        path.unlink()

        assert report["errors"] == [] and report["imported"] == 1
        assert _reads_of(db, _only_item(db, "Round")) == seeded

    def test_an_imported_read_item_has_its_one_read_not_two(self, reader, db, tmp_path):
        """Design § 6: the funnel made a read from the imported `read`
        status; the archive's read replaces it rather than joining it."""
        report = _apply(db, tmp_path, {
            "items": [{"id": 1, "title": "Once", "isbn": "9780000000125", "media_type": "book",
                       "reading_status": "read", "date_started": "2021-01-01",
                       "date_finished": "2021-02-01"}],
            "reads": [{"item_id": 1, "outcome": "finished", "started_at": "2021-01-01",
                       "ended_at": "2021-02-01", "created_at": "2021-02-01 08:00:00"}],
        })
        assert report["errors"] == []
        assert _reads_of(db, _only_item(db, "Once")) == [
            ("2021-01-01", "2021-02-01", "finished", "2021-02-01 08:00:00")]

    def test_a_legacy_reading_archive_keeps_its_open_read_beside_two_finishes(
            self, reader, db, tmp_path):
        """R7: a legacy `reading_log` row is a finished read, and the funnel's
        open read for a `reading` status stays: two finished plus one open."""
        report = _apply(db, tmp_path, {
            "items": [{"id": 1, "title": "Again", "isbn": "9780000000125", "media_type": "book",
                       "reading_status": "reading", "date_started": "2024-03-03"}],
            "reading_log": [
                {"item_id": 1, "status": "read", "date_started": "2019-01-01",
                 "date_finished": "2019-02-02", "notes": None, "created_at": "2019-02-02 10:00:00"},
                {"item_id": 1, "status": "read", "date_started": None,
                 "date_finished": None, "notes": None, "created_at": "2020-05-05 10:00:00"},
            ],
        })
        assert report["errors"] == []
        reads = _reads_of(db, _only_item(db, "Again"))
        assert [r[:3] for r in reads if r[2] == "finished"] == [
            ("2019-01-01", "2019-02-02", "finished"), (None, None, "finished")]
        assert [r[:3] for r in reads if r[2] is None] == [("2024-03-03", None, None)]
        assert len(reads) == 3

    def test_legacy_archive_rewrites_history(self, reader, db, tmp_path):
        """codex-B4, owner's option A: a legacy `read` summary corrected to a
        finish older than another log row wins. The latest log row takes the
        corrected dates; the other keeps its own; the summary stays as
        archived. A later summary date edit moves the corrected read only."""
        from app.services import item_write
        report = _apply(db, tmp_path, {
            "items": [{"id": 1, "title": "Backdated", "isbn": "9780000000125",
                       "media_type": "book", "reading_status": "read",
                       "date_started": "2023-01-01", "date_finished": "2023-01-10"}],
            "reading_log": [
                {"item_id": 1, "status": "read", "date_started": "2024-01-01",
                 "date_finished": "2024-01-10", "notes": None,
                 "created_at": "2024-01-10 09:00:00"},
                {"item_id": 1, "status": "read", "date_started": "2025-01-01",
                 "date_finished": "2025-01-10", "notes": None,
                 "created_at": "2025-01-10 09:00:00"},
            ],
        })
        assert report["errors"] == []
        item = _only_item(db, "Backdated")

        def summary():
            return tuple(db.execute(
                "SELECT reading_status, date_started, date_finished FROM user_item_state "
                "WHERE user_id = ? AND item_id = ?", (reader["id"], item)).fetchone())

        assert summary() == ("read", "2023-01-01", "2023-01-10")
        assert _reads_of(db, item) == [
            ("2024-01-01", "2024-01-10", "finished", "2024-01-10 09:00:00"),
            ("2023-01-01", "2023-01-10", "finished", "2025-01-10 09:00:00")]
        item_write.update_item_fields(db, item, {"date_finished": "2023-01-12"})
        assert summary() == ("read", "2023-01-01", "2023-01-12")
        assert [r[:3] for r in _reads_of(db, item)] == [
            ("2024-01-01", "2024-01-10", "finished"),
            ("2023-01-01", "2023-01-12", "finished")]

    def test_non_empty_reads_win_over_a_legacy_reading_log(self, reader, db, tmp_path):
        """R7 / G87: an archive carrying both keys is read from `reads`, in
        the preview count and in the apply."""
        library = {
            "items": [{"id": 1, "title": "Both", "isbn": "9780000000125", "media_type": "book"}],
            "reads": [{"item_id": 1, "outcome": "dnf", "created_at": "2022-02-02 02:02:02"}],
            "reading_log": [{"item_id": 1, "status": "read", "created_at": "2011-01-01 01:01:01"},
                            {"item_id": 1, "status": "read", "created_at": "2012-01-01 01:01:01"}],
        }
        assert _plan(db, tmp_path, library, name="p.zip")["summary"]["reading_log"] == 1
        report = _apply(db, tmp_path, library)
        assert report["errors"] == []
        assert _reads_of(db, _only_item(db, "Both")) == [
            (None, None, "dnf", "2022-02-02 02:02:02")]

    def test_a_matched_item_takes_no_archived_read_only_its_summarys(self, reader, db, tmp_path):
        """G27, codex-R10: an update writes the archive's status to the
        importer's summary through the funnel, which makes that status's
        read; the archive's own read rows do not attach."""
        existing = _insert_item(db, title="Matched", isbn="9780000000125")
        db.execute("COMMIT")
        report = _apply(db, tmp_path, {
            "items": [{"id": 1, "title": "Matched", "isbn": "9780000000125", "media_type": "book",
                       "reading_status": "read", "date_finished": "2023-03-03"}],
            "reads": [{"item_id": 1, "outcome": "finished", "ended_at": "2001-01-01",
                       "created_at": "2001-01-01 00:00:00"}],
        }, mode="update")
        assert report["updated"] == 1 and report["errors"] == []
        reads = _reads_of(db, existing)
        assert [r[:3] for r in reads] == [(None, "2023-03-03", "finished")]
        assert reads[0][3] != "2001-01-01 00:00:00"

    def test_deselected_reads_attach_no_archived_read_only_the_summarys(
            self, reader, db, tmp_path):
        """codex-R10: with the reads toggle off, the created item's summary
        still has its one read; the archive's rows are counted, not landed."""
        report = _apply(db, tmp_path, {
            "items": [{"id": 1, "title": "Skipped Reads", "isbn": "9780000000125",
                       "media_type": "book", "reading_status": "read",
                       "date_finished": "2023-03-03"}],
            "reads": [{"item_id": 1, "outcome": "finished", "ended_at": "2001-01-01",
                       "created_at": "2001-01-01 00:00:00"},
                      {"item_id": 1, "outcome": "dnf"}],
        }, selection={"reading_log": False})
        assert report["imported"] == 1 and report["deselected"]["reading_log"] == 2
        reads = _reads_of(db, _only_item(db, "Skipped Reads"))
        assert [r[:3] for r in reads] == [(None, "2023-03-03", "finished")]
        assert reads[0][3] != "2001-01-01 00:00:00"

    def test_a_create_that_lands_in_trash_takes_its_reads_exactly(self, reader, db, tmp_path):
        """codex-R10: the create is trashed before the history pass, so its
        reads are replaced and fitted on the physical rows the view hides."""
        report = _apply(db, tmp_path, {
            "items": [{"id": 1, "title": "Binned", "isbn": "9780000000125", "media_type": "book",
                       "deleted_at": "2025-05-05 05:05:05", "reading_status": "read",
                       "date_started": "2022-01-01", "date_finished": "2022-02-02"}],
            "reads": [{"item_id": 1, "outcome": "finished", "started_at": "2022-01-01",
                       "ended_at": "2022-02-02", "created_at": "2022-02-02 12:00:00"}],
        })
        assert report["trashed"] == 1 and report["errors"] == []
        assert _reads_of(db, _only_item(db, "Binned")) == [
            ("2022-01-01", "2022-02-02", "finished", "2022-02-02 12:00:00")]


class TestArchiveCarriesTheSharedMark:
    def test_a_shared_read_round_trips_and_only_it_carries_the_key(self, reader, db):
        item = _insert_item(db, title="Together", isbn="9780000000125")
        for ended, shared, key in (("2024-01-01", 1, "k" * 22), ("2024-02-02", 0, "m" * 22)):
            db.execute(
                "INSERT INTO user_reads (user_id, item_id, ended_at, outcome, shared, session_key) "
                "VALUES (?, ?, ?, 'finished', ?, ?)", (reader["id"], item, ended, shared, key))
        db.execute("COMMIT")

        path = build_archive(db)
        with zipfile.ZipFile(path) as zf:
            reads = json.loads(zf.read("library.json"))["reads"]
        assert [r.get("shared", "absent") for r in reads] == [1, "absent"]
        assert not any("session_key" in r for r in reads)

        _wipe_library(db)
        with read_archive(path) as ar:
            report = merge_archive(db, ar, mode="skip")
        db.execute("COMMIT")
        path.unlink()

        assert report["errors"] == []
        assert [tuple(r) for r in db.execute(
            "SELECT ended_at, shared, session_key FROM user_reads WHERE item_id = ? ORDER BY id",
            (_only_item(db, "Together"),))] == [("2024-01-01", 1, None), ("2024-02-02", 0, None)]

    @pytest.mark.parametrize("outcome, mark, expected", [
        ("finished", {"shared": 1}, 1),
        ("finished", {"shared": True}, 1),
        ("finished", {}, 0),
        ("finished", {"shared": "1"}, 0),
        ("finished", {"shared": 2}, 0),
        ("finished", {"shared": [1]}, 0),
        ("dnf", {"shared": 1}, 0),
        (None, {"shared": 1}, 0),
    ])
    def test_only_a_finished_read_marked_1_or_true_imports_as_shared(
            self, reader, db, tmp_path, outcome, mark, expected):
        # An open read is kept only under a `reading` summary.
        summary = {"reading_status": "reading"} if outcome is None else {}
        report = _apply(db, tmp_path, {
            "items": [{"id": 1, "title": "Marked", "isbn": "9780000000125", "media_type": "book",
                       **summary}],
            "reads": [{"item_id": 1, "outcome": outcome, **mark}],
        })
        assert report["errors"] == []
        assert [tuple(r) for r in db.execute(
            "SELECT outcome, shared FROM user_reads WHERE item_id = ?",
            (_only_item(db, "Marked"),))] == [(outcome, expected)]


_COPY_ROWS = (
    "SELECT c.copy_number, c.is_primary, c.position_order, c.condition, c.copy_barcode, "
    "c.left_on, c.left_reason, c.left_note, c.deleted_at, c.missing_since, "
    "l.name AS location FROM item_copies c JOIN items i ON i.id = c.item_id "
    "LEFT JOIN locations l ON l.id = c.location_id "
    "WHERE i.title = ? ORDER BY c.copy_number"
)


def _copy_rows(db, title):
    """Every physical copy of one title, whether or not it is live."""
    return [dict(r) for r in db.execute(_COPY_ROWS, (title,))]


def _seam_of(db, title):
    """The item's own `owned` and shelf, whether or not it is in Trash."""
    return tuple(db.execute(
        "SELECT i.owned, l.name FROM items i LEFT JOIN locations l "
        "ON l.id = i.location_id WHERE i.title = ?", (title,)).fetchone())


class TestArchiveCarriesDepartures:
    """A copy that left keeps its date, reason and note through the archive.
    The values are checked before the first write; the departure itself is
    replayed through `item_copies.depart_copy`."""

    def test_each_kind_of_copy_comes_back_as_it_was(self, db):
        den = _insert_location(db, name="Den")
        loft = _insert_location(db, name="Loft")
        item_id = _insert_item(db, title="Mixed", isbn="9780553293357", owned=1)
        departed = item_copies.add_copy(db, item_id, {
            "location_id": loft, "condition": "Good", "copy_barcode": "ASSET-001"})
        item_copies.add_copy(db, item_id, {"location_id": den, "position_order": 4})
        trashed = item_copies.add_copy(db, item_id, {"location_id": loft})
        missing = item_copies.add_copy(db, item_id, {"location_id": loft})
        # Copy 1 was the primary, so copy 2 inherits that and the shelf.
        item_copies.depart_copy(
            db, departed, on="2026-12-20", reason="gifted", note="To Sam\nfor the birthday")
        item_copies.trash_copy(db, trashed, at="2026-01-01 01:01:01")
        item_copies.mark_missing(db, missing)
        db.execute("COMMIT")
        before, seam = _copy_rows(db, "Mixed"), _seam_of(db, "Mixed")
        assert seam == (1, "Den")
        assert [r["is_primary"] for r in before] == [0, 1, 0, 0]

        report = _import_into_fresh(db, build_archive(db))

        assert report["errors"] == []
        # The missing mark is the one thing the archive leaves behind.
        before[3]["missing_since"] = None
        assert _copy_rows(db, "Mixed") == before
        assert _seam_of(db, "Mixed") == seam
        assert [r["copy_number"] for r in db.execute(
            "SELECT copy_number FROM copies_live ORDER BY copy_number")] == [2, 4]

    @pytest.mark.parametrize("owned", [0, 1])
    def test_an_item_whose_copies_have_all_left_gets_no_copy_back(self, db, owned):
        """The loan and ownership questions the form asks are not asked of a
        past fact, and nothing invents a copy in the departed ones' place."""
        den = _insert_location(db, name="Den")
        item_id = _insert_item(db, title="All Gone", isbn="9780553293357", owned=1)
        for on, reason in (("2025-05-05", "sold"), ("2026-06-06", "lost")):
            copy_id = item_copies.add_copy(db, item_id, {"location_id": den})
            item_copies.depart_copy(db, copy_id, on=on, reason=reason, note=None)
        item_write.update_item_fields(db, item_id, {"owned": owned})
        db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)",
                   (item_id, _insert_borrower(db, name="Bea")))
        db.execute("COMMIT")
        before = _copy_rows(db, "All Gone")

        report = _import_into_fresh(db, build_archive(db))

        assert report["errors"] == []
        assert db.execute("SELECT COUNT(*) FROM copies_live").fetchone()[0] == 0
        assert _copy_rows(db, "All Gone") == before
        assert [(r["left_on"], r["left_reason"], r["location"]) for r in before] == [
            ("2025-05-05", "sold", "Den"), ("2026-06-06", "lost", "Den")]
        assert _seam_of(db, "All Gone") == (owned, None)

    def test_a_trashed_items_departed_copy_shows_once_it_is_restored(self, db):
        item_id = _insert_item(db, title="Binned", isbn="9780553293357", owned=1)
        copy_id = item_copies.add_copy(db, item_id)
        item_copies.add_copy(db, item_id)
        item_copies.depart_copy(
            db, copy_id, on="2026-12-20", reason="donated", note="School fair")
        item_write.trash_item(db, item_id, at=_ITEM_GONE_AT)
        db.execute("COMMIT")

        report = _import_into_fresh(db, build_archive(db))

        assert report["errors"] == [] and report["trashed"] == 1
        new_id = db.execute("SELECT id FROM items").fetchone()["id"]
        assert item_copies.departed_for_item(db, new_id) == []
        item_write.restore_item(db, new_id)
        assert [(r["copy_number"], r["left_on"], r["left_reason"], r["left_note"])
                for r in item_copies.departed_for_item(db, new_id)] == [
            (1, "2026-12-20", "donated", "School fair")]
        assert [r["copy_number"] for r in item_copies.copies_for_item(db, new_id)] == [2]

    def test_a_barcode_a_departed_copy_here_still_holds_is_dropped(self, db, tmp_path):
        """A departed copy keeps its UNIQUE slot, so the clash check has to
        see it. The archive's own departed copy keeps its details."""
        holder = _insert_item(db, title="Holder", isbn="9780441013593", owned=1)
        copy_id = item_copies.add_copy(db, holder, {"copy_barcode": "ASSET-001"})
        item_copies.depart_copy(db, copy_id, on="2026-12-20", reason="sold", note=None)
        db.execute("COMMIT")

        report = _apply(db, tmp_path, {"items": [{
            "id": 1, "title": "Newcomer", "media_type": "book", "owned": 1,
            "copies": [{"copy_number": 1, "copy_barcode": "ASSET-001",
                        "left_on": "2026-12-01", "left_reason": "lost"}],
        }]})

        assert report["imported"] == 1
        assert len(report["errors"]) == 1
        assert "ASSET-001" in report["errors"][0] and f"item {holder}" in report["errors"][0]
        [row] = _copy_rows(db, "Newcomer")
        assert (row["copy_barcode"], row["left_on"]) == (None, "2026-12-01")
        assert _copy_rows(db, "Holder")[0]["copy_barcode"] == "ASSET-001"

    def test_a_hand_built_departed_primary_gives_way_to_the_copy_here(self, db, tmp_path):
        report = _apply(db, tmp_path, {"items": [{
            "id": 1, "title": "Hand Built", "media_type": "book", "owned": 1,
            "location": "Attic",
            "copies": [
                {"copy_number": 1, "location": "Attic", "is_primary": 1, "position_order": 3,
                 "left_on": "2026-12-01", "left_reason": "replaced", "left_note": "  "},
                {"copy_number": 2, "location": "Den", "is_primary": 0, "position_order": 5},
            ],
        }]})

        assert report["errors"] == []
        assert [(r["is_primary"], r["position_order"], r["left_on"], r["left_note"])
                for r in _copy_rows(db, "Hand Built")] == [
            (0, None, "2026-12-01", None), (1, 5, None, None)]

    def test_a_shelf_on_the_item_does_not_bring_a_departed_copy_back(self, db, tmp_path):
        """The item's own location makes `insert_item` create a placeholder
        primary. A repair that counted departed copies would reconcile one
        into it, and the copy would come back as if it had never left."""
        report = _apply(db, tmp_path, {"items": [{
            "id": 1, "title": "Emptied", "media_type": "book", "owned": 1,
            "location": "Den",
            "copies": [{"copy_number": 1, "location": "Den",
                        "left_on": "2026-12-01", "left_reason": "sold"}],
        }]})
        assert report["errors"] == []
        assert db.execute("SELECT COUNT(*) FROM copies_live").fetchone()[0] == 0
        assert [r["left_on"] for r in _copy_rows(db, "Emptied")] == ["2026-12-01"]
        assert _seam_of(db, "Emptied") == (1, None)

    def test_a_date_ahead_of_this_servers_day_imports(self, db, tmp_path):
        """The source may be in a time zone where it is already tomorrow."""
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        report = _apply(db, tmp_path, {"items": [{
            "id": 1, "title": "Ahead", "media_type": "book",
            "copies": [{"copy_number": 1, "left_on": tomorrow, "left_reason": "sold"}],
        }]})
        assert report["errors"] == [] and report["imported"] == 1
        assert _copy_rows(db, "Ahead")[0]["left_on"] == tomorrow

    @pytest.mark.parametrize("bad, fragment", [
        ({"left_on": "2026-12-20", "left_reason": "burnt"}, "left_reason"),
        ({"left_on": "2026-12-20"}, "left_reason"),
        ({"left_on": "2026-02-30", "left_reason": "sold"}, "left_on"),
        ({"left_on": "20261220", "left_reason": "sold"}, "left_on"),
        ({"left_on": "", "left_reason": "sold"}, "left_on"),
        ({"left_on": 20261220, "left_reason": "sold"}, "left_on"),
        ({"left_on": "2026-12-20", "left_reason": ["sold"]}, "left_reason"),
        ({"left_on": "2026-12-20", "left_reason": "sold", "left_note": {}}, "left_note"),
        ({"left_on": "2026-12-20", "left_reason": "sold", "left_note": "x" * 501},
         "longer than 500 characters"),
        ({"left_reason": "sold"}, "the day is missing"),
        ({"left_note": "To Sam"}, "the day is missing"),
        ({"left_on": "2026-12-20", "left_reason": "sold",
          "deleted_at": "2026-12-21 00:00:00"}, "also in Trash"),
        ({"left_on": "2026-12-20", "left_reason": "sold", "deleted_at": "nonsense"},
         "also in Trash"),
    ], ids=["unknown-reason", "no-reason", "impossible-date", "compact-date", "empty-date",
            "number-date", "list-reason", "object-note", "long-note", "reason-without-date",
            "note-without-date", "in-trash-too", "in-trash-with-a-bad-date"])
    def test_a_malformed_departure_refuses_the_whole_record(self, db, tmp_path, bad, fragment):
        """The plan keeps its `create` verdict, so apply reaches the record's
        own checks rather than reporting a refusal the plan had made. The
        preview names nothing the refused record would have created."""
        plan, report = _plan_and_apply(db, _zip_for(tmp_path, {"items": [{
            "id": 1, "title": "Malformed", "media_type": "book", "owned": 1,
            "location": "Only Here", "tags": ["only-here"],
            "copies": [{"copy_number": 1, "location": "Only Here", "is_primary": 1},
                       {"copy_number": 2, "location": "Only There", **bad}],
        }]}))

        assert [r["verdict"] for r in plan["items"]] == ["create"]
        assert plan["summary"]["would_create"]["locations"] == []
        assert report["imported"] == 0
        assert len(report["errors"]) == 1 and fragment in report["errors"][0]
        for table in ("items", "item_copies", "locations", "tags", "item_tags"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table


class TestAFinishInTheFuture:
    """Left out, as in every other import, and named once for each item."""

    LEFT_OUT = "imported without its finish date, because it is in the future"

    def _library(self, day):
        return {
            "items": [{"id": 1, "title": "Dune", "media_type": "book", "reading_status": "read",
                       "date_finished": day},
                      {"id": 2, "title": "Emma", "media_type": "book", "reading_status": "read",
                       "date_finished": "2020-01-01"}],
            "reads": [{"item_id": 1, "outcome": "finished", "ended_at": day},
                      {"item_id": 2, "outcome": "finished", "ended_at": "2020-01-01"},
                      {"item_id": 2, "outcome": "finished", "ended_at": day}],
        }

    def test_a_new_item_comes_in_without_the_date(self, reader, db, tmp_path):
        _plan, report = _plan_and_apply(db, _zip_for(tmp_path, self._library("2099-01-01")))
        db.execute("COMMIT")
        assert report["imported"] == 2
        assert report["errors"] == [f"Archive item 1 ('Dune'): {self.LEFT_OUT}",
                                    "Archive item 2 ('Emma'): one of its reads was " + self.LEFT_OUT]
        assert [tuple(r) for r in db.execute(
            "SELECT i.title, r.outcome, r.ended_at FROM user_reads r JOIN items i ON i.id = r.item_id "
            "ORDER BY i.title, r.id")] == [
                ("Dune", "finished", None), ("Emma", "finished", "2020-01-01"), ("Emma", "finished", None)]
        assert [tuple(r) for r in db.execute(
            "SELECT i.title, s.reading_status FROM user_item_state s JOIN items i ON i.id = s.item_id "
            "ORDER BY i.title")] == [("Dune", "read"), ("Emma", "read")]
        assert db.execute("SELECT COUNT(*) FROM user_item_state WHERE date_finished > '2098'").fetchone()[0] == 0

    def test_an_item_you_have_keeps_its_date(self, reader, db, tmp_path):
        first = _zip_for(tmp_path, self._library("2024-03-01"), name="first.zip")
        _plan_and_apply(db, first)
        db.execute("COMMIT")
        _plan, report = _plan_and_apply(db, _zip_for(tmp_path, self._library("2099-01-01")), mode="update")
        db.execute("COMMIT")
        assert report["updated"] == 2 and len(report["errors"]) == 1
        assert [r[0] for r in db.execute(
            "SELECT s.date_finished FROM user_item_state s JOIN items i ON i.id = s.item_id "
            "WHERE i.title = 'Dune'")] == ["2024-03-01"]
