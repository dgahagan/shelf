"""The tags of a series on its own page, and the three routes behind it (#342)."""

import json
import re
from html import unescape
from urllib.parse import quote

import pytest

from app import household
from app.database import get_db
from app.services import item_write, series_defaults, tags as tags_svc
from tests.conftest import _create_user, _insert_item, signed_in
from tests.test_features_gate import off

NAME = "Foo / Bar"
API = f"/api/series/{quote(NAME, safe='')}/tags"


def _books(db, *titles, series=NAME, **kwargs):
    return [_insert_item(db, title=t, isbn=None, series_name=series, **kwargs) for t in titles]


def _give(db, *names, series=NAME):
    for name in names:
        series_defaults.add_tag(db, series, name)


def _tags(*items):
    with get_db() as db:
        return [[t["name"] for t in tags_svc.get_item_tags(db, i)] for i in items]


def _series():
    with get_db() as db:
        return [t["name"] for t in series_defaults.tags_of(db, NAME)]


def _tag_id(name):
    with get_db() as db:
        return tags_svc.tag_ids_for_names(db, [name])[0]


def _page(client):
    resp = client.get(f"/series/{quote(NAME, safe='')}")
    assert resp.status_code == 200
    return resp.text


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]


def _apply_button(html):
    m = re.search(r'<button[^>]*data-testid="series-tags-apply"[^>]*>(.*?)</button>', html, re.S)
    return m and (unescape(re.search(r'hx-confirm="([^"]*)"', m.group(0)).group(1)), m.group(1).strip())


def test_adding_and_removing_change_the_series_and_no_book(editor_client, db):
    (book,) = _books(db, "One")
    db.commit()
    resp = editor_client.post(API, data={"name": "  Fantasy  "})
    assert resp.status_code == 200 and 'id="series-tags"' in resp.text and "Fantasy" in resp.text
    assert _toast(resp)["message"] == "Tag added: Fantasy"
    again = _toast(editor_client.post(API, data={"name": "fantasy"}))
    assert (again["message"], again["type"]) == ("This tag is there already: fantasy", "info")
    assert _series() == ["Fantasy"]
    assert _tags(book) == [[]]

    editor_client.post(f"{API}/apply")
    assert _tags(book) == [["Fantasy"]]
    assert editor_client.delete(f"{API}/{_tag_id('Fantasy')}").status_code == 200
    assert _series() == []
    assert _tags(book) == [["Fantasy"]]


def test_the_button_gives_the_tags_to_every_live_book_and_counts_what_changed(editor_client, db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    plain, half, full, private = _books(db, "Plain", "Half", "Full", "Private")
    db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (private,))
    (padded,) = _books(db, "Padded", series=" foo / bar ")
    (other,) = _books(db, "Other", series="Foo")
    (trashed,) = _books(db, "Trash")
    item_write.trash_item(db, trashed)
    (theirs,) = _books(db, "Theirs", household_id=2)
    _give(db, "Fantasy", "Signed")
    tags_svc.attach_tags(db, full, ["Fantasy", "Signed"])
    # Somebody took it off this one. The button says all books, so it returns.
    tags_svc.attach_tags(db, half, ["Fantasy", "Signed"])
    tags_svc.detach_tags(db, half, tags_svc.tag_ids_for_names(db, ["Signed"]))
    db.commit()

    question, label = _apply_button(_page(editor_client))
    assert question == "Add Fantasy, Signed to 4 books? Books that have them stay as they are."
    assert label == "Add to 4 books"

    resp = editor_client.post(f"{API}/apply")
    assert _toast(resp) == {"message": "Added the tags to 4 books", "type": "success"}
    both = ["Fantasy", "Signed"]
    assert _tags(plain, half, full, private, padded) == [both] * 5
    assert _tags(other, trashed) == [[], []]
    assert db.execute("SELECT COUNT(*) FROM item_tags WHERE item_id = ?", (theirs,)).fetchone()[0] == 0
    # Nothing is left to do: a line in place of the button.
    assert _apply_button(resp.text) is None
    assert "All books in this series have these tags." in resp.text
    assert _toast(editor_client.post(f"{API}/apply"))["message"] == "Added the tags to 0 books"


def test_one_book_is_singular(editor_client, db):
    _books(db, "One")
    _give(db, "Fantasy")
    db.commit()
    question, label = _apply_button(_page(editor_client))
    assert question.startswith("Add Fantasy to 1 book?")
    assert label == "Add to 1 book"
    assert _toast(editor_client.post(f"{API}/apply"))["message"] == "Added the tags to 1 book"


def test_a_name_and_a_tag_are_escaped(editor_client, db):
    _books(db, "One", series='A"<b>')
    _give(db, '"><i>x', series='A"<b>')
    db.commit()
    html = editor_client.get(f"/series/{quote('A\"<b>', safe='')}").text
    assert "<i>x" not in html
    assert f'/api/series/{quote("A\"<b>", safe="")}/tags/apply' in html


def test_with_no_tags_an_editor_sees_the_input_only(editor_client, db):
    _books(db, "One")
    db.commit()
    html = _page(editor_client)
    assert "Tags for this series" in html and 'list="series-tag-suggestions"' in html
    assert "A book that joins" not in html and _apply_button(html) is None


def test_a_viewer_sees_links_and_no_control(viewer_client, db):
    _books(db, "One")
    db.commit()
    assert "Tags for this series" not in _page(viewer_client)
    with get_db() as conn:
        _give(conn, "Fantasy")
    html = _page(viewer_client)
    section = html[html.index('id="series-tags"'):html.index('data-testid="series-card"')]
    assert "/browse?tag=Fantasy" in section
    assert not re.search(r"<button|<form|<input|hx-|book", section), section


@pytest.mark.parametrize("method, path, data", [
    ("POST", API, {"name": "New"}), ("DELETE", f"{API}/1", None), ("POST", f"{API}/apply", None)])
def test_who_may(client, db, method, path, data):
    (book,) = _books(db, "One")
    _give(db, "Fantasy")
    db.commit()

    def call():
        return client.request(method, path, data=data)

    signed_in(client, _create_user("v", "password123", "V", "viewer"))
    assert call().status_code == 403
    signed_in(client, _create_user("e", "password123", "E", "editor"))
    off("series")
    assert call().status_code == 403
    assert (_series(), _tags(book)) == (["Fantasy"], [[]])


def test_a_series_without_a_live_book_is_refused(editor_client, db):
    (book,) = _books(db, "One")
    _give(db, "Fantasy")
    item_write.trash_item(db, book)
    db.commit()
    for resp in (editor_client.post(API, data={"name": "New"}), editor_client.post(f"{API}/apply"),
                 editor_client.delete(f"{API}/{_tag_id('Fantasy')}")):
        assert resp.status_code == 404
        assert _toast(resp) == {"message": "Series not found", "type": "error"}
    assert _series() == ["Fantasy"]
    assert _toast(editor_client.post(API, data={"name": " "}))["type"] == "error"


def test_the_check_and_the_write_hold_the_lock(editor_client, db, monkeypatch):
    _books(db, "One")
    db.commit()
    seen = []
    real = series_defaults.has_books
    monkeypatch.setattr(series_defaults, "has_books",
                        lambda conn, name: seen.append(conn.in_transaction) or real(conn, name))
    editor_client.post(API, data={"name": "New"})
    assert seen == [True]


def test_another_librarys_tag_is_not_taken_off(editor_client, db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _books(db, "One")
    db.commit()
    with household.household_scope(2), get_db() as conn:
        _give(conn, "Theirs")
        theirs = tags_svc.tag_ids_for_names(conn, ["Theirs"])[0]
    assert editor_client.delete(f"{API}/{theirs}").status_code == 200
    assert db.execute("SELECT COUNT(*) FROM series_tags WHERE tag_id = ?", (theirs,)).fetchone()[0] == 1
