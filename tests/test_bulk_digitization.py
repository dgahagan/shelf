"""POST /api/digitization/bulk and the Browse bulk bar's group for it.

What was written is read from the physical table, outside every scope. One
`TestClient` (G173): every user is created first, and each test switches
identity with `signed_in`.
"""

import sqlite3
from contextlib import contextmanager

import pytest

import app.config
from app import household
from app.database import get_db
from app.routers import digitization as route
from tests.conftest import _create_user, _insert_item, _insert_location, signed_in
from tests.test_features_gate import _set, off

BULK = "/api/digitization/bulk"
NOTHING_FITS = ("Only owned DVDs, CDs, vinyl and cassettes take this, "
                "so nothing was changed.")
LEFT_ONE = "1 was left alone: only owned DVDs, CDs, vinyl and cassettes take this."
LEFT_MANY = "{} were left alone: only owned DVDs, CDs, vinyl and cassettes take this."
GROUP = 'data-testid="bulk-digitization"'


@pytest.fixture
def people(client):
    return {
        "owner": _create_user("owner", "password123", "Owner", "admin"),
        "member": _create_user("member", "password123", "Member", "editor"),
        "viewer": _create_user("viewer", "password123", "Viewer", "viewer"),
    }


@pytest.fixture
def member(client, people):
    """The client, signed in as an editor: the least role that may write."""
    signed_in(client, people["member"])
    return client


def _item(title="Disc", media_type="cd", owned=1, **columns):
    with household.household_scope(None), get_db() as db:
        item_id = _insert_item(db, title=title, isbn=None, media_type=media_type,
                               owned=owned, **columns)
        db.commit()  # G48
    return item_id


def _sql(statement, *params):
    with household.household_scope(None), get_db() as db:
        rows = [tuple(r) for r in db.execute(statement, params)]
        db.commit()
    return rows


def _stored(item_id):
    [row] = _sql("SELECT digitization, digitization_note FROM items WHERE id = ?", item_id)
    return row


def _row(item_id):
    [row] = _sql("SELECT * FROM items WHERE id = ?", item_id)
    return row


def _post(client, ids, state="done", **extra):
    return client.post(BULK, json={"item_ids": ids, "state": state, **extra})


def _mixed():
    """Two CDs that fit, and the three kinds of item that do not."""
    return {
        "cd_a": _item("Disc A", digitization_note="box 1"),
        "cd_b": _item("Disc B", digitization="skipped"),
        "wish": _item("Wished", owned=0, wishlisted=True, digitization="verified"),
        "book": _item("Novel", media_type="book", digitization="verified",
                      digitization_note="stray"),
        "album": _item("Album", media_type="digital_music", digitization="verified"),
    }


def test_the_discs_change_and_the_rest_stay_byte_for_byte(member):
    ids = _mixed()
    rest = {k: _row(v) for k, v in ids.items() if k not in ("cd_a", "cd_b")}
    resp = _post(member, list(ids.values()))
    assert resp.status_code == 200
    assert resp.json() == {
        "ok": True, "updated": 2, "left": 3,
        "message": "Updated 2 items. " + LEFT_MANY.format(3)}
    assert _stored(ids["cd_a"]) == ("done", "box 1")  # the note is not touched
    assert _stored(ids["cd_b"]) == ("done", None)
    assert {k: _row(ids[k]) for k in rest} == rest


def test_the_message_has_a_singular_and_a_plural_form(member):
    disc, book = _item("One"), _item("Novel", media_type="book")
    assert _post(member, [disc, book]).json()["message"] == "Updated 1 item. " + LEFT_ONE
    assert _post(member, [disc]).json()["message"] == "Updated 1 item."
    other = _item("Two")
    assert _post(member, [disc, other]).json()["message"] == "Updated 2 items."


def test_not_digitized_clears_the_state_and_leaves_the_note(member):
    disc = _item(digitization="verified", digitization_note="box 3")
    assert _post(member, [disc], state="todo").json()["updated"] == 1
    assert _stored(disc) == (None, "box 3")


def test_a_note_in_the_body_is_never_written(member):
    disc = _item(digitization_note="keep")
    assert _post(member, [disc], note="overwritten", digitization_note="x").json()["ok"]
    assert _stored(disc) == ("done", "keep")


def test_when_nothing_fits_nothing_is_written(member):
    ids = _mixed()
    chosen = [ids[k] for k in ("wish", "book", "album")]
    before = [_row(i) for i in chosen]
    resp = _post(member, chosen)
    assert resp.status_code == 200
    assert resp.json() == {"ok": False, "updated": 0, "left": 3, "message": NOTHING_FITS}
    assert [_row(i) for i in chosen] == before


@pytest.mark.parametrize("body", [
    {"item_ids": [True], "state": "done"},
    {"item_ids": ["1"], "state": "done"},
    {"item_ids": [0], "state": "done"},
    {"item_ids": [-1], "state": "done"},
    {"item_ids": [2 ** 63], "state": "done"},
    {"item_ids": [1.5], "state": "done"},
    {"item_ids": list(range(1, app.config.BULK_VISIBILITY_MAX + 2)), "state": "done"},
    {"item_ids": 1, "state": "done"},
    {"item_ids": "1", "state": "done"},
    {"item_ids": None, "state": "done"},
    {"state": "done"},
    {"item_ids": [], "state": "done"},
    {"item_ids": [1], "state": 1},
    {"item_ids": [1], "state": ["done"]},
    {"item_ids": [1], "state": ""},
    {"item_ids": [1], "state": "laserdisc"},
    {"item_ids": [1]},
    [1, 2],
    "done",
    None,
], ids=lambda b: repr(b)[:40])
def test_a_bad_body_is_refused_and_writes_nothing(member, body):
    disc = _item()
    assert disc == 1
    resp = member.post(BULK, json=body)
    assert resp.status_code == 400
    assert resp.json()["ok"] is False
    assert _stored(disc) == (None, None)


def test_a_body_that_is_not_json_is_refused(member):
    _item()
    for kwargs in ({"content": b"{not json", "headers": {"Content-Type": "application/json"}},
                   {"data": {"item_ids": "1", "state": "done"}}):
        assert member.post(BULK, **kwargs).status_code == 400
    assert _stored(1) == (None, None)


def test_the_largest_allowed_list_is_accepted(member):
    disc = _item()
    ids = [disc] + list(range(10_000, 10_000 + app.config.BULK_VISIBILITY_MAX - 1))
    assert _post(member, ids).json()["updated"] == 1


def test_a_trashed_item_is_not_written_or_counted(member):
    live, binned = _item("Live"), _item("Binned")
    _sql("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", binned)
    body = _post(member, [live, binned]).json()
    assert (body["updated"], body["left"]) == (1, 0)
    assert _stored(binned) == (None, None)


def test_another_librarys_item_is_not_written_or_counted(member):
    _sql("INSERT INTO households (id, name) VALUES (2, 'Second')")
    mine = _item("Mine", household_id=1)
    elsewhere = _item("Elsewhere", household_id=2)
    elsewhere_book = _item("Elsewhere book", media_type="book", household_id=2)
    body = _post(member, [mine, elsewhere, elsewhere_book]).json()
    assert (body["updated"], body["left"]) == (1, 0)
    assert _stored(elsewhere) == (None, None)


def test_status_reads_copies_and_tags_of_the_changed_items_are_unchanged(member, people):
    reader = people["member"]["id"]
    with household.household_scope(1), household.user_scope(reader), get_db() as db:
        disc = _insert_item(db, title="Alien", isbn=None, media_type="dvd", owned=1,
                            reading_status="read", date_finished="2026-03-04",
                            rating=8, state_user=reader)
        place = _insert_location(db, "Film shelf")
        db.execute("INSERT INTO item_copies (item_id, copy_number, is_primary, location_id) "
                   "VALUES (?, 1, 1, ?)", (disc, place))
        tag = db.execute("INSERT INTO tags (household_id, name) VALUES (1, 'Scary') "
                         "RETURNING id").fetchone()[0]
        db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (disc, tag))
        db.commit()

    def rest():
        return {table: _sql(f"SELECT * FROM {table} WHERE item_id = ? ORDER BY 1, 2", disc)
                for table in ("user_item_state", "user_reads", "item_copies", "item_tags")}

    before = rest()
    assert all(before.values()), before
    assert _post(member, [disc], state="verified").json()["updated"] == 1
    assert rest() == before


# --- who may, and the feature ---------------------------------------------------------


def test_a_viewer_is_refused_and_writes_nothing(client, people):
    disc = _item()
    signed_in(client, people["viewer"])
    assert _post(client, [disc]).status_code == 403
    assert _stored(disc) == (None, None)


def test_feature_off_refuses_hides_and_keeps(member):
    disc = _item(digitization="verified")
    assert GROUP in member.get("/browse").text
    off("digitization")
    assert _post(member, [disc]).status_code == 403
    assert GROUP not in member.get("/browse").text
    assert _stored(disc) == ("verified", None)
    _set("digitization", True)
    assert GROUP in member.get("/browse").text


@pytest.mark.parametrize("who,present", [("owner", True), ("member", True), ("viewer", False)])
def test_the_group_renders_by_role(client, people, who, present):
    signed_in(client, people[who])
    html = client.get("/browse").text
    assert (GROUP in html) is present
    assert ('data-testid="bulk-digitization-apply"' in html) is present


def test_the_groups_select_has_no_name_and_offers_the_four_states(member):
    html = member.get("/browse").text
    select = html.split('id="bulk-digitization-select"')[1].split("</select>")[0]
    assert 'name="' not in select.split(">")[0]
    values = [v.split('"')[0] for v in select.split('<option value="')[1:]]
    assert values == ["", "todo", "done", "verified", "skipped"]
    assert "Digitization (every disc)" in html


# --- the write lock -----------------------------------------------------------------


def test_the_selection_is_read_under_the_write_lock(member, monkeypatch):
    """G18: a rival writer is already locked out when the rows are first read."""
    disc = _item()
    probes = []
    real_get_db = route.get_db

    class LockProbingConnection:
        def __init__(self, conn):
            self._conn = conn

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def execute(self, sql, *args, **kwargs):
            result = self._conn.execute(sql, *args, **kwargs)
            if "FROM items_live" in sql:
                rival = sqlite3.connect(str(app.config.DATABASE_PATH), timeout=0)
                try:
                    rival.execute("BEGIN IMMEDIATE")
                    probes.append("acquired")
                    rival.rollback()
                except sqlite3.OperationalError as exc:
                    probes.append(f"locked: {exc}")
                finally:
                    rival.close()
            return result

    @contextmanager
    def probing_get_db():
        with real_get_db() as conn:
            yield LockProbingConnection(conn)

    monkeypatch.setattr(route, "get_db", probing_get_db)
    assert _post(member, [disc]).json()["updated"] == 1
    assert probes, "the rows were never read: the probe did not fire"
    assert probes[0].startswith("locked"), probes
