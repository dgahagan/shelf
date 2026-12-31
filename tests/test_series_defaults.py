"""The tags of a series and the record of removed tags: the service (#342)."""

import pytest

from app import household
from app.database import get_db
from app.services import series_defaults, tags as tags_svc
from tests.conftest import _insert_item


def _names(db, item_id):
    return [t["name"] for t in tags_svc.get_item_tags(db, item_id)]


def _series(db, name="Dune Saga"):
    return [t["name"] for t in series_defaults.tags_of(db, name)]


def _removed(db):
    return [tuple(r) for r in db.execute(
        "SELECT r.item_id, t.name FROM item_tags_removed r JOIN tags t ON t.id = r.tag_id "
        "ORDER BY r.item_id, t.name")]


def _tag_id(db, name):
    return tags_svc.tag_ids_for_names(db, [name])[0]


def test_case_and_outer_spaces_are_one_series_and_accents_are_not(db):
    series_defaults.add_tag(db, " Dune Saga ", "Fantasy")
    series_defaults.add_tag(db, "dune saga", "fantasy")
    series_defaults.add_tag(db, "Élan", "One")
    series_defaults.add_tag(db, "élan", "Two")
    assert _series(db) == _series(db, " DUNE saga ") == ["Fantasy"]
    assert (_series(db, "Élan"), _series(db, "élan")) == (["One"], ["Two"])
    assert db.execute("SELECT DISTINCT series_name FROM series_tags WHERE series_name LIKE 'dune%'"
                      ).fetchone()[0] == "Dune Saga"


def test_two_libraries_do_not_share_the_tags_of_a_name(db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    series_defaults.add_tag(db, "Dune Saga", "Ours")
    db.commit()
    with household.household_scope(2), get_db() as other:
        assert _series(other) == []
        series_defaults.add_tag(other, "Dune Saga", "Theirs")
        ours = other.execute("SELECT id FROM tags WHERE name = 'Ours'").fetchone()[0]
        assert not series_defaults.remove_tag(other, "Dune Saga", ours)
    assert _series(db) == ["Ours"]


def test_a_tag_only_a_series_has_is_no_orphan(db):
    item = _insert_item(db, series_name="Dune Saga")
    tags_svc.attach_tags(db, item, ["Fantasy", "Alone"])
    series_defaults.add_tag(db, "Dune Saga", "Fantasy")
    ids = [_tag_id(db, "Fantasy"), _tag_id(db, "Alone")]
    tags_svc.detach_tags(db, item, ids)
    tags_svc.gc_orphans(db, ids)
    assert _series(db) == ["Fantasy"]
    assert [t["name"] for t in tags_svc.get_all_tags(db)] == ["Fantasy"]
    # The last use of all: off the series, the tag goes.
    assert series_defaults.remove_tag(db, "dune saga", ids[0])
    assert tags_svc.get_all_tags(db) == []


@pytest.mark.parametrize("enforced", ["ON", "OFF"])
def test_deleting_a_tag_takes_it_off_series_and_records(db, enforced):
    item = _insert_item(db)
    tags_svc.attach_tags(db, item, ["Fantasy"])
    series_defaults.add_tag(db, "Dune Saga", "Fantasy")
    tag = _tag_id(db, "Fantasy")
    tags_svc.detach_tags(db, item, [tag])
    db.commit()
    db.execute(f"PRAGMA foreign_keys = {enforced}")
    tags_svc.delete_tag(db, tag)
    for table in ("tags", "series_tags", "item_tags_removed"):
        assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table


def test_the_item_page_and_the_bulk_bar_record_what_they_remove(editor_client):
    with get_db() as db:
        one, two = (_insert_item(db, title=t, isbn=None) for t in ("One", "Two"))
        for item in (one, two):
            tags_svc.attach_tags(db, item, ["Signed", "Keep"])
        signed = _tag_id(db, "Signed")
    assert editor_client.delete(f"/api/items/{one}/tags/{signed}").status_code == 200
    with get_db() as db:
        assert _removed(db) == [(one, "Signed")]
    # Every item, also one that no longer has the tag: only `two` changes.
    assert editor_client.post("/api/items/bulk-tags", json={
        "item_ids": [one, two], "remove": ["Keep"]}).json()["updated"] == 2
    with get_db() as db:
        # "Keep" had no use left, so the tag is gone and its records with it.
        assert _removed(db) == [(one, "Signed")]
        assert _names(db, two) == ["Signed"]
        series_defaults.add_tag(db, "Dune Saga", "Signed")
    editor_client.post("/api/items/bulk-tags", json={"item_ids": [one, two], "remove": ["Signed"]})
    with get_db() as db:
        assert _removed(db) == [(one, "Signed"), (two, "Signed")]
