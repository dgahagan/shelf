"""Each CSV row imports whole or not at all (plan csv-import-row-atomicity).

The first half pins `csv_import.row_savepoint` and `RowLocations.mark()`/
`rewind()` on a real `get_db()` connection. The second half pins the route:
every row runs in its savepoint, and what it staged is published only after
`RELEASE`. Both assert on the database rather than on what the import reports
(G85): a partial write is invisible in a report by definition. The route
catches a row's exceptions, so a raising stub proves nothing by the status
code (G115) — the late failures here call the real function first and raise
after it has written.
"""

import csv
import io
import sqlite3
from unittest.mock import AsyncMock, Mock

import pytest

from app import database, household
from app.database import get_db
from app.routers import items_common
from app.services import audiobookshelf, cover_queue, csv_import, item_copies, item_write
from app.services import tags as tags_svc
from app.services.csv_import import CsvSavepointError, RowLocations, row_savepoint
from tests.conftest import _insert_item
from tests.test_audible_import_route import ASIN_A, ASIN_B, _cli_tsv


class _RowFailed(Exception):
    """The body's own failure, distinct from anything the helper raises."""


def _begin(db):
    """The import's outer transaction; a savepoint needs one (G16)."""
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")


def _location_ids(name):
    """The live locations called `name`, read on a fresh connection, so only
    what was committed counts."""
    with get_db() as conn:
        return [r["id"] for r in conn.execute(
            "SELECT id FROM locations_live WHERE name = ?", (name,))]


def test_a_failed_row_leaves_no_location_and_the_name_resolves_again():
    with get_db() as db:
        _begin(db)
        locs = RowLocations(db)
        with pytest.raises(_RowFailed):
            with row_savepoint(db, locs):
                locs.ensure("Attic")
                raise _RowFailed("boom")
        # The savepoint rolled the location back, and the cache forgot it.
        assert db.execute(
            "SELECT COUNT(*) FROM locations_live WHERE name = 'Attic'"
        ).fetchone()[0] == 0
        assert locs.created == []
        assert db.in_transaction  # the import's transaction is still open

        with row_savepoint(db, locs):
            attic = locs.ensure("Attic")
        # A cache that kept the rolled-back id would answer it here, and no
        # row would hold it.
        assert db.execute(
            "SELECT name FROM locations_live WHERE id = ?", (attic,)
        ).fetchone()["name"] == "Attic"
        assert locs.created == ["Attic"]
    assert _location_ids("Attic") == [attic]


def test_entries_cached_before_the_mark_survive_the_rewind():
    with get_db() as db:
        _begin(db)
        locs = RowLocations(db)
        den = locs.ensure("Den")
        with pytest.raises(_RowFailed):
            with row_savepoint(db, locs):
                locs.ensure("Attic")
                raise _RowFailed("boom")
        assert locs.created == ["Den"]
        assert locs.mark() == (1, 1)
        # Answered from the cache: the earlier row's location, unchanged.
        assert locs.ensure("Den") == den
        assert locs.created == ["Den"]
    assert _location_ids("Den") == [den]
    assert _location_ids("Attic") == []


def test_a_row_that_returns_keeps_its_writes():
    with get_db() as db:
        _begin(db)
        locs = RowLocations(db)
        with row_savepoint(db, locs):
            attic = locs.ensure("Attic")
        assert db.in_transaction  # RELEASE ends the savepoint, not the import
        assert locs.created == ["Attic"]
        assert locs.ensure("Attic") == attic
    assert _location_ids("Attic") == [attic]


def test_no_open_transaction_is_refused_and_nothing_is_written():
    ran = []
    with get_db() as db:
        assert not db.in_transaction
        locs = RowLocations(db)
        with pytest.raises(CsvSavepointError, match="G16"):
            with row_savepoint(db, locs):
                ran.append(True)
                locs.ensure("Attic")
        assert not db.in_transaction
    assert ran == []
    assert locs.created == []
    assert _location_ids("Attic") == []


@pytest.mark.parametrize("statement, body_fails, message", [
    ("SAVEPOINT", False, "not taken"),
    ("ROLLBACK TO", True, "not rolled back"),
    ("RELEASE", False, "not released"),
    ("RELEASE", True, "not rolled back"),
])
def test_a_machinery_failure_aborts_the_whole_import(monkeypatch, statement,
                                                       body_fails, message):
    """A savepoint statement that raises is never a row error: it propagates
    out of `get_db()`, which rolls the whole import back — the location an
    earlier row made included."""
    real_execute = database._Connection.execute

    def execute(self, sql, *args):
        if sql.startswith(f"{statement} {csv_import._ROW_SAVEPOINT}"):
            raise sqlite3.OperationalError("injected savepoint failure")
        return real_execute(self, sql, *args)

    with monkeypatch.context() as m:
        m.setattr(database._Connection, "execute", execute)
        with pytest.raises(CsvSavepointError, match=message) as err:
            with get_db() as db:
                _begin(db)
                locs = RowLocations(db)
                locs.ensure("Den")
                with row_savepoint(db, locs):
                    locs.ensure("Attic")
                    if body_fails:
                        raise _RowFailed("boom")
    assert isinstance(err.value.__cause__, sqlite3.OperationalError)
    assert _location_ids("Den") == []
    assert _location_ids("Attic") == []



# ---------------------------------------------------------------------------
# The route: each row in its savepoint, published after RELEASE (T4)
# ---------------------------------------------------------------------------

def _csv(header: list[str], *rows: list[str]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue()


def _post(client, content, mode="skip", name="import.csv", **extra):
    resp = client.post(
        "/api/import/csv",
        files={"file": (name, io.BytesIO(content.encode()), "text/csv")},
        data={"mode": mode, **extra},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.fixture
def boom_tags(monkeypatch):
    """`tags.attach_tags` that writes, **then** raises for a row tagged `boom`.

    On both paths the tags are the row's last write but the state flags, so
    the raise lands after the restore, the location, the metadata and the
    tag rows. Returns the ids it failed, so a test can see the id a
    rolled-back insert was handed."""
    real = tags_svc.attach_tags
    failed = []

    def attach(db, item_id, names):
        real(db, item_id, names)
        if any(n.lower() == "boom" for n in names):
            failed.append(item_id)
            raise ValueError("injected late failure")

    monkeypatch.setattr(tags_svc, "attach_tags", attach)
    return failed


def _count(db, sql, *args):
    return db.execute(sql, args).fetchone()[0]


def _item_ids(db, title):
    """Physical table on purpose: a trashed row counts too."""
    return [r[0] for r in db.execute("SELECT id FROM items WHERE title = ?", (title,))]


class TestALateFailureLeavesNothing:
    def test_a_failed_insert_leaves_its_location_to_the_next_good_row(
            self, admin_client, db, boom_tags):
        data = _post(admin_client, _csv(
            ["title", "location", "tags"],
            ["Boom Book", "Attic", "boom"],
            ["Good Book", "Attic", ""],
        ))
        # The database first: the report cannot show a partial write.
        assert _item_ids(db, "Boom Book") == []
        assert _count(db, "SELECT COUNT(*) FROM tags WHERE name = 'boom'") == 0
        [attic] = [r[0] for r in db.execute("SELECT id FROM locations WHERE name = 'Attic'")]
        [good] = _item_ids(db, "Good Book")
        assert db.execute("SELECT location_id FROM items WHERE id = ?",
                          (good,)).fetchone()[0] == attic
        copies = db.execute(
            "SELECT item_id, location_id, is_primary FROM item_copies").fetchall()
        assert [tuple(c) for c in copies] == [(good, attic, 1)]
        assert data["locations_created"] == ["Attic"]
        assert data["errors"] == ["Row 2: injected late failure"]
        assert (data["imported"], data["error_count"]) == (1, 1)

    def test_an_update_over_a_trashed_item_changes_nothing(
            self, admin_client, db, boom_tags):
        """The review's finding-2 case, re-triggered by an injected failure
        (design reconciliation 1): a restore followed by a raise."""
        item_id = _insert_item(db, title="Book", isbn=None, publisher="Old")
        den = db.execute("INSERT INTO locations (name) VALUES ('Den')").lastrowid
        item_copies.add_copy(db, item_id, {"location_id": den, "condition": "good"})
        tags_svc.attach_tags(db, item_id, ["keep"])
        item_write.trash_item(db, item_id)
        db.execute("COMMIT")
        before_item = dict(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())
        before_copies = [tuple(r) for r in db.execute(
            "SELECT * FROM item_copies WHERE item_id = ? ORDER BY id", (item_id,))]

        data = _post(admin_client, _csv(
            ["title", "publisher", "location", "tags"],
            ["Book", "New", "Attic", "boom"],
        ), mode="update")

        after_item = dict(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())
        assert after_item["deleted_at"] is not None
        assert after_item == before_item
        assert [tuple(r) for r in db.execute(
            "SELECT * FROM item_copies WHERE item_id = ? ORDER BY id", (item_id,))] == before_copies
        assert [r[0] for r in db.execute(
            "SELECT t.name FROM item_tags it JOIN tags t ON t.id = it.tag_id "
            "WHERE it.item_id = ?", (item_id,))] == ["keep"]
        assert _count(db, "SELECT COUNT(*) FROM locations WHERE name = 'Attic'") == 0
        assert boom_tags == [item_id]  # the raise came after the restore
        assert data["locations_created"] == []
        assert (data["error_count"], data["restored"]) == (1, 0)

    def test_a_corrected_duplicate_after_the_failed_row_imports(
            self, admin_client, db, boom_tags):
        """The failed row never reserved its in-file key."""
        data = _post(admin_client, _csv(
            ["title", "location", "page_count", "tags"],
            ["Book", "A", "", "boom"],
            ["Book", "A", "215", ""],
            ["Other", "B", "112", ""],
        ))
        assert data["error_count"] == 1
        assert (data["imported"], data["skipped"]) == (2, 0)
        [book] = _item_ids(db, "Book")
        assert db.execute("SELECT page_count FROM items WHERE id = ?",
                          (book,)).fetchone()[0] == 215
        assert data["locations_created"] == ["A", "B"]


def test_an_unreadable_page_count_imports_the_row_and_its_duplicate_is_skipped(
        admin_client, db):
    """Design reconciliation 1: `²` is dropped, not a row error, so the
    corrected row behind it is an in-file duplicate."""
    data = _post(admin_client, _csv(
        ["title", "location", "page_count"],
        ["Book", "A", "²"],
        ["Book", "A", "215"],
    ))
    assert data["errors"] == []
    assert (data["imported"], data["skipped"]) == (1, 1)
    [book] = _item_ids(db, "Book")
    assert db.execute("SELECT page_count FROM items WHERE id = ?",
                      (book,)).fetchone()[0] is None
    assert {"column": "page_count", "reason": "invalid_number"} in data["dropped"]


class TestNothingStagedLeaks:
    def test_a_failing_audible_title_match_is_neither_matched_nor_stamped(
            self, admin_client, db, monkeypatch):
        """The tags hook never fires for an Audible row, so the row function
        itself is wrapped: real call, then raise (codex-R3)."""
        dune = _insert_item(db, title="Dune", authors="Frank Herbert",
                            isbn="9780000000026", media_type="audiobook")
        db.execute("COMMIT")  # G48: the request must see the seed
        linked = []
        monkeypatch.setattr(audiobookshelf, "auto_link",
                            lambda ids, subtitles: linked.append((list(ids), dict(subtitles))))
        real = csv_import.import_row
        staged = []

        def import_row(db, row, **kw):
            out = real(db, row, **kw)
            if row.get("title") == "Dune":
                staged.append(out.matched_id)
                raise ValueError("injected late failure")
            return out

        monkeypatch.setattr(csv_import, "import_row", import_row)
        data = _post(admin_client, _cli_tsv(
            {}, {"asin": ASIN_B, "title": "Children of Dune"}), name="library.tsv")

        assert db.execute("SELECT asin FROM items WHERE id = ?", (dune,)).fetchone()[0] is None
        assert staged == [dune]  # the row did match, and stamp, before the raise
        [children] = _item_ids(db, "Children of Dune")
        assert linked == [([children], {})]
        assert data["matched"] == 0
        assert data["errors"] == ["Row 2: injected late failure"]
        assert data["imported"] == 1

    @pytest.fixture
    def recorded(self, client, monkeypatch):
        """Cover hand-offs on, every one recorded rather than stubbed with a
        raise (G115). The env var goes after the client fixture set it."""
        monkeypatch.delenv("SHELF_DISABLE_COVER_ENRICH", raising=False)
        calls = {"enqueue": [], "enrich": [], "link": []}
        monkeypatch.setattr(cover_queue, "enqueue",
                            lambda i, h=None: calls["enqueue"].append((i, h)))

        async def _noop():
            return None

        def enrich(ids):
            calls["enrich"].append(list(ids))
            return _noop()

        monkeypatch.setattr(items_common, "_enrich_import_covers", enrich)
        monkeypatch.setattr(audiobookshelf, "auto_link",
                            lambda ids, subtitles: calls["link"].append(list(ids)))
        return calls

    def test_a_failed_isbn_row_queues_no_cover_and_its_reused_id_queues_once(
            self, admin_client, db, boom_tags, recorded):
        data = _post(admin_client, _csv(
            ["title", "isbn", "tags"],
            ["Boom Book", "9780441013593", "boom"],
            ["Good Book", "9780140449136", ""],
        ), enrich_covers="on")
        [good] = _item_ids(db, "Good Book")
        assert boom_tags == [good]  # SQLite handed the good row the same id
        assert recorded["enrich"] == [[good]]
        assert recorded["enqueue"] == []
        assert data["errors"] == ["Row 2: injected late failure"]
        assert data["covers_queued"] == 1

    def test_a_failed_audible_row_queues_no_cover_hint_and_links_nothing(
            self, admin_client, db, monkeypatch, recorded):
        url = "https://m.media-amazon.com/images/I/x.jpg"
        real = csv_import.import_row
        failed = []

        def import_row(db, row, **kw):
            out = real(db, row, **kw)
            if row.get("asin") == ASIN_A:
                failed.append(out.audible_created)
                raise ValueError("injected late failure")
            return out

        monkeypatch.setattr(csv_import, "import_row", import_row)
        data = _post(admin_client, _cli_tsv(
            {"cover_url": url},
            {"asin": ASIN_B, "title": "Dune Messiah", "cover_url": url},
        ), name="library.tsv", enrich_covers="on")

        [messiah] = _item_ids(db, "Dune Messiah")
        assert _item_ids(db, "Dune") == []
        assert failed == [messiah]  # the same id, handed out twice
        assert recorded["enqueue"] == [
            (messiah, {"cover_url": url, "skip_title_search": True})]
        assert recorded["link"] == [[messiah]]
        assert data["errors"] == ["Row 2: injected late failure"]
        assert data["covers_queued"] == 1

    @pytest.mark.parametrize("tag, dropped", [
        ("boom", []),
        ("", [{"column": "page_count", "reason": "invalid_number"}]),
    ])
    def test_a_failed_rows_dropped_entry_is_absent(self, admin_client, boom_tags,
                                                    tag, dropped):
        data = _post(admin_client, _csv(
            ["title", "page_count", "tags"], ["Book", "unknown", tag]))
        assert data["dropped"] == dropped
        assert data["error_count"] == (1 if tag else 0)


@pytest.mark.parametrize("mode, counts", [
    # Skip mode leaves a hit's tags alone, so `Trashed Two` is a restore.
    ("skip", (1, 2, 2, 1, 1)),
    ("update", (2, 1, 1, 1, 2)),
])
def test_each_row_counts_once(admin_client, db, boom_tags, mode, counts):
    """One row of each kind, the error-plus-restore case among them (update
    mode): the five counts add up to the rows in the file."""
    _insert_item(db, title="Live One", isbn=None)
    for title in ("Trashed One", "Trashed Two"):
        item_write.trash_item(db, _insert_item(db, title=title, isbn=None))
    db.execute("COMMIT")
    rows = [
        ["New One", "", ""],        # imported
        ["New One", "", ""],        # skipped: an in-file duplicate
        ["Live One", "", ""],       # skip: skipped; update: imported
        ["Trashed One", "", ""],    # restored
        ["Gone", "1", ""],          # trashed
        ["", "", ""],               # error: missing title
        ["Trashed Two", "", "boom"],  # skip: restored; update: error after its restore
    ]
    data = _post(admin_client, _csv(["title", "deleted", "tags"], *rows), mode=mode)

    total = (data["imported"] + data["skipped"] + data["restored"]
             + data["trashed"] + data["error_count"])
    assert total == len(rows)
    assert (data["imported"], data["skipped"], data["restored"], data["trashed"],
            data["error_count"]) == counts
    still_trashed = db.execute("SELECT deleted_at FROM items WHERE title = 'Trashed Two'"
                               ).fetchone()[0] is not None
    assert still_trashed is (mode == "update")


def test_an_unpredicted_database_error_is_one_row_error(admin_client, db, monkeypatch):
    real = item_write.insert_item

    def insert_item(db, *a, **kw):
        new_id = real(db, *a, **kw)
        if kw.get("title") == "Bad":
            raise sqlite3.IntegrityError("UNIQUE constraint failed: injected")
        return new_id

    monkeypatch.setattr(item_write, "insert_item", insert_item)
    data = _post(admin_client, _csv(
        ["title", "location"], ["Before", "Den"], ["Bad", "Cellar"], ["After", "Den"]))

    assert _item_ids(db, "Bad") == []
    assert _count(db, "SELECT COUNT(*) FROM locations WHERE name = 'Cellar'") == 0
    assert len(_item_ids(db, "Before")) == len(_item_ids(db, "After")) == 1
    assert data["errors"] == ["Row 3: UNIQUE constraint failed: injected"]
    assert (data["imported"], data["error_count"]) == (2, 1)
    assert data["locations_created"] == ["Den"]


@pytest.mark.parametrize("statement, nth, tag", [
    ("ROLLBACK TO", 1, "boom"),  # the bad row's rollback fails
    ("RELEASE", 2, ""),          # the second good row's release fails
])
def test_a_machinery_failure_fails_the_request_and_commits_nothing(
        admin_client, db, monkeypatch, boom_tags, statement, nth, tag):
    real_execute = database._Connection.execute
    seen = []

    def execute(self, sql, *args):
        if sql.startswith(f"{statement} {csv_import._ROW_SAVEPOINT}"):
            seen.append(sql)
            if len(seen) == nth:
                raise sqlite3.OperationalError("injected savepoint failure")
        return real_execute(self, sql, *args)

    monkeypatch.setattr(database._Connection, "execute", execute)
    with pytest.raises(CsvSavepointError):
        admin_client.post(
            "/api/import/csv",
            files={"file": ("import.csv", io.BytesIO(_csv(
                ["title", "location", "tags"], ["Good", "Den", ""], ["Second", "Den", tag],
            ).encode()), "text/csv")},
            data={"mode": "skip"},
        )
    monkeypatch.undo()
    assert _item_ids(db, "Good") == []
    assert _item_ids(db, "Second") == []
    assert _count(db, "SELECT COUNT(*) FROM locations WHERE name = 'Den'") == 0


async def test_with_no_user_in_scope_the_import_still_runs_in_one_transaction(
        admin_user, db, boom_tags):
    """No user in scope, so `require_live_user` never runs and never begins
    a transaction: the route's own BEGIN IMMEDIATE is what the savepoints
    stand on. Without it every row would fail on G16."""
    from app.routers.items_csv import import_csv

    content = _csv(["title", "location", "tags"],
                   ["Boom Book", "Attic", "boom"], ["Good Book", "Attic", ""])
    upload = Mock(read=AsyncMock(return_value=content.encode()))
    request = Mock(form=AsyncMock(return_value={"file": upload, "mode": "skip"}))
    with household.user_scope(None):
        data = await import_csv(request, admin_user)

    assert _item_ids(db, "Boom Book") == []
    assert len(_item_ids(db, "Good Book")) == 1
    assert _count(db, "SELECT COUNT(*) FROM locations WHERE name = 'Attic'") == 1
    assert data["errors"] == ["Row 2: injected late failure"]
    assert data["imported"] == 1


# ---------------------------------------------------------------------------
# An unreadable file is a whole-file error (plan defect-sweep-2026-12c § 4)
# ---------------------------------------------------------------------------

_BIG = "x" * 140_000  # past csv's 131,072-character field limit
_REFUSAL = ("This file could not be read as CSV, so nothing was imported. "
            "The usual cause is a quotation mark that is never closed. "
            "Export the file again and upload it.")

# Each cause as one raw line that csv.reader refuses. The unclosed quote
# swallows every later line into one field until the limit trips.
_BAD = {
    "oversized": _BIG,
    "unclosed_quote": '"never closed' + "\n" + "word,word,word\n" * 12_000,
    "bare_cr": "a\rb",
}


def _post_raw(client, text, mode="skip", **extra):
    resp = client.post(
        "/api/import/csv",
        files={"file": ("import.csv", io.BytesIO(text.encode()), "text/csv")},
        data={"mode": mode, **extra},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _refused(data):
    assert data == {"error": _REFUSAL, "imported": 0, "skipped": 0, "errors": []}


@pytest.fixture
def side_effects(monkeypatch):
    """Records every cover or link hand-off an import could make."""
    calls = []
    monkeypatch.delenv("SHELF_DISABLE_COVER_ENRICH", raising=False)
    monkeypatch.setattr(cover_queue, "enqueue", lambda *a, **k: calls.append("enqueue"))
    monkeypatch.setattr(audiobookshelf, "auto_link", lambda *a, **k: calls.append("auto_link"))
    monkeypatch.setattr(items_common, "_enrich_import_covers",
                        lambda *a, **k: calls.append("enrich"))
    monkeypatch.setattr(cover_queue, "filter_cover_eligible",
                        lambda ids: calls.append("filter") or ids)
    return calls


@pytest.mark.parametrize("cause", list(_BAD))
def test_an_unreadable_header_is_a_whole_file_error(admin_client, db, cause):
    _refused(_post_raw(admin_client, _BAD[cause] + "\n"
                       "Book,Attic\n"))
    assert _count(db, "SELECT COUNT(*) FROM items") == 0


@pytest.mark.parametrize("cause", list(_BAD))
def test_an_unreadable_later_row_keeps_nothing_from_before_it(
        admin_client, db, side_effects, cause):
    text = "title,location,tags\nGood Book,Attic,fresh\n" + _BAD[cause] + "\n"
    _refused(_post_raw(admin_client, text, enrich_covers="1"))
    # A fresh connection: only what was committed counts.
    assert _item_ids(db, "Good Book") == []
    assert _count(db, "SELECT COUNT(*) FROM locations WHERE name = 'Attic'") == 0
    assert _count(db, "SELECT COUNT(*) FROM tags WHERE name = 'fresh'") == 0
    assert side_effects == []  # no cover queued, nothing linked


def test_an_unreadable_later_row_undoes_an_update_made_before_it(admin_client, db):
    item_id = _insert_item(db, title="Book", isbn=None, publisher="Old")
    db.execute("COMMIT")
    text = "title,publisher\nBook,New\n" + _BAD["bare_cr"] + "\n"
    _refused(_post_raw(admin_client, text, mode="update"))
    assert db.execute("SELECT publisher FROM items WHERE id = ?",
                      (item_id,)).fetchone()[0] == "Old"
