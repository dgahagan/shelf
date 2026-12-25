"""Recording, correcting and undoing a departure from the item page.

`routers/copy_departures.py` and the departure half of the copies block. The
rules themselves are pinned in `tests/test_copy_departure_rules.py`; here each
refusal is pinned by the channel a person can see (G145): the inline message of
a 200, or the exact `HX-Trigger` of a 404 or 409.
"""

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta
from html import unescape

import pytest

import app.config
from app import household
from app.database import get_db
from app.routers import copy_departures as departure_routes
from app.services import item_copies
from tests.conftest import (
    _insert_borrower,
    _insert_foreign_location,
    _insert_item,
    _insert_location,
)

NOTE = "To the school fair"
GIVEN = {"left_on": "2026-12-20", "reason": "donated", "note": NOTE}
LEFT = {"on": "2026-12-20", "reason": "donated", "note": NOTE}


def _tomorrow():
    return (date.today() + timedelta(days=1)).isoformat()


def _url(item, copy=None, tail=""):
    middle = f"/copies/{copy}" if copy else ""
    return f"/api/items/{item}{middle}/departure{tail}"


def _row(db, copy_id):
    return dict(db.execute("SELECT * FROM item_copies WHERE id = ?", (copy_id,)).fetchone())


def _item(db, item_id):
    return dict(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())


def _dump(db):
    return {t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY rowid")]
            for t in ("item_copies", "items", "list_items", "checkouts")}


def _trigger(resp):
    return json.loads(resp.headers["HX-Trigger"])


def _toast(message, kind="success"):
    return {"showToast": {"message": message, "type": kind}}


def _reload(message, copy_id):
    """The toast travels with the reload, and the focus goes to the copy's Edit."""
    return {"shelfReloadWithToast": {"target": "body", "message": message, "type": "success",
                                     "focus": f"copy-edit-{copy_id}"}}


def _tag(html, testid):
    """One element's own opening tag."""
    return re.search(rf'<[a-z]+\b[^>]*data-testid="{testid}"[^>]*>', html, re.S).group(0)


def _alert(html):
    return unescape(re.search(r'<p role="alert"[^>]*>([^<]*)</p>', html).group(1))


def _lend(db, item_id):
    db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)",
               (item_id, _insert_borrower(db, f"Reader {item_id}")))
    db.commit()


@pytest.fixture
def pair(db):
    """An owned item: copy 1, the primary, in the study; copy 2 in the loft."""
    # Offsets the ids, so an item id used as a copy id cannot pass by chance.
    decoy = _insert_item(db, title="Decoy", isbn="9780000020017", owned=1)
    item_copies.add_copy(db, decoy, {"location_id": None})
    item_copies.add_copy(db, decoy, {"location_id": None})
    study, loft = _insert_location(db, "Study"), _insert_location(db, "Loft")
    item = _insert_item(db, title="Two Copies", isbn="9780000020024", owned=1,
                        location_id=study)
    first = item_copies.add_copy(db, item, {"location_id": study})
    second = item_copies.add_copy(db, item, {"location_id": loft})
    db.commit()
    return {"item": item, "first": first, "second": second, "loft": loft,
            "study": study, "decoy": decoy}


@pytest.fixture
def only(db):
    """An owned item whose one copy has no location and no details."""
    item = _insert_item(db, title="One Copy", isbn="9780000020031", owned=1)
    copy = item_copies.add_copy(db, item, {"location_id": None})
    db.commit()
    return {"item": item, "copy": copy}


@pytest.fixture
def bare(db):
    """An owned item in the den, with no copy row (G86)."""
    den = _insert_location(db, "Den")
    item = _insert_item(db, title="No Copy", isbn="9780000020048", owned=1, location_id=den)
    db.commit()
    return {"item": item, "den": den}


def _depart(db, copy_id, **changes):
    item_copies.depart_copy(db, copy_id, **{**LEFT, **changes})
    db.commit()


class TestRecord:
    def test_the_primary_leaves_and_the_survivor_takes_its_place(self, editor_client, db, pair):
        resp = editor_client.post(_url(pair["item"], pair["first"]), data=GIVEN)

        assert resp.status_code == 200
        assert _trigger(resp) == _toast("Copy #1 recorded as gone")
        row = _row(db, pair["first"])
        assert (row["left_on"], row["left_reason"], row["left_note"], row["is_primary"]) == (
            "2026-12-20", "donated", NOTE, 0)
        assert _row(db, pair["second"])["is_primary"] == 1
        item = _item(db, pair["item"])
        assert (item["location_id"], item["owned"]) == (pair["loft"], 1)
        assert "Loft" in resp.text
        assert f'data-testid="departed-copy-{pair["first"]}"' in resp.text
        assert "Donated · 2026-12-20" in resp.text and NOTE in resp.text

    def test_the_form_is_blank_but_for_today(self, editor_client, pair):
        html = editor_client.get(_url(pair["item"], pair["second"])).text

        assert "Copy #2 has left" in html
        assert f'hx-post="{_url(pair["item"], pair["second"])}"' in html
        today = date.today().isoformat()
        assert f'value="{today}"' in _tag(html, "departure-date")
        assert f'max="{today}"' in _tag(html, "departure-date")
        assert " checked" not in html
        assert "departure-ownership" not in html
        assert "maxlength" not in html and "novalidate" in _tag(html, "departure-form")
        assert 'type="submit"' in _tag(html, "departure-save")
        assert [r for r in re.findall(r'name="reason" value="(\w+)"', html)] == [
            "donated", "sold", "gifted", "replaced", "lost"]

    def test_gone_reloads_the_page_and_ends_ownership(self, editor_client, db, only):
        form = editor_client.get(_url(only["item"], only["copy"])).text
        assert "departure-ownership" in form and " checked" not in form

        resp = editor_client.post(_url(only["item"], only["copy"]),
                                  data={**GIVEN, "ownership": "gone"})

        assert resp.status_code == 200
        assert _trigger(resp) == _reload(
            "Copy #1 recorded as gone. The item is no longer marked as owned.", only["copy"])
        assert f'id="copy-edit-{only["copy"]}"' in resp.text
        assert _item(db, only["item"])["owned"] == 0
        assert _row(db, only["copy"])["left_on"] == "2026-12-20"

    def test_kept_leaves_an_owned_item_with_no_copy(self, editor_client, db, only):
        resp = editor_client.post(_url(only["item"], only["copy"]),
                                  data={**GIVEN, "ownership": "kept"})
        assert _trigger(resp) == _toast("Copy #1 recorded as gone")
        assert _item(db, only["item"])["owned"] == 1

        page = editor_client.get(f"/item/{only['item']}")
        assert page.status_code == 200
        for html in (resp.text, page.text):
            assert "Location:" not in html
            assert 'data-testid="edit-copy-' not in html
            assert 'data-testid="item-left"' not in html
            assert f'data-testid="departed-copy-{only["copy"]}"' in html
            assert 'data-testid="add-copy"' in html

    def test_an_unowned_items_last_copy_is_not_asked_about(self, editor_client, db, only):
        db.execute("UPDATE items SET owned = 0 WHERE id = ?", (only["item"],))
        db.commit()
        assert "departure-ownership" not in editor_client.get(
            _url(only["item"], only["copy"])).text
        resp = editor_client.post(_url(only["item"], only["copy"]), data=GIVEN)
        assert _trigger(resp) == _toast("Copy #1 recorded as gone")

    def test_a_second_post_keeps_the_first_values(self, editor_client, db, pair):
        url = _url(pair["item"], pair["first"])
        editor_client.post(url, data=GIVEN)
        before = _dump(db)

        again = editor_client.post(url, data={**GIVEN, "reason": "sold", "note": "Other"})

        assert again.status_code == 404
        assert _trigger(again) == _toast("Copy not found", "error")
        assert _dump(db) == before

    def test_the_places_row_of_another_edition_is_refreshed(self, editor_client, db, pair):
        from app.services import media_groups
        media_groups.link_items(db, pair["item"], pair["decoy"], link_type="format")
        db.commit()
        left = editor_client.post(_url(pair["item"], pair["first"]), data=GIVEN)
        back = editor_client.post(_url(pair["item"], pair["first"], "/return"))
        assert "hx-swap-oob" in left.text and "hx-swap-oob" in back.text


class TestRefusals:
    @pytest.mark.parametrize("change, message", [
        ({"reason": ""}, "Choose why it left."),
        ({"reason": "stolen"}, "Choose why it left."),
        ({"left_on": ""}, "Enter a valid date."),
        ({"left_on": "2026-02-30"}, "Enter a valid date."),
        ({"left_on": "tomorrow"}, "The date cannot be in the future."),
        ({"note": "x" * 501}, "The note is too long (500 characters at most)."),
        ({"ownership": ""}, "This is the last copy. Say whether you still own it."),
        ({"ownership": "yes"}, "This is the last copy. Say whether you still own it."),
    ])
    def test_a_field_is_refused_on_the_form(self, editor_client, db, pair, only, bare,
                                            change, message):
        if change.get("left_on") == "tomorrow":
            change = {"left_on": _tomorrow()}
        data = {**GIVEN, "ownership": "kept", **change}
        _depart(db, pair["first"], on="2026-01-02", reason="sold", note="Old")
        before = _dump(db)
        urls = [_url(only["item"], only["copy"]), _url(bare["item"])]
        if "ownership" not in change:
            urls.append(_url(pair["item"], pair["first"], "/edit"))
        for url in urls:
            resp = editor_client.post(url, data=data)

            assert resp.status_code == 200, url
            assert "HX-Trigger" not in resp.headers
            assert _alert(resp.text) == message
            # What was typed is still there, and the form goes where it went.
            assert f'hx-post="{url}"' in resp.text
            assert f'value="{data["left_on"]}"' in _tag(resp.text, "departure-date")
            assert data["note"] in resp.text
            if data["reason"] == "donated":
                assert " checked" in _tag(resp.text, "departure-reason-donated")
            if data["ownership"] == "kept" and not url.endswith("/edit"):
                assert " checked" in _tag(resp.text, "departure-kept")
            assert _dump(db) == before

    def test_an_open_loan_refuses_the_last_copy(self, editor_client, db, only, bare):
        for item in (only["item"], bare["item"]):
            _lend(db, item)
        before = _dump(db)
        for url in (_url(only["item"], only["copy"]), _url(bare["item"])):
            resp = editor_client.post(url, data={**GIVEN, "ownership": "gone"})
            assert resp.status_code == 200
            assert _alert(resp.text) == "This item is on loan. Check it in first."
            assert " checked" in _tag(resp.text, "departure-gone")
            assert _dump(db) == before

    def test_a_form_opened_before_the_other_copy_left(self, editor_client, db, pair):
        url = _url(pair["item"], pair["second"])
        assert "departure-ownership" not in editor_client.get(url).text
        _depart(db, pair["first"])
        before = _dump(db)

        resp = editor_client.post(url, data={**GIVEN, "reason": "sold"})

        assert resp.status_code == 200
        assert _alert(resp.text) == "This is the last copy. Say whether you still own it."
        assert "departure-ownership" in resp.text
        assert " checked" in _tag(resp.text, "departure-reason-sold")
        assert _dump(db) == before

    def test_a_typed_note_is_escaped(self, editor_client, only):
        resp = editor_client.post(_url(only["item"], only["copy"]), data={
            **GIVEN, "note": "</textarea><script>x</script>"})
        assert "<script>" not in resp.text


class TestWithoutACopy:
    def test_the_copy_is_made_and_leaves(self, editor_client, db, bare):
        form = editor_client.get(_url(bare["item"])).text
        assert "This item has left" in form and "departure-ownership" in form

        resp = editor_client.post(_url(bare["item"]), data={**GIVEN, "ownership": "gone"})

        rows = db.execute("SELECT * FROM item_copies WHERE item_id = ?",
                          (bare["item"],)).fetchall()
        assert _trigger(resp) == _reload(
            "Copy #1 recorded as gone. The item is no longer marked as owned.", rows[0]["id"])
        assert [(r["left_on"], r["location_id"]) for r in rows] == [("2026-12-20", bare["den"])]
        assert _item(db, bare["item"])["owned"] == 0

    def test_a_stale_or_unfit_form_is_a_toast(self, editor_client, db, pair, bare):
        ebook = _insert_item(db, title="Ebook", isbn="9780000020055", owned=1,
                             media_type="ebook")
        db.commit()
        editor_client.post(_url(bare["item"]), data={**GIVEN, "ownership": "kept"})
        before = _dump(db)
        for item, message in (
            (pair["item"], "This item has a copy now. Use Edit on that copy."),
            (ebook, "This item has no physical copy to record."),
            (bare["item"], "This item has no physical copy to record."),
        ):
            for resp in (editor_client.get(_url(item)),
                         editor_client.post(_url(item), data={**GIVEN, "ownership": "gone"})):
                assert resp.status_code == 409
                assert _trigger(resp) == _toast(message, "error")
        assert _dump(db) == before

    def test_the_button_shows_only_where_an_object_can_leave(self, editor_client, db, bare, pair):
        no = [
            _insert_item(db, title="E", isbn="9780000020062", owned=1, media_type="ebook"),
            _insert_item(db, title="W", isbn="9780000020079", owned=0),
            _insert_item(db, title="A", isbn="9780000020086", owned=1, media_type="audiobook"),
            pair["item"],
        ]
        db.execute("UPDATE items SET abs_id = 'li_1' WHERE id = ?", (no[2],))
        db.commit()
        html = editor_client.get(f"/item/{bare['item']}").text
        assert f'hx-get="{_url(bare["item"])}"' in _tag(html, "item-left")
        for item in no:
            assert 'data-testid="item-left"' not in editor_client.get(f"/item/{item}").text


class TestCorrect:
    def test_the_form_holds_what_was_recorded(self, editor_client, db, only):
        _depart(db, only["copy"], note="\nFirst line\nsecond")
        html = editor_client.get(_url(only["item"], only["copy"])).text

        assert "Copy #1: correct the departure" in html
        assert f'hx-post="{_url(only["item"], only["copy"], "/edit")}"' in html
        assert " checked" in _tag(html, "departure-reason-donated")
        assert 'value="2026-12-20"' in _tag(html, "departure-date")
        # The parser drops one newline after the tag; the note's own survives.
        assert "\n\nFirst line\nsecond</textarea>" in html
        assert "departure-ownership" not in html

    def test_it_is_corrected_and_ownership_is_left_alone(self, editor_client, db, only):
        _depart(db, only["copy"])
        resp = editor_client.post(_url(only["item"], only["copy"], "/edit"), data={
            "left_on": "2026-12-01", "reason": "lost", "note": "", "ownership": "gone"})

        assert _trigger(resp) == _toast("Departure saved")
        row = _row(db, only["copy"])
        assert (row["left_on"], row["left_reason"], row["left_note"]) == (
            "2026-12-01", "lost", None)
        assert _item(db, only["item"])["owned"] == 1
        assert "Lost · 2026-12-01" in resp.text

    def test_a_copy_that_is_here_has_nothing_to_correct_or_undo(self, editor_client, db, pair):
        before = _dump(db)
        for tail in ("/edit", "/return"):
            resp = editor_client.post(_url(pair["item"], pair["first"], tail), data=GIVEN)
            assert resp.status_code == 404
            assert _trigger(resp) == _toast("Copy not found", "error")
        assert _dump(db) == before


class TestPutBack:
    def test_a_copy_comes_back_once(self, editor_client, db, pair):
        _depart(db, pair["first"])
        url = _url(pair["item"], pair["first"], "/return")

        resp = editor_client.post(url)

        assert _trigger(resp) == _toast("Copy #1 is back")
        row = _row(db, pair["first"])
        assert (row["left_on"], row["left_reason"], row["left_note"], row["location_id"]) == (
            None, None, None, pair["study"])
        assert 'data-testid="departed-list"' not in resp.text
        assert editor_client.post(url).status_code == 404

    def test_an_unowned_item_is_owned_again_and_the_page_reloads(self, editor_client, db, only):
        editor_client.post(_url(only["item"], only["copy"]), data={**GIVEN, "ownership": "gone"})

        resp = editor_client.post(_url(only["item"], only["copy"], "/return"))

        assert _trigger(resp) == _reload(
            "Copy #1 is back, and the item is marked as owned again.", only["copy"])
        assert _item(db, only["item"])["owned"] == 1
        # Neither a location nor a detail, and still editable.
        assert f'data-testid="edit-copy-{only["copy"]}"' in resp.text


class TestAnotherLibrarysLocation:
    """A row saved before 0.154.1 can name a location of another library. It
    counts as no location, and no route answers it with a 500."""

    def _file_at_theirs(self, db, copy_id):
        db.execute("UPDATE item_copies SET location_id = ?, position_order = 5 WHERE id = ?",
                   (_insert_foreign_location(db), copy_id))
        db.commit()

    def _placed(self, db, copy_id):
        row = _row(db, copy_id)
        return row["is_primary"], row["location_id"], row["position_order"]

    def test_the_survivor_ends_up_with_no_location(self, editor_client, db, pair):
        self._file_at_theirs(db, pair["second"])

        resp = editor_client.post(_url(pair["item"], pair["first"]), data=GIVEN)

        assert resp.status_code == 200
        assert self._placed(db, pair["second"]) == (1, None, None)
        assert _item(db, pair["item"])["location_id"] is None

    def test_the_only_copy_is_put_back_with_no_location(self, editor_client, db, only):
        _depart(db, only["copy"])
        self._file_at_theirs(db, only["copy"])

        resp = editor_client.post(_url(only["item"], only["copy"], "/return"))

        assert resp.status_code == 200
        assert self._placed(db, only["copy"]) == (1, None, None)
        assert _item(db, only["item"])["location_id"] is None

    def test_a_secondary_is_put_back_as_it_was(self, editor_client, db, pair):
        _depart(db, pair["second"])
        self._file_at_theirs(db, pair["second"])
        stored = _row(db, pair["second"])["location_id"]

        resp = editor_client.post(_url(pair["item"], pair["second"], "/return"))

        assert resp.status_code == 200
        assert "No location</span>" in resp.text and "Theirs" not in resp.text
        assert f"location_filter={stored}" not in resp.text
        assert self._placed(db, pair["second"]) == (0, stored, 5)
        assert _item(db, pair["item"])["location_id"] == pair["study"]


class TestTheBlock:
    def test_every_edit_button_has_the_one_id_of_its_copy(self, editor_client, db, pair, only):
        """A reload sends the focus to this id, so live or gone it is the same
        name, and it is on the page once."""
        def ids(item_id):
            html = editor_client.get(f"/item/{item_id}").text
            return re.findall(r'id="copy-edit-(\d+)"', html), html

        both = [str(pair["first"]), str(pair["second"])]
        assert sorted(ids(pair["item"])[0]) == sorted(both)  # a list
        _depart(db, pair["first"])
        found, html = ids(pair["item"])  # one gone, one placed
        assert sorted(found) == sorted(both)
        assert f'id="copy-edit-{pair["first"]}"' in _tag(html, f"edit-departure-{pair['first']}")
        assert f'id="copy-edit-{pair["second"]}"' in _tag(html, f"edit-copy-{pair['second']}")
        assert ids(only["item"])[0] == [str(only["copy"])]  # no location

    def test_a_lone_copy_with_nothing_recorded_offers_an_editor_edit(self, editor_client, only):
        html = editor_client.get(f"/item/{only['item']}").text
        assert f'data-testid="edit-copy-{only["copy"]}"' in html
        panel = editor_client.get(f"/api/items/{only['item']}/copies/{only['copy']}/edit").text
        assert f'hx-get="{_url(only["item"], only["copy"])}"' in _tag(
            panel, f"copy-left-{only['copy']}")

    @pytest.mark.parametrize("column, value, shown", [
        ("copy_barcode", "COPY-9", "COPY-9"),
        ("missing_since", "2026-12-01", "missing since 2026-12-01"),
    ])
    def test_a_viewer_sees_a_lone_copys_barcode_or_missing_mark(
            self, viewer_client, db, only, column, value, shown):
        db.execute(f"UPDATE item_copies SET {column} = ? WHERE id = ?", (value, only["copy"]))
        db.commit()
        html = viewer_client.get(f"/item/{only['item']}").text
        assert "No location" in html and shown in html

    def test_an_editors_row_carries_the_note_and_named_controls(self, editor_client, db, only):
        _depart(db, only["copy"])
        html = editor_client.get(f"/item/{only['item']}").text
        assert 'id="item-copies" class="col-span-2"' in html
        assert NOTE in html
        note = _tag(html, f"departed-note-{only['copy']}")
        assert "whitespace-pre-wrap" in note and "wrap-anywhere" in note
        edit = _tag(html, f"edit-departure-{only['copy']}")
        back = _tag(html, f"put-back-copy-{only['copy']}")
        assert 'aria-label="Edit the departure of copy #1"' in edit
        assert 'aria-label="Put back copy #1"' in back
        assert f'hx-get="{_url(only["item"], only["copy"])}"' in edit
        assert f'hx-post="{_url(only["item"], only["copy"], "/return")}"' in back

    def test_a_viewer_sees_the_list_without_note_or_controls(self, viewer_client, db, only):
        _depart(db, only["copy"])
        html = viewer_client.get(f"/item/{only['item']}").text
        assert 'id="item-copies" class="col-span-2"' in html
        assert "No longer here" in html and "Donated · 2026-12-20" in html
        assert NOTE not in html
        assert "departed-note-" not in html
        assert "/departure" not in html and "put-back-copy" not in html


def _routes(item, copy):
    return [("GET", _url(item)), ("POST", _url(item)),
            ("GET", _url(item, copy)), ("POST", _url(item, copy)),
            ("POST", _url(item, copy, "/edit")), ("POST", _url(item, copy, "/return"))]


class TestReach:
    def test_a_viewer_is_refused_on_every_route(self, viewer_client, db, pair, bare):
        _depart(db, pair["first"])
        before = _dump(db)
        for item, copy in ((pair["item"], pair["first"]), (pair["item"], pair["second"]),
                           (bare["item"], 1)):
            for method, url in _routes(item, copy):
                resp = viewer_client.request(method, url, data={**GIVEN, "ownership": "gone"})
                assert resp.status_code == 403, (method, url)
                assert NOTE not in resp.text
        assert _dump(db) == before

    def test_each_route_reaches_its_own_handler(self, client):
        """An earlier route with the same shape would answer instead (G119)."""
        from starlette.routing import Match

        from app.main import app
        found = []
        for method, path in _routes(3, 4):
            scope = {"type": "http", "method": method, "path": path, "root_path": ""}
            found.append(next(r.endpoint for r in app.router.routes if hasattr(r, "matches")
                              and r.matches(scope)[0] == Match.FULL))
        assert [f"{f.__module__}.{f.__name__}" for f in found] == [
            f"app.routers.copy_departures.{name}" for name in (
                "item_form", "record_item", "copy_form", "record_copy",
                "correct_copy", "return_copy")]

    @pytest.mark.parametrize("data", [{**GIVEN, "ownership": "gone"}, {"reason": "stolen"}])
    def test_a_foreign_or_mismatched_id_answers_as_a_missing_one(
            self, editor_client, db, pair, only, data):
        """A bad field too: it must not be judged before the row is found."""
        _depart(db, pair["first"])
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        db.commit()
        with household.household_scope(2), get_db() as other:
            foreign = _insert_item(other, title="Theirs", isbn="9780000020093", owned=1,
                                   household_id=2)
            here = item_copies.add_copy(other, foreign, {"location_id": None})
            gone = item_copies.add_copy(other, foreign, {"location_id": None})
            item_copies.depart_copy(other, gone, **LEFT)
            other.commit()
        before = _dump(db)

        def answers(item, copy):
            replies = [editor_client.request(m, u, data=data) for m, u in _routes(item, copy)]
            return [(r.status_code, r.text, r.headers.get("HX-Trigger")) for r in replies]

        missing = answers(999999, 999999)
        assert {a[0] for a in missing} == {404}
        assert answers(foreign, here) == answers(foreign, gone) == missing

        # Under an item of this household, so only the four copy routes apply.
        no_such_copy = answers(only["item"], 999999)[2:]
        assert {a[0] for a in no_such_copy} == {404}
        for copy in (here, gone, pair["first"], pair["second"]):
            assert answers(only["item"], copy)[2:] == no_such_copy
        assert _dump(db) == before


@pytest.mark.parametrize("route", ["record_item", "record_copy", "correct_copy", "return_copy"])
def test_each_post_reads_its_rows_under_the_write_lock(admin_client, db, monkeypatch, route):
    """G18: the live-copy count, the loan and the ownership decide the write.

    Read before the lock, two requests could each see the other's copy as the
    one that stays, and take both without the ownership question. At the
    route's first statement on the rows, a rival writer must be locked out.
    """
    item = _insert_item(db, title="Lockable", isbn="9780000001030")
    db.commit()
    if route == "record_item":
        url, data = _url(item), {**GIVEN, "ownership": "gone"}
    else:
        copy = item_copies.add_copy(db, item)
        item_copies.add_copy(db, item)
        if route != "record_copy":
            item_copies.depart_copy(db, copy, **LEFT)
        db.commit()
        tail = {"record_copy": "", "correct_copy": "/edit", "return_copy": "/return"}[route]
        url, data = _url(item, copy, tail), GIVEN

    probes = []
    real_get_db = departure_routes.get_db

    class LockProbingConnection:
        """Passes everything through, but tries the lock at the first row read."""

        def __init__(self, conn):
            self._conn = conn

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def execute(self, sql, *args, **kwargs):
            if not probes and re.search(r"\b(items|item_copies|items_live|copies_live)\b", sql):
                rival = sqlite3.connect(str(app.config.DATABASE_PATH), timeout=0)
                try:
                    rival.execute("BEGIN IMMEDIATE")
                    probes.append("acquired")
                    rival.rollback()
                except sqlite3.OperationalError as exc:
                    probes.append(str(exc))
                finally:
                    rival.close()
            return self._conn.execute(sql, *args, **kwargs)

    @contextmanager
    def probing_get_db():
        with real_get_db() as conn:
            yield LockProbingConnection(conn)

    monkeypatch.setattr(departure_routes, "get_db", probing_get_db)
    resp = admin_client.post(url, data=data)

    assert resp.status_code == 200
    assert "HX-Trigger" in resp.headers  # it saved; a refused form carries none
    assert probes == ["database is locked"]


class TestTheFocusAfterADeparture:
    """The toast stays in HX-Trigger; the element that takes the focus comes
    after settle. A reload carries its own focus, so it sends no second one."""

    @staticmethod
    def _names(resp, copy):
        assert json.loads(resp.headers["HX-Trigger-After-Settle"]) == {
            "shelfFocus": {"target": "body", "id": f"copy-edit-{copy}"}}
        assert "showToast" in _trigger(resp)
        assert resp.text.count(f' id="copy-edit-{copy}"') == 1

    def test_record_correct_and_put_back_name_that_copy(self, editor_client, pair):
        url = _url(pair["item"], pair["first"])
        self._names(editor_client.post(url, data=GIVEN), pair["first"])
        self._names(editor_client.post(url + "/edit", data={**GIVEN, "reason": "sold"}), pair["first"])
        self._names(editor_client.post(url + "/return"), pair["first"])

    def test_an_item_with_no_copy_row_names_the_row_it_got(self, editor_client, db, bare):
        resp = editor_client.post(_url(bare["item"]), data={**GIVEN, "ownership": "kept"})
        [(copy,)] = [tuple(r) for r in db.execute(
            "SELECT id FROM item_copies WHERE item_id = ?", (bare["item"],))]
        self._names(resp, copy)

    def test_a_reload_carries_its_own_focus_only(self, editor_client, only):
        url = _url(only["item"], only["copy"])
        for resp in (editor_client.post(url, data={**GIVEN, "ownership": "gone"}),
                     editor_client.post(url + "/return")):
            assert _trigger(resp)["shelfReloadWithToast"]["focus"] == f"copy-edit-{only['copy']}"
            assert "HX-Trigger-After-Settle" not in resp.headers

    def test_the_form_and_a_refusal_name_nothing(self, editor_client, pair):
        url = _url(pair["item"], pair["first"])
        for resp in (editor_client.get(url), editor_client.post(url, data={}),
                     editor_client.post(url + "/edit", data=GIVEN)):
            assert "HX-Trigger-After-Settle" not in resp.headers

    def test_cancel_says_which_copy_it_came_from(self, editor_client, pair, bare):
        cancel = _tag(editor_client.get(_url(pair["item"], pair["first"])).text, "departure-cancel")
        assert f'hx-get="/api/items/{pair["item"]}/copies?copy={pair["first"]}"' in cancel
        cancel = _tag(editor_client.get(_url(bare["item"])).text, "departure-cancel")
        assert f'hx-get="/api/items/{bare["item"]}/copies"' in cancel
