"""Portable library archive — what the library borrowed (#368), merged after the item loop."""
from __future__ import annotations

from app.services import archive_format, archive_messages, archive_plan, borrowings


def merge_borrowings(run: ImportRun) -> None:  # noqa: F821 — ImportRun lives in archive_apply, which this module must not import
    """What the library borrowed, for created items only, as `archive_history._merge_checkouts`. One
    choice in the preview, **loans**, covers both ways."""
    titles = archive_plan._titles(run.library)
    for row in run.library.get("borrowings") or []:
        new_id = run.id_map.get(archive_plan._ref_key(row.get("item_id")))
        if new_id is None:
            continue
        if not run.sel["checkouts"]:
            run.deselected["checkouts"] += 1
            continue
        title = titles.get(archive_plan._ref_key(row.get("item_id")))
        try:
            with run.savepoint("archive_history"):
                borrowings.import_archived(run.db, new_id, row)
        except archive_format.ArchiveSavepointError:
            raise  # the machinery failed: abort the import, never report it per row
        except borrowings.Refused as e:
            run.errors.append(archive_messages.borrowed(row.get("item_id"), archive_messages.borrowed_refused(e.code), title))
        except Exception as e:
            run.errors.append(archive_messages.borrowed(row.get("item_id"), archive_messages.refusal(e, row), title))
