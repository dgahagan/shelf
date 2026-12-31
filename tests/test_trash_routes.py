"""The Trash API: restore, delete permanently, empty expired.

Rows are seeded and trashed through the funnel functions, then committed
before the first request (G48). Expiry is a raw backdate on this connection.
"""

import json
import sqlite3
from contextlib import contextmanager

import pytest

from app.services import item_copies, item_write, trash
from app.services.item_write import insert_item
from tests.conftest import _insert_borrower, _insert_foreign_location, _insert_location


def _item(db, title="Trash Route", **fields):
    return insert_item(db, title=title, source="test", **fields)


def _item_with_copies(db, title, n=2):
    """An item with a primary copy and `n - 1` secondaries; returns (item, [copy ids])."""
    loc = _insert_location(db, f"{title} shelf")
    item_id = _item(db, title, location_id=loc)
    primary = db.execute(
        "SELECT id FROM copies_live WHERE item_id = ? AND is_primary = 1", (item_id,)
    ).fetchone()["id"]
    others = [item_copies.add_copy(db, item_id, {"location_id": loc}) for _ in range(n - 1)]
    return item_id, [primary, *others]


def _backdate_item(db, item_id, days):
    db.execute(
        "UPDATE items SET deleted_at = datetime('now', ?) WHERE id = ?",
        (f"-{days} days", item_id),
    )


def _backdate_copy(db, copy_id, days):
    db.execute(
        "UPDATE item_copies SET deleted_at = datetime('now', ?) WHERE id = ?",
        (f"-{days} days", copy_id),
    )


def _physical_item(db, item_id):
    return db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()


def _physical_copy(db, copy_id):
    return db.execute("SELECT * FROM item_copies WHERE id = ?", (copy_id,)).fetchone()


def _tag(db, item_id, name="keepme"):
    tag_id = db.execute("INSERT INTO tags (name) VALUES (?)", (name,)).lastrowid
    db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item_id, tag_id))
    return tag_id


def _loan(db, item_id, *, open_=True):
    bid = _insert_borrower(db, f"Borrower {item_id}")
    return db.execute(
        "INSERT INTO checkouts (item_id, borrower_id, checked_in) VALUES (?, ?, ?)",
        (item_id, bid, None if open_ else "2026-01-01"),
    ).lastrowid


def _install_lock_probe(monkeypatch, sql_prefix):
    """Record whether a rival writer can take the lock when `sql_prefix` runs.

    Wraps the Trash router's `get_db` so each statement starting with
    `sql_prefix` is followed by a zero-timeout rival `BEGIN IMMEDIATE`; the
    returned list gains "acquired" or "locked: …" per hit.
    """
    import app.config
    import app.routers.trash as trash_router

    probe_results = []
    real_get_db = trash_router.get_db

    class LockProbingConnection:
        def __init__(self, conn):
            self._conn = conn

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def execute(self, sql, *args, **kwargs):
            result = self._conn.execute(sql, *args, **kwargs)
            if sql.startswith(sql_prefix):
                rival = sqlite3.connect(str(app.config.DATABASE_PATH), timeout=0)
                try:
                    rival.execute("BEGIN IMMEDIATE")
                    probe_results.append("acquired")
                    rival.rollback()
                except sqlite3.OperationalError as exc:
                    probe_results.append(f"locked: {exc}")
                finally:
                    rival.close()
            return result

    @contextmanager
    def probing_get_db():
        with real_get_db() as conn:
            yield LockProbingConnection(conn)

    monkeypatch.setattr(trash_router, "get_db", probing_get_db)
    return probe_results


def _toast(resp):
    """What the row's button did: a toast, since a notice over the list may be out of view."""
    toast = json.loads(resp.headers["HX-Trigger"])["showToast"]
    return toast["type"], toast["message"]


class TestRestoreItem:
    def test_restores_with_loans_tags_and_copies_intact(self, editor_client, db):
        item_id, copies = _item_with_copies(db, "Round Trip")
        _tag(db, item_id)
        loan = _loan(db, item_id)
        item_write.trash_item(db, item_id)
        db.commit()

        resp = editor_client.post(f"/api/trash/items/{item_id}/restore")
        assert resp.status_code == 200
        assert _toast(resp) == ("success", "Restored 1 item.")
        assert db.execute("SELECT 1 FROM items_live WHERE id = ?", (item_id,)).fetchone()
        assert db.execute(
            "SELECT COUNT(*) FROM item_tags WHERE item_id = ?", (item_id,)
        ).fetchone()[0] == 1
        assert db.execute(
            "SELECT checked_in FROM checkouts WHERE id = ?", (loan,)
        ).fetchone()["checked_in"] is None
        assert db.execute(
            "SELECT COUNT(*) FROM copies_live WHERE item_id = ?", (item_id,)
        ).fetchone()[0] == len(copies)

    def test_restoring_a_live_item_is_idempotent(self, editor_client, db):
        item_id = _item(db, "Already Live")
        db.commit()
        resp = editor_client.post(f"/api/trash/items/{item_id}/restore")
        assert resp.status_code == 200
        assert _toast(resp) == ("error", "That row is not in Trash anymore.")

    def test_restoring_a_missing_item_is_404(self, editor_client):
        assert editor_client.post("/api/trash/items/99999/restore").status_code == 404


class TestRestoreCopy:
    def test_restores_a_trashed_copy_of_a_live_item_as_secondary(self, editor_client, db):
        item_id, (primary, secondary) = _item_with_copies(db, "Copy Back")
        item_copies.trash_copy(db, secondary)
        db.commit()

        resp = editor_client.post(f"/api/trash/copies/{secondary}/restore")
        assert resp.status_code == 200
        assert _toast(resp) == ("success", "Restored the copy.")
        row = db.execute("SELECT * FROM copies_live WHERE id = ?", (secondary,)).fetchone()
        assert row is not None and row["is_primary"] == 0
        assert db.execute(
            "SELECT is_primary FROM copies_live WHERE id = ?", (primary,)
        ).fetchone()["is_primary"] == 1

    def test_restored_trashed_primary_returns_as_secondary(self, editor_client, db):
        item_id, (primary, secondary) = _item_with_copies(db, "Old Primary")
        item_copies.trash_copy(db, primary)  # promotes `secondary`
        db.commit()

        assert editor_client.post(f"/api/trash/copies/{primary}/restore").status_code == 200
        assert db.execute(
            "SELECT is_primary FROM copies_live WHERE id = ?", (primary,)
        ).fetchone()["is_primary"] == 0
        assert db.execute(
            "SELECT is_primary FROM copies_live WHERE id = ?", (secondary,)
        ).fetchone()["is_primary"] == 1

    @pytest.mark.parametrize("others", [0, 1])
    def test_a_copy_at_another_librarys_location_comes_back(self, editor_client, db, others):
        """Alone it becomes the primary, with no location. Beside another copy
        it is a secondary and keeps what is stored."""
        item_id, copies = _item_with_copies(db, "Theirs Back", n=1 + others)
        copy = copies[-1]
        item_copies.trash_copy(db, copy)
        theirs = _insert_foreign_location(db)
        db.execute("UPDATE item_copies SET location_id = ?, position_order = 5 WHERE id = ?",
                   (theirs, copy))
        db.commit()
        seam = _physical_item(db, item_id)["location_id"]

        assert editor_client.post(f"/api/trash/copies/{copy}/restore").status_code == 200

        row = db.execute("SELECT * FROM copies_live WHERE id = ?", (copy,)).fetchone()
        assert (row["is_primary"], row["location_id"], row["position_order"]) == (
            (0, theirs, 5) if others else (1, None, None))
        assert _physical_item(db, item_id)["location_id"] == (seam if others else None)

    def test_copy_of_a_trashed_item_is_refused_and_nothing_written(self, editor_client, db):
        item_id, (_primary, secondary) = _item_with_copies(db, "Item Gone")
        item_copies.trash_copy(db, secondary)
        item_write.trash_item(db, item_id)
        db.commit()
        before = _physical_copy(db, secondary)["deleted_at"]

        resp = editor_client.post(f"/api/trash/copies/{secondary}/restore")
        assert resp.status_code == 200
        assert _physical_copy(db, secondary)["deleted_at"] == before
        assert _physical_item(db, item_id)["deleted_at"] is not None

    def test_already_live_copy_answers_unchanged(self, editor_client, db):
        _item_id, (_primary, secondary) = _item_with_copies(db, "Live Copy")
        db.commit()
        before = dict(_physical_copy(db, secondary))

        resp = editor_client.post(f"/api/trash/copies/{secondary}/restore")
        assert resp.status_code == 200
        assert _toast(resp) == ("error", "That row is not in Trash anymore.")
        assert dict(_physical_copy(db, secondary)) == before

    def test_missing_copy_is_404(self, editor_client):
        assert editor_client.post("/api/trash/copies/99999/restore").status_code == 404

    def test_copy_state_tells_the_three_none_cases_apart(self, db):
        item_id, (_primary, live, trashed_copy) = _item_with_copies(db, "States", n=3)
        item_copies.trash_copy(db, trashed_copy)
        assert trash.copy_state(db, 99999) is None
        assert trash.copy_state(db, live) == "live"
        assert trash.copy_state(db, trashed_copy) == "trashed"
        item_write.trash_item(db, item_id)
        assert trash.copy_state(db, live) == "item_trashed"
        assert trash.copy_state(db, trashed_copy) == "item_trashed"


class TestPurgeItem:
    def test_purge_fires_the_cascades_and_nulls_scan_log(self, admin_client, db):
        import app.config

        item_id, copies = _item_with_copies(db, "Purge Me")
        _tag(db, item_id)
        _loan(db, item_id)
        cover = app.config.COVERS_DIR / "purge-me.jpg"
        cover.parent.mkdir(parents=True, exist_ok=True)
        cover.write_bytes(b"jpeg")
        db.execute("UPDATE items SET cover_path = ? WHERE id = ?", ("purge-me.jpg", item_id))
        log_id = db.execute(
            "INSERT INTO scan_log (isbn, media_type, result, item_id) VALUES (?, ?, ?, ?)",
            ("9780000000001", "book", "added", item_id),
        ).lastrowid
        item_write.trash_item(db, item_id)
        db.commit()

        resp = admin_client.delete(f"/api/trash/items/{item_id}")
        assert resp.status_code == 200
        assert _physical_item(db, item_id) is None
        for table in ("checkouts", "item_tags", "item_copies"):
            assert db.execute(
                f"SELECT COUNT(*) FROM {table} WHERE item_id = ?", (item_id,)
            ).fetchone()[0] == 0, table
        assert db.execute(
            "SELECT item_id FROM scan_log WHERE id = ?", (log_id,)
        ).fetchone()["item_id"] is None
        # Out of scope, pinned so nobody adds an unlink by accident: no delete
        # path removes a cover file.
        assert cover.exists()

    def test_purging_a_live_item_is_refused(self, admin_client, db):
        item_id = _item(db, "Still Live")
        db.commit()
        assert admin_client.delete(f"/api/trash/items/{item_id}").status_code == 404
        assert _physical_item(db, item_id)["deleted_at"] is None


class TestPurgeCopy:
    def test_purge_removes_only_that_copy_and_mints_no_primary(self, admin_client, db):
        item_id, (primary, secondary, third) = _item_with_copies(db, "Copy Purge", n=3)
        item_copies.trash_copy(db, secondary)
        db.commit()
        before = {
            r["id"]: r["is_primary"]
            for r in db.execute("SELECT id, is_primary FROM item_copies WHERE item_id = ?", (item_id,))
            if r["id"] != secondary
        }

        resp = admin_client.delete(f"/api/trash/copies/{secondary}")
        assert resp.status_code == 200
        # Said, and with no row left the focus goes to the link above the list.
        assert "Permanently deleted 1 row." in resp.headers["HX-Trigger"]
        assert "trash-filter" in resp.headers["HX-Trigger-After-Settle"]
        assert _physical_copy(db, secondary) is None
        after = {
            r["id"]: r["is_primary"]
            for r in db.execute("SELECT id, is_primary FROM item_copies WHERE item_id = ?", (item_id,))
        }
        assert after == before

    def test_purging_a_live_copy_is_refused(self, admin_client, db):
        _item_id, (_primary, secondary) = _item_with_copies(db, "Live Copy Purge")
        db.commit()
        assert admin_client.delete(f"/api/trash/copies/{secondary}").status_code == 404
        assert _physical_copy(db, secondary) is not None


class TestEmptyExpired:
    def _seed(self, db):
        old = _item(db, "Old Trash")
        new = _item(db, "New Trash")
        item_write.trash_item(db, old)
        item_write.trash_item(db, new)
        _backdate_item(db, old, 200)
        _backdate_item(db, new, 10)
        live_item, (_p1, live_copy) = _item_with_copies(db, "Live Holder")
        item_copies.trash_copy(db, live_copy)
        _backdate_copy(db, live_copy, 200)
        gone_item, (_p2, gone_copy) = _item_with_copies(db, "Trashed Holder")
        item_copies.trash_copy(db, gone_copy)
        _backdate_copy(db, gone_copy, 200)
        item_write.trash_item(db, gone_item)  # trashed now: not expired itself
        db.commit()
        return old, new, live_copy, gone_item, gone_copy

    def test_purges_only_what_is_past_the_window(self, admin_client, db):
        old, new, live_copy, gone_item, gone_copy = self._seed(db)

        resp = admin_client.post("/api/trash/empty-expired")
        assert resp.status_code == 200
        assert any(f'"trash-restore-item-{left}"' in resp.headers["HX-Trigger-After-Settle"]
                   for left in (new, gone_item))
        assert _physical_item(db, old) is None
        assert _physical_item(db, new) is not None
        assert _physical_copy(db, live_copy) is None
        # A copy of a trashed item is left to its item.
        assert _physical_copy(db, gone_copy) is not None
        assert _physical_item(db, gone_item) is not None

    def test_zero_retention_purges_nothing(self, admin_client, db):
        old, new, live_copy, _gone_item, gone_copy = self._seed(db)
        db.execute(
            "INSERT INTO settings (key, value) VALUES ('trash_retention_days', '0')"
        )
        db.commit()

        assert admin_client.post("/api/trash/empty-expired").status_code == 200
        assert _physical_item(db, old) is not None
        assert _physical_copy(db, live_copy) is not None

    def test_the_set_is_chosen_under_the_write_lock(self, admin_client, db, monkeypatch):
        """G18: a rival writer must already be locked out when expired_ids reads."""
        self._seed(db)
        probe_results = _install_lock_probe(monkeypatch, "SELECT i.id FROM items i WHERE")
        assert admin_client.post("/api/trash/empty-expired").status_code == 200
        assert probe_results, "expired_ids never ran — the probe did not fire"
        assert probe_results[0].startswith("locked"), (
            f"got {probe_results[0]!r} — Empty expired chose its set outside "
            "the write lock (G18)"
        )


class TestGuardReadsAreUnderTheLock:
    """G18 for the single-row routes: the read that decides runs under the lock.

    Restore item is not here: its guard is the `UPDATE` itself, which takes
    the write lock on its own, so no probe can tell a missing `BEGIN
    IMMEDIATE` apart there.
    """

    def _purge_item_target(self, db):
        item_id = _item(db, "Probe Purge Item")
        item_write.trash_item(db, item_id)
        return "delete", f"/api/trash/items/{item_id}"

    def _copy_target(self, db, method, suffix):
        _item_id, (_primary, secondary) = _item_with_copies(db, f"Probe {suffix}")
        item_copies.trash_copy(db, secondary)
        return method, f"/api/trash/copies/{secondary}{suffix}"

    @pytest.mark.parametrize("route,guard_sql", [
        ("purge_item", "SELECT id FROM items WHERE id = ? AND deleted_at IS NOT NULL"),
        ("purge_copy", "SELECT id FROM item_copies WHERE id = ? AND deleted_at IS NOT NULL"),
        ("restore_copy", "SELECT c.deleted_at AS copy_deleted"),
    ])
    def test_the_guard_read_holds_the_write_lock(self, admin_client, db, monkeypatch, route, guard_sql):
        if route == "purge_item":
            method, path = self._purge_item_target(db)
        elif route == "purge_copy":
            method, path = self._copy_target(db, "delete", "")
        else:
            method, path = self._copy_target(db, "post", "/restore")
        db.commit()
        probe_results = _install_lock_probe(monkeypatch, guard_sql)
        assert getattr(admin_client, method)(path).status_code == 200
        assert probe_results, f"{route}'s guard read never ran — the probe did not fire"
        assert probe_results[0].startswith("locked"), (
            f"got {probe_results[0]!r} — {route} read its guard outside the write lock (G18)"
        )


class TestStaleWritesToATrashedItem:
    """A page opened before the item went to Trash can still post to it."""

    def test_checkout_refuses_a_trashed_item(self, editor_client, db):
        item_id = _item(db, "Stale Lend")
        borrower = _insert_borrower(db, "Stale Borrower")
        item_write.trash_item(db, item_id)
        db.commit()
        resp = editor_client.post(
            f"/api/items/{item_id}/checkout",
            data={"borrower_id": borrower}, follow_redirects=False,
        )
        assert resp.status_code == 404
        assert db.execute(
            "SELECT COUNT(*) AS n FROM checkouts WHERE item_id = ?", (item_id,)
        ).fetchone()["n"] == 0

    def test_edit_refuses_a_trashed_item(self, editor_client, db):
        item_id = _item(db, "Stale Edit")
        item_write.trash_item(db, item_id)
        db.commit()
        resp = editor_client.post(
            f"/api/items/{item_id}",
            data={"title": "Renamed In Trash"}, follow_redirects=False,
        )
        assert resp.status_code == 404
        assert _physical_item(db, item_id)["title"] == "Stale Edit"


class TestRoles:
    EDITOR_ROUTES = [
        ("post", "/api/trash/items/1/restore"),
        ("post", "/api/trash/copies/1/restore"),
    ]
    ADMIN_ROUTES = [
        ("delete", "/api/trash/items/1"),
        ("delete", "/api/trash/copies/1"),
        ("post", "/api/trash/empty-expired"),
    ]

    @pytest.mark.parametrize("method,path", EDITOR_ROUTES + ADMIN_ROUTES)
    def test_viewer_is_refused_everywhere(self, viewer_client, method, path):
        assert getattr(viewer_client, method)(path).status_code == 403

    @pytest.mark.parametrize("method,path", ADMIN_ROUTES)
    def test_editor_is_refused_the_admin_routes(self, editor_client, method, path):
        assert getattr(editor_client, method)(path).status_code == 403

    @pytest.mark.parametrize("method,path", EDITOR_ROUTES)
    def test_editor_reaches_the_restore_routes(self, editor_client, method, path):
        # 404: no such row — but past the role check.
        assert getattr(editor_client, method)(path).status_code == 404


def _trashed(db, title):
    item_id = _item(db, title)
    item_write.trash_item(db, item_id)
    return item_id


def _is_trashed(db, item_id):
    return _physical_item(db, item_id)["deleted_at"] is not None


def _error_toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]


BULK = "/api/trash/items/restore"


class TestBulkRestore:
    """Restore selected: one locked request for many items (Trash bulk restore)."""

    def test_restores_every_posted_item(self, editor_client, db):
        ids = [_trashed(db, f"Bulk {n}") for n in range(3)]
        bystander = _trashed(db, "Bulk Unselected")
        db.commit()
        resp = editor_client.post(BULK, data={"item_id": [str(i) for i in ids]})
        assert resp.status_code == 200
        assert not any(_is_trashed(db, i) for i in ids)
        assert _is_trashed(db, bystander)
        assert 'data-testid="trash-restored-notice"' in resp.text
        assert "Restored 3 items." in resp.text
        assert "already restored" not in resp.text

    def test_counts_live_and_unknown_ids_as_skipped(self, editor_client, db):
        trashed = _trashed(db, "Bulk Trashed")
        live = _item(db, "Bulk Live")
        db.commit()
        resp = editor_client.post(BULK, data={"item_id": [str(trashed), str(live), "99999"]})
        assert resp.status_code == 200
        assert not _is_trashed(db, trashed)
        assert "Restored 1 item." in resp.text
        assert "2 were already restored or deleted elsewhere." in resp.text

    def test_nothing_restored_is_the_not_found_notice_at_200(self, editor_client, db):
        live = _item(db, "Bulk Only Live")
        trashed = _trashed(db, "Bulk Bystander")
        db.commit()
        resp = editor_client.post(BULK, data={"item_id": [str(live), "99999"]})
        assert resp.status_code == 200
        assert 'data-testid="trash-notice-not-found"' in resp.text
        assert "trash-restored-notice" not in resp.text
        assert _is_trashed(db, trashed)
        assert not _is_trashed(db, live)

    def test_no_ids_answers_the_list_unchanged(self, editor_client, db):
        trashed = _trashed(db, "Bulk Untouched")
        db.commit()
        resp = editor_client.post(BULK)
        assert resp.status_code == 200
        assert 'id="trash-list"' in resp.text
        assert "trash-restored-notice" not in resp.text
        assert "trash-notice-not-found" not in resp.text
        assert _is_trashed(db, trashed)

    def test_another_households_item_is_skipped(self, two_households, db):
        from app import household
        from app.database import get_db

        h1, h2 = two_households["h1"]["item"], two_households["h2"]["item"]
        for hid, item_id in ((1, h1), (2, h2)):
            with household.household_scope(hid), get_db() as conn:  # G174
                assert item_write.trash_item(conn, item_id)

        resp = two_households["client"].post(BULK, data={"item_id": [str(h1), str(h2)]})
        assert resp.status_code == 200
        assert not _is_trashed(db, h2)
        assert _is_trashed(db, h1)
        assert "Restored 1 item." in resp.text
        assert "1 was already restored or deleted elsewhere." in resp.text

    def test_viewer_is_refused_and_nothing_restored(self, viewer_client, db):
        trashed = _trashed(db, "Bulk Viewer")
        db.commit()
        assert viewer_client.post(BULK, data={"item_id": [str(trashed)]}).status_code == 403
        assert _is_trashed(db, trashed)

    def test_editor_restores(self, editor_client, db):
        trashed = _trashed(db, "Bulk Editor")
        db.commit()
        assert editor_client.post(BULK, data={"item_id": [str(trashed)]}).status_code == 200
        assert not _is_trashed(db, trashed)

    def test_anonymous_is_refused_and_nothing_restored(self, client, db):
        trashed = _trashed(db, "Bulk Anonymous")
        db.commit()
        resp = client.post(BULK, data={"item_id": [str(trashed)]}, follow_redirects=False)
        assert resp.status_code == 303
        assert _is_trashed(db, trashed)

    def test_over_the_cap_is_a_400_toast_and_restores_nothing(self, editor_client, db, monkeypatch):
        import app.config

        monkeypatch.setattr(app.config, "TRASH_BULK_RESTORE_MAX", 2)
        ids = [_trashed(db, f"Bulk Cap {n}") for n in range(3)]
        db.commit()
        resp = editor_client.post(BULK, data={"item_id": [str(i) for i in ids]})
        assert resp.status_code == 400
        assert _error_toast(resp) == {
            "message": "Select at most 2 items to restore at once.", "type": "error",
        }
        assert all(_is_trashed(db, i) for i in ids)

    @pytest.mark.parametrize("bad", ["abc", "", "-1", "1.5"])
    def test_a_non_integer_id_refuses_the_whole_selection(self, editor_client, db, bad):
        trashed = _trashed(db, "Bulk Malformed")
        db.commit()
        resp = editor_client.post(BULK, data={"item_id": [str(trashed), bad]})
        assert resp.status_code == 400
        assert _error_toast(resp) == {
            "message": "That selection could not be read — reload Trash and try again.",
            "type": "error",
        }
        assert _is_trashed(db, trashed)

    def test_a_duplicated_id_is_restored_and_counted_once(self, editor_client, db):
        trashed = _trashed(db, "Bulk Twice")
        db.commit()
        resp = editor_client.post(BULK, data={"item_id": [str(trashed), str(trashed)]})
        assert resp.status_code == 200
        assert not _is_trashed(db, trashed)
        assert "Restored 1 item." in resp.text
        assert "already restored" not in resp.text

    def test_the_lock_is_taken_before_any_restore(self, editor_client, db, monkeypatch):
        """D6/G18: a statement-order pin, not a rival probe — restore_item's
        guard is the UPDATE itself, so a rival is locked out at the first
        UPDATE either way (see TestGuardReadsAreUnderTheLock)."""
        import app.routers.trash as trash_router

        ids = [_trashed(db, f"Bulk Lock {n}") for n in range(2)]
        db.commit()
        statements = []
        real_get_db = trash_router.get_db

        class RecordingConnection:
            def __init__(self, conn):
                self._conn = conn

            def __getattr__(self, name):
                return getattr(self._conn, name)

            def execute(self, sql, *args, **kwargs):
                statements.append(sql)
                return self._conn.execute(sql, *args, **kwargs)

        @contextmanager
        def recording_get_db():
            with real_get_db() as conn:
                yield RecordingConnection(conn)

        monkeypatch.setattr(trash_router, "get_db", recording_get_db)
        assert editor_client.post(BULK, data={"item_id": [str(i) for i in ids]}).status_code == 200
        restores = [n for n, sql in enumerate(statements)
                    if sql.startswith("UPDATE items SET deleted_at = NULL")]
        assert len(restores) == 2, statements
        assert statements[0] == "BEGIN IMMEDIATE", (
            f"first statement was {statements[0]!r} — Restore selected wrote "
            "before taking the write lock (G18)"
        )

    def test_the_item_returns_with_its_live_copies_only(self, editor_client, db):
        item_id, (primary, secondary) = _item_with_copies(db, "Bulk Copies")
        item_copies.trash_copy(db, secondary)
        item_write.trash_item(db, item_id)
        db.commit()
        resp = editor_client.post(BULK, data={"item_id": [str(item_id)]})
        assert resp.status_code == 200
        assert not _is_trashed(db, item_id)
        live = [r["id"] for r in db.execute(
            "SELECT id FROM copies_live WHERE item_id = ?", (item_id,))]
        assert live == [primary]
        assert _physical_copy(db, secondary)["deleted_at"] is not None

    @pytest.mark.parametrize("extra", [1, 2])
    def test_past_the_form_field_ceiling_is_the_cap_toast(self, editor_client, db, extra):
        """codex-R1: 1001 fields parse and fail the count; 1002 fail Starlette's
        own max_fields — both must answer the visible toast, not a bare 400."""
        import app.config

        cap = app.config.TRASH_BULK_RESTORE_MAX
        trashed = [_trashed(db, f"Bulk Ceiling {n}") for n in range(2)]
        db.commit()
        fillers = [str(100_000 + n) for n in range(cap + extra - len(trashed))]
        resp = editor_client.post(BULK, data={"item_id": [str(i) for i in trashed] + fillers})
        assert resp.status_code == 400
        assert _error_toast(resp) == {
            "message": f"Select at most {cap} items to restore at once.", "type": "error",
        }
        assert all(_is_trashed(db, i) for i in trashed)

    def test_the_field_ceiling_follows_the_cap(self, editor_client, db, monkeypatch):
        """Past Starlette's default 1000 fields but under a raised cap: the
        handler's own `max_fields` must let the post through."""
        import app.config

        monkeypatch.setattr(app.config, "TRASH_BULK_RESTORE_MAX", 1200)
        trashed = [_trashed(db, f"Bulk Raised {n}") for n in range(2)]
        db.commit()
        fillers = [str(100_000 + n) for n in range(1100)]
        resp = editor_client.post(BULK, data={"item_id": [str(i) for i in trashed] + fillers})
        assert resp.status_code == 200
        assert not any(_is_trashed(db, i) for i in trashed)
        assert "Restored 2 items." in resp.text

    @pytest.mark.parametrize("huge", [str(2**63), "1" * 20, "0" * 20 + "1"])
    def test_an_id_past_sqlite_integer_range_is_refused_not_a_500(self, editor_client, db, huge):
        trashed = _trashed(db, "Bulk Huge")
        db.commit()
        resp = editor_client.post(BULK, data={"item_id": [str(trashed), huge]})
        assert resp.status_code == 400
        assert _error_toast(resp)["type"] == "error"
        assert _is_trashed(db, trashed)

    def test_ids_are_deduplicated_on_their_integer_value(self, editor_client, db):
        trashed = _trashed(db, "Bulk Leading Zero")
        db.commit()
        resp = editor_client.post(BULK, data={"item_id": [str(trashed), f"0{trashed}"]})
        assert resp.status_code == 200
        assert "Restored 1 item." in resp.text
        assert "already restored" not in resp.text


def test_each_button_in_trash_names_its_item(admin_client, db):
    item = _item(db, title="Named Item")
    holder, copies = _item_with_copies(db, "Named Holder")
    db.commit()
    admin_client.delete(f"/api/items/{item}")
    admin_client.delete(f"/api/items/{holder}/copies/{copies[1]}")
    html = admin_client.get("/trash").text
    for name in ("Restore: Named Item", "Delete permanently: Named Item",
                 "Restore: Named Holder, Copy #2", "Delete permanently: Named Holder, Copy #2"):
        assert f'aria-label="{name}"' in html
