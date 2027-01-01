"""The portable archive inside one household (Households 1a, T7).

Export reads only the active household (Trash included); import stamps the
active household on everything it creates, and a name another household owns
is refused before the first write (triage codex-R7).
"""

import json
import shutil
import zipfile
from pathlib import Path

import pytest

from app import household
from app.database import get_db
from app.household import PERSONAL_ITEM_COLUMNS
from app.services import archive as archive_svc


def _seed(conn, hid, tag, loc, bor, series, isbn, *, trashed_isbn=None):
    """One household's worth of every exported kind, all names distinct."""
    loc_id = conn.execute(
        "INSERT INTO locations (name, household_id) VALUES (?, ?) RETURNING id", (loc, hid)
    ).fetchone()[0]
    item = conn.execute(
        "INSERT INTO items (title, isbn, series_name, location_id, household_id) "
        "VALUES (?, ?, ?, ?, ?) RETURNING id",
        (f"Book of {hid}", isbn, series, loc_id, hid),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO item_copies (item_id, copy_number, is_primary, location_id) VALUES (?, 1, 1, ?)",
        (item, loc_id),
    )
    tag_id = conn.execute(
        "INSERT INTO tags (name, household_id) VALUES (?, ?) RETURNING id", (tag, hid)
    ).fetchone()[0]
    conn.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item, tag_id))
    bor_id = conn.execute(
        "INSERT INTO borrowers (name, household_id) VALUES (?, ?) RETURNING id", (bor, hid)
    ).fetchone()[0]
    conn.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (item, bor_id))
    # A finished read by the household's first member, if it has one; its
    # `created_at` marks it, since an import never rewrites that column.
    conn.execute("INSERT INTO user_reads (item_id, started_at, ended_at, outcome, created_at, user_id) "
                 "SELECT ?, '2025-01-01', '2025-01-10', 'finished', ?, MIN(user_id) "
                 "FROM household_members WHERE household_id = ? HAVING MIN(user_id) IS NOT NULL",
                 (item, f"2001-01-0{hid} 00:00:00", hid))
    conn.execute("INSERT INTO series_meta (name, household_id) VALUES (?, ?)", (series, hid))
    conn.execute(
        "INSERT INTO valuation_history (total_value, priced_count, household_id) VALUES (?, 1, ?)",
        (1000 + hid, hid),
    )
    if trashed_isbn:
        gone = conn.execute(
            "INSERT INTO items (title, isbn, household_id, deleted_at) "
            "VALUES (?, ?, ?, datetime('now')) RETURNING id",
            (f"Trashed of {hid}", trashed_isbn, hid),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO item_copies (item_id, copy_number, is_primary) VALUES (?, 1, 0)", (gone,)
        )
    return item


def _member(conn, hid, name):
    """A user who is a member of household `hid`; returns the user id."""
    uid = conn.execute(
        "INSERT INTO users (username, password, display_name, role) "
        "VALUES (?, 'x', ?, 'editor') RETURNING id", (name, name),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO household_members (household_id, user_id, role) VALUES (?, ?, 'member')",
        (hid, uid),
    )
    return uid


@pytest.fixture
def two():
    """Two households with one member each; returns {household id: user id}.
    Each household's seeded read is its member's."""
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        members = {1: _member(conn, 1, "one"), 2: _member(conn, 2, "two")}
        _seed(conn, 1, "TagOne", "ShelfOne", "BorOne", "SeriesOne", "9789000500015",
              trashed_isbn="9789000500022")
        _seed(conn, 2, "TagTwo", "ShelfTwo", "BorTwo", "SeriesTwo", "9789000500039")
    return members


def _export(hid, dest, user_id=None):
    with household.household_scope(hid), household.user_scope(user_id), get_db() as conn:
        path = archive_svc.build_archive(conn)
    shutil.copy(path, dest)
    with zipfile.ZipFile(dest) as zf:
        return json.loads(zf.read("library.json"))


def _dump(hid):
    """Every row of household `hid` across the archive's tables, physically."""
    out = {}
    with household.household_scope(None), get_db() as conn:
        for table in ("items", "locations", "tags", "borrowers", "series_meta", "valuation_history"):
            out[table] = [tuple(r) for r in conn.execute(
                f"SELECT * FROM {table} WHERE household_id = ? ORDER BY rowid", (hid,))]
        out["children"] = [tuple(r) for r in conn.execute(
            "SELECT 'c', c.* FROM item_copies c JOIN items i ON i.id = c.item_id WHERE i.household_id = ? "
            "ORDER BY c.id", (hid,))]
    return out


def test_an_export_carries_only_its_household(two, tmp_path):
    # Exported as household 2's member: the reads are the exporter's.
    lib = json.dumps(_export(2, tmp_path / "a.zip", two[2]))
    for marker in ("Book of 1", "TagOne", "ShelfOne", "BorOne", "SeriesOne", "2001-01-01 00:00:00",
                   "1001", "Trashed of 1"):
        assert marker not in lib, marker
    for marker in ("Book of 2", "TagTwo", "ShelfTwo", "BorTwo", "SeriesTwo", "2001-01-02 00:00:00", "1002"):
        assert marker in lib, marker


def test_two_exports_in_flight_each_keep_their_own_library(two):
    # Both archives are built before either is read: with one shared temp
    # name the second build would replace the first, and household 1's
    # download would carry household 2's library.
    paths = {}
    for hid in (1, 2):
        with household.household_scope(hid), household.user_scope(two[hid]), get_db() as conn:
            paths[hid] = archive_svc.build_archive(conn)
    for hid, other in ((1, 2), (2, 1)):
        with zipfile.ZipFile(paths[hid]) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            lib = json.loads(zf.read("library.json"))
        titles = {i["title"] for i in lib["items"]}
        assert f"Book of {hid}" in titles
        assert f"Book of {other}" not in titles
        assert manifest["counts"]["items"] == len(lib["items"])
        assert manifest["counts"]["items"] == (2 if hid == 1 else 1)  # 1 carries its trash
    assert paths[1] != paths[2]


def test_an_export_still_carries_its_households_trash(two, tmp_path):
    lib = _export(1, tmp_path / "a.zip")
    trashed = [i for i in lib["items"] if i["title"] == "Trashed of 1"]
    assert len(trashed) == 1 and trashed[0]["deleted_at"]
    assert len(trashed[0]["copies"]) == 1


def _import(hid, path, user_id=None, mode="skip"):
    reader = archive_svc.read_archive(path)
    with household.household_scope(hid), household.user_scope(user_id), get_db() as conn:
        return archive_svc.merge_archive(conn, reader, mode=mode)


def test_an_archive_imports_into_the_importing_household(two, tmp_path):
    # An archive from a third household, which is then emptied, so its names
    # and identifiers are free when household 2 imports it.
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (3, 'Source')")
        _seed(conn, 3, "TagThree", "ShelfThree", "BorThree", "SeriesThree", "9789000500046")
    _export(3, tmp_path / "three.zip")
    with household.household_scope(None), get_db() as conn:
        for table in ("checkouts", "user_reads", "item_tags", "item_copies"):
            conn.execute(f"DELETE FROM {table}")
        for table in ("items", "locations", "tags", "borrowers", "series_meta", "valuation_history"):
            conn.execute(f"DELETE FROM {table} WHERE household_id = 3")
    before_one = _dump(1)

    result = _import(2, tmp_path / "three.zip")
    assert result["imported"] == 1, result

    assert _dump(1) == before_one
    with household.household_scope(None), get_db() as conn:
        for table in ("items", "locations", "tags", "borrowers", "series_meta"):
            rows = conn.execute(
                f"SELECT household_id FROM {table} WHERE name = ? OR name = ? OR name = ? "
                "OR name = ? OR name = ?" if table != "items" else
                "SELECT household_id FROM items WHERE title = 'Book of 3'",
                ("TagThree", "ShelfThree", "BorThree", "SeriesThree", "x") if table != "items" else (),
            ).fetchall()
            assert rows and {r[0] for r in rows} == {2}, table


def _hand_archive(tmp_path, library: dict):
    path = tmp_path / "hand.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps({
            "format": "shelf-archive", "version": archive_svc.FORMAT_VERSION,
            "app_version": None, "exported_at": "2026-11-30T00:00:00Z",
        }))
        zf.writestr("library.json", json.dumps(library))
    return path


def _library(**overrides):
    lib = {"items": [], "locations": [], "tags": [], "borrowers": [], "series": [],
           "reads": [], "checkouts": [], "valuation_history": []}
    lib.update(overrides)
    return lib


def _ids(hid, table, name):
    with household.household_scope(None), get_db() as conn:
        return [r[0] for r in conn.execute(
            f"SELECT id FROM {table} WHERE household_id = ? AND name = ? COLLATE NOCASE", (hid, name))]


def test_top_level_names_another_household_owns_import_as_its_own(two, tmp_path):
    """Households 1b: the name keys are per household, so an archive naming
    household 1's location, tag, borrower and series imports under scope 2."""
    path = _hand_archive(tmp_path, _library(
        locations=[{"name": "ShelfOne", "sort_order": 0}],
        tags=[{"name": "TagOne"}],
        borrowers=[{"name": "BorOne"}],
        series=[{"name": "SeriesOne"}],
        items=[{"id": 1, "title": "Newcomer", "isbn": "9789000501007", "media_type": "book"}],
    ))
    before_one = _dump(1)
    result = _import(2, path)
    assert result["errors"] == [] and result["imported"] == 1, result
    assert _dump(1) == before_one
    for table, name in (("locations", "ShelfOne"), ("tags", "TagOne"), ("borrowers", "BorOne")):
        assert len(_ids(1, table, name)) == 1 and len(_ids(2, table, name)) == 1, table
    with household.household_scope(None), get_db() as conn:
        got = conn.execute("SELECT household_id FROM series_meta WHERE name = 'SeriesOne' "
                           "ORDER BY household_id").fetchall()
    assert [r[0] for r in got] == [1, 2]


def test_an_item_reaching_household_1s_tag_and_copy_location_lands_in_household_2(two, tmp_path):
    path = _hand_archive(tmp_path, _library(items=[
        {"id": 1, "title": "Reaches", "isbn": "9789000501014", "media_type": "book",
         "tags": ["TagOne"], "location": "ShelfOne",
         "copies": [{"copy_number": 1, "is_primary": True, "location": "ShelfOne"}]},
    ]))
    before_one = _dump(1)
    result = _import(2, path)
    assert result["errors"] == [] and result["imported"] == 1, result
    assert _dump(1) == before_one
    own_shelf = _ids(2, "locations", "ShelfOne")
    own_tag = _ids(2, "tags", "TagOne")
    assert len(own_shelf) == 1 and len(own_tag) == 1
    with household.household_scope(None), get_db() as conn:
        item = conn.execute("SELECT id, location_id FROM items WHERE title = 'Reaches' AND household_id = 2").fetchone()
        assert item[1] == own_shelf[0]
        assert {r[0] for r in conn.execute("SELECT location_id FROM item_copies WHERE item_id = ?", (item[0],))} == {own_shelf[0]}
        assert [r[0] for r in conn.execute("SELECT tag_id FROM item_tags WHERE item_id = ?", (item[0],))] == own_tag


def test_a_loan_to_household_1s_borrower_name_uses_household_2s_own(two, tmp_path):
    path = _hand_archive(tmp_path, _library(
        items=[{"id": 1, "title": "Lent", "isbn": "9789000501021", "media_type": "book"}],
        checkouts=[{"item_id": 1, "borrower": "BorOne", "checked_out_at": "2026-01-01 00:00:00"}],
    ))
    before_one = _dump(1)
    result = _import(2, path)
    assert result["errors"] == [], result
    assert _dump(1) == before_one
    own = _ids(2, "borrowers", "BorOne")
    assert len(own) == 1
    with household.household_scope(None), get_db() as conn:
        got = conn.execute(
            "SELECT c.borrower_id FROM checkouts c JOIN items i ON i.id = c.item_id "
            "WHERE i.title = 'Lent' AND i.household_id = 2").fetchall()
    assert [r[0] for r in got] == own


def test_a_deselected_section_still_writes_nothing(two, tmp_path):
    """DR5, rewritten for 1b: with item work and loans switched off, the
    location and borrower names are never created, and only the selected
    valuation rows land."""
    path = _hand_archive(tmp_path, _library(
        locations=[{"name": "ShelfOne", "sort_order": 0}],
        checkouts=[{"item_id": 1, "borrower": "BorOne"}],
        valuation_history=[{"total_value": 5.0, "priced_count": 1, "created_at": "2026-01-01 00:00:00"}],
    ))
    reader = archive_svc.read_archive(path)
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM valuation_history WHERE household_id = 2")
    before = _dump(1), _dump(2)
    with household.household_scope(2), get_db() as conn:
        plan = archive_svc.plan_archive(conn, reader)
        archive_svc.apply_plan(conn, reader, plan, selection={
            "include_creates": False, "include_updates": False, "checkouts": False,
            "reading_log": False, "valuation_history": True})
    after = _dump(1), _dump(2)
    assert after[0] == before[0]
    assert {k: v for k, v in after[1].items() if k != "valuation_history"} == \
        {k: v for k, v in before[1].items() if k != "valuation_history"}
    assert _ids(2, "locations", "ShelfOne") == [] and _ids(2, "borrowers", "BorOne") == []
    with household.household_scope(None), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM valuation_history WHERE household_id = 2").fetchone()[0] == 1


def test_a_copy_barcode_household_1_uses_is_still_a_clash_naming_no_holder(two, tmp_path):
    """copy_barcode's key is still global (deferred), so the clash stays."""
    with household.household_scope(None), get_db() as conn:
        conn.execute("UPDATE item_copies SET copy_barcode = 'BC-ONE' WHERE item_id = "
                     "(SELECT id FROM items WHERE title = 'Book of 1')")
    path = _hand_archive(tmp_path, _library(items=[
        {"id": 1, "title": "Barcoded", "isbn": "9789000501038", "media_type": "book",
         "copies": [{"copy_number": 1, "is_primary": True, "copy_barcode": "BC-ONE"}]},
    ]))
    result = _import(2, path)
    assert result["imported"] == 1, result
    clash = [e for e in result["errors"] if "BC-ONE" in e]
    assert clash and "another library on this server" in clash[0]
    assert "Book of 1" not in clash[0]


# --- Households 2b, T9: the archive carries one person's reading state ------

_FIXTURES = Path(__file__).parent / "fixtures"


def _state(conn, item_id):
    """Every user's row for `item_id`, as {user_id: (status, started, finished, hc id, rating)}."""
    return {r[0]: tuple(r[1:]) for r in conn.execute(
        f"SELECT user_id, {', '.join(PERSONAL_ITEM_COLUMNS)} FROM user_item_state "
        "WHERE item_id = ? ORDER BY user_id", (item_id,))}


def _set_state(conn, user_id, item_id, values):
    conn.execute(
        f"INSERT INTO user_item_state (user_id, item_id, {', '.join(PERSONAL_ITEM_COLUMNS)}) "
        f"VALUES (?, ?, {', '.join('?' for _ in PERSONAL_ITEM_COLUMNS)})",
        (user_id, item_id, *values))


def _item_id(conn, hid, title):
    return conn.execute(
        "SELECT id FROM items WHERE title = ? AND household_id = ?", (title, hid)
    ).fetchone()[0]


A_STATE = ("read", "2025-01-01", "2025-01-10", 111, None)
B_STATE = ("reading", "2025-03-01", None, 222, None)


@pytest.fixture
def two_readers(two):
    """Household 1's member A (`two[1]`) and a second member B hold different
    state and history for "Book of 1"; household 2 gains a fresh member C
    beside its own member D (`two[2]`). Returns the four user ids."""
    with household.household_scope(None), get_db() as conn:
        a, d = two[1], two[2]
        b = _member(conn, 1, "bee")
        c = _member(conn, 2, "cee")
        book = _item_id(conn, 1, "Book of 1")
        _set_state(conn, a, book, A_STATE)
        _set_state(conn, b, book, B_STATE)
        conn.execute("INSERT INTO user_reads (item_id, started_at, created_at, user_id) "
                     "VALUES (?, '2025-03-01', '2002-02-02 00:00:00', ?)", (book, b))
    return {"a": a, "b": b, "c": c, "d": d}


def _personal(item):
    return tuple(item[col] for col in PERSONAL_ITEM_COLUMNS)


_HC_USER_BOOK = PERSONAL_ITEM_COLUMNS.index("hardcover_user_book_id")


def _unlinked(state):
    """`state` as it travels through an archive: the Hardcover user-book id
    never does (#285 — it is bound to one Hardcover account)."""
    return state[:_HC_USER_BOOK] + (None,) + state[_HC_USER_BOOK + 1:]


def test_an_export_carries_the_exporters_state_and_history_only(two_readers, tmp_path):
    lib = _export(1, tmp_path / "a.zip", two_readers["a"])
    book = next(i for i in lib["items"] if i["title"] == "Book of 1")
    assert _personal(book) == _unlinked(A_STATE)
    marks = [r["created_at"] for r in lib["reads"]]
    assert marks == ["2001-01-01 00:00:00"]  # A's read from the seed, and not B's
    assert "reading_log" not in lib

    lib_b = _export(1, tmp_path / "b.zip", two_readers["b"])
    book_b = next(i for i in lib_b["items"] if i["title"] == "Book of 1")
    assert _personal(book_b) == _unlinked(B_STATE)
    assert [r["created_at"] for r in lib_b["reads"]] == ["2002-02-02 00:00:00"]


def test_an_export_with_no_user_carries_no_personal_state(two_readers, tmp_path):
    lib = _export(1, tmp_path / "n.zip")
    book = next(i for i in lib["items"] if i["title"] == "Book of 1")
    assert _personal(book) == (None,) * len(PERSONAL_ITEM_COLUMNS)
    assert lib["reads"] == []


def test_an_imported_archive_gives_its_state_to_the_importer_alone(two_readers, tmp_path):
    _export(1, tmp_path / "a.zip", two_readers["a"])
    result = _import(2, tmp_path / "a.zip", two_readers["c"])
    # The seed's ISBNs are not checksummed and household 1's valuation rows
    # meet household 2's: those errors are the seed's, not the state's.
    assert result["imported"] == 1, result  # "Trashed of 1" counts as trashed
    assert not [e for e in result["errors"] if "reads" in e], result

    with household.household_scope(None), get_db() as conn:
        new = _item_id(conn, 2, "Book of 1")
        assert _state(conn, new) == {two_readers["c"]: _unlinked(A_STATE)}
        # A's one read, not a second one beside it from the imported status.
        reads = conn.execute(
            "SELECT user_id, outcome, started_at, ended_at, created_at FROM user_reads "
            "WHERE item_id = ?", (new,)).fetchall()
        assert [tuple(r) for r in reads] == [
            (two_readers["c"], "finished", "2025-01-01", "2025-01-10", "2001-01-01 00:00:00")]
        # The frozen columns are not written.
        frozen = conn.execute(
            f"SELECT {', '.join(PERSONAL_ITEM_COLUMNS)} FROM items WHERE id = ?", (new,)
        ).fetchone()
        assert tuple(frozen) == (None,) * len(PERSONAL_ITEM_COLUMNS)


def test_update_mode_writes_present_values_to_the_importers_row_only(two_readers, tmp_path):
    c, d = two_readers["c"], two_readers["d"]
    with household.household_scope(None), get_db() as conn:
        book = conn.execute(
            "INSERT INTO items (title, isbn, media_type, household_id) "
            "VALUES ('Matched', '9780441013593', 'book', 2) RETURNING id"
        ).fetchone()[0]
        _set_state(conn, c, book, ("reading", "2024-05-05", None, None, None))
        _set_state(conn, d, book, ("want_to_read", None, None, 77, None))
    path = _hand_archive(tmp_path, _library(items=[{
        "id": 1, "title": "Matched", "isbn": "9780441013593", "media_type": "book",
        "reading_status": "read", "date_started": None, "date_finished": "2025-06-06",
        "hardcover_user_book_id": 999,
    }]))

    result = _import(2, path, c, mode="update")
    assert result["errors"] == [] and result["updated"] == 1, result

    with household.household_scope(None), get_db() as conn:
        # An empty archive value keeps the importer's own (the update rule).
        assert _state(conn, book) == {
            # The archive's Hardcover link is not taken (#285); C had none.
            c: ("read", "2024-05-05", "2025-06-06", None, None),
            d: ("want_to_read", None, None, 77, None),
        }


def test_an_archive_from_before_per_user_state_imports_onto_the_importer(two_readers, tmp_path):
    """The fixture is `main`'s own export (1d2b2fa9), written before
    user_item_state existed: the personal fields came from the item row, and
    its log row carries no user. That row becomes one finished read."""
    src = _FIXTURES / "archive_v2_before_personal_state"
    path = tmp_path / "legacy.zip"
    with zipfile.ZipFile(path, "w") as zf:
        for name in ("manifest.json", "library.json"):
            zf.writestr(name, (src / name).read_text())

    result = _import(2, path, two_readers["c"])
    assert result["errors"] == [] and result["imported"] == 1, result

    with household.household_scope(None), get_db() as conn:
        new = _item_id(conn, 2, "Legacy Read")
        # An old archive's Hardcover link is not taken either (#285).
        assert _state(conn, new) == {two_readers["c"]: ("read", "2025-01-02", "2025-02-03", None, None)}
        reads = conn.execute(
            "SELECT user_id, outcome, started_at, ended_at, created_at FROM user_reads "
            "WHERE item_id = ?", (new,)).fetchall()
        assert [tuple(r) for r in reads] == [
            (two_readers["c"], "finished", "2025-01-02", "2025-02-03", "2025-02-03 10:00:00")]


def test_an_archive_with_no_personal_fields_writes_no_state(two_readers, tmp_path):
    path = _hand_archive(tmp_path, _library(items=[
        {"id": 1, "title": "Plain", "isbn": "9789000501045", "media_type": "book"}]))
    result = _import(2, path, two_readers["c"])
    assert result["errors"] == [] and result["imported"] == 1, result
    with household.household_scope(None), get_db() as conn:
        assert _state(conn, _item_id(conn, 2, "Plain")) == {}


def test_a_restored_twin_takes_none_of_the_archives_state_or_history(two_readers, tmp_path):
    """G27, unchanged: a twin restored from Trash is not newly created, so
    the archive's reads skip it; and a restore applies no caller value
    (D5), so the importer's row keeps what survived the Trash."""
    c = two_readers["c"]
    with household.household_scope(None), get_db() as conn:
        twin = conn.execute(
            "INSERT INTO items (title, isbn, media_type, household_id, deleted_at) "
            "VALUES ('Twin', '9789000501052', 'book', 2, datetime('now')) RETURNING id"
        ).fetchone()[0]
        _set_state(conn, c, twin, ("reading", "2024-01-01", None, None, None))
    path = _hand_archive(tmp_path, _library(
        items=[{"id": 1, "title": "Twin", "isbn": "9789000501052", "media_type": "book",
                "reading_status": "read", "date_finished": "2025-07-07"}],
        reads=[{"item_id": 1, "outcome": "finished", "created_at": "2003-03-03 00:00:00"}],
    ))

    result = _import(2, path, c)
    assert result["errors"] == [] and result["restored"] == 1, result

    with household.household_scope(None), get_db() as conn:
        assert _state(conn, twin) == {c: ("reading", "2024-01-01", None, None, None)}
        assert conn.execute(
            "SELECT COUNT(*) FROM user_reads WHERE item_id = ?", (twin,)).fetchone()[0] == 0


def test_a_no_user_import_writes_no_ownerless_read(two, tmp_path):
    """Diff review (gemini m3): an item with no personal columns passes the
    funnel with no user, but its read would be nobody's. It is refused as
    an error instead, and the item still lands."""
    path = _hand_archive(tmp_path, _library(
        items=[{"id": 1, "title": "Logged", "media_type": "book"}],
        reads=[{"item_id": 1, "outcome": "finished", "ended_at": "2025-01-01",
                "created_at": "2025-01-01 10:00:00"}],
    ))
    result = _import(2, path, None)
    assert result["errors"] == ["reads for archive item 1 ('Logged'): it could not be saved"], result
    with household.household_scope(None), get_db() as conn:
        logged = _item_id(conn, 2, "Logged")
        assert conn.execute(
            "SELECT COUNT(*) FROM user_reads WHERE item_id = ?", (logged,)).fetchone()[0] == 0


# --- Reading life, T2: the rating rides the archive like the other personal fields

def _rated_a(two_readers, rating):
    with household.household_scope(None), get_db() as conn:
        conn.execute(
            "UPDATE user_item_state SET rating = ? WHERE user_id = ? AND item_id = ?",
            (rating, two_readers["a"], _item_id(conn, 1, "Book of 1")))


def test_a_rating_round_trips_through_the_archive(two_readers, tmp_path):
    _rated_a(two_readers, 7)
    lib = _export(1, tmp_path / "a.zip", two_readers["a"])
    assert next(i for i in lib["items"] if i["title"] == "Book of 1")["rating"] == 7

    result = _import(2, tmp_path / "a.zip", two_readers["c"])
    assert result["imported"] == 1, result
    with household.household_scope(None), get_db() as conn:
        new = _item_id(conn, 2, "Book of 1")
        assert _state(conn, new) == {two_readers["c"]: ("read", "2025-01-01", "2025-01-10", None, 7)}


def test_an_archive_without_a_rating_key_inserts_null_and_keeps_a_rating_on_update(
        two_readers, tmp_path):
    c = two_readers["c"]
    plain = {"id": 1, "title": "Older", "isbn": "9780441013593", "media_type": "book",
             "reading_status": "read"}
    path = _hand_archive(tmp_path, _library(items=[plain]))
    result = _import(2, path, c)
    assert result["errors"] == [] and result["imported"] == 1, result
    with household.household_scope(None), get_db() as conn:
        item = _item_id(conn, 2, "Older")
        assert _state(conn, item) == {c: ("read", None, None, None, None)}
        conn.execute("UPDATE user_item_state SET rating = 9 WHERE item_id = ?", (item,))

    result = _import(2, path, c, mode="update")
    assert result["errors"] == [] and result["updated"] == 1, result
    with household.household_scope(None), get_db() as conn:
        assert _state(conn, item)[c][4] == 9


def test_a_rating_out_of_range_fails_that_record_and_writes_nothing_of_it(
        two_readers, tmp_path):
    """G85: validated before the location get-or-create. The location is not
    in the archive's top-level list, so only the record itself could create
    it (codex-R2)."""
    c = two_readers["c"]
    with household.household_scope(None), get_db() as conn:
        matched = conn.execute(
            "INSERT INTO items (title, isbn, media_type, household_id) "
            "VALUES ('Matched', '9780441013593', 'book', 2) RETURNING id"
        ).fetchone()[0]
    path = _hand_archive(tmp_path, _library(items=[
        {"id": 1, "title": "Bad New", "isbn": "9789000501069", "media_type": "book",
         "rating": 11, "location": "Stray Shelf New"},
        {"id": 2, "title": "Bad Matched", "isbn": "9780441013593", "media_type": "book",
         "rating": 11, "location": "Stray Shelf Update"},
        {"id": 3, "title": "Good", "isbn": "9789000501076", "media_type": "book",
         "rating": 5},
    ]))
    result = _import(2, path, c, mode="update")
    assert len(result["errors"]) == 2, result
    with household.household_scope(None), get_db() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM items WHERE title = 'Bad New'").fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM locations WHERE name LIKE 'Stray Shelf%'").fetchone()[0] == 0
        assert _state(conn, matched) == {}
        assert _state(conn, _item_id(conn, 2, "Good"))[c][4] == 5
