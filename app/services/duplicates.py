"""Probable duplicate records, grouped for the Duplicates page.

Two keys, both read through ``items_live`` and computed per request:

- **identifier** (certain) — ``to_isbn13`` of the first of ``isbn``,
  ``isbn10``, ``upc`` it accepts. The permissive helper is deliberate: it is
  what puts a pre-#20 row holding a UPC in ``isbn`` beside its correctly filed
  twin, which ``canonical_isbn_pair`` would reject as a non-ISBN.
- **title_author** (probable) — ``(fold_title(title), first author's
  name_key, media_type)``, only among rows with no identifier at all.

Invariants the page and its tests rest on:

- A group never crosses ``media_type``: a paperback and an ebook of one work
  are Related Media, not duplicates.
- The music family takes no part — its identity lives on release records, not
  on the item row. Magazines are in neither list for the same reason; they have
  a third one, ``issue_groups``, which compares the issues (``periodical_twins``).
- A title group never holds a row that has an identifier: two rows with
  different ISBNs and one title are two editions, the case a
  ``(title, media_type)`` unique index was rejected over.
- An empty fold never groups. ``fold_title`` maps every title with no letter or
  digit ("???") to ``""``; grouping on it would make one "duplicate" of them all.
- Nothing is cached and no key is stored (G13, G57). The page is opened
  rarely, and a stored key is a second answer that drifts from the title.

A pair the user called "not duplicates" lives in ``duplicate_dismissals`` as
``(min id, max id)``. A group is hidden while every pair in it is dismissed,
so a third record joining it re-surfaces the group. Dismissal rows outlive a
trashed member (they cascade only on purge) and are read joined through
``items_live`` on both sides, so they never render while either side is in
Trash and are back in force when it is restored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from itertools import combinations

from app import i18n
from app.i18n import N_
from app.config import MUSIC_MEDIA_TYPES, PERIODICAL_MEDIA_TYPES
from app.row_ids import fits_sqlite_int
from app.services import (authors, borrowings, covers, digitization, disc_format, item_merge, national,
                          periodical_records, periodical_twins, series_number)
from app.services.isbn import to_isbn13
from app.services.title_match import fold_title

# One dismissal writes n(n-1)/2 pair rows, and every later /duplicates render
# reads them all back through _dismissed(): 19,900 rows at 200 (about 21 ms to
# write once, about 8 ms per render after). It is also the pair bound, so no
# second constant is wanted.
MAX_IDS = 200
# Past this size a group shows no marks for what a merge copies. The plan is
# worked out for each choice of kept record, so its cost and its size on the
# page grow with the square of the group: 201 records with long notes took 5 s.
MAX_PLANNED = 50
_EXCLUDED_MEDIA_TYPES = PERIODICAL_MEDIA_TYPES | MUSIC_MEDIA_TYPES
_IDENTIFIER_COLUMNS = ("isbn", "isbn10", "upc")
# What the card prints, then every column `item_merge.merge_fill` reads. The
# card does not show `visibility`.
_COLUMNS = (
    "id", "title", "isbn10", "media_type", "created_at", "notes", "visibility",
    *sorted(item_merge.MERGE_FILLABLE),
    *(column for columns in item_merge.MERGE_GROUPS.values() for column in columns),
)
# Columns filled together are one value on the card, under the group's name.
_SHOWN_AS = {column: name for name, columns in item_merge.MERGE_GROUPS.items()
             for column in columns}


#: The name of each field a card lists by name, as ``Member.values`` keys it.
FIELD_LABELS = {
    "asin": N_("Asin"),
    "authors": N_("Authors"),
    "bgg_id": N_("Bgg id"),
    "description": N_("Description"),
    "disc_format": N_("Disc format"),
    "duration_mins": N_("Duration mins"),
    "language": N_("Language"),
    "manual_value": N_("Manual value"),
    "max_players": N_("Max players"),
    "min_age": N_("Min age"),
    "min_players": N_("Min players"),
    "narrator": N_("Narrator"),
    "original_title": N_("Original title"),
    "page_count": N_("Page count"),
    "piece_count": N_("Piece count"),
    "platform": N_("Platform"),
    "publish_year": N_("Publish year"),
    "publisher": N_("Publisher"),
    "subtitle": N_("Subtitle"),
    "notes": N_("Notes"),
    "series": N_("Series"),
    "digitization": N_("Digitization"),
    "audiobookshelf": N_("Audiobookshelf"),
    "hardcover": N_("Hardcover"),
}


@dataclass(frozen=True)
class Member:
    id: int
    title: str
    subtitle: str | None
    authors: str | None
    isbn: str | None
    isbn10: str | None
    upc: str | None
    media_type: str
    cover_path: str | None
    created_at: str | None
    copy_count: int
    rooms: tuple[str, ...]
    tag_count: int
    on_loan: bool
    borrowed: bool
    #: ``(field, value)`` for each field the card shows that this record has
    #: non-empty: what a merge could copy from it. Single fields in sorted
    #: order, then one value for each group of columns.
    values: tuple[tuple[str, object], ...]
    #: What a merge that keeps this record takes from the others:
    #: ``{other id: {"copy": [field, …], "add": ["notes"]}}``. Ids and field
    #: names only, since the page carries it in an attribute. Empty in a group
    #: larger than ``MAX_PLANNED``.
    merge_plan: dict[int, dict[str, list[str]]]

    @property
    def filled(self) -> tuple[str, ...]:
        return tuple(name for name, _ in self.values)


@dataclass(frozen=True)
class Group:
    kind: str  # "identifier" | "title_author" | "issue"
    key: str
    media_type: str
    members: tuple[Member, ...]
    #: Whether the page asks if the person owns each of these records.
    asks_own_each: bool

    @property
    def member_ids(self) -> tuple[int, ...]:
        return tuple(m.id for m in self.members)


def identifier_key(row) -> str | None:
    """The 13-digit key of the first identifier ``to_isbn13`` accepts.

    Empties are skipped before the call — ``to_isbn13(None)`` raises. A value
    it rejects (an ASIN in ``isbn``) is skipped and the next column tried.
    """
    for column in _IDENTIFIER_COLUMNS:
        value = row[column]
        if not value:
            continue
        key = to_isbn13(str(value))
        if key:
            return key
    return None


def title_author_key(row) -> tuple[str, str, str] | None:
    """``(fold, first author's name_key, media_type)``, or None on an empty fold."""
    folded = fold_title(row["title"] or "")
    if not folded:
        return None
    parsed = authors.parse(row["authors"])
    return (folded, parsed[0].name_key if parsed else "", row["media_type"])


def _ids_param(ids) -> str:
    # One bound JSON array instead of one placeholder per id: the statement
    # count stays fixed however many members there are, and no group size
    # can reach SQLite's variable limit.
    return json.dumps(sorted(ids))


def _card_facts(db, ids: set[int]) -> tuple[dict, dict, dict, set, set]:
    """Copies, rooms, tags and loans (both ways) for the grouped members — five reads."""
    if not ids:
        return {}, {}, {}, set(), set()
    param = _ids_param(ids)
    copies: dict[int, int] = {}
    for row in db.execute(
        "SELECT item_id, COUNT(*) AS n FROM copies_live "
        "WHERE item_id IN (SELECT value FROM json_each(?)) GROUP BY item_id",
        (param,),
    ):
        copies[row["item_id"]] = row["n"]
    rooms: dict[int, list[str]] = {}
    for row in db.execute(
        "SELECT DISTINCT c.item_id, l.name FROM copies_live c "
        "JOIN locations_live l ON l.id = c.location_id "
        "WHERE c.item_id IN (SELECT value FROM json_each(?)) "
        "ORDER BY c.item_id, l.name COLLATE NOCASE",
        (param,),
    ):
        rooms.setdefault(row["item_id"], []).append(row["name"])
    tags: dict[int, int] = {}
    for row in db.execute(
        "SELECT item_id, COUNT(*) AS n FROM item_tags "
        "WHERE item_id IN (SELECT value FROM json_each(?)) GROUP BY item_id",
        (param,),
    ):
        tags[row["item_id"]] = row["n"]
    loans = item_merge.active_loan_ids(db, sorted(ids))
    return copies, rooms, tags, loans, borrowings.borrowed_ids(db, ids)


def _dismissed(db) -> set[tuple[int, int]]:
    return {
        (row["item_a_id"], row["item_b_id"])
        for row in db.execute(
            # CROSS JOIN keeps the order as written. Left to itself SQLite pairs
            # every item with every item first: 4 s for 4,000 of them.
            "SELECT d.item_a_id, d.item_b_id FROM duplicate_dismissals d "
            "CROSS JOIN items_live a ON a.id = d.item_a_id "
            "CROSS JOIN items_live b ON b.id = d.item_b_id"
        )
    }


def _collect(rows, key_fn) -> dict:
    buckets: dict = {}
    for row in rows:
        key = key_fn(row)
        if key is not None:
            buckets.setdefault(key, []).append(row)
    return {k: v for k, v in buckets.items() if len(v) >= 2}


def _visible(buckets: dict, dismissed: set) -> list[tuple]:
    out = []
    for key, rows in buckets.items():
        rows = sorted(rows, key=lambda r: r["id"])
        ids = [r["id"] for r in rows]
        if all(pair in dismissed for pair in combinations(ids, 2)):
            continue
        out.append((key, rows))
    out.sort(key=lambda kr: ((kr[1][0]["title"] or "").casefold(), kr[1][0]["id"]))
    return out


def _shown_values(row) -> tuple[tuple[str, object], ...]:
    """The non-empty values on a record's card, as ``Member.values`` lists them."""
    values: list[tuple[str, object]] = []
    for field in sorted(item_merge.MERGE_FILLABLE | {"notes"}):
        value = row[field]
        if item_merge.is_empty(value):
            continue
        if field == "disc_format":
            # Means something on a film only; elsewhere it is a dormant value.
            if row["media_type"] != "dvd":
                continue
            value = disc_format.label(value)
        elif field == "language":
            value = national.book_lang_name(value)
        values.append((field, value))

    if not item_merge.is_empty(row["series_name"]):
        number = series_number.display(row["series_position"], row["series_label"])
        name = row["series_name"]
        values.append(("series", f"{name} #{number}" if number is not None else name))
    # Shown whatever the ownership or the feature flag: the merge moves the
    # pair either way, and nothing may be lost unseen.
    if ((row["digitization"] or row["digitization_note"])
            and row["media_type"] in digitization.MEDIA_TYPES):
        word = i18n.gettext(digitization.label(row["digitization"]))
        note = row["digitization_note"]
        values.append(("digitization", f"{word} — {note}" if note else word))
    # The Audiobookshelf library id is left out: it says nothing to a reader.
    if not item_merge.is_empty(row["abs_id"]):
        values.append(("audiobookshelf", row["abs_id"]))
    hardcover = [str(row[c]) for c in item_merge.MERGE_GROUPS["hardcover"]
                 if not item_merge.is_empty(row[c])]
    if hardcover:
        values.append(("hardcover", " / ".join(hardcover)))
    # Only a cover whose file is there can be copied. A file that turns out
    # not to be an image is refused at the merge: finding that here would mean
    # reading every cover on the page.
    if row["cover_path"] and covers.cover_file(row["cover_path"]):
        values.append(("cover", row["cover_path"]))
    return tuple(values)


def _merge_plan(keep, others, shown: dict[int, set[str]]) -> dict[int, dict[str, list[str]]]:
    """``Member.merge_plan`` for one choice of kept record.

    ``others`` come in the order the page posts them, ascending id. ``shown``
    is the fields on each card: a field that is not there gets no mark.
    """
    plan: dict[int, dict[str, list[str]]] = {}

    def mark(other_id, mode, field):
        if field in shown[other_id]:
            plan.setdefault(other_id, {}).setdefault(mode, []).append(field)

    for other_id, fill, notes_added in item_merge.preview(keep, others):
        for field in sorted({_SHOWN_AS.get(column, column) for column in fill}):
            mark(other_id, "add" if field == "notes" and notes_added else "copy", field)
    # The merge copies one cover, after everything else, and only for a kept
    # record that names none.
    if item_merge.is_empty(keep["cover_path"]):
        source = next((o["id"] for o in others if "cover" in shown[o["id"]]), None)
        if source is not None:
            mark(source, "copy", "cover")
    return plan


def groups(db, *, cap: int = 200) -> tuple[list[Group], list[Group], dict]:
    """Identifier groups, title groups, and how many of each fell past ``cap``.

    A fixed number of statements per call, whatever the group count: one
    candidate read, one dismissals read, then four card reads and one of the
    owned objects, over the grouped members only.
    """
    rows = [
        row for row in db.execute(f"SELECT {', '.join(_COLUMNS)} FROM items_live")
        if row["media_type"] not in _EXCLUDED_MEDIA_TYPES
    ]
    keyed = {row["id"]: identifier_key(row) for row in rows}
    by_identifier = _collect(rows, lambda r: (keyed[r["id"]], r["media_type"])
                             if keyed[r["id"]] else None)
    by_title = _collect([r for r in rows if keyed[r["id"]] is None], title_author_key)

    dismissed = _dismissed(db)
    ident = _visible(by_identifier, dismissed)
    title = _visible(by_title, dismissed)
    hidden = {"identifier": max(0, len(ident) - cap),
              "title_author": max(0, len(title) - cap)}
    ident, title = ident[:cap], title[:cap]

    cards = _card_maker(db, {r["id"] for _, rs in ident + title for r in rs})
    return ([cards("identifier", key[0], rs) for key, rs in ident],
            [cards("title_author", " / ".join(key[:2]), rs) for key, rs in title], hidden)


def issue_groups(db, *, cap: int = 200) -> tuple[list[Group], int]:
    """Magazine issues that are probably one, and how many groups fell past ``cap``.

    A pair called "not duplicates" is never in one group here, also when a third
    issue fits both: two issues of one magazine are alike in most ways.
    """
    found = periodical_twins.find(db, _dismissed(db))
    shown = found[:cap]
    issues = {issue["item_id"]: issue for group in shown for issue in group}
    rows = {row["id"]: row for row in db.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM items_live WHERE id IN (SELECT value FROM json_each(?))",
        (_ids_param(issues),))}
    cards = _card_maker(db, set(issues), issues)
    return ([cards("issue", group[0]["publication_title"], [rows[i["item_id"]] for i in group])
             for group in shown], len(found) - len(shown))


def _card_maker(db, ids: set[int], issues: dict[int, dict] | None = None):
    """A function that builds one ``Group`` of these records: kind, key, rows.

    ``issues`` holds the periodical issue of each record, if they are magazines.
    """
    copies, rooms, tags, loans, borrowed = _card_facts(db, ids)
    objects = item_merge.owned_objects(db, sorted(ids))

    def plan_for(keep, rs, shown):
        others = [r for r in rs if r is not keep]
        plan = _merge_plan(keep, others, shown)
        if issues:
            for other_id, fields in periodical_twins.taken(
                    issues[keep["id"]], [issues[r["id"]] for r in others]):
                plan.setdefault(other_id, {}).setdefault("copy", []).extend(fields)
        return plan

    def members(rs) -> tuple[Member, ...]:
        # Plain dicts: the plan reads every column once per choice of keeper.
        rs = [dict(r) for r in rs]
        values = {r["id"]: _shown_values(r) for r in rs}
        if issues:
            values = {i: periodical_twins.shown_values(issues[i]) + vs for i, vs in values.items()}
        shown = {i: {name for name, _ in vs} for i, vs in values.items()}
        planned = len(rs) <= MAX_PLANNED
        return tuple(
            Member(
                id=row["id"], title=row["title"], subtitle=row["subtitle"],
                authors=row["authors"], isbn=row["isbn"], isbn10=row["isbn10"],
                upc=row["upc"], media_type=row["media_type"],
                cover_path=row["cover_path"], created_at=row["created_at"],
                copy_count=copies.get(row["id"], 0),
                rooms=tuple(rooms.get(row["id"], ())),
                tag_count=tags.get(row["id"], 0),
                on_loan=row["id"] in loans,
                borrowed=row["id"] in borrowed,
                values=values[row["id"]],
                merge_plan=plan_for(row, rs, shown) if planned else {},
            )
            for row in rs
        )

    def build(kind: str, key: str, rs) -> Group:
        return Group(kind=kind, key=key, media_type=rs[0]["media_type"], members=members(rs),
                     asks_own_each=item_merge.asks_own_each(
                         objects[r["id"]] for r in rs if r["id"] in objects))

    return build


def dismissed_pairs(db, limit: int = 200) -> list[dict]:
    """Dismissed pairs whose two records are both live, newest first."""
    return [
        dict(row)
        for row in db.execute(
            "SELECT d.item_a_id AS a_id, a.title AS a_title, "
            "d.item_b_id AS b_id, b.title AS b_title, d.created_at "
            "FROM duplicate_dismissals d "
            "JOIN items_live a ON a.id = d.item_a_id "
            "JOIN items_live b ON b.id = d.item_b_id "
            "ORDER BY d.created_at DESC, d.item_a_id, d.item_b_id LIMIT ?",
            (limit,),
        )
    ]


def parse_ids(raw, *, exact: int | None = None) -> list[int] | str:
    """Validate a request's ``item_ids``: a list of distinct positive ints that
    SQLite can store.

    Returns the ids ascending, or the refusal message the route shows.
    """
    if not isinstance(raw, list) or not all(
        isinstance(v, int) and not isinstance(v, bool) and v > 0 and fits_sqlite_int(v)
        for v in raw
    ):
        return i18n.gettext("Invalid request")
    ids = sorted(set(raw))
    if len(ids) < 2:
        return i18n.gettext("Pick at least two records")
    if exact is not None and len(ids) != exact:
        return i18n.gettext("Invalid request")
    if len(ids) > MAX_IDS:
        return i18n.gettext("Too many records in one group")
    return ids


def dismiss(db, item_ids: list[int]) -> str | None:
    """Write every pair of ``item_ids`` as dismissed; a refusal message or None.

    Runs inside the caller's ``BEGIN IMMEDIATE`` (G18): the liveness read and
    the inserts must see one state. On a refusal nothing has been written,
    and the caller rolls back.
    """
    live = db.execute(
        "SELECT COUNT(*) AS n FROM items_live WHERE id IN (SELECT value FROM json_each(?))",
        (_ids_param(item_ids),),
    ).fetchone()["n"]
    if live != len(set(item_ids)):
        return i18n.gettext("One of these records no longer exists — reload the page")
    db.executemany(
        "INSERT OR IGNORE INTO duplicate_dismissals (item_a_id, item_b_id) VALUES (?, ?)",
        list(combinations(sorted(set(item_ids)), 2)),
    )
    return None


def keep_apart(db, item_id: int, others: list[dict]) -> None:
    """Dismiss a new magazine issue with each of ``others`` that the page would
    offer with it: a person just said that it is none of them.

    ``others`` are rows of ``periodical_records.issues_to_ask_about``, so some can
    be in Trash; restored, they stay apart too. Runs in the caller's transaction.
    """
    new = periodical_records.issue_of(db, item_id)
    db.executemany(
        "INSERT OR IGNORE INTO duplicate_dismissals (item_a_id, item_b_id) VALUES (?, ?)",
        [(min(item_id, o["item_id"]), max(item_id, o["item_id"])) for o in others
         if periodical_records.twin_rank(new, o) is not None])


def restore(db, a: int, b: int) -> None:
    """Remove one dismissed pair. Runs inside the caller's ``BEGIN IMMEDIATE``."""
    db.execute(
        "DELETE FROM duplicate_dismissals WHERE item_a_id = ? AND item_b_id = ? "
        # Both ends this household's (Households 1a, T14).
        "AND item_a_id IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope)) "
        "AND item_b_id IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope))",
        (min(a, b), max(a, b)),
    )
