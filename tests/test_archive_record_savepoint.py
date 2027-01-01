"""Each archive record imports whole or not at all (plan archive-record-savepoint)."""

import pytest

from app import config, database, household
from app.database import get_db
from app.services import archive_apply, archive_plan, archive_values
from app.services.archive_apply import merge_archive
from app.services.archive_format import ArchiveSavepointError
from app.services.archive_reader import read_archive
from app.services.item_write import insert_item
from tests.test_archive import _JPEG, _zip_for
from tests.test_archive_fidelity import _PC98, _library, _node


@pytest.fixture(autouse=True)
def no_value_check(monkeypatch):
    """Off, so that a record with a bad value gets as far as its write and has something
    to roll back. `test_archive_fidelity` has the check."""
    monkeypatch.setattr(archive_values, "refused", lambda item: None)


def _user():
    with household.household_scope(None), get_db() as conn:
        uid = conn.execute(
            "INSERT INTO users (username, password, display_name, role) "
            "VALUES ('u', 'x', 'u', 'editor') RETURNING id").fetchone()[0]
        conn.execute(
            "INSERT INTO household_members (household_id, user_id, role) VALUES (1, ?, 'member')",
            (uid,))
    return uid


def _merge_as_user(path, mode="skip"):
    """Import under a real user scope: a read is refused without one."""
    uid = _user()
    with household.user_scope(uid), get_db() as conn, read_archive(path) as reader:
        report = merge_archive(conn, reader, mode=mode)
        conn.execute("COMMIT") if conn.in_transaction else None
    return uid, report


def _rows(sql, *args):
    with get_db() as conn:
        return [tuple(r) for r in conn.execute(sql, args)]


def test_string_id_record_imports_whole(tmp_path):
    """C4: an item with id "abc" keeps everything, history included."""
    library = {
        "items": [{
            "id": "abc", "title": "Whole", "media_type": "book",
            "visibility": "private", "deleted_at": "2020-01-02 03:04:05",
            "tags": ["one", "two"],
            "copies": [
                {"copy_number": 1, "location": "Den", "is_primary": 1},
                {"copy_number": 2, "location": "Attic", "is_primary": 0},
            ],
        }],
        "reads": [{"item_id": "abc", "outcome": "finished", "ended_at": "2019-05-01"}],
    }
    uid, report = _merge_as_user(_zip_for(tmp_path, library))
    assert report["errors"] == []
    assert report["trashed"] == 1
    items = _rows("SELECT id, visibility, deleted_at FROM items")
    assert len(items) == 1
    assert items[0][1] == "private"
    assert items[0][2].startswith("2020-01-02")
    assert _rows("SELECT COUNT(*) FROM item_tags WHERE item_id = ?", items[0][0]) == [(2,)]
    assert _rows("SELECT COUNT(*) FROM item_copies WHERE item_id = ?", items[0][0]) == [(2,)]
    assert _rows("SELECT item_id, user_id, ended_at FROM user_reads") == [(items[0][0], uid, "2019-05-01")]


def test_int_history_row_does_not_attach_to_a_string_id(tmp_path):
    """Accepted consequence (design 3): "5" and 5 no longer join."""
    library = {
        "items": [{"id": "5", "title": "Five", "media_type": "book"}],
        "reads": [{"item_id": 5, "outcome": "finished"}],
    }
    _uid, report = _merge_as_user(_zip_for(tmp_path, library))
    assert report["imported"] == 1
    assert _rows("SELECT COUNT(*) FROM user_reads") == [(0,)]


def test_preview_and_apply_agree_on_history_counts_for_string_ids(db, tmp_path):
    library = {
        "items": [{"id": "abc", "title": "A", "media_type": "book"}],
        "reads": [{"item_id": "abc", "outcome": "finished"},
                  {"item_id": 7, "outcome": "finished"}],
        "checkouts": [{"item_id": "abc", "borrower": "Bo"}],
    }
    path = _zip_for(tmp_path, library)
    with read_archive(path) as reader:
        plan = archive_plan.plan_archive(db, reader, mode="skip")
    s = plan["summary"]
    assert (s["reading_log"], s["checkouts"]) == (1, 1)
    assert "Bo" in [n if isinstance(n, str) else n.get("name") for n in s["would_create"]["borrowers"]]


def test_unhashable_history_item_id_is_a_non_match(db, tmp_path):
    library = {
        "items": [{"id": 1, "title": "A", "media_type": "book"}],
        "reads": [{"item_id": [1], "outcome": "finished"},
                  {"item_id": {"x": 1}, "outcome": "finished"},
                  {"item_id": 1, "outcome": "finished"}],
        "checkouts": [{"item_id": [1], "borrower": "Bo"}],
    }
    path = _zip_for(tmp_path, library)
    with read_archive(path) as reader:
        plan = archive_plan.plan_archive(db, reader, mode="skip")
    s = plan["summary"]
    assert (s["reading_log"], s["checkouts"]) == (1, 0)
    _uid, report = _merge_as_user(path)
    assert report["errors"] == []
    assert _rows("SELECT COUNT(*) FROM user_reads") == [(1,)]
    assert _rows("SELECT COUNT(*) FROM checkouts") == [(0,)]


# -- T8: each record runs inside a savepoint ----------------------------------

_TABLES = ("items", "item_copies", "item_tags", "locations", "game_platforms",
           "borrowers", "user_reads", "checkouts", "valuation_history", "tags")


def _physical(db):
    """Physical row counts, never the views: a partial write is invisible in
    the report by definition (G85)."""
    return {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in _TABLES}


_GARAGE = [_node("Garage", "Garage", None)]


def _rec(id_=1, title="Probe", **extra):
    rec = {"id": id_, "title": title, "media_type": "video_game", "platform": "pc98",
           "location": "Garage", "tags": ["probe-tag"]}
    rec.update(extra)
    return rec


def _admin_merge(db, path, mode="skip"):
    with read_archive(path) as ar:
        return merge_archive(db, ar, mode=mode, may_create_platforms=True)


def _late_failure(monkeypatch, title="Bad"):
    """Fail the record titled `title` after every write it makes — its tag
    link, location, platform, counters and cover decision all happen first
    (codex-R9: an insert-time failure reaches none of them)."""
    real = archive_apply._apply_record

    def wrapped(run, pos, item):
        landed = real(run, pos, item)
        if item.get("title") == title:
            raise RuntimeError("late failure")
        return landed

    monkeypatch.setattr(archive_apply, "_apply_record", wrapped)


_BIND_CLASS = [
    pytest.param({"publish_year": 10**30}, id="publish_year_1e30"),
    pytest.param({"publisher": {"x": 1}}, id="publisher_dict"),
]


@pytest.mark.parametrize("bad", _BIND_CLASS)
def test_a_create_that_fails_at_the_write_leaves_nothing(reader, db, tmp_path, bad):
    before = _physical(db)
    path = _library(tmp_path, items=[_rec(**bad)], locations=_GARAGE,
                    game_platforms=[_PC98])
    report = _admin_merge(db, path)
    assert report["imported"] == 0 and len(report["errors"]) == 1, report
    assert _physical(db) == before


@pytest.mark.parametrize("bad", _BIND_CLASS)
def test_an_update_that_fails_at_the_write_changes_nothing(reader, db, tmp_path, bad):
    """The matched row has no location, so a record that got further would
    create `Garage`, register pc98 and link the tag."""
    item_id = insert_item(db, {"title": "Probe", "media_type": "video_game",
                               "source": "test", "platform": "snes"})
    db.execute("COMMIT")
    row_before = tuple(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())
    before = _physical(db)
    path = _library(tmp_path, items=[_rec(**bad)], locations=_GARAGE,
                    game_platforms=[_PC98])
    report = _admin_merge(db, path, mode="update")
    assert report["updated"] == 0 and len(report["errors"]) == 1, report
    assert _physical(db) == before
    assert tuple(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()) == row_before


def test_b3_a_non_scalar_personal_value_leaves_nothing_and_a_corrected_retry_creates(
        reader, db, tmp_path):
    """B3, under a real user scope (codex-R8): `_personal_user` would refuse
    the record in the preflight without one, and the test would pass for the
    wrong reason. The value passes `validate_item_fields` and fails at
    `_write_personal`, after `items` is written."""
    before = _physical(db)
    bad = _library(tmp_path, name="bad.zip", locations=_GARAGE, game_platforms=[_PC98],
                   items=[_rec(date_started={"x": 1})])
    report = _admin_merge(db, bad)
    assert report["imported"] == 0 and len(report["errors"]) == 1, report
    # Reached the write, not refused for want of a user (`_personal_user`).
    assert "its field “date_started” has a value" in report["errors"][0], report
    assert _physical(db) == before
    good = _library(tmp_path, name="good.zip", locations=_GARAGE, game_platforms=[_PC98],
                    items=[_rec(date_started="2020-01-02")])
    report = _admin_merge(db, good)
    assert report["imported"] == 1 and report["errors"] == [], report


_ONE_CACHE = {
    # Each case names only its own cache's thing, so a rewind that misses
    # one cache reds that case for that cache's reason.
    "tag": {"media_type": "book", "tags": ["fresh"]},
    "location": {"media_type": "book", "location": "Garage"},
    "platform": {"media_type": "video_game", "platform": "pc98"},
}


@pytest.mark.parametrize("cache", sorted(_ONE_CACHE))
def test_the_record_after_a_rolled_back_one_is_whole(db, tmp_path, monkeypatch, cache):
    """Record 1 makes a new tag, shelf or platform and is rolled back;
    record 2 names the same one. It must exist once, and be record 2's."""
    _late_failure(monkeypatch)
    items = [{"id": 1, "title": "Bad", **_ONE_CACHE[cache]},
             {"id": 2, "title": "Good", **_ONE_CACHE[cache]}]
    path = _library(tmp_path, items=items, locations=_GARAGE, game_platforms=[_PC98])
    report = _admin_merge(db, path)
    assert report["errors"] == ["Archive item 1 ('Bad'): it could not be saved"], report
    assert report["imported"] == 1, report
    good = db.execute("SELECT id, location_id, platform FROM items WHERE title = 'Good'").fetchone()
    if cache == "tag":
        tags = db.execute("SELECT id FROM tags WHERE name = 'fresh'").fetchall()
        assert len(tags) == 1
        links = db.execute("SELECT tag_id FROM item_tags WHERE item_id = ?", (good["id"],)).fetchall()
        assert [r["tag_id"] for r in links] == [tags[0]["id"]]
    elif cache == "location":
        locs = db.execute("SELECT id FROM locations WHERE name = 'Garage'").fetchall()
        assert len(locs) == 1
        assert good["location_id"] == locs[0]["id"]
    else:
        assert good["platform"] == "pc98"
        assert db.execute("SELECT COUNT(*) FROM game_platforms WHERE slug = 'pc98'").fetchone()[0] == 1


def test_the_run_forgets_a_rolled_back_record(reader, db, tmp_path, monkeypatch):
    """Its ISBN warning, its counter, its `deselected` cover and its id_map
    entry all go with it: a read naming it attaches to nothing,
    not to the next item SQLite hands the reissued id."""
    _late_failure(monkeypatch)
    library = {
        "items": [
            {"id": 1, "title": "Bad", "media_type": "book", "isbn": "123",
             "cover": "covers/1.jpg"},
            {"id": 2, "title": "Good", "media_type": "book"},
        ],
        "reads": [{"item_id": 1, "outcome": "finished"}],
    }
    path = _zip_for(tmp_path, library, entries=[("covers/1.jpg", _JPEG)])
    with read_archive(path) as ar:
        plan = archive_plan.plan_archive(db, ar)
    with read_archive(path) as ar:
        report = archive_apply.apply_plan(db, ar, plan, {"covers": False})
    assert report["errors"] == ["Archive item 1 ('Bad'): it could not be saved"]
    assert (report["imported"], report["trashed"], report["restored"],
            report["skipped"], report["drifted"]) == (1, 0, 0, 0, 0)
    assert report["deselected"]["covers"] == 0
    assert db.execute("SELECT COUNT(*) FROM user_reads").fetchone()[0] == 0


def test_a_rolled_back_record_writes_no_cover_for_its_reissued_id(db, tmp_path, monkeypatch):
    """The cover rule: the file cannot roll back, and SQLite hands the
    rolled-back id to the next item, so the file waits for RELEASE."""
    _late_failure(monkeypatch)
    library = {"items": [
        {"id": 1, "title": "Bad", "media_type": "book", "cover": "covers/1.jpg"},
        {"id": 2, "title": "Good", "media_type": "book"},
    ]}
    path = _zip_for(tmp_path, library, entries=[("covers/1.jpg", _JPEG)])
    with read_archive(path) as ar:
        report = merge_archive(db, ar)
    assert report["imported"] == 1 and report["covers_installed"] == 0, report
    good = db.execute("SELECT id, cover_path FROM items WHERE title = 'Good'").fetchone()
    assert good["cover_path"] is None
    assert not (config.COVERS_DIR / f"{good['id']}.jpg").exists()


def test_a_released_record_still_installs_its_cover(db, tmp_path, monkeypatch):
    _late_failure(monkeypatch)
    library = {"items": [
        {"id": 1, "title": "Bad", "media_type": "book", "cover": "covers/1.jpg"},
        {"id": 2, "title": "Good", "media_type": "book", "cover": "covers/2.jpg"},
    ]}
    good_bytes = _JPEG + b"good"
    path = _zip_for(tmp_path, library, entries=[("covers/1.jpg", _JPEG),
                                                ("covers/2.jpg", good_bytes)])
    with read_archive(path) as ar:
        report = merge_archive(db, ar)
    assert report["covers_installed"] == 1, report
    good = db.execute("SELECT id FROM items WHERE title = 'Good'").fetchone()
    assert (config.COVERS_DIR / f"{good['id']}.jpg").read_bytes() == good_bytes


# -- the savepoint needs the outer transaction --------------------------------


def _statements(db):
    seen = []
    db.set_trace_callback(seen.append)
    return seen


def test_with_every_write_toggle_off_nothing_is_written_and_no_savepoint_taken(db, tmp_path):
    library = {"items": [{"id": 1, "title": "A", "media_type": "book", "tags": ["t"]}],
               "tags": [{"name": "t"}],
               "valuation_history": [{"total_value": 1, "priced_count": 1}]}
    path = _zip_for(tmp_path, library)
    with read_archive(path) as ar:
        plan = archive_plan.plan_archive(db, ar)
    before = _physical(db)
    seen = _statements(db)
    with read_archive(path) as ar:
        report = archive_apply.apply_plan(db, ar, plan, {
            "include_creates": False, "include_updates": False,
            "valuation_history": False})
    db.set_trace_callback(None)
    assert report["deselected"]["creates"] == 1, report
    assert _physical(db) == before
    assert db.in_transaction is False
    assert not [s for s in seen if "SAVEPOINT" in s.upper() or "BEGIN" in s.upper()]


def test_a_valuation_only_apply_runs_under_the_write_lock(db, tmp_path, monkeypatch):
    """The valuation section writes inside a savepoint, which needs the
    outer transaction: the lock is held from the registry read on."""
    import sqlite3

    library = {"items": [{"id": 1, "title": "A", "media_type": "book"}],
               "valuation_history": [{"total_value": 1, "priced_count": 1},
                                     {"total_value": 2, "priced_count": 2}]}
    path = _zip_for(tmp_path, library)
    with read_archive(path) as ar:
        plan = archive_plan.plan_archive(db, ar)
    assert not db.in_transaction
    real = archive_apply.get_game_platforms
    probed = []

    def probe(conn):
        rival = sqlite3.connect(config.DATABASE_PATH, timeout=0)
        try:
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                rival.execute("BEGIN IMMEDIATE")
        finally:
            rival.close()
        probed.append(True)
        return real(conn)

    monkeypatch.setattr(archive_apply, "get_game_platforms", probe)
    with read_archive(path) as ar:
        report = archive_apply.apply_plan(db, ar, plan, {
            "include_creates": False, "include_updates": False})
    assert probed == [True]
    assert report["errors"] == [], report
    assert db.execute("SELECT COUNT(*) FROM valuation_history").fetchone()[0] == 2


def test_a_caller_owned_transaction_is_left_open_and_uncommitted(db, tmp_path, monkeypatch):
    _late_failure(monkeypatch)
    library = {"items": [{"id": 1, "title": "Bad", "media_type": "book"},
                         {"id": 2, "title": "Good", "media_type": "book"}]}
    path = _zip_for(tmp_path, library)
    before = _physical(db)
    db.execute("BEGIN")
    with read_archive(path) as ar:
        report = merge_archive(db, ar)
    assert report["imported"] == 1, report
    assert db.in_transaction
    assert db.execute("SELECT title FROM items").fetchall()[0]["title"] == "Good"
    db.rollback()
    assert _physical(db) == before


def test_a_savepoint_refuses_to_run_without_an_outer_transaction(db, tmp_path):
    path = _zip_for(tmp_path, {"items": []})
    with read_archive(path) as ar:
        run = archive_apply.ImportRun(
            db=db, reader=ar, sel=archive_apply.normalize_selection(), mode="skip",
            may_create_platforms=False, library=ar.library, cover_names=set())
    assert not db.in_transaction
    with pytest.raises(RuntimeError, match="G16"):
        with run.savepoint("archive_record"):
            pass


def test_a_rollback_that_fails_aborts_the_whole_import(tmp_path, monkeypatch):
    """codex-R1: a ROLLBACK TO that raises must not be reported as one
    record's error and committed with the rest — it propagates, and
    `get_db()` rolls the whole import back, the good record included."""
    import sqlite3

    real_execute = database._Connection.execute

    def execute(self, sql, *args):
        if sql.startswith("ROLLBACK TO"):
            raise sqlite3.OperationalError("injected rollback failure")
        return real_execute(self, sql, *args)

    with get_db() as conn:
        before = _physical(conn)
    path = _library(tmp_path, locations=_GARAGE, game_platforms=[_PC98],
                    items=[_rec(1, "Good"), _rec(2, "Bad", publish_year=10**30)])
    with monkeypatch.context() as m:
        m.setattr(database._Connection, "execute", execute)
        with pytest.raises(ArchiveSavepointError, match="not rolled back"):
            with get_db() as conn, read_archive(path) as ar:
                merge_archive(conn, ar, may_create_platforms=True)
    with get_db() as conn:
        assert _physical(conn) == before


# -- T9: history rows and the valuation section take savepoints ---------------

_HIST = ("items", "borrowers", "user_reads", "checkouts", "valuation_history")


def _hist_counts():
    with get_db() as conn:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in _HIST}


def _book(id_=1, title="A"):
    return {"id": id_, "title": title, "media_type": "book"}


def test_a_bad_read_row_is_one_error_and_the_rest_attach(tmp_path):
    """codex-R4: each row has its own savepoint inside its item's, so a bad
    row is one error and the same item's good rows, before and after it,
    still attach."""
    library = {
        "items": [_book(1, "A"), _book(2, "B")],
        "reads": [{"item_id": 1, "outcome": "finished", "ended_at": "2020-01-01"},
                  {"item_id": 1, "outcome": "finished", "ended_at": {"x": 1}},
                  {"item_id": 1, "outcome": "reread"},
                  {"item_id": 1, "outcome": "finished", "ended_at": "2021-01-01"},
                  {"item_id": 2, "outcome": "dnf"}],
    }
    uid, report = _merge_as_user(_zip_for(tmp_path, library))
    assert len(report["errors"]) == 2, report["errors"]
    assert all(e.startswith("reads for archive item 1 (") for e in report["errors"])
    assert _hist_counts()["items"] == 2
    assert _rows(
        "SELECT i.title, r.ended_at, r.outcome, r.user_id FROM user_reads r "
        "JOIN items i ON i.id = r.item_id ORDER BY r.id"
    ) == [("A", "2020-01-01", "finished", uid), ("A", "2021-01-01", "finished", uid),
          ("B", None, "dnf", uid)]


def test_a_read_created_at_that_is_not_text_takes_the_database_time(tmp_path):
    """codex-R4: `created_at` is bound only as text; anything else, like an
    absent one, falls back to SQL time rather than refusing the row."""
    library = {
        "items": [_book(1)],
        "reads": [{"item_id": 1, "outcome": "finished", "created_at": "2001-02-03 04:05:06"},
                  {"item_id": 1, "outcome": "finished", "created_at": {"x": 1}},
                  {"item_id": 1, "outcome": "finished"}],
    }
    _uid, report = _merge_as_user(_zip_for(tmp_path, library))
    assert report["errors"] == []
    stamps = [r[0] for r in _rows("SELECT created_at FROM user_reads ORDER BY id")]
    assert stamps[0] == "2001-02-03 04:05:06"
    assert all(isinstance(t, str) and t[:2] == "20" and t > "2025" for t in stamps[1:]), stamps


def test_a_failed_checkout_rewinds_its_new_borrower(tmp_path):
    library = {
        "items": [_book(1)],
        "checkouts": [{"item_id": 1, "borrower": "Bo", "checked_out": {"x": 1}},
                      {"item_id": 1, "borrower": "Bo"}],
    }
    _uid, report = _merge_as_user(_zip_for(tmp_path, library))
    assert len(report["errors"]) == 1 and report["errors"][0].startswith("Checkout for archive item 1")
    # The failed row's borrower was rolled back with it, then created once by the next row.
    assert _hist_counts()["borrowers"] == 1
    assert _rows("SELECT COUNT(*) FROM borrowers WHERE name = 'Bo'") == [(1,)]
    assert _hist_counts()["checkouts"] == 1


def test_a_failed_checkout_leaves_no_borrower_when_no_row_follows(tmp_path):
    library = {"items": [_book(1)],
               "checkouts": [{"item_id": 1, "borrower": "Solo", "checked_out": {"x": 1}}]}
    _uid, report = _merge_as_user(_zip_for(tmp_path, library))
    assert len(report["errors"]) == 1
    assert _rows("SELECT COUNT(*) FROM borrowers WHERE name = 'Solo'") == [(0,)]
    assert _hist_counts()["checkouts"] == 0


def test_a_bad_valuation_row_leaves_the_section_unmerged(db, tmp_path):
    library = {"items": [_book(1)],
               "valuation_history": [{"total_value": 1, "priced_count": 1},
                                     {"total_value": 10**30, "priced_count": 1},
                                     {"total_value": 3, "priced_count": 3}]}
    path = _zip_for(tmp_path, library)
    report = _admin_merge(db, path)
    assert len(report["errors"]) == 1 and report["errors"][0].startswith("The valuation history was not imported")
    assert db.execute("SELECT COUNT(*) FROM valuation_history").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1


def test_a_valuation_only_failure_is_an_error_not_a_raise(db, tmp_path):
    library = {"items": [], "valuation_history": [{"total_value": 10**30, "priced_count": 1}]}
    path = _zip_for(tmp_path, library)
    with read_archive(path) as ar:
        plan = archive_plan.plan_archive(db, ar)
    with read_archive(path) as ar:
        report = archive_apply.apply_plan(db, ar, plan, {
            "include_creates": False, "include_updates": False})
    assert [e for e in report["errors"] if e.startswith("The valuation history was not imported")]
    assert db.execute("SELECT COUNT(*) FROM valuation_history").fetchone()[0] == 0


def _failing_rollback(monkeypatch_ctx):
    import sqlite3

    real_execute = database._Connection.execute

    def execute(self, sql, *args):
        if sql.startswith("ROLLBACK TO"):
            raise sqlite3.OperationalError("injected rollback failure")
        return real_execute(self, sql, *args)

    monkeypatch_ctx.setattr(database._Connection, "execute", execute)


@pytest.mark.parametrize("library", [
    pytest.param({"items": [_book(1)], "reads": [{"item_id": 1, "ended_at": {"x": 1},
                                                   "outcome": "finished"}]},
                 id="reads"),
    pytest.param({"items": [_book(1)],
                  "checkouts": [{"item_id": 1, "borrower": "Bo", "checked_out": {"x": 1}}]},
                 id="checkouts"),
    pytest.param({"items": [_book(1)], "valuation_history": [{"total_value": 10**30}]},
                 id="valuation_history"),
])
def test_a_history_rollback_that_fails_aborts_the_whole_import(tmp_path, monkeypatch, library):
    """codex-R1: the three history handlers re-raise a savepoint-machinery
    failure; nothing is committed, the good item included."""
    uid = _user()
    before = _hist_counts()
    path = _zip_for(tmp_path, library)
    with monkeypatch.context() as m:
        _failing_rollback(m)
        with pytest.raises(ArchiveSavepointError, match="not rolled back"):
            with household.user_scope(uid), get_db() as conn, read_archive(path) as ar:
                merge_archive(conn, ar)
    assert _hist_counts() == before


def test_an_object_borrower_in_a_checkout_is_a_clean_row_error(db, tmp_path):
    """codex-R3a: the preview's borrower scan no longer 500s on a non-text
    borrower, and apply reports the row."""
    library = {"items": [_book(1)],
               "checkouts": [{"item_id": 1, "borrower": {"x": 1}},
                             {"item_id": 1, "borrower": "Bo"}]}
    path = _zip_for(tmp_path, library)
    with read_archive(path) as reader:
        plan = archive_plan.plan_archive(db, reader, mode="skip")
    names = [n if isinstance(n, str) else n.get("name") for n in plan["summary"]["would_create"]["borrowers"]]
    assert names == ["Bo"]
    _uid, report = _merge_as_user(path)
    assert len(report["errors"]) == 1 and report["errors"][0].startswith("Checkout for archive item 1")
    assert _rows("SELECT COUNT(*) FROM checkouts") == [(1,)]
    assert _rows("SELECT name FROM borrowers") == [("Bo",)]
