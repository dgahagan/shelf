"""Portable library archive — the history merges `apply_plan` runs after its item loop: reading log, checkouts, valuation history."""
from __future__ import annotations

from app import household
from app.services import archive_format, archive_plan


def _merge_reading_log(run: ImportRun) -> None:  # noqa: F821 — ImportRun lives in archive_apply, which this module must not import
    db = run.db
    for row in run.library.get("reading_log") or []:
        new_id = run.id_map.get(archive_plan._ref_key(row.get("item_id")))
        if new_id is None:
            continue
        if not run.sel["reading_log"]:
            run.deselected["reading_log"] += 1
            continue
        try:
            with run.savepoint("archive_history"):
                # The importer's history: an archive carries one person's log,
                # and it lands on whoever imports it (Households 2b, D10). With
                # no user in scope the row would be NULL-owned and nobody could
                # ever see it, so it is refused, as the funnel refuses personal
                # state (diff review m3).
                if household.scope_user(db) is None:
                    raise household.UserScopeMissing("a reading_log row needs a user in scope")
                db.execute(
                    "INSERT INTO reading_log (item_id, status, date_started, date_finished, "
                    "notes, created_at, user_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        new_id, row.get("status"), row.get("date_started"),
                        row.get("date_finished"), row.get("notes"),
                        row.get("created_at") if archive_plan._present(row.get("created_at")) else archive_plan._sql_now(db),
                        household.scope_user(db),
                    ),
                )
        except archive_format.ArchiveSavepointError:
            raise  # the machinery failed: abort the import, never report it per row
        except Exception as e:
            run.errors.append(f"reading_log for archive item {row.get('item_id')}: {e}")


def _merge_checkouts(run: ImportRun) -> None:  # noqa: F821 — ImportRun lives in archive_apply, which this module must not import
    db = run.db
    for row in run.library.get("checkouts") or []:
        new_id = run.id_map.get(archive_plan._ref_key(row.get("item_id")))
        if new_id is None:
            continue
        if not run.sel["checkouts"]:
            run.deselected["checkouts"] += 1
            continue
        try:
            with run.savepoint("archive_history"):
                borrower_id = run.get_borrower_id(row.get("borrower"))
                if borrower_id is None:
                    run.errors.append(f"Checkout for archive item {row.get('item_id')}: missing borrower name")
                    continue
                # `checkouts` has no household column: the loan belongs to its
                # item's. Confirm both ends are this household's, in this
                # transaction. The physical items, scoped, because a trashed
                # item's loan is exported and so must import.
                if not db.execute(
                    "SELECT 1 FROM items WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)", (new_id,)
                ).fetchone() or not db.execute(
                    "SELECT 1 FROM borrowers_live WHERE id = ?", (borrower_id,)
                ).fetchone():
                    run.errors.append(f"Checkout for archive item {row.get('item_id')}: not in this library")
                    continue
                db.execute(
                    "INSERT INTO checkouts (item_id, borrower_id, checked_out, due_date, "
                    "checked_in, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        new_id, borrower_id,
                        row.get("checked_out") if archive_plan._present(row.get("checked_out")) else archive_plan._sql_now(db),
                        row.get("due_date"), row.get("checked_in"), row.get("notes"),
                        row.get("created_at") if archive_plan._present(row.get("created_at")) else archive_plan._sql_now(db),
                    ),
                )
        except archive_format.ArchiveSavepointError:
            raise  # the machinery failed: abort the import, never report it per row
        except Exception as e:
            run.errors.append(f"Checkout for archive item {row.get('item_id')}: {e}")


def _merge_valuation_history(run: ImportRun) -> None:  # noqa: F821 — ImportRun lives in archive_apply, which this module must not import
    db = run.db
    # valuation_history: only into an empty table — merging another
    # collection's totals would garble the chart.
    vh_rows = run.library.get("valuation_history") or []
    if vh_rows and not run.sel["valuation_history"]:
        run.deselected["valuation_history"] += len(vh_rows)
    elif vh_rows:
        existing_count = db.execute("SELECT COUNT(*) AS c FROM valuation_history_live").fetchone()["c"]
        if existing_count == 0:
            # One savepoint for the whole section: half a chart is worse than
            # none, so a failing row leaves the section unmerged (one error).
            try:
                with run.savepoint("archive_history"):
                    for row in vh_rows:
                        db.execute(
                            "INSERT INTO valuation_history (total_value, priced_count, created_at, "
                            "household_id) VALUES (?, ?, ?, ?)",
                            (
                                row.get("total_value"), row.get("priced_count"),
                                row.get("created_at") if archive_plan._present(row.get("created_at")) else archive_plan._sql_now(db),
                                household.scope_id(db),
                            ),
                        )
            except archive_format.ArchiveSavepointError:
                raise
            except Exception as e:
                run.errors.append(f"valuation_history: not merged — {e}")
        else:
            run.errors.append(
                f"valuation_history: {len(vh_rows)} row(s) not merged — "
                "local valuation history already exists"
            )
