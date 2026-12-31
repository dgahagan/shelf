"""The reader refuses a library.json whose entries are the wrong shape (G87).

A hand-built archive can hold a non-object entry or a non-text name. Both used
to surface as an AttributeError (a 500) from deep inside the importer; the
reader now refuses them before anything is planned or written.
"""
import json

import pytest

from app.services import archive_apply, archive_format, archive_plan
from app.services.archive_reader import _validated_copies, read_archive
from tests.test_archive import _write_zip


def _reader(tmp_path, library, name="a.zip"):
    return read_archive(_write_zip(tmp_path / name, [], library=json.dumps(library)))


def _count(db, table):
    return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


@pytest.mark.parametrize("key", archive_format._LIBRARY_KEYS)
@pytest.mark.parametrize("bad", [1, "x", [], None])
def test_a_non_object_entry_is_refused(tmp_path, key, bad):
    # The new per-entry message, not the location tree's older guard, which
    # also says "is not an object" and would keep the locations cases green.
    with pytest.raises(archive_format.ArchiveError, match=r"entry \d+ of \w+ is not an object"):
        with _reader(tmp_path, {key: [bad]}) as reader:
            reader.library


@pytest.mark.parametrize("key", ["tags", "borrowers", "series"])
@pytest.mark.parametrize("name", [{"x": 1}, 5, ["a"]])
def test_a_non_text_name_is_refused(tmp_path, key, name):
    with pytest.raises(archive_format.ArchiveError, match="is not text"):
        with _reader(tmp_path, {key: [{"name": name}]}) as reader:
            reader.library


@pytest.mark.parametrize("key", ["tags", "borrowers", "series"])
@pytest.mark.parametrize("entry", [{}, {"name": None}, {"name": "ok"}])
def test_an_absent_or_null_name_is_accepted(tmp_path, key, entry):
    with _reader(tmp_path, {key: [entry]}) as reader:
        assert reader.library[key] == [entry]


def test_a_tag_with_an_object_name_is_refused_before_any_write(db, tmp_path):
    before = _count(db, "tags")
    with pytest.raises(archive_format.ArchiveError):
        with _reader(tmp_path, {"tags": [{"name": {"x": 1}}]}) as reader:
            archive_apply.merge_archive(db, reader)
    assert _count(db, "tags") == before


def test_a_non_object_item_is_refused_before_any_write(db, tmp_path):
    before = _count(db, "items")
    with pytest.raises(archive_format.ArchiveError):
        with _reader(tmp_path, {"items": [5]}) as reader:
            archive_apply.merge_archive(db, reader)
    assert _count(db, "items") == before


@pytest.mark.parametrize("field", ["media_type", "isbn", "upc"])
@pytest.mark.parametrize("bad", [5, {"x": 1}, ["a"]])
def test_aliased_collisions_survives_a_non_text_identity(field, bad):
    library = {"items": [
        {"id": 1, "title": "A", field: bad},
        {"id": 2, "title": "B", field: bad},
    ]}
    assert archive_plan._aliased_collisions(library) == {}


@pytest.mark.parametrize("bad", [5, {"x": 1}, ["a"]])
def test_a_tag_with_a_non_text_media_type_imports_as_global(db, tmp_path, bad):
    library = {"tags": [{"name": "Cozy", "media_type": bad}],
               "items": [{"id": 1, "title": "T", "isbn": "9780000000125",
                          "tags": ["Cozy"]}]}
    with _reader(tmp_path, library) as reader:
        report = archive_apply.merge_archive(db, reader)
    assert report["errors"] == []
    assert report["imported"] == 1


def test_a_copy_without_departure_keys_and_one_with_nulls_read_alike():
    """Absent means an archive older than departures; null is what an export
    writes for a copy that is here. Both mean here (G87)."""
    nulls = {"left_on": None, "left_reason": None, "left_note": None}
    old, new = ({"copy_number": 1, "is_primary": 1, "position_order": 2, **extra}
                for extra in ({}, nulls))
    assert _validated_copies({"copies": [old]}) == _validated_copies({"copies": [new]})
    [copy] = _validated_copies({"copies": [new]})
    assert (copy["is_primary"], copy["position_order"], copy["left_on"]) == (1, 2, None)


# -- The reader's refusal messages go through gettext (G154) ----------------

def _truncated_library(tmp_path):
    """A zip whose library.json deflate stream is cut short."""
    p = _write_zip(tmp_path / "t.zip", [], library=json.dumps(
        {"tags": [{"name": f"tag {i}"} for i in range(200)]}))
    raw = bytearray(p.read_bytes())
    import zipfile
    with zipfile.ZipFile(p) as zf:
        info = zf.getinfo("library.json")
    start = info.header_offset + 30 + len(info.filename.encode())
    half = info.compress_size // 2
    # Zero the back half of the compressed stream: the inflater hits garbage.
    raw[start + half:start + info.compress_size] = b"\x00" * (info.compress_size - half)
    p.write_bytes(bytes(raw))
    return p


def _trigger_too_many(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.archive_reader.MAX_ENTRIES", 1)
    return _write_zip(tmp_path / "a.zip", [])


def _trigger_newer(tmp_path, monkeypatch):
    monkeypatch.setattr(archive_format, "FORMAT_VERSION", 0)
    return _write_zip(tmp_path / "a.zip", [])


def _trigger_too_large(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.archive_reader.MAX_JSON_SIZE", 1)
    return _write_zip(tmp_path / "a.zip", [])


def _trigger_damaged(tmp_path, monkeypatch):
    return _truncated_library(tmp_path)


def _trigger_not_json(tmp_path, monkeypatch):
    return _write_zip(tmp_path / "a.zip", [], library="{not json")


def _trigger_wrong_shape(tmp_path, monkeypatch):
    return _write_zip(tmp_path / "a.zip", [], library="[]")


def _trigger_not_a_list(tmp_path, monkeypatch):
    return _write_zip(tmp_path / "a.zip", [], library=json.dumps({"tags": 5}))


def _trigger_entry_not_object(tmp_path, monkeypatch):
    return _write_zip(tmp_path / "a.zip", [], library=json.dumps({"tags": [5]}))


def _trigger_name_not_text(tmp_path, monkeypatch):
    return _write_zip(tmp_path / "a.zip", [], library=json.dumps({"tags": [{"name": 5}]}))


@pytest.mark.parametrize("trigger", [
    _trigger_too_many, _trigger_newer, _trigger_too_large, _trigger_damaged,
    _trigger_not_json, _trigger_wrong_shape, _trigger_not_a_list,
    _trigger_entry_not_object, _trigger_name_not_text,
])
def test_a_reader_refusal_goes_through_gettext(tmp_path, monkeypatch, trigger):
    from app import i18n
    path = trigger(tmp_path, monkeypatch)
    monkeypatch.setattr(i18n, "gettext", lambda msgid: "@@" + msgid)
    with pytest.raises(archive_format.ArchiveError) as caught:
        with read_archive(path) as reader:
            reader.library
    assert str(caught.value).startswith("@@")


# -- A copy's integers are range-checked in the preflight (G85) -------------

_TABLES = ("items", "item_copies", "item_tags", "locations")


def _copy_item(**copy):
    entry = {"copy_number": 1, "location": "Only For This Copy"}
    entry.update(copy)
    return {"id": 1, "title": "Overflow", "media_type": "book", "owned": 1,
            "source": "manual", "copies": [entry]}


@pytest.mark.parametrize("field", ["copy_number", "position_order",
                                   "acquisition_price"])
@pytest.mark.parametrize("big", [10**30, 1 << 63], ids=["1e30", "2^63"])
def test_a_copy_integer_past_sqlite_range_is_refused_before_any_write(
    db, tmp_path, field, big
):
    library = {"items": [_copy_item(**{field: big})]}
    before = {t: _count(db, t) for t in _TABLES}

    with _reader(tmp_path, library) as reader:
        plan = archive_plan.plan_archive(db, reader)
        # A preflight refusal is an error here too, and notes no location.
        assert plan["summary"]["create"] == 0
        assert plan["summary"]["error_count"] == 1
        assert plan["summary"]["would_create"]["locations"] == []
        report = archive_apply.apply_plan(db, reader, plan)

    assert report["imported"] == 0
    assert len(report["errors"]) == 1
    assert field in report["errors"][0]
    assert {t: _count(db, t) for t in _TABLES} == before


def test_the_largest_position_order_is_accepted(db, tmp_path):
    library = {"items": [_copy_item(position_order=(1 << 63) - 1)]}
    with _reader(tmp_path, library) as reader:
        report = archive_apply.merge_archive(db, reader)
    assert report["errors"] == []
    assert report["imported"] == 1


@pytest.mark.parametrize("manifest,expected", [
    ({}, None),
    ({"library": None}, None),
    ({"library": 5}, None),
    ({"library": ""}, None),
    ({"library": "   "}, None),
    ({"library": "\ud800"}, None),
    ({"library": "  Smith Family  "}, "Smith Family"),
    ({"library": "x" * 150}, "x" * 100),
])
def test_library_label_normalises_an_untrusted_name(manifest, expected):
    from app.services.archive_reader import library_label
    assert library_label(manifest) == expected
