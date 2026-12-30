"""The portable archive carries the tags of a series (#342)."""

import json
import zipfile

import pytest

from app.services import series_defaults, tags as tags_svc
from app.services.archive import build_archive, merge_archive, plan_archive, read_archive
from tests.conftest import _insert_item
from tests.test_archive import _wipe_library, _write_zip

SAGA = "Dune Saga"


def _tags(db, name=SAGA):
    return [t["name"] for t in series_defaults.tags_of(db, name)]


def _give(db, name, *tags):
    for tag in tags:
        series_defaults.add_tag(db, name, tag)


def _exported(path):
    with zipfile.ZipFile(path) as zf:
        entries = json.loads(zf.read("library.json"))["series"]
    return {s["name"]: s["tags"] for s in entries}


def _import(db, path, mode="skip"):
    with read_archive(path) as reader:
        report = merge_archive(db, reader, mode=mode)
    db.commit()
    return report


def _plan(db, path):
    with read_archive(path) as reader:
        return plan_archive(db, reader, mode="skip")


def _hand_made(tmp_path, *series, **library):
    return _write_zip(tmp_path / "a.zip", [], library=json.dumps(
        {"items": [], "series": list(series), **library}))


def test_a_round_trip_carries_them_with_and_without_a_synopsis(admin_user, db):
    _insert_item(db, title="Dune", isbn=None, series_name=SAGA)
    _insert_item(db, title="Arrakis", isbn=None, series_name="Bare")
    db.execute("INSERT INTO series_meta (name, description) VALUES (?, 'About sand')", (SAGA,))
    db.execute("INSERT INTO series_meta (name, description) VALUES ('Untagged', 'x')")
    tags_svc.get_or_create_tag(db, "Fantasy", media_type="book")
    _give(db, SAGA, "Signed", "Fantasy")
    _give(db, "Bare", "Fantasy")  # no series_meta row of its own
    db.commit()
    path = build_archive(db)
    expected = {SAGA: ["Fantasy", "Signed"], "Bare": ["Fantasy"], "Untagged": []}
    assert _exported(path) == expected

    _wipe_library(db)
    for table in ("series_tags", "tags", "series_meta"):
        db.execute(f"DELETE FROM {table}")
    db.commit()
    for _ in range(2):  # the second import changes nothing
        assert _import(db, path)["errors"] == []
        assert _exported(build_archive(db)) == expected
    assert db.execute("SELECT description FROM series_meta WHERE name = ?", (SAGA,)).fetchone()[0] == "About sand"
    # The tag keeps its scope, and no book got one from its series.
    assert db.execute("SELECT media_type FROM tags WHERE name = 'Fantasy'").fetchone()[0] == "book"
    assert db.execute("SELECT COUNT(*) FROM item_tags").fetchone()[0] == 0


def test_a_series_that_has_tags_here_keeps_its_own(db, tmp_path):
    _give(db, SAGA, "Ours")
    db.execute("INSERT INTO series_meta (name, description) VALUES ('Known', 'Kept')")
    db.commit()
    path = _hand_made(tmp_path, {"name": " DUNE saga ", "tags": ["Theirs"]},
                      {"name": "Known", "tags": ["New"], "description": "Ignored"})
    names = _plan(db, path)
    assert "Theirs" not in json.dumps(names, default=str)
    _import(db, path)
    assert _tags(db) == ["Ours"]
    assert _tags(db, "Known") == ["New"]
    assert db.execute("SELECT description FROM series_meta WHERE name = 'Known'").fetchone()[0] == "Kept"


def test_the_preview_counts_a_tag_that_only_a_series_names(db, tmp_path):
    path = _hand_made(tmp_path, {"name": SAGA, "tags": ["Fantasy"]})
    assert "Fantasy" in json.dumps(_plan(db, path), default=str)
    assert tags_svc.get_all_tags(db) == []


@pytest.mark.parametrize("value, expected", [
    (None, []), ("Fantasy", []), ({"a": 1}, []), (7, []), ([], []),
    (["Fantasy", 7, None, ["x"], "  ", "fantasy "], ["Fantasy"]),
])
def test_a_value_that_is_no_list_of_names_is_ignored(db, tmp_path, value, expected):
    path = _hand_made(tmp_path, {"name": SAGA, "tags": value}, {"name": "Old file"})
    _plan(db, path)
    assert _import(db, path)["errors"] == []
    assert (_tags(db), _tags(db, "Old file")) == (expected, [])
