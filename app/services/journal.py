"""The reading journal: the one writer of `reading_entries` (reading life, part 3b).

An entry is one dated update on a read: an optional progress value, optional
text, or both (design § 1). It names a read, never a user or an item; the read
names both. This module is the only code that inserts, updates or deletes
`reading_entries`;
`tests/test_item_write.py::TestSingleWritePath::test_only_journal_writes_reading_entries`
pins that (plan R1).

**Which read an entry attaches to** is not decided here. It is
`reading.entry_read(db, user_id, item_id)` (plan R3), resolved at submit time
under the write lock; the router calls `reading`, then `journal`. This module
must not import `reading` at module top: plan R4 has `reading` import this
module for its read rules. `timeline` imports `reading` inside the function.

**Validation** (plan R5) is one pure function, `validate`, used by create and
edit. An over-long text is refused, never cut (design § 2). The units an
entry may use are a parameter: the item page and the home dialog pass
`offered_units(item)`, and the archive import passes `UNITS` with no `today`,
so a backup restores the stored fields as they were even after the item's
measures changed (codex-R10).

**Reads and writes.** Every read here goes through `reading_entries_live`,
`user_reads_live` and `items_live`, so it sees only the scope user's entries
on items this connection may see. The two exceptions read the physical table
keyed on read ids their caller found, each with its reason at the function:
`has_entries` (the read rules, R4) and `entries_for_reads` (the archive
export, R7). The interactive writers check the entry or read
through those views first and then write the physical row by id. Every
function takes the caller's `db` and opens no connection of its own (G112).
`create`, `edit` and `delete` call `live_user.require_live_user` before
anything else, so a reader deleted since auth answers `UserGone`, not a
"no read" or a 404 (G209, codex-R13); that call also takes the write lock
when the caller has not (G18).

**Order and percent** (plan R6). `ENTRY_ORDER` is the one order of entries:
by the reader's date, then by when the row was written, then by id. Percent
is derived for display and never stored (design § 1).
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta

from app import household, i18n, live_user
from app.services import archive_values, finishes

#: The longest body, after `strip()`. Over it is refused, never cut (R5).
MAX_BODY = 5000

#: The longest `quote_ref`, after `strip()`.
MAX_REF = 200

#: The two kinds of text. The first is the default.
KINDS = ("note", "quote")

#: The progress units, in the order a form offers them.
UNITS = ("page", "minute", "percent")

#: The largest page or minute value accepted. Percent stops at 100.
MAX_PROGRESS = 1_000_000

#: The one order of entries, newest first: the timeline within a read,
#: `/journal`, and "latest progress" (R6). Unprefixed; `_order(alias)` spells
#: it for a query that joins other tables with the same column names.
ENTRY_ORDER = "entered_on DESC, created_at DESC, id DESC"

#: The columns `validate` returns and `create` / `edit` write.
FIELDS = ("entered_on", "progress", "progress_unit", "kind", "body", "quote_ref")

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DIGITS = re.compile(r"[0-9]+")


def _order(alias: str) -> str:
    return ", ".join(f"{alias}.{term}" for term in ENTRY_ORDER.split(", "))


def _measure(item, key: str):
    if item is None:
        return None
    try:
        return item[key]
    except (KeyError, IndexError):
        return None


def offered_units(item) -> tuple[str, ...]:
    """The units an entry on `item` may use (design § 2): `page` when it has
    a `page_count`, `minute` when it has a `duration_mins`, `percent` always.
    `item` is any mapping or row with those keys."""
    units = []
    if _measure(item, "page_count"):
        units.append("page")
    if _measure(item, "duration_mins"):
        units.append("minute")
    units.append("percent")
    return tuple(units)


def percent(progress, unit, page_count, duration_mins) -> int | None:
    """The progress as a whole percent, rounded half up and capped at 100, or
    None when there is no progress or no measure to divide by."""
    if progress is None or unit is None:
        return None
    if unit == "percent":
        total = 100
    elif unit == "page":
        total = page_count
    elif unit == "minute":
        total = duration_mins
    else:
        return None
    if not total or total <= 0:
        return None
    return min(100, int(progress * 100 / total + 0.5))


def shown_total(progress, unit, page_count, duration_mins) -> int | None:
    """The size to print after "of" for a page or minute entry, or None.

    None when the item has no such size, and when the value runs past it (a
    merge can carry "p. 150" onto a 144-page item): "p. 150 of 144" is an
    impossible fraction, so the value is shown alone."""
    total = {"page": page_count, "minute": duration_mins}.get(unit)
    if progress is None or not total or total <= 0 or progress > total:
        return None
    return total


def _text(value) -> str | None:
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _progress(raw) -> tuple[int | None, str | None]:
    """A whole number of 0 or more (ASCII digits only), None for blank, or
    the sentence that refuses it."""
    if raw is None:
        return None, None
    if isinstance(raw, int) and not isinstance(raw, bool):
        if raw >= 0:
            return raw, None
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None, None
        if _DIGITS.fullmatch(text):
            # Bounded before `int()`, which raises past 4,300 digits
            # (codex-D3): a value longer than any ceiling reads as just over
            # it, so the unit's own ceiling sentence refuses it.
            digits = text.lstrip("0") or "0"
            if len(digits) > len(str(MAX_PROGRESS)):
                return MAX_PROGRESS + 1, None
            return int(digits), None
    return None, i18n.gettext("Progress must be a whole number, 0 or more")


def validate(units, entered_on, progress, unit, kind, body, quote_ref, *,
             today: date | None, keep_unit: str | None = None) -> tuple[dict | None, str | None]:
    """Check one entry's input (plan R5). Pure: reads nothing, writes nothing.

    Returns `(fields, None)` with the clean values for `FIELDS`, or
    `(None, sentence)` with the one sentence that refuses it.

    - `units`: the units this entry may use. Interactive input passes
      `offered_units(item)`; the archive import passes `UNITS` (codex-R10).
      `keep_unit` is an edited entry's existing unit, accepted even when the
      item no longer offers it.
    - `today`: the server's local date. A blank `entered_on` defaults to it,
      and a date later than tomorrow is refused (one day of slack for a
      reader east of the server). `None` (the archive import) skips both:
      the date is then required and any valid date is kept.
    - `progress` is a whole number, at least 0; a percent at most 100, a page
      or minute at most `MAX_PROGRESS`. A unit without a value, or a value
      without a unit, is refused.
    - `kind` defaults to `note`. A quote needs a body; a note's `quote_ref`
      is dropped.
    - `body` and `quote_ref` are stripped; over `MAX_BODY` / `MAX_REF` is
      refused, never cut. At least one of progress or body.

    The sentences are translated when this is called, inside the request
    (G154).
    """
    raw_date = _text(entered_on)
    if raw_date is None:
        if today is None:
            return None, i18n.gettext("Enter dates as YYYY-MM-DD")
        day = today.isoformat()
    else:
        try:
            if not _DATE.fullmatch(raw_date):
                raise ValueError(raw_date)
            date.fromisoformat(raw_date)
        except ValueError:
            return None, i18n.gettext("Enter dates as YYYY-MM-DD")
        if today is not None and raw_date > (today + timedelta(days=1)).isoformat():
            return None, i18n.gettext("The entry's date is in the future")
        day = raw_date

    value, error = _progress(progress)
    if error:
        return None, error

    unit = _text(unit)
    if unit is not None and unit not in UNITS:
        return None, i18n.gettext("Choose pages, minutes or percent")
    if (value is None) != (unit is None):
        return None, i18n.gettext("Give progress as a number with its unit")
    if unit is not None and unit not in units and unit != keep_unit:
        return None, i18n.gettext("This item does not offer that unit")
    if unit == "percent" and value > 100:
        return None, i18n.gettext("A percent is at most 100")
    if unit in ("page", "minute") and value > MAX_PROGRESS:
        return None, i18n.gettext("That progress value is too large")

    kind = _text(kind) or KINDS[0]
    if kind not in KINDS:
        return None, i18n.gettext("Choose note or quote")

    body = _text(body)
    if body is not None and len(body) > MAX_BODY:
        return None, i18n.gettext(
            "The text is too long: at most %(max)s characters") % {"max": MAX_BODY}
    ref = _text(quote_ref) if kind == "quote" else None
    if ref is not None and len(ref) > MAX_REF:
        return None, i18n.gettext(
            "The quote's reference is too long: at most %(max)s characters") % {"max": MAX_REF}

    if kind == "quote" and body is None:
        return None, i18n.gettext("A quote needs its text")
    if value is None and body is None:
        return None, i18n.gettext("Give progress, text, or both")

    return {"entered_on": day, "progress": value, "progress_unit": unit,
            "kind": kind, "body": body, "quote_ref": ref}, None


def create(db, user_id: int, read_id: int | None, fields: dict) -> int | None:
    """Add one entry to `read_id` with `validate`'s clean `fields`. Returns
    its id, or None when there is no read to attach it to: `read_id` is None
    (the item has no read; the reader starts it first) or is not a read in
    `user_reads_live`.

    Re-checks the user before deciding anything (G209, codex-R13): a deleted
    reader's reads cascaded away with them, so "no read" would be the wrong
    answer."""
    live_user.require_live_user(db, user_id)
    if read_id is None:
        return None
    if db.execute("SELECT 1 FROM user_reads_live WHERE id = ?", (read_id,)).fetchone() is None:
        return None
    columns = ", ".join(FIELDS)
    marks = ", ".join("?" for _ in FIELDS)
    return db.execute(
        f"INSERT INTO reading_entries (read_id, {columns}) VALUES (?, {marks}) RETURNING id",
        (read_id, *(fields.get(name) for name in FIELDS)),
    ).fetchone()[0]


def own_entry(db, entry_id: int):
    """The scope user's entry `entry_id` with its read's `item_id` and
    `outcome`, through the views, or None (another member's, a trashed or
    hidden item's, or unknown)."""
    return db.execute(
        "SELECT e.*, r.item_id, r.outcome FROM reading_entries_live e "
        "JOIN user_reads_live r ON r.id = e.read_id WHERE e.id = ?",
        (entry_id,),
    ).fetchone()


def edit(db, user_id: int, entry_id: int, fields: dict) -> bool | None:
    """Replace one entry's fields with `validate`'s clean `fields`. None when
    the entry is not the scope user's (`own_entry`). The read it belongs to
    does not change."""
    live_user.require_live_user(db, user_id)
    if own_entry(db, entry_id) is None:
        return None
    sets = ", ".join(f"{name} = ?" for name in FIELDS)
    db.execute(
        f"UPDATE reading_entries SET {sets} WHERE id = ?",
        (*(fields.get(name) for name in FIELDS), entry_id),
    )
    return True


def delete(db, user_id: int, entry_id: int) -> bool | None:
    """Delete one entry. None when it is not the scope user's (`own_entry`)."""
    live_user.require_live_user(db, user_id)
    if own_entry(db, entry_id) is None:
        return None
    db.execute("DELETE FROM reading_entries WHERE id = ?", (entry_id,))
    return True


# --- The read rules' two calls (plan R4) ---------------------------------------
#
# `reading` asks these when a machine path (a sync, a merge, an archive fold)
# would delete an open read: keep a read that has entries, and move the
# entries before a merge deletes the duplicate's open read. Both key on read
# ids the caller found on the physical `user_reads`, never on the scope: a
# merge may run as another member and the boot merge as nobody, and the view
# would hide exactly the entries that must be kept or moved.

def has_entries(db, read_id: int) -> bool:
    """Whether read `read_id` has any journal entry. Physical, for the
    reason above."""
    return db.execute(
        "SELECT 1 FROM reading_entries WHERE read_id = ? LIMIT 1", (read_id,)
    ).fetchone() is not None


def entry_count(db, read_id: int) -> int:
    """How many journal entries read `read_id` has, as the read's Delete
    confirmation counts them (`reading.history`, the live view)."""
    return db.execute(
        "SELECT COUNT(*) FROM reading_entries_live WHERE read_id = ?", (read_id,)
    ).fetchone()[0]


def move_entries(db, from_read_id: int, to_read_id: int) -> None:
    """Move every entry of read `from_read_id` onto read `to_read_id`, so the
    merge can delete the first read without its entries cascading away
    (design § 7). Both reads are the same user's; the caller pairs them."""
    db.execute(
        "UPDATE reading_entries SET read_id = ? WHERE read_id = ?",
        (to_read_id, from_read_id),
    )


# --- The portable archive (plan R7) -------------------------------------------
#
# An archive `reads` row carries its read's entries as a nested `entries`
# list, oldest first, so the import inserts them in creation order. The reader
# coerces only top-level keys, so this module validates the nested rows.

#: The keys of one archived entry, in the order the export writes them.
ARCHIVE_FIELDS = (*FIELDS, "created_at")

#: The export's order: `ENTRY_ORDER` reversed, oldest first.
_ARCHIVE_ORDER = "read_id, entered_on, created_at, id"


def entries_for_reads(db, read_ids) -> dict[int, list[dict]]:
    """The entries of reads `read_ids`, for the archive export: `{read_id:
    [entry, ...]}`, each entry a dict of `ARCHIVE_FIELDS`, oldest first. A
    read with no entry is absent.

    Physical `reading_entries`, keyed on the read ids the export found: the
    archive carries Trash, and the view would hide a trashed item's entries.
    The caller's reads are the exporting user's alone, in the scope household
    (`archive_export._fetch_reads`), so no other member's entry is read. One
    query, the ids passed as one JSON parameter."""
    ids = [int(i) for i in read_ids]
    if not ids:
        return {}
    rows = db.execute(
        f"SELECT read_id, {', '.join(ARCHIVE_FIELDS)} FROM reading_entries "
        "WHERE read_id IN (SELECT value FROM json_each(?)) "
        f"ORDER BY {_ARCHIVE_ORDER}",
        (json.dumps(ids),),
    ).fetchall()
    out: dict[int, list[dict]] = {}
    for row in rows:
        out.setdefault(row["read_id"], []).append({k: row[k] for k in ARCHIVE_FIELDS})
    return out


def attach_archived(db, read_id: int, entries, guard) -> None:
    """Insert an archive read's `entries` onto read `read_id`, which the
    import just inserted (`reading.replace_closed_reads`).

    `entries` is the row's `entries` value: absent (None) and `[]` both mean
    none, as a 3a-era archive has no key (G87). The caller has already
    refused a value that is not a list.

    Each entry is checked and inserted inside its own `with guard():`, a
    savepoint nested in the read's, so a bad entry is one error and its read
    and siblings keep (G85). The check is `validate` with every unit and no
    `today` (codex-R10): an archive restores the stored fields, so a page
    entry whose item has since lost its `page_count`, or a date the server's
    clock would call future, still imports. An over-long or contentless entry
    is refused exactly as interactive input is, never cut. A `created_at`
    that is not text is dropped, so the row takes the database's time."""
    for n, entry in enumerate(entries or [], start=1):
        with guard():
            if not isinstance(entry, dict):
                raise ValueError(archive_values.journal_entry_refused(n))
            fields, error = validate(
                UNITS, entry.get("entered_on"), entry.get("progress"),
                entry.get("progress_unit"), entry.get("kind"), entry.get("body"),
                entry.get("quote_ref"), today=None)
            if error:
                raise ValueError(archive_values.journal_entry_refused(n, error))
            created = entry.get("created_at")
            if not isinstance(created, str) or not created.strip():
                created = None
            columns = ", ".join(FIELDS)
            marks = ", ".join("?" for _ in FIELDS)
            db.execute(
                f"INSERT INTO reading_entries (read_id, {columns}, created_at) "
                f"VALUES (?, {marks}, COALESCE(?, datetime('now')))",
                (read_id, *(fields[name] for name in FIELDS), created),
            )


def _with_percent(row, page_count, duration_mins) -> dict:
    entry = dict(row)
    entry["percent"] = percent(entry["progress"], entry["progress_unit"],
                               page_count, duration_mins)
    entry["total"] = shown_total(entry["progress"], entry["progress_unit"],
                                 page_count, duration_mins)
    return entry


def timeline(db, item_id: int) -> dict:
    """The scope user's journal on one item, for the item-page timeline.

    Returns `{"reads": [{"read": {id, outcome, started_at, ended_at},
    "entries": [...]}, ...], "target_read_id": id | None}`:

    - `reads` is every read of the scope user on the item, newest first by
      `reading.LATEST_ORDER`, including reads with no entries;
    - each read's `entries` are in `ENTRY_ORDER`, each a dict of the row with
      its derived `percent`;
    - `target_read_id` is the read a new entry attaches to now
      (`reading.entry_read`), None when the item has no read. The form
      never carries it: create resolves it again at submit time (R3).

    Empty for an item the connection cannot see, and with no user in scope.
    """
    from app.services import reading

    item = db.execute(
        "SELECT page_count, duration_mins FROM items_live WHERE id = ?", (item_id,)
    ).fetchone()
    user_id = household.scope_user(db)
    if item is None or user_id is None:
        return {"reads": [], "target_read_id": None}
    reads = db.execute(
        "SELECT id, outcome, started_at, ended_at FROM user_reads_live "
        f"WHERE item_id = ? ORDER BY {reading.LATEST_ORDER}",
        (item_id,),
    ).fetchall()
    rows = db.execute(
        "SELECT e.* FROM reading_entries_live e JOIN user_reads_live r ON r.id = e.read_id "
        f"WHERE r.item_id = ? ORDER BY {_order('e')}",
        (item_id,),
    ).fetchall()
    by_read: dict[int, list] = {}
    for row in rows:
        by_read.setdefault(row["read_id"], []).append(
            _with_percent(row, item["page_count"], item["duration_mins"]))
    target = reading.entry_read(db, user_id, item_id) if reads else None
    return {
        "reads": [{"read": dict(r), "entries": by_read.get(r["id"], [])} for r in reads],
        "target_read_id": target,
    }


def recent(db, *, kind: str | None, page: int, size: int = 30) -> tuple[list[dict], bool]:
    """One page of the scope user's entries across every item, newest first
    (`/journal`, plan R8). Returns `(rows, has_next)`.

    `kind` is `note` or `quote` for entries of that kind **with a body**, or
    None for every entry, progress-only ones included. `page` is 1-based; a
    value below 1 reads as 1, and a page past the end has no rows. Each row
    carries the item's `item_id`, `title`, `media_type`, `cover_path`,
    `page_count` and `duration_mins`, and the derived `percent`. Reads
    `items_live`, so an entry links only to an item the view shows (G114).
    """
    page = page if isinstance(page, int) and page >= 1 else 1
    where, params = "", []
    if kind in KINDS:
        where = "WHERE e.kind = ? AND e.body IS NOT NULL "
        params.append(kind)
    rows = db.execute(
        "SELECT e.*, r.item_id, i.title, i.media_type, i.cover_path, "
        "i.page_count, i.duration_mins FROM reading_entries_live e "
        "JOIN user_reads_live r ON r.id = e.read_id "
        "JOIN items_live i ON i.id = r.item_id "
        f"{where}ORDER BY {_order('e')} LIMIT ? OFFSET ?",
        (*params, size + 1, (page - 1) * size),
    ).fetchall()
    has_next = len(rows) > size
    return [_with_percent(r, r["page_count"], r["duration_mins"]) for r in rows[:size]], has_next


def in_period(db, key: str, quotes: int = 2) -> dict:
    """The scope user's entries dated in the period `key` (`YYYY` or `YYYY-MM`).

    Returns `{"count": n, "quotes": [...]}`. `count` is every entry in the
    period, progress-only ones included. `quotes` are the newest `quotes`
    entries of kind `quote` with a body, in `ENTRY_ORDER`, each a dict of
    `item_id`, `title` and `body`. Same joins as `recent`, so an entry on a
    trashed or hidden item is in neither (G114).
    """
    joins = (
        "FROM reading_entries_live e "
        "JOIN user_reads_live r ON r.id = e.read_id "
        "JOIN items_live i ON i.id = r.item_id "
    )
    dated = "substr(e.entered_on, 1, length(?)) = ?"
    count = db.execute(f"SELECT COUNT(*) AS c {joins}WHERE {dated}", (key, key)).fetchone()["c"]
    rows = db.execute(
        f"SELECT r.item_id AS item_id, i.title AS title, e.body AS body {joins}"
        f"WHERE {dated} AND e.kind = 'quote' AND e.body IS NOT NULL "
        f"ORDER BY {_order('e')} LIMIT ?",
        (key, key, quotes),
    ).fetchall()
    return {"count": count, "quotes": [dict(row) for row in rows]}


def entry_periods(db) -> set[str]:
    """The distinct `YYYY-MM` prefixes of the scope user's entry dates, as
    stored. A date that names no year is skipped."""
    return {row["p"] for row in db.execute(
        "SELECT DISTINCT substr(e.entered_on, 1, 7) AS p FROM reading_entries_live e "
        "JOIN user_reads_live r ON r.id = e.read_id "
        "JOIN items_live i ON i.id = r.item_id "
        f"WHERE {finishes.names_year('e.entered_on')}"
    )}


def latest_progress(db, item_ids) -> dict[int, dict]:
    """Per item, the scope user's newest entry (`ENTRY_ORDER`) that has a
    progress value, on that item's **open** read: `{item_id: {entered_on,
    progress, progress_unit, page_count, duration_mins, percent}}`. An item
    with no such entry is absent. Text-only entries and entries on closed
    reads are ignored (the home strip, T9)."""
    ids = list(dict.fromkeys(int(i) for i in item_ids))
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    rows = db.execute(
        "SELECT r.item_id, e.entered_on, e.progress, e.progress_unit, "
        "i.page_count, i.duration_mins FROM reading_entries_live e "
        "JOIN user_reads_live r ON r.id = e.read_id "
        "JOIN items_live i ON i.id = r.item_id "
        f"WHERE r.outcome IS NULL AND e.progress IS NOT NULL AND r.item_id IN ({marks}) "
        f"ORDER BY {_order('e')}",
        ids,
    ).fetchall()
    latest: dict[int, dict] = {}
    for row in rows:
        if row["item_id"] in latest:
            continue
        entry = {key: row[key] for key in
                 ("entered_on", "progress", "progress_unit", "page_count", "duration_mins")}
        entry["percent"] = percent(row["progress"], row["progress_unit"],
                                   row["page_count"], row["duration_mins"])
        entry["total"] = shown_total(row["progress"], row["progress_unit"],
                                     row["page_count"], row["duration_mins"])
        latest[row["item_id"]] = entry
    return latest
