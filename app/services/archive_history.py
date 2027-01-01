"""Portable library archive — the history merges `apply_plan` runs after its item loop: reads, checkouts, valuation history."""
from __future__ import annotations

from contextlib import contextmanager

from app import household
from app.services import archive_format, archive_messages, archive_plan, archive_values, reading


def _archived_reads(library: dict) -> list:
    """The archive's reads (R7). A non-empty `reads` wins. Otherwise a legacy
    `reading_log` is read as finished reads: new exports never write it, so a
    non-empty one means an archive from before reads existed. The reader turns
    an absent key into `[]`, so absent and empty are one answer here (G87)."""
    if library.get("reads"):
        return library["reads"]
    return [
        {"item_id": r.get("item_id"), "started_at": r.get("date_started"),
         "ended_at": r.get("date_finished"), "outcome": "finished",
         "created_at": r.get("created_at")}
        for r in library.get("reading_log") or []
    ]


@contextmanager
def _one_read(run: ImportRun, archive_id, title):  # noqa: F821 — ImportRun lives in archive_apply
    """One read row in its own savepoint, nested in its item's: a bad row is
    one error, and the same item's other rows still attach (codex-R4, G85)."""
    try:
        with run.savepoint("archive_read"):
            yield
    except archive_format.ArchiveSavepointError:
        raise  # the machinery failed: abort the import, never report it per row
    except Exception as e:
        run.errors.append(archive_messages.reads(archive_id, archive_messages.refusal(e), title))


def _merge_reads(run: ImportRun) -> None:  # noqa: F821 — ImportRun lives in archive_apply, which this module must not import
    """Give each item this import created the archive's reads, exactly
    (`reading.replace_closed_reads`). A matched or restored item has no
    `id_map` entry, so no archived read attaches to it (G27); its summary's
    own read is the funnel's. The selection key stays `reading_log` (R7)."""
    db = run.db
    by_item: dict[int, list] = {}
    for row in _archived_reads(run.library):
        new_id = run.id_map.get(archive_plan._ref_key(row.get("item_id")))
        if new_id is None:
            continue
        if not run.sel["reading_log"]:
            run.deselected["reading_log"] += 1
            continue
        by_item.setdefault(new_id, []).append(row)
    titles = archive_plan._titles(run.library)
    for new_id, rows in by_item.items():
        archive_id = rows[0].get("item_id")
        title = titles.get(archive_plan._ref_key(archive_id))
        if (archive_plan._ref_key(archive_id) not in run.finish_reported
                and any(reading.in_future(row.get("ended_at")) for row in rows)):
            run.errors.append(archive_messages.record(
                archive_id, archive_messages.read_without_finish_date(), title))
        try:
            with run.savepoint("archive_history"):
                # The importer's history: an archive carries one person's
                # reads, and they land on whoever imports it (Households 2b,
                # D10). With no user in scope they would be nobody's, so they
                # are refused, as the funnel refuses personal state.
                user_id = household.scope_user(db)
                if user_id is None:
                    raise household.UserScopeMissing("reads need a user in scope")
                reading.replace_closed_reads(
                    db, user_id, new_id, rows, lambda: _one_read(run, archive_id, title))
        except archive_format.ArchiveSavepointError:
            raise  # the machinery failed: abort the import, never report it per row
        except Exception as e:
            run.errors.append(archive_messages.reads(archive_id, archive_messages.refusal(e), title))


def _merge_checkouts(run: ImportRun) -> None:  # noqa: F821 — ImportRun lives in archive_apply, which this module must not import
    db, titles = run.db, archive_plan._titles(run.library)
    for row in run.library.get("checkouts") or []:
        new_id = run.id_map.get(archive_plan._ref_key(row.get("item_id")))
        if new_id is None:
            continue
        if not run.sel["checkouts"]:
            run.deselected["checkouts"] += 1
            continue
        title = titles.get(archive_plan._ref_key(row.get("item_id")))
        try:
            with run.savepoint("archive_history"):
                borrower_id = run.get_borrower_id(row.get("borrower"))
                if borrower_id is None:
                    run.errors.append(archive_messages.checkout(row.get("item_id"), archive_messages.missing_borrower(), title))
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
                    run.errors.append(archive_messages.checkout(row.get("item_id"), archive_messages.not_in_this_library(), title))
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
            run.errors.append(archive_messages.checkout(row.get("item_id"), archive_messages.refusal(e, row), title))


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
                                *archive_values.valuation_numbers(row),
                                row.get("created_at") if archive_plan._present(row.get("created_at")) else archive_plan._sql_now(db),
                                household.scope_id(db),
                            ),
                        )
            except archive_format.ArchiveSavepointError:
                raise
            except Exception as e:
                run.errors.append(archive_messages.valuation_failed(archive_messages.refusal(e)))
        else:
            run.errors.append(archive_messages.valuation_kept(len(vh_rows)))
