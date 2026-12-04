"""The portable archive and borrow requests (row 15, slice 2, T2).

The archive carries borrowers by name only: never `borrowers.user_id` (an
account id is not portable between servers) and never `borrow_requests`
(transient workflow state; design §7, G147). And on import a borrower name
matches only a row linked to no account, so an imported loan never lands in
an account's Borrowing view (codex-R1); a name held only by a linked row
takes decision 6's suffix, and the preview counts it as new.
"""

import json
import shutil
import zipfile

import pytest

from app import household
from app.database import get_db
from app.services import archive as archive_svc


def _user(conn, name):
    return conn.execute(
        "INSERT INTO users (username, password, display_name, role) "
        "VALUES (?, 'x', ?, 'viewer') RETURNING id", (name, name),
    ).fetchone()[0]


def _item(conn, hid, title):
    item = conn.execute(
        "INSERT INTO items (title, household_id) VALUES (?, ?) RETURNING id", (title, hid),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO item_copies (item_id, copy_number, is_primary) VALUES (?, 1, 1)", (item,),
    )
    return item


def _borrower(conn, hid, name, user_id=None):
    return conn.execute(
        "INSERT INTO borrowers (name, household_id, user_id) VALUES (?, ?, ?) RETURNING id",
        (name, hid, user_id),
    ).fetchone()[0]


def _lend(conn, item, borrower):
    return conn.execute(
        "INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?) RETURNING id",
        (item, borrower),
    ).fetchone()[0]


@pytest.fixture
def second():
    """A second, empty library (household 2)."""
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")


def _export(hid, dest):
    with household.household_scope(hid), get_db() as conn:
        path = archive_svc.build_archive(conn)
    shutil.copy(path, dest)
    with zipfile.ZipFile(dest) as zf:
        return json.loads(zf.read("library.json"))


def _preview(hid, path):
    reader = archive_svc.read_archive(path)
    with household.household_scope(hid), get_db() as conn:
        return archive_svc.plan_archive(conn, reader)


def _import(hid, path):
    reader = archive_svc.read_archive(path)
    with household.household_scope(hid), get_db() as conn:
        return archive_svc.merge_archive(conn, reader, mode="skip")


def _keys(node):
    """Every dict key at any depth of a JSON value."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _keys(value)
    elif isinstance(node, list):
        for value in node:
            yield from _keys(value)


def _loan_of(hid, title):
    """(borrower id, borrower name, borrower user_id) of `title`'s loan in `hid`."""
    with household.household_scope(None), get_db() as conn:
        return tuple(conn.execute(
            "SELECT b.id, b.name, b.user_id FROM checkouts c "
            "JOIN items i ON i.id = c.item_id JOIN borrowers b ON b.id = c.borrower_id "
            "WHERE i.household_id = ? AND i.title = ?", (hid, title),
        ).fetchone())


def _borrowers(hid):
    with household.household_scope(None), get_db() as conn:
        return [tuple(r) for r in conn.execute(
            "SELECT id, name, user_id FROM borrowers WHERE household_id = ? ORDER BY id", (hid,))]


def test_the_archive_carries_no_borrower_link_and_no_requests(second, tmp_path):
    with household.household_scope(None), get_db() as conn:
        sam = _user(conn, "sam")
        others = [_user(conn, f"asker{n}") for n in range(4)]
        lent = _item(conn, 1, "Lent Book")
        spare = _item(conn, 1, "Spare Book")
        linked = _borrower(conn, 1, "Sam", sam)
        loan = _lend(conn, lent, linked)
        for asker, status, checkout in zip(
            others, ("pending", "approved", "declined", "cancelled"), (None, loan, None, None)
        ):
            conn.execute(
                "INSERT INTO borrow_requests (household_id, item_id, requester_id, status, "
                "checkout_id) VALUES (1, ?, ?, ?, ?)",
                (spare if status == "pending" else lent, asker, status, checkout),
            )

    library = _export(1, tmp_path / "one.zip")
    keys = set(_keys(library))
    assert "user_id" not in keys
    assert "borrow_requests" not in keys
    assert {b["name"] for b in library["borrowers"]} == {"Sam"}

    result = _import(2, tmp_path / "one.zip")
    assert result["imported"] == 2, result

    with household.household_scope(None), get_db() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM borrowers WHERE household_id = 2 AND user_id IS NOT NULL"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM borrow_requests WHERE household_id = 2"
        ).fetchone()[0] == 0
    _, name, user_id = _loan_of(2, "Lent Book")
    assert (name, user_id) == ("Sam", None)


def _archive_lent_to(tmp_path, *names):
    """An archive from household 1 holding one book lent to each unlinked
    borrower in `names`; household 1 is then emptied, so household 1 plays no
    further part. Returns the archive's path."""
    with household.household_scope(None), get_db() as conn:
        for name in names:
            _lend(conn, _item(conn, 1, f"Book for {name}"), _borrower(conn, 1, name))
    path = tmp_path / "source.zip"
    _export(1, path)
    with household.household_scope(None), get_db() as conn:
        for table in ("checkouts", "item_copies"):
            conn.execute(f"DELETE FROM {table}")
        for table in ("items", "borrowers"):
            conn.execute(f"DELETE FROM {table} WHERE household_id = 1")
    return path


def test_an_imported_loan_never_lands_on_a_linked_borrower(second, tmp_path):
    path = _archive_lent_to(tmp_path, "Sam")
    with household.household_scope(None), get_db() as conn:
        sam = _user(conn, "sam")
        linked = _borrower(conn, 2, "sam", sam)
        _lend(conn, _item(conn, 2, "Sam's Own Loan"), linked)

    preview = _preview(2, path)
    assert preview["summary"]["would_create"]["borrowers"] == ["Sam (2)"]

    _import(2, path)

    row_id, name, user_id = _loan_of(2, "Book for Sam")
    assert row_id != linked
    assert (name, user_id) == ("Sam (2)", None)
    # The linked row and its loan are as they were.
    assert _borrowers(2) == [(linked, "sam", sam), (row_id, "Sam (2)", None)]
    assert _loan_of(2, "Sam's Own Loan") == (linked, "sam", sam)


def test_an_unlinked_borrower_of_the_same_name_is_still_matched(second, tmp_path):
    path = _archive_lent_to(tmp_path, "Sam")
    with household.household_scope(None), get_db() as conn:
        plain = _borrower(conn, 2, "sam")

    assert _preview(2, path)["summary"]["would_create"]["borrowers"] == []

    _import(2, path)

    assert _loan_of(2, "Book for Sam") == (plain, "sam", None)
    assert _borrowers(2) == [(plain, "sam", None)]


def test_the_suffix_keeps_distinct_archive_names_apart(second, tmp_path):
    """`Sam` would take `Sam (2)`, which the archive's own `Sam (2)` names
    too: they stay two people, and the preview lists what apply creates."""
    path = _archive_lent_to(tmp_path, "Sam", "Sam (2)")
    with household.household_scope(None), get_db() as conn:
        _borrower(conn, 2, "Sam", _user(conn, "sam"))

    would_create = _preview(2, path)["summary"]["would_create"]["borrowers"]

    _import(2, path)

    first, second_ = _loan_of(2, "Book for Sam"), _loan_of(2, "Book for Sam (2)")
    assert first[0] != second_[0]
    assert first[2] is None and second_[2] is None
    created = {name for _, name, user_id in _borrowers(2) if user_id is None}
    assert sorted(would_create) == sorted(created) == ["Sam (2)", "Sam (2) (2)"]


def _created_by_import(hid, path):
    """(preview's would-create borrowers, names apply then created), sorted."""
    before = {row_id for row_id, _, _ in _borrowers(hid)}
    would_create = _preview(hid, path)["summary"]["would_create"]["borrowers"]
    _import(hid, path)
    created = [name for row_id, name, _ in _borrowers(hid) if row_id not in before]
    return sorted(would_create), sorted(created)


def test_the_preview_claims_rows_as_apply_does_across_ascii_case_twins(second, tmp_path):
    """codex-B1: two unlinked rows differ only in ASCII case. Apply resolves by
    SQLite `NOCASE` and claims by row, so `Sam` (its own name linked) takes
    `Sam (2)` and the archive's `Sam (2)` takes `sam (2)`: nothing is created.
    The preview must say the same."""
    path = _archive_lent_to(tmp_path, "Sam", "Sam (2)")
    with household.household_scope(None), get_db() as conn:
        _borrower(conn, 2, "Sam", _user(conn, "sam"))
        upper = _borrower(conn, 2, "Sam (2)")
        lower = _borrower(conn, 2, "sam (2)")

    would_create, created = _created_by_import(2, path)

    assert would_create == created == []
    assert _loan_of(2, "Book for Sam") == (upper, "Sam (2)", None)
    assert _loan_of(2, "Book for Sam (2)") == (lower, "sam (2)", None)


@pytest.mark.parametrize("linked", [True, False])
def test_the_preview_folds_ascii_only_as_apply_does(second, tmp_path, linked):
    """codex-B1 / gemini-F3: `NOCASE` folds ASCII only, so `élodie` is not
    `Élodie`. Apply creates `élodie` beside either kind of `Élodie` row, and the
    preview must list exactly that: not `élodie (2)`, and not nothing."""
    path = _archive_lent_to(tmp_path, "élodie")
    with household.household_scope(None), get_db() as conn:
        _borrower(conn, 2, "Élodie", _user(conn, "elodie") if linked else None)

    would_create, created = _created_by_import(2, path)

    assert would_create == created == ["élodie"]
    _, name, user_id = _loan_of(2, "Book for élodie")
    assert (name, user_id) == ("élodie", None)


def test_two_archive_names_apart_only_in_non_ascii_case_stay_two(second, tmp_path):
    """codex-B1: `Élodie` and `élodie` are two borrowers to `NOCASE`, so apply
    keys them apart and creates both; the preview's claims must be keyed the
    same way, not by `casefold()`."""
    path = _archive_lent_to(tmp_path, "Élodie", "élodie")

    would_create, created = _created_by_import(2, path)

    assert would_create == created == sorted(["Élodie", "élodie"])
    assert _loan_of(2, "Book for Élodie")[1] == "Élodie"
    assert _loan_of(2, "Book for élodie")[1] == "élodie"
