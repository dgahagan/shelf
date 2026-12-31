"""The tags of a series follow its name: rename, merge, Remove all, and moving
out the last book (#342)."""

import re
from urllib.parse import quote

import pytest

from app.database import get_db
from app.services import item_write, series_defaults, tags as tags_svc
from tests.conftest import _insert_item

OLD, NEW = "Dune Saga", "Dune / Chronicles"


def _give(db, series, *names):
    for name in names:
        series_defaults.add_tag(db, series, name)


def _state(*items):
    """(tags of OLD, tags of NEW, [tags of each item])."""
    with get_db() as db:
        def names(rows):
            return [r["name"] for r in rows]
        return (names(series_defaults.tags_of(db, OLD)), names(series_defaults.tags_of(db, NEW)),
                [names(tags_svc.get_item_tags(db, i)) for i in items])


def _all_tags():
    with get_db() as db:
        return [t["name"] for t in tags_svc.get_all_tags(db)]


def _post(client, name, action, **data):
    body = client.post(f"/api/series/{quote(name, safe='')}/{action}", data=data).json()
    assert body["ok"] is True, body
    return body


def _book(db, title, series, **kwargs):
    return _insert_item(db, title=title, isbn=None, series_name=series, **kwargs)


@pytest.mark.parametrize("typed", [OLD, "dune SAGA"])
def test_a_rename_to_a_free_name_moves_the_tags(editor_client, db, typed):
    book = _book(db, "Dune", " Dune Saga ")
    _give(db, OLD, "Fantasy")
    db.commit()
    _post(editor_client, typed, "rename", new_name=NEW)
    assert _state(book) == ([], ["Fantasy"], [[]])


def test_the_tags_left_behind_by_an_emptied_series_do_not_win(editor_client, db):
    """Nothing is in the target, so its name is free: a sync that emptied it
    left tags there, and they must not replace the ones that are in use."""
    book = _book(db, "Dune", OLD)
    _give(db, OLD, "Fantasy")
    _give(db, NEW, "Stale")
    db.commit()
    _post(editor_client, OLD, "rename", new_name=NEW)
    assert _state(book) == ([], ["Fantasy"], [[]])
    assert _all_tags() == ["Fantasy"]


def test_a_merge_onto_a_series_with_tags_is_a_join_by_hand(editor_client, db):
    moved, there = _book(db, "Dune", OLD), _book(db, "Messiah", NEW)
    trashed = _book(db, "Heretics", OLD)
    item_write.trash_item(db, trashed)
    _give(db, OLD, "Mine")
    _give(db, NEW, "Fantasy", "Signed")
    tags_svc.attach_tags(db, moved, ["Signed"])
    tags_svc.detach_tags(db, moved, tags_svc.tag_ids_for_names(db, ["Signed"]))
    db.commit()
    assert _post(editor_client, OLD, "rename", new_name=NEW)["merged"] is True
    both = ["Fantasy", "Signed"]
    assert _state(moved, trashed, there) == ([], both, [both, both, []])
    assert _all_tags() == both  # "Mine" had no other use


def test_a_merge_onto_a_series_without_tags_brings_them_and_tags_no_book(editor_client, db):
    moved, there = _book(db, "Dune", OLD), _book(db, "Messiah", NEW)
    _give(db, OLD, "Fantasy")
    db.commit()
    _post(editor_client, OLD, "rename", new_name=NEW)
    assert _state(moved, there) == ([], ["Fantasy"], [[], []])


def test_a_refused_rename_changes_no_tag(editor_client, db):
    _give(db, OLD, "Fantasy")
    _give(db, NEW, "Other")
    db.commit()
    assert editor_client.post(f"/api/series/{quote(OLD)}/rename",
                              data={"new_name": NEW}).json()["ok"] is False
    assert _state() == (["Fantasy"], ["Other"], [])


def test_remove_all_drops_the_tags_of_the_series_and_keeps_the_books_own(editor_client, db):
    book = _book(db, "Dune", OLD)
    _give(db, OLD, "Fantasy", "Alone")
    tags_svc.attach_tags(db, book, ["Fantasy"])
    db.commit()
    _post(editor_client, OLD, "remove-all")
    assert _state(book) == ([], [], [["Fantasy"]])
    assert _all_tags() == ["Fantasy"]  # no item and no series used "Alone"


@pytest.mark.parametrize("how", ["edit", "bulk"])
def test_moving_out_the_last_book_drops_them(admin_client, db, how):
    first, last = _book(db, "Dune", OLD), _book(db, "Messiah", OLD)
    _give(db, OLD, "Fantasy")
    db.commit()

    def move(item):
        if how == "edit":
            admin_client.post(f"/api/items/{item}", data={"series_name": "Else"},
                              follow_redirects=False)
        else:
            admin_client.post("/api/items/bulk-update", json={
                "item_ids": [item], "updates": {"series_name": "Else"}})

    move(first)
    assert _state()[0] == ["Fantasy"]
    move(last)
    assert _state()[0] == []
    assert _all_tags() == []


def test_a_book_in_trash_still_holds_the_series(admin_client, db):
    kept, last = _book(db, "Dune", OLD), _book(db, "Messiah", OLD)
    item_write.trash_item(db, kept)
    _give(db, OLD, "Fantasy")
    db.commit()
    admin_client.post(f"/api/items/{last}", data={"series_name": ""}, follow_redirects=False)
    assert _state()[0] == ["Fantasy"]


@pytest.mark.parametrize("page", ["/series", "/series?q=dune", "/series/Dune%20Saga"])
def test_the_page_names_the_tags_of_each_series_for_the_merge_warning(editor_client, db, page):
    """`mergeDropsTags` in components-item.js compares the ids."""
    for n, series in enumerate((" Dune Saga ", NEW, "Bare Dune")):
        _book(db, f"Dune {n}", series)
    _give(db, "dune saga", "Fantasy", "Sand")
    _give(db, NEW, "Fantasy")
    db.commit()
    ids = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM tags")}
    options = re.findall(r'<option value="([^"]+)"(?: data-tag-ids="([^"]*)")?></option>',
                         editor_client.get(page).text.split('id="series-names"')[1])
    assert dict(options) == {"Dune Saga": f"{ids['Fantasy']} {ids['Sand']}", NEW: str(ids["Fantasy"]), "Bare Dune": ""}
