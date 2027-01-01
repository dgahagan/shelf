#!/usr/bin/env python3
"""Tripwire lint: every read of `items` or `item_copies` in app/ must go
through its TEMP view (app/database.py::get_db()), not the physical table.

T1 added `deleted_at` to `items`/`item_copies`; the earlier soft-delete-seam
plan's own T2 made get_db() create a per-connection `CREATE TEMP VIEW IF NOT
EXISTS items_live AS SELECT * FROM items WHERE deleted_at IS NULL` and T4-T6
repointed the ~172 existing direct reads in app/ onto that view, so the
items census is 0 and this script has guarded it there ever since — a new
direct read of `items` in app/ reds it.

This plan's own T1 added the second view, `copies_live` — a copy is live
only if it AND its item are untrashed (see the CREATE in get_db()). Its T2
taught the same script the second relation, item_copies -> copies_live, as a
parallel set of functions (`find_copy_violations`, `copy_allowlist_mismatches`)
that share the items functions' normaliser and span-matcher rather than
duplicating them. T3-T5 repointed every non-exempt read, driving the copies
census to 0, and this task (T6) is what makes main() fail on it — a new
direct read of item_copies in app/ now reds the build exactly as a new direct
read of items already does.

Only app/**/*.py is scanned. Tests legitimately read the physical tables (a
later plan needs them to) and are out of scope.

G53: prose in app/ that needs to talk about this should say "the items
table"/"items_live" or "the item_copies table"/"copies_live", never write
the literal `FROM items` / `JOIN items` / `FROM item_copies` / `JOIN
item_copies` construct in a comment or docstring — this guard strips
`#`-comment *lines* but not inline prose inside a docstring, and a comment
quoting either construct must not trip it.

Run directly (exit 1 on items violations, items mismatches, copies
violations, or copies allowlist mismatches) or via
tests/test_items_live_lint.py.
"""

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Strip a string literal's prefix together with its opening quote, before
# the bare-quote strip below. Skipping this turns `f"FROM items i "` into
# `fFROM items i ` and `\bFROM` no longer matches, because `f` and `F` are
# both word characters with no boundary between them. Three statements have
# exactly this shape today: app/routers/items.py:901, app/routers/pages.py:70,
# app/routers/series.py:83. (An equivalent fix is a prefix-aware matcher —
# `(?<!\w)(?:[rubf]{1,2})?(FROM|JOIN)\s+items\b` — this file picks the
# prefix-strip approach instead.)
_STRING_PREFIX_QUOTE = re.compile(r'\b[rRbBuUfF]{1,2}"')

# The forbidden construct. Excluded, each pinned in
# tests/test_items_live_lint.py even though only the first exists in app/
# today:
#   - preceded by "DELETE " (`DELETE FROM items ...`) — a write, stays on
#     the physical table.
#   - preceded by "yield " (`yield from items`).
#   - followed by " import" (`from items import x`).
# `\b` does not split on `_`, so items_live / item_copies / item_tags /
# item_links never match.
_ITEMS_READ = re.compile(
    r"(?<!DELETE )(?<!yield )\b(FROM|JOIN)\s+items\b(?! import)", re.I
)

VIOLATION_MSG = (
    "{path}:{line}: reads the items table directly — read through "
    "items_live (writes and the allowlisted lookups in "
    "scripts/check_items_live.py stay on items; prose quoting the "
    "FROM/JOIN construct inside a docstring trips this too, see G53)"
)

# The item_copies twin of _ITEMS_READ. No `yield`/`import` exclusion is
# needed here — nothing in app/ does `yield from item_copies` or
# `from item_copies import x` today, unlike the items case (see the
# `_ITEMS_READ` comment above) — but the DELETE exclusion still applies:
# app/services/item_copies.py has three `DELETE FROM item_copies ...`
# statements (writes, stay on the physical table). `\b` does not split on
# `_`, so `copies_live` never matches.
_COPIES_READ = re.compile(r"(?<!DELETE )\b(FROM|JOIN)\s+item_copies\b", re.I)

COPIES_VIOLATION_MSG = (
    "{path}:{line}: reads the item_copies table directly — read through "
    "copies_live (writes and the allowlisted lookups in "
    "scripts/check_items_live.py stay on item_copies; prose quoting the "
    "FROM/JOIN construct inside a docstring trips this too, see G53)"
)

#: repo-relative path -> {statement substring: how many reads it may suppress}.
#: A substring identifies a legitimate direct read of the physical `items`
#: table, and is normalised the same way the scanner reads source (quotes
#: stripped, whitespace collapsed to single spaces). Mirrors
#: RAW_UPDATE_ALLOWLIST in tests/test_item_write.py — each entry was read at
#: its call site and carries a one-line reason. Allowlisted by
#: repository-relative path, never by basename (G88).
#:
#: An entry must SPAN the read it excuses (see `_spanning`), so it has to
#: quote enough of its statement to contain the FROM/JOIN clause outright.
#: Keep each one long enough that a *different* statement cannot reproduce
#: it and allowlist itself: the count beside it is the structural half of
#: that guard, and `allowlist_mismatches()` reds when a new read rides along
#: inside an existing entry's text.
#:
#: Every entry (here and in COPIES_ALLOWLIST) carries one `[visibility: …]`
#: line directly above its key: the item visibility decision (row 14d). The
#: closed set is `predicate` (the read applies the visibility rule),
#: `caller-guarded` (a viewer reaches it only after a view read answered),
#: `sees-all, gated` (a member, owner or server-admin gate; those see private
#: rows anyway), `sees-all, probe` (it predicts a UNIQUE violation or finds
#: the row a view hides) and `n/a, boot` (no request in scope).
#: tests/test_visibility_allowlist.py pins it.
ALLOWLIST: dict[str, dict[str, int]] = {
    "app/database.py": {
        # The items_live view CREATE in get_db() itself — the seam reads the
        # physical table by definition. Without this entry the lint reds on
        # the statement that defines it. It carries the item visibility
        # predicate (`household.visible_sql("items")`, row 14d).
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: predicate]
        "SELECT * FROM items WHERE deleted_at IS NULL": 1,
        # The items_live body once user_item_state exists (Households 2b,
        # _items_live_sql): the same seam, with the scope user's personal
        # state in place of the frozen columns. It carries the item
        # visibility predicate (`household.visible_sql("i")`, row 14d).
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: predicate]
        "FROM items i WHERE i.deleted_at IS NULL AND i.household_id": 1,
        # The copies_live view CREATE in get_db() — it joins the items
        # relation so that trashing an item hides its copies with no write
        # to them, so the seam's own definition reads the physical table.
        # Its items join carries the visibility predicate (row 14d).
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: predicate]
        "FROM item_copies c JOIN items i ON i.id = c.item_id "
        "WHERE c.deleted_at IS NULL AND i.deleted_at IS NULL": 1,
        # The three inherited tenant views (Households 1a, decision 10): they
        # ignore the item's `deleted_at`, so a trashed item's loans and its
        # authors and publication stay its household's. Reading items_live
        # here would hide them. checkouts_live and authors_live do take the
        # item visibility predicate on their items join (row 14d, R5).
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: predicate]
        "SELECT c.* FROM checkouts c JOIN items i ON i.id = c.item_id": 1,
        # borrowings_live: as checkouts_live, for what the library borrowed.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: predicate]
        "SELECT b.* FROM borrowings b JOIN items i ON i.id = b.item_id": 1,
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: predicate]
        "SELECT 1 FROM item_authors ia JOIN items i ON i.id = ia.item_id": 1,
        # The user_reads_live view CREATE in get_db() (reading life). Unlike
        # checkouts_live it hides a trashed item's reads, so it spells
        # `i.deleted_at IS NULL` on the physical join as copies_live does,
        # beside the scope user's id and the item visibility predicate.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: predicate]
        "SELECT r.* FROM user_reads r JOIN items i ON i.id = r.item_id": 1,
        # The finished_by_live view CREATE in get_db(): who finished an item,
        # of the people who share it. Hides a trashed item, and shows nothing
        # at all to a connection that may not see private items.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: predicate]
        "SELECT st.item_id, st.user_id FROM user_item_state st JOIN items i ON i.id = st.item_id": 1,
        # The user_up_next_live view CREATE in get_db() (Up Next): the same
        # four predicates as user_reads_live, spelled on the physical join.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: predicate]
        "SELECT u.* FROM user_up_next u JOIN items i ON i.id = u.item_id": 1,
        # Migration 87 (Households 1b): each publication takes the lowest
        # household among its issues' items, across every household on purpose.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "(SELECT MIN(i.household_id) FROM periodical_issues pi JOIN items i ON i.id = pi.item_id": 1,
        # Migration 99 (Households 2b): copy each item's reading state to
        # every member of its household; trashed items included.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "THEN i.hardcover_user_book_id END "
        "FROM items i JOIN household_members m ON m.household_id = i.household_id": 1,
        # Migration 100 (_copy_reading_log_step): copy each reading_log row to
        # every member of its item's household, then delete the copied
        # originals; trashed items included.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "r.created_at, m.user_id FROM reading_log r JOIN items i ON i.id = r.item_id "
        "JOIN household_members m": 1,
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "DELETE FROM reading_log WHERE user_id IS NULL AND item_id IN ( "
        "SELECT i.id FROM items i JOIN household_members m": 1,
        # Migration 119 (_retire_reading_log_step): copy each owned
        # reading_log row into user_reads, then backfill reads from the
        # users' summaries; trashed items included, as in migration 99.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "'finished', r.created_at FROM reading_log r JOIN items i ON i.id = r.item_id "
        "JOIN users u": 1,
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "WHEN 'read' THEN 'finished' END, datetime('now') FROM user_item_state s "
        "JOIN items i ON i.id = s.item_id": 1,
        # Migrations 20 and 21 (UPC re-filing) — the two statements share
        # this prefix and diverge after it, so one substring, two hits.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "AND NOT EXISTS (SELECT 1 FROM items o WHERE o.upc =": 2,
        # Migration 26 — backfill primary copies from legacy locations.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "SELECT i.id, 1, i.location_id, 1 FROM items i": 1,
        # Migration 36 — seed the wishlist from every unowned item.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "SELECT (SELECT id FROM lists WHERE slug = 'wishlist'), id "
        "FROM items WHERE owned = 0": 1,
        # gc_orphaned_series_meta: a soft-deleted item keeps its series
        # alive so a restore finds it intact. The statement also filters on
        # the current household, so another household's item never keeps a
        # series_meta row alive.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT 1 FROM items WHERE {series_names.MATCH_SQL.format(col='series_name')}": 1,
        # _retire_kids_book's unlocked short-circuit and its re-read under
        # the lock. A trashed kids_book row must be rewritten too: leaving
        # one behind means a row whose media_type the write funnel refuses
        # if it is ever restored.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "FROM items WHERE media_type = 'kids_book'": 2,
        # _retire_kids_book's twin lookup. It exists to predict this
        # household's UNIQUE(household_id, isbn, media_type) collision the rewrite would otherwise
        # hand to the database, and a trashed row still holds its unique
        # slot (G107).
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "SELECT id FROM items WHERE media_type = 'book' AND": 1,
    },
    "app/services/item_write.py": {
        # _trashed_twin — the insert funnel's collision-with-Trash lookup.
        # It must read the physical table because the UNIQUE constraints do:
        # a trashed row still holds its (household_id, isbn, media_type) /
        # (household_id, upc, media_type) slot, so items_live would hide exactly the row whose
        # slot the INSERT is about to collide with (G107).
        # `LIMIT 1` is load-bearing *here*, not only in SQLite: without it
        # this text is a prefix of refuse_trash_collision's statements below
        # and would silently span those reads too, which is the exact
        # ride-along G105 exists to catch.
        # [class 2: predicts this household's UNIQUE; names no other household's row]
        # [visibility: sees-all, probe]
        "SELECT id, title FROM items "
        "WHERE isbn = ? AND media_type = ? AND deleted_at IS NOT NULL "
        "AND household_id = (SELECT household_id FROM temp._scope) LIMIT 1": 1,
        # [class 2: predicts this household's UNIQUE; names no other household's row]
        # [visibility: sees-all, probe]
        "SELECT id, title FROM items "
        "WHERE upc = ? AND media_type = ? AND deleted_at IS NOT NULL "
        "AND household_id = (SELECT household_id FROM temp._scope) LIMIT 1": 1,
        # _trashed_twin, the ISBN-10 step. The first read predicts the
        # UNIQUE failure on the ISBN-13, as the insert would meet it, also on
        # a private item the view hides; it answers yes or no.
        # [class 2: predicts this household's UNIQUE; names no other household's row]
        # [visibility: sees-all, probe]
        "SELECT 1 FROM items WHERE isbn = ? AND media_type = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)": 1,
        # The second finds an old row stored under the ISBN-10. It predicts no
        # UNIQUE key: the insert claims the ISBN-13 slot.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "SELECT id, title, isbn FROM items "
        "WHERE isbn = ? AND media_type = ? AND deleted_at IS NOT NULL "
        "AND household_id = (SELECT household_id FROM temp._scope) ORDER BY id LIMIT 1": 1,
        # refuse_trash_collision — the update funnel's mirror of the same
        # rule. `AND id != ?` excludes the row being edited, so re-saving an
        # item's own unchanged identifiers is never a collision. Physical for
        # the same reason as the two above.
        # [class 2: predicts this household's UNIQUE; names no other household's row]
        # [visibility: sees-all, probe]
        "SELECT id, title FROM items WHERE isbn = ? AND media_type = ? "
        "AND deleted_at IS NOT NULL AND id != ?": 1,
        # [class 2: predicts this household's UNIQUE; names no other household's row]
        # [visibility: sees-all, probe]
        "SELECT id, title FROM items WHERE upc = ? AND media_type = ? "
        "AND deleted_at IS NOT NULL AND id != ?": 1,
        # trashed_title — names the trashed row blocking an edit, for the
        # edit page's refusal arm. Physical by definition: a live row has no
        # title to report here.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT title FROM items WHERE id = ? AND deleted_at IS NOT NULL": 1,
        # trashed_record — what the check card of a scan shows of the item in
        # Trash that Add would restore. The view hides exactly that row.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id, title, subtitle, authors, series_name, publisher, publish_year, cover_path, media_type "
        "FROM items WHERE id = ? AND deleted_at IS NOT NULL": 1,
        # _write_personal — the funnel's user_item_state upsert (Households
        # 2b). It selects the item ids with the item statement's own WHERE,
        # and _execute_update's UPDATE matches trashed rows too, so the view
        # would drop a trashed row's state write the UPDATE made (G107's
        # direction). Household predicate in the statement.
        # [class 1: this household's row the view hides]
        # [visibility: caller-guarded]
        "SELECT ?, id, {marks} FROM items WHERE ({where})": 1,
        # _write_personal's before-state snapshot (reading life, R1): the
        # summary of every item the upsert below it is about to write, so
        # reading.reconcile can tell a status change from a repeat. It must
        # match exactly the rows the upsert matches, trashed ones included,
        # so it reads the physical table with the same WHERE and household
        # predicate.
        # [class 1: this household's row the view hides]
        # [visibility: caller-guarded]
        "FROM items i LEFT JOIN user_item_state s ON s.item_id = i.id AND s.user_id = ? "
        "WHERE ({where}) AND i.household_id": 1,
    },
    "app/routers/music.py": {
        # _release_holder: musicbrainz_release_id is unique across every
        # household (not made per household in 1b); answers only "ours or not", and the route names
        # nothing about another household's holder (diff review B3).
        # [class 2: predicts a global UNIQUE; names no other household's row]
        # [visibility: sees-all, gated]
        "FROM music_releases r JOIN items i ON i.id = r.item_id WHERE r.musicbrainz_release_id = ?": 1,
    },
    "app/services/media_groups.py": {
        # unlink_items: both ends this household's (diff review m1).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope))": 2,
    },
    "app/services/duplicates.py": {
        # restore: both ends of a dismissed pair must be this household's
        # items, trashed or not (Households 1a, T14).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope))": 2,
    },
    "app/services/music_catalog.py": {
        # _link_release_group_siblings: siblings in this household only, a
        # trashed one included, as the link table carries Trash (T14).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "FROM music_releases r JOIN items i ON i.id = r.item_id": 1,
        # save_release: this household's items that are no longer music give up
        # the id being saved. A trashed one still holds the unique id.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope) "
        "AND media_type NOT IN": 1,
    },
    "app/services/periodical_records.py": {
        # find_duplicate_issue's fallback pass: a trashed issue the caller may
        # restore, found only within this household (T14). And _issues_near: the
        # trashed issues that a scan's card asks about before one is restored.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "JOIN items i ON i.id = pi.item_id AND i.household_id = (SELECT household_id FROM temp._scope)": 2,
    },
    "app/services/periodical_issues.py": {
        # A renamed publication: the titles of its trashed issues follow too, or
        # a restored one would keep the old title. This household's rows only.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "JOIN items i ON i.id = pi.item_id AND i.household_id = (SELECT household_id FROM temp._scope)": 1,
    },
    "app/routers/cover_files.py": {
        # The /covers/{name} lookup (Households 1a, decision 11): the Trash
        # page renders a trashed item's cover, which items_live hides, so the
        # physical table with the household predicate; still fails closed.
        # It carries the item visibility predicate after the household one
        # (`household.visible_sql("items")`, row 14d).
        # [class 1: this household's row the view hides]
        # [visibility: predicate]
        "SELECT cover_path FROM items WHERE id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)": 1,
    },
    "app/services/item_copies.py": {
        # restore_copy and its guard: find this household's trashed copy,
        # which copies_live hides. [class 1]
        # [visibility: sees-all, gated]
        "AND item_id IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope))": 2,
    },
    "app/services/author_index.py": {
        # reindex_items: the author index covers trashed rows too (soft
        # delete writes nothing to children), so the existence check before
        # linking finds the rows the view hides (G107).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id FROM items WHERE id IN (": 1,
        # rebuild_all: the boot build indexes every physical row, trashed
        # ones included, for the same reason.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "SELECT id, authors FROM items WHERE authors IS NOT NULL": 1,
    },
    "app/services/trash.py": {
        # lone_barcodes — what Store Mode calls "in Trash". The live half of
        # the question reads items_live.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT DISTINCT i.upc FROM items i WHERE i.upc IS NOT NULL": 1,
        # expired_count's two halves. It counts exactly the rows the views
        # hide: trashed items, and trashed copies whose item is live (the
        # item join is physical so the copy half can ask that itself).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "(SELECT COUNT(*) FROM items i WHERE": 1,
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "(SELECT COUNT(*) FROM item_copies c JOIN items i "
        "ON i.id = c.item_id AND i.deleted_at IS NULL WHERE": 1,
        # expired_ids — what Empty expired purges, chosen under its lock.
        # Same two halves as the count, returning ids.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT i.id FROM items i WHERE": 1,
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT c.id FROM item_copies c JOIN items i ON i.id = c.item_id "
        "AND i.deleted_at IS NULL WHERE": 1,
        # copy_state — tells restore_copy's three None outcomes apart; must
        # see a trashed copy and a trashed item, which the views hide.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "FROM item_copies c JOIN items i ON i.id = c.item_id WHERE c.id = ?": 1,
        # purge_item's guard — a purge starts from the row items_live hides.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id FROM items WHERE id = ? AND deleted_at IS NOT NULL": 1,
        # listing()'s item half — the Trash page itself, so it must see the
        # rows items_live hides by definition.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "FROM items i WHERE i.deleted_at IS NOT NULL": 1,
        # listing()'s copy half — the JOIN to items is part of the read
        # (G107): a copy's group heading needs to know whether its item is
        # live or trashed, which items_live cannot answer either way. The
        # full span (through the WHERE) keeps this text from also spanning
        # copy_state's shorter "...c.item_id WHERE c.id = ?" match above —
        # a short prefix here would ride along on that one too (G105).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "FROM item_copies c JOIN items i ON i.id = c.item_id "
        "LEFT JOIN locations_live l ON l.id = c.location_id "
        "WHERE c.deleted_at IS NOT NULL": 1,
    },
    "app/services/audiobookshelf.py": {
        # The ABS external-id matcher. Physical so a trashed row is SEEN and
        # skipped — through the view an ISBN-less item would miss and the
        # next sync would insert a duplicate. `abs_id` is a plain index, not
        # unique, so the read orders live rows first and a trashed row is
        # acted on only when no live row shares the id (claude-R4).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "FROM items WHERE abs_id = ? AND household_id = (SELECT household_id FROM temp._scope) "
        "ORDER BY deleted_at IS NOT NULL, id LIMIT 1": 1,
    },
    "app/services/komga_records.py": {
        # _existing_record. The JOIN is part of the read (G107): joining the
        # view is what hid a trashed item's record, and komga_id is the
        # record table's PRIMARY KEY — so a hidden record meant a fresh
        # insert, a PK violation, and the whole block rolled back.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "SELECT kr.*, i.source, i.media_type, i.deleted_at FROM komga_records kr "
        "JOIN items i ON i.id = kr.item_id WHERE kr.komga_id = ?": 1,
        # detach_record: a Komga holding is this household's only through
        # its item, trashed or not (diff review B2). A write: it forgets the
        # holding whatever the item's visibility. No caller in app/ today; its
        # first caller must be member-gated, because the tag below assumes it.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope))": 1,
        # records_for_item: the same household rule, plus the item visibility
        # predicate (`household.visible_sql("items")`, row 14d) — it serves
        # the viewer-gated item action, which must not resolve a private
        # item's holding (G114).
        # [class 1: this household's row the view hides]
        # [visibility: predicate]
        "IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope) "
        "AND {household.visible_sql('items')})": 1,
    },
    "app/services/kavita_records.py": {
        # Every record lookup of the sync (`Matcher._records`). As for Komga: a
        # record whose item is in Trash must be seen, or the sync would add again
        # what a person deleted.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "FROM kavita_records kr JOIN items i ON i.id = kr.item_id "
        "WHERE i.household_id = (SELECT household_id FROM temp._scope)": 1,
        # `_IN_SCOPE`: a record is this household's only through its item, trashed
        # or not. For the notes of the sync itself (free a number, mark a book as
        # missing), which no reader sees.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "item_id IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope))": 1,
        # places: the same household rule and the visibility predicate, for the
        # item page and the editions of an item (G114).
        # [class 1: this household's row the view hides]
        # [visibility: predicate]
        "IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope) "
        "AND {household.visible_sql('items')})": 1,
    },
    "app/services/romm_records.py": {
        # _existing_record — same reasoning as Komga's, and RomM has no
        # IntegrityError handler at all, so the rollback was unconditional.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "SELECT rr.*, i.source, i.deleted_at FROM romm_records rr "
        "JOIN items i ON i.id = rr.item_id WHERE rr.romm_id = ?": 1,
        # detach_record: a RomM holding is this household's only through
        # its item, trashed or not (T14). A write: it forgets the
        # holding whatever the item's visibility. No caller in app/ today; its
        # first caller must be member-gated, because the tag below assumes it.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope))": 1,
        # records_for_item: the same household rule, plus the item visibility
        # predicate (`household.visible_sql("items")`, row 14d) — it serves
        # the viewer-gated item action, which must not resolve a private
        # item's holding (G114).
        # [class 1: this household's row the view hides]
        # [visibility: predicate]
        "IN (SELECT id FROM items WHERE household_id = (SELECT household_id FROM temp._scope) "
        "AND {household.visible_sql('items')})": 1,
    },
    "app/routers/hardcover.py": {
        # _trashed_by_hardcover_id — run only after every live strategy in
        # _find_existing_item (or add-to-shelf's two live guards) has missed,
        # which is the live-wins rule for a non-unique key (claude-R4,
        # claude-M2). Physical because it exists to find the row the view
        # hides.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id FROM items WHERE hardcover_book_id = ? "
        "AND deleted_at IS NOT NULL AND household_id = (SELECT household_id FROM temp._scope) LIMIT 1": 1,
    },
    "app/services/isbn_holder.py": {
        # stored_forms: the texts with hyphens or spaces under which a row may
        # hold an ISBN. It finds rows and predicts no UNIQUE key. Trash too,
        # because resolve() reports a trashed row. It gives out texts only; the
        # caller's own read decides which rows count.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "SELECT DISTINCT isbn FROM items WHERE isbn GLOB ? "
        "AND household_id = (SELECT household_id FROM temp._scope)": 1,
    },
    "app/services/private_guard.py": {
        # The guard triggers' own test of a row's item: it must see the
        # private and trashed rows it refuses writes to.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "SELECT visibility FROM items WHERE id = {ref}": 1,
        # is_private(): a token's answer is filtered by the item's own
        # visibility, and an item in Trash is one the view hides.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "SELECT 1 FROM items WHERE id = ? AND visibility": 1,
    },
    "app/services/barcode_resolve.py": {
        # resolve() (moved from items_scan_modes._find_item_by_barcode) —
        # the existing-item scan modes must find a row in Trash so they can report it and offer Restore instead of
        # "not in your collection". Ordered live-first: an ISBN held by a
        # live row and a trashed one (different media types) answers live.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "SELECT i.*, l.name as location_name FROM items i "
        "LEFT JOIN locations_live l ON i.location_id = l.id WHERE i.isbn IN ({marks})": 1,
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "SELECT i.*, l.name as location_name FROM items i "
        "LEFT JOIN locations_live l ON i.location_id = l.id WHERE i.upc = ?": 1,
        # resolve()'s copy-barcode read — finds the row the view hides, not a
        # UNIQUE prediction: a trashed copy, or a copy of a trashed item, must
        # still resolve so the scan reports it. Physical on both tables (G107).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "SELECT i.*, l.name AS location_name, c.id AS copy_id, "
        "c.copy_number, c.location_id AS copy_location_id, "
        "cl.name AS copy_location_name, "
        "c.left_on AS copy_left_on, c.left_reason AS copy_left_reason, "
        "COALESCE(i.deleted_at, c.deleted_at) AS trash_stamp, "
        "(i.deleted_at IS NULL AND c.deleted_at IS NOT NULL) AS copy_trashed "
        "FROM item_copies c JOIN items i ON i.id = c.item_id": 1,
    },
    "app/routers/items_csv.py": {
        # export_csv's editor/admin branch — the CSV export carries Trash for
        # editor/admin (design plan-soft-delete-export). The viewer branch
        # stays on items_live, so this text spans only the physical-table
        # read a non-viewer export takes.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT i.*, l.name as location_name, {lists.WISHLISTED_SQL} AS wishlisted "
        "FROM items i LEFT JOIN locations_live l ON i.location_id = l.id "
        "WHERE i.household_id = (SELECT household_id FROM temp._scope) ORDER BY i.title": 1,
    },
    "app/services/import_pairs.py": {
        # read_library — the items a row of an import can be, by title. Trash
        # too: an item there can be the one a row means, and it counts as
        # another item of the title. NOT a UNIQUE-prediction read.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT i.*, l.name AS location, {lists.WISHLISTED_SQL} AS wishlisted "
        "FROM items i LEFT JOIN locations_live l ON l.id = i.location_id "
        "WHERE i.household_id = (SELECT household_id FROM temp._scope) "
        "AND i.id <= COALESCE(?, i.id) ORDER BY i.id": 1,
    },
    "app/services/csv_import.py": {
        # CSV dedup — same reason as _find_item_by_barcode above. `isbn IN
        # (?, ?)` can match two different rows (the ISBN-13 and ISBN-10 forms
        # can each be held by a different item), so the read orders a live row
        # first and only acts on a trashed hit when no live row matches
        # (claude-R4, "live wins").
        # [class 2: predicts this household's UNIQUE; names no other household's row]
        # [visibility: sees-all, gated]
        "SELECT id, deleted_at FROM items WHERE media_type = ? AND isbn IN (?, ?) "
        "AND household_id = (SELECT household_id FROM temp._scope) ORDER BY deleted_at IS NOT NULL, id LIMIT 1": 1,
        # _paired_item — the item the pairing gave the row (`csv_pairs`), read
        # again by id for its `deleted_at`. It can be in Trash, and is then
        # restored. NOT a UNIQUE-prediction read.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id, deleted_at FROM items WHERE id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)": 1,
        # CSV dedup on UPC — predicts this household's
        # UNIQUE(household_id, upc, media_type) (idx_items_upc_type), which a trashed row still holds (G107).
        # [class 2: predicts this household's UNIQUE; names no other household's row]
        # [visibility: sees-all, gated]
        "SELECT id, deleted_at FROM items WHERE upc = ? AND media_type = ? "
        "AND household_id = (SELECT household_id FROM temp._scope) ORDER BY deleted_at IS NOT NULL, id LIMIT 1": 1,
        # match_audiobook — finds the row the view hides, not a
        # UNIQUE prediction (items.asin is deliberately not unique): a
        # trashed audiobook holding the ASIN must be found so the route
        # restores it rather than creating a twin (G107).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id, deleted_at FROM items WHERE asin = ? AND media_type = 'audiobook' "
        "AND household_id = (SELECT household_id FROM temp._scope) ORDER BY deleted_at IS NOT NULL, id LIMIT 1": 1,
    },
    "app/routers/item_copies.py": {
        # _barcode_conflict — copy_barcode is UNIQUE collection-wide, so this
        # predicts the raw constraint and must join the physical items table,
        # not items_live, or a trashed item's copy would be hidden and the
        # insert would fail on the UNIQUE with a 500 instead of returning
        # this conflict response.
        # [class 2: predicts a global UNIQUE; names no other household's row]
        # [visibility: sees-all, probe]
        "SELECT c.id AS copy_id, c.item_id, CASE WHEN i.household_id = (SELECT household_id FROM temp._scope) "
        "THEN i.title END AS title FROM item_copies c "
        "JOIN items i ON i.id = c.item_id WHERE c.copy_barcode = ?": 1,
    },
    "app/services/archive_export.py": {
        # _build_items — the portable archive carries Trash — design
        # plan-soft-delete-export. A trashed item's row must be seen so it is
        # exported (and so id_map carries it, dragging its tags/reading
        # log/checkouts along).
        # [class 1: this household's row the view hides]
        # The LEFT JOIN overlays the exporting user's personal state on the
        # frozen columns (Households 2b, D10).
        # [visibility: sees-all, gated]
        "FROM items i LEFT JOIN user_item_state s ON s.item_id = i.id "
        "AND s.user_id = {household.SCOPE_USER_SQL} "
        "LEFT JOIN locations_live locations ON locations.id = i.location_id "
        "WHERE i.household_id = (SELECT household_id FROM temp._scope) ORDER BY i.id": 1,
        # _copies_by_item's join to its items, and _fetch_reads' —
        # physical and scoped to the household, so a trashed item's copies
        # and reads are exported with it (Households 1a, T7).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "FROM item_copies c JOIN items i ON i.id = c.item_id "
        "AND i.household_id = (SELECT household_id FROM temp._scope)": 1,
        # [class 1: this household's row the view hides]
        # Only the exporting user's rows (Households 2b, D10).
        # [visibility: sees-all, gated]
        "FROM user_reads r JOIN items i ON i.id = r.item_id "
        "WHERE i.household_id = (SELECT household_id FROM temp._scope) "
        "AND r.user_id = {household.SCOPE_USER_SQL}": 1,
    },
    "app/services/archive_history.py": {
        # apply_plan's checkout guard: the loan's item is this household's.
        # Physical because a trashed item's loan is exported, so must import.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT 1 FROM items WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)": 1,
    },
    "app/services/archive_apply.py": {
        # apply_plan's pre-import bound. Physical so a trashed row whose id is
        # above the live maximum is still inside the bound the trashed-twin
        # lookup uses; through the view it would be invisible to it.
        # [class 4: an instance-wide number or lookup]
        # [visibility: sees-all, gated]
        "SELECT COALESCE(MAX(id), 0) AS m FROM items": 1,
        # Import's copy-barcode clash: asks only whether the holder is this
        # household's, so another household's item is not named. [class 2]
        # [visibility: sees-all, gated]
        "(SELECT household_id FROM items WHERE id = c.item_id) = (SELECT household_id FROM temp._scope) AS ours": 1,
    },
    "app/services/archive_plan.py": {
        # plan_archive's pre-import bound. Physical so a trashed row whose id
        # is above the live maximum is still inside the bound the trashed-twin
        # lookup below uses; through the view it would be invisible to it.
        # [class 4: an instance-wide number or lookup]
        # [visibility: sees-all, gated]
        "SELECT COALESCE(MAX(id), 0) AS m FROM items": 1,
    },
    "app/services/archive_match.py": {
        # _trashed_twin_lookup — finds the row the view hides, so an archive
        # record can be classified `restore` (or left alone in Trash) before
        # anything is written (G85). NOT a UNIQUE-prediction read: both exist to
        # find a trashed row, not to foresee a collision (G107).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id, cover_path FROM items WHERE isbn = ? AND media_type = ? "
        "AND deleted_at IS NOT NULL AND id <= ? AND household_id = (SELECT household_id FROM temp._scope) "
        "ORDER BY id LIMIT 1": 1,
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id, cover_path FROM items WHERE upc = ? AND media_type = ? "
        "AND deleted_at IS NOT NULL AND id <= ? AND household_id = (SELECT household_id FROM temp._scope) "
        "ORDER BY id LIMIT 1": 1,
        # The same lookup's ISBN-10 step, for an old row stored that way.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id, isbn, cover_path FROM items WHERE isbn = ? AND media_type = ? "
        "AND deleted_at IS NOT NULL AND id <= ? AND household_id = (SELECT household_id FROM temp._scope) "
        "ORDER BY id LIMIT 1": 1,
        # _paired_row — the item the pairing gave a record (`archive_pairs`),
        # read by id. It can be in Trash, and is then restored.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id, isbn, cover_path FROM items WHERE id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)": 1,
    },
    "app/services/series_defaults.py": {
        # joining — which of the items a write is about to touch are not in
        # the series yet. Physical because the UPDATE is: a bulk edit writes a
        # trashed item too, and restoring it later is not a join.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id FROM items WHERE id IN ({marks}) AND household_id = {household.SCOPE_SQL}": 1,
        # renaming — the items that a rename moves onto a series with tags,
        # trashed ones too, for the same reason.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id FROM items WHERE {_IN_SERIES} AND household_id = {household.SCOPE_SQL}": 1,
        # gc — is any item still in the series? A trashed one can come back,
        # so it holds the tags of its series, as it holds the synopsis.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT 1 FROM items WHERE {_IN_SERIES} AND household_id = {household.SCOPE_SQL} LIMIT 1": 1,
    },
    "app/services/membership.py": {
        # delete_household's HasItems probe (issue #292). Physical so a
        # trashed item still refuses the delete: Trash is restorable, so it
        # is still the library's data, and items_live hides it.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT 1 FROM items WHERE household_id = (SELECT household_id FROM temp._scope) LIMIT 1": 1,
    },
}

#: The item_copies twin of ALLOWLIST — same shape, same G88/G53 rules, a
#: separate dict because find_violations()/allowlist_mismatches() keep their
#: current meaning (items only, per this task's spec) and must not fold
#: item_copies reads in. Eight entries, each at its current spelling in the
#: tree today — allowlisted by repository-relative path, never by basename
#: (G88): app/services/item_copies.py and app/routers/item_copies.py are
#: both keys here on purpose, and an entry under one must never excuse a
#: read in the other.
COPIES_ALLOWLIST: dict[str, dict[str, int]] = {
    "app/services/trip.py": {
        # _LEFT — whether a copy of the book left the library. copies_live
        # hides that copy, so through the view a book whose last copy left
        # reads as one that never had a copy, and would be suggested. The
        # item comes from items_live in every statement that uses it.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT 1 FROM item_copies d WHERE d.item_id = i.id": 1,
    },
    "app/services/copy_labels.py": {
        # next_number — a trashed copy still holds its copy_barcode UNIQUE
        # slot, so the next generated number must see it (G107's first
        # class: predicting the constraint).
        # [class 2: predicts a global UNIQUE; names no other household's row]
        # [visibility: sees-all, gated]
        "SELECT copy_barcode FROM item_copies WHERE copy_barcode LIKE ?": 1,
    },
    "app/services/barcode_resolve.py": {
        # resolve()'s copy-barcode read — finds the row the view hides, not a
        # UNIQUE prediction: a trashed copy, or a copy of a trashed item, must
        # still resolve so the scan reports it. Same statement as its ALLOWLIST entry.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, probe]
        "SELECT i.*, l.name AS location_name, c.id AS copy_id, "
        "c.copy_number, c.location_id AS copy_location_id, "
        "cl.name AS copy_location_name, "
        "c.left_on AS copy_left_on, c.left_reason AS copy_left_reason, "
        "COALESCE(i.deleted_at, c.deleted_at) AS trash_stamp, "
        "(i.deleted_at IS NULL AND c.deleted_at IS NOT NULL) AS copy_trashed "
        "FROM item_copies c JOIN items i ON i.id = c.item_id": 1,
    },
    "app/database.py": {
        # The copies_live view CREATE in get_db() itself — the seam reads
        # the physical table by definition, same reasoning as the
        # items_live entry above.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: predicate]
        "SELECT c.* FROM item_copies c JOIN items i ON i.id = c.item_id": 1,
        # Migration 26 — backfill primary copies from legacy locations; the
        # NOT EXISTS guard reads item_copies to decide whether a row needs
        # backfilling at all.
        # [class 3: seam definition, boot or migration step over every household]
        # [visibility: n/a, boot]
        "WHERE i.owned = 1 AND i.location_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM item_copies c WHERE c.item_id = i.id)": 1,
    },
    "app/services/item_copies.py": {
        # backfill_legacy_locations — the app-level rerun of migration 26's
        # backfill (idempotent), same NOT EXISTS guard and the same quoted
        # text as the app/database.py migration entry above; this is fine,
        # they are separate path keys.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "WHERE i.owned = 1 AND i.location_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM item_copies c WHERE c.item_id = i.id)": 1,
        # sync_primary_location — numbers a new primary copy above whatever
        # copy_number this item already has.
        # [class 2: predicts a per-item UNIQUE; names no other household's row]
        # [visibility: sees-all, gated]
        "SELECT COALESCE(MAX(copy_number), 0) + 1 AS n FROM item_copies "
        "WHERE item_id = ?": 1,
        # add_copy — the numbering half only. A trashed copy still holds its
        # (item_id, copy_number) slot, so numbering must see what the UNIQUE
        # constraint sees. The "does this item have a copy" half is a
        # separate statement and reads the view.
        # [class 2: predicts a per-item UNIQUE; names no other household's row]
        # [visibility: sees-all, gated]
        "SELECT COALESCE(MAX(copy_number), 0) AS highest "
        "FROM item_copies WHERE item_id = ?": 1,
        # restore_copy — NOT the predict-a-UNIQUE-violation class the three
        # entries above are. This read exists to find the row `copies_live`
        # is deliberately hiding: a restore has to start from the trashed
        # copy, which by definition no view will return. Reading the view
        # here would make the function a silent no-op.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id, item_id, location_id FROM item_copies "
        "WHERE id = ? AND deleted_at IS NOT NULL": 1,
        # purge_copy — the same class as restore_copy's read: a purge starts
        # from the trashed copy no view will return.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id FROM item_copies WHERE id = ? AND deleted_at IS NOT NULL": 1,
        # return_copy — finds a copy that has left, which `copies_live` hides.
        # The item half reads items_live, so the household, the private-item
        # rule and a trashed item are the view's.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT c.id, c.item_id, c.location_id, i.owned FROM item_copies c "
        "JOIN items_live i ON i.id = c.item_id": 1,
        # departed_for_item — the item page's list of copies that have left.
        # A viewer reaches it, after the page has read the item through
        # items_live; the join repeats that rule.
        # [class 1: this household's row the view hides]
        # [visibility: caller-guarded]
        "SELECT c.* FROM item_copies c JOIN items_live i ON i.id = c.item_id "
        "WHERE c.item_id = ? AND c.left_on IS NOT NULL": 1,
        # departed_copy — the same read for one copy, behind the editor's
        # correct and put-back controls.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT c.* FROM item_copies c JOIN items_live i ON i.id = c.item_id "
        "WHERE c.id = ? AND c.item_id = ? AND c.left_on IS NOT NULL": 1,
        # gone_since — which copies went to Trash or left during a loan.
        # Returned clears their place, and a merge asks for them.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT c.id FROM item_copies c JOIN items_live i ON i.id = c.item_id "
        "WHERE c.item_id = ? AND (c.deleted_at >= ?": 1,
    },
    "app/services/item_merge.py": {
        # _reparent_copies — numbers the losing item's copies above the
        # keeper's own highest copy_number so nothing collides.
        # [class 2: predicts a per-item UNIQUE; names no other household's row]
        # [visibility: sees-all, gated]
        "SELECT COALESCE(MAX(copy_number), 0) AS n FROM item_copies "
        "WHERE item_id = ?": 1,
        # _reparent_copies — the row-selection read. NOT the
        # predict-a-UNIQUE-violation class the entry above (and most of this
        # allowlist) is: this one exists so a trashed copy of the losing item
        # is not left invisibly parented to it and destroyed by the caller's
        # cascading `DELETE FROM items`. `copies_live` would hide exactly
        # that row, and a trashed copy is restorable, so the loss would be
        # silent and irreversible — see `reparent_children`'s docstring,
        # which already forbids losing anything restorable (G107).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT id FROM item_copies WHERE item_id = ? "
        "ORDER BY copy_number, id": 1,
        # _seed_first_copy — does this item have a copy row of any kind? A
        # trashed or departed copy also means its shelf was recorded, so a
        # merge must not invent a first copy beside one the view hides.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT 1 FROM item_copies WHERE item_id = ? LIMIT 1": 1,
    },
    "app/routers/item_copies.py": {
        # _barcode_conflict — copy_barcode is UNIQUE collection-wide, so the
        # conflict check has to read item_copies directly to find the other
        # item holding the barcode. (The join is now `items`, not
        # `items_live` — allowlisted separately under the items ALLOWLIST
        # above, for the same reason.)
        # [class 2: predicts a global UNIQUE; names no other household's row]
        # [visibility: sees-all, probe]
        "SELECT c.id AS copy_id, c.item_id, CASE WHEN i.household_id = (SELECT household_id FROM temp._scope) "
        "THEN i.title END AS title FROM item_copies c "
        "JOIN items i ON i.id = c.item_id WHERE c.copy_barcode = ?": 1,
    },
    "app/services/trash.py": {
        # expired_count's copy half — finds the trashed copies the view
        # hides, counted only while their item is live.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "(SELECT COUNT(*) FROM item_copies c JOIN items i "
        "ON i.id = c.item_id AND i.deleted_at IS NULL WHERE": 1,
        # expired_ids' copy half and copy_state — both find trashed copies
        # the view hides (see the items ALLOWLIST entries for this path).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "SELECT c.id FROM item_copies c JOIN items i ON i.id = c.item_id "
        "AND i.deleted_at IS NULL WHERE": 1,
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "FROM item_copies c JOIN items i ON i.id = c.item_id WHERE c.id = ?": 1,
        # listing()'s copy half — same reasoning as the items ALLOWLIST
        # entry above (a copy group must see a trashed copy no view returns,
        # and its item's live/trashed state for the heading link); same full
        # span for the same reason.
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "FROM item_copies c JOIN items i ON i.id = c.item_id "
        "LEFT JOIN locations_live l ON l.id = c.location_id "
        "WHERE c.deleted_at IS NOT NULL": 1,
    },
    "app/services/archive_export.py": {
        # _copies_by_item — the portable archive carries Trash — design
        # plan-soft-delete-export. A trashed item's trashed copies must be
        # seen so they are exported too (they are already demoted, so no
        # further transform is needed).
        # [class 1: this household's row the view hides]
        # [visibility: sees-all, gated]
        "c.deleted_at AS deleted_at FROM item_copies c JOIN items i ON i.id = c.item_id "
        "AND i.household_id = (SELECT household_id FROM temp._scope) "
        "LEFT JOIN locations_live locations ON locations.id = c.location_id "
        "ORDER BY c.item_id, c.copy_number, c.id": 1,
    },
    "app/services/archive_apply.py": {
        # Archive import — same copy_barcode UNIQUE conflict check as
        # _barcode_conflict above, on the import path instead of the API.
        # [class 2: predicts a global UNIQUE; names no other household's row]
        # [visibility: sees-all, gated]
        "FROM item_copies c WHERE c.copy_barcode = ?": 1,
    },
}


# --- Households 1a: every tenant table, and the two write rules ------------
#
# The two relations above (items, item_copies) keep their own pattern,
# allowlist and message, because tests/test_items_live_lint.py loads them by
# name. Every other tenant table is declared once here: its scoped view, its
# read allowlist, and whether it is *direct* (carries `household_id`). T8-T11
# of plan-households-tenancy-seam add the rest of the map.
#
# Three rules, over every file under app/:
#   1. a read of a mapped table goes through its view (the same normalised
#      text and the same span rule as the two relations above);
#   2. an `INSERT INTO <direct table>` names `household_id` in its column
#      list, and an upsert's DO UPDATE carries `excluded.household_id`;
#      `items` is exempt: `insert_item` builds its column list and
#      tests/test_household_items.py pins the stamp;
#   3. an `UPDATE <direct table>` or `DELETE FROM <direct table>` mentions
#      `household_id` (or the scope expression) — decision 4: even after a
#      scoped read of the same row, so an unscoped connection changes nothing.
#
# Rules 2 and 3 read each string expression through the AST, so a statement
# split across adjacent literals, f-string fragments or `+` is one string. A
# docstring is not a statement and is skipped. SQL whose *table name* is
# computed at run time (archive's `_get_or_create_by_name`) is invisible to
# all three rules; its tests are its proof.

#: table -> the TEMP view `get_db()` creates for it.
TENANT_VIEWS: dict[str, str] = {
    "share_links": "share_links_live",
    "locations": "locations_live",
    "borrowers": "borrowers_live",
    "checkouts": "checkouts_live",
    "borrowings": "borrowings_live",
    "tags": "tags_live",
    "series_meta": "series_meta_live",
    "release_watches": "release_watches_live",
    "valuation_history": "valuation_history_live",
    "audit_sessions": "audit_sessions_live",
    "scan_log": "scan_log_live",
    "authors": "authors_live",
    "periodical_publications": "periodical_publications_live",
    "borrow_requests": "borrow_requests_live",
    "wishlist_claims": "wishlist_claims_live",
    "user_reads": "user_reads_live",
    "reading_entries": "reading_entries_live",
    "user_up_next": "user_up_next_live",
    "saved_searches": "saved_searches_live",
    "fill_sessions": "fill_sessions_live",
    "fill_entries": "fill_entries_live",
    "reader_guardians": "reader_guardians_live",
    "trip_items": "trip_items_live",
    "series_tags": "series_tags_live",
    "item_contents": "item_contents_live",
}

#: Tables that carry `household_id`: rules 2 and 3 apply to them.
DIRECT_TABLES: frozenset[str] = frozenset(
    {
        "items",
        "share_links",
        "periodical_publications",
        "locations",
        "borrowers",
        "tags",
        "series_meta",
        "release_watches",
        "valuation_history",
        "audit_sessions",
        "scan_log",
        "household_members",
        "household_invites",
        "borrow_requests",
        "wishlist_claims",
        "saved_searches",
        "fill_sessions",
        "fill_entries",
        "reader_guardians",
        "trip_items",
        "series_tags",
        "item_contents",
    }
)

#: table -> repo-relative path -> {statement substring: reads it excuses}.
#: Same shape and span rule as ALLOWLIST above (G88, G105).
TENANT_READ_ALLOWLIST: dict[str, dict[str, dict[str, int]]] = {
    "share_links": {
        "app/routers/share.py": {
            # _link — the token lookup, which also refuses an expired link.
            # It runs before any household exists: an anonymous visitor has
            # none until the link names it.
            # [class 4: an instance-wide number or lookup]
            "SELECT * FROM share_links WHERE token = ?": 1,
        },
        "app/features.py": {
            # _probe_share_links — the count behind the instance-wide Sharing
            # toggle's "turning this off hides N links" note. It counts only
            # links that have not expired.
            # [class 4: an instance-wide number or lookup]
            "SELECT COUNT(*) FROM share_links": 1,
        },
    },
    "checkouts": {
        "app/database.py": {
            # get_db — the checkouts_live view definition itself.
            # [class 3: seam definition, boot or migration step over every household]
            "SELECT c.* FROM checkouts c JOIN items i": 1,
        },
    },
    "borrowings": {
        "app/database.py": {
            # get_db — the borrowings_live view definition itself.
            # [class 3: seam definition, boot or migration step over every household]
            "SELECT b.* FROM borrowings b JOIN items i": 1,
        },
    },
    "user_reads": {
        "app/database.py": {
            # get_db — the user_reads_live view definition itself.
            # [class 3: seam definition, boot or migration step over every household]
            "SELECT r.* FROM user_reads r JOIN items i": 1,
            # Migration 119 (_retire_reading_log_step): the backfill's "no
            # copied read yet" check and the latest copied read the summary's
            # dates go to, for every user and item; trashed items included.
            # [class 3: seam definition, boot or migration step over every household]
            "SELECT 1 FROM user_reads c WHERE c.user_id = s.user_id": 1,
            # [class 3: seam definition, boot or migration step over every household]
            "(SELECT l.id FROM user_reads l WHERE l.user_id = s.user_id": 1,
        },
        "app/services/reading.py": {
            # _open_reads — reconcile's "is there an open read" check, which
            # predicts idx_user_reads_open (one open read per user and item)
            # before an INSERT. Physical because the index is: a trashed
            # item's open read still holds the slot, and the funnel writes
            # trashed items' summaries too (G107). Keys on an explicit user
            # and item from the funnel's household-scoped snapshot.
            # [class 2: predicts a per-item UNIQUE; names no other household's row]
            "SELECT id, started_at FROM user_reads "
            "WHERE user_id = ? AND item_id = ? AND outcome IS NULL ORDER BY id": 1,
            # _latest_read and _latest_closed_read — the read a summary
            # projects to. Not the UNIQUE-prediction class: they exist to
            # find the reads of a trashed item the funnel just wrote (the
            # view hides them), and for fit_to_summary the reads of an
            # explicit user who may not be the scope user (a merge, the boot
            # merge). Keyed on an explicit user and item.
            # [class 1: this household's row the view hides]
            "SELECT id, started_at, ended_at, outcome FROM user_reads "
            "WHERE user_id = ? AND item_id = ? ORDER BY": 1,
            # [class 1: this household's row the view hides]
            "SELECT id, started_at, ended_at, outcome FROM user_reads "
            "WHERE user_id = ? AND item_id = ? AND outcome IS NOT NULL": 1,
            # reparent — the merge's user enumeration and its open-read
            # collision check. The merged-away item may be trashed (the view
            # hides its reads, which must still move) and the merge may run
            # as another member or, at boot, as nobody (codex-R2), so users
            # come from physical rows on both items, never from the scope.
            # Both items are the caller's, from its household-scoped merge.
            # [class 1: this household's row the view hides]
            "UNION SELECT user_id FROM user_reads WHERE item_id = ?": 1,
            # reparent — the pairs of one user's open reads on both items:
            # the other item's open read must go (idx_user_reads_open allows
            # one) after its journal entries move to the keeper's. Physical
            # for the same reasons as the enumeration above.
            # [class 2: predicts a per-item UNIQUE; names no other household's row]
            "SELECT o.id AS other_read, k.id AS keep_read FROM user_reads o "
            "JOIN user_reads k ON k.user_id = o.user_id": 2,
            # _read_holding — predicts idx_user_reads_hardcover (one read per
            # Hardcover read id per user) before merge_remote_reads or
            # link_hardcover_read stores an id. Physical because the index
            # is: a trashed item's read still holds the id, and the index
            # spans every household the reader belongs to. Answers only
            # "held or not" (and, for the merge, "on this item or not");
            # nothing about the holder is shown.
            # [class 2: predicts a per-user UNIQUE; names no other household's row]
            "SELECT id, item_id, started_at, ended_at, outcome FROM user_reads "
            "WHERE user_id = ? AND hardcover_read_id = ?": 1,
            # finish_held — predicts idx_user_reads_abs_finish (one read per
            # Audiobookshelf finish per user) before record_finish stores an
            # identity. Physical because the index is: a trashed item's read
            # still holds it, and the index spans every household the reader
            # belongs to. Answers only "held or not".
            # [class 2: predicts a per-user UNIQUE; names no other household's row]
            "SELECT 1 FROM user_reads WHERE user_id = ? AND abs_finish_id = ?": 1,
            # session_held — predicts idx_user_reads_session (one read per
            # submission per user) before record_finish stores a key. Physical
            # because the index is: a trashed item's read still holds it, and
            # the index spans every household the reader belongs to. Answers
            # only "held or not".
            # [class 2: predicts a per-user UNIQUE; names no other household's row]
            "SELECT 1 FROM user_reads WHERE user_id = ? AND session_key = ?": 1,
            # _unlinked_reads — the reads of one item a remote read may adopt
            # in merge_remote_reads. Keyed on an explicit user and item, like
            # _latest_read: the pull names the reader, who may not be the
            # scope user. Not the UNIQUE-prediction class.
            # [class 1: this household's row the view hides]
            "SELECT id, started_at, ended_at, outcome FROM user_reads "
            "WHERE user_id = ? AND item_id = ? AND hardcover_read_id IS NULL": 1,
            # summary_read_link — the link id of the read _summary_read has
            # just found on the physical table, for the same explicit user.
            # [class 1: this household's row the view hides]
            "SELECT hardcover_read_id, shared FROM user_reads WHERE id = ? AND user_id = ?": 1,
        },
        "app/services/archive_export.py": {
            # _fetch_reads — the portable archive carries Trash, so a trashed
            # item's reads are exported with it. Physical, joined to the
            # scope household's items, only the exporting user's reads
            # (Households 2b, D10; codex-R13).
            # [class 1: this household's row the view hides]
            # [visibility: sees-all, gated]
            "FROM user_reads r JOIN items i ON i.id = r.item_id "
            "WHERE i.household_id = (SELECT household_id FROM temp._scope) "
            "AND r.user_id = {household.SCOPE_USER_SQL}": 1,
        },
    },
    "reading_entries": {
        "app/database.py": {
            # get_db — the reading_entries_live view definition itself, which
            # inherits its scope by joining user_reads_live.
            # [class 3: seam definition, boot or migration step over every household]
            "SELECT e.* FROM reading_entries e JOIN user_reads_live r": 1,
        },
        "app/services/journal.py": {
            # has_entries — whether an open read a machine path would delete
            # has entries, so reading._drop_open_read keeps it (plan R4). Not
            # the UNIQUE-prediction class: it exists to see the entries the
            # view hides, because the merge runs as another member or, at
            # boot, as nobody, and the item may be trashed. Keyed on a read
            # id the caller found on its own household-scoped item.
            # [class 1: this household's row the view hides]
            "SELECT 1 FROM reading_entries WHERE read_id = ? LIMIT 1": 1,
            # entries_for_reads — the portable archive carries Trash, so a
            # trashed item's reads export with their entries, which the view
            # hides (plan R7). Keyed on the read ids archive_export._fetch_reads
            # found: the exporting user's reads on the scope household's items,
            # so no other member's entry is read.
            # [class 1: this household's row the view hides]
            # [visibility: sees-all, gated]
            "FROM reading_entries WHERE read_id IN (SELECT value FROM json_each(?))": 1,
        },
    },
    "user_up_next": {
        "app/database.py": {
            # get_db — the user_up_next_live view definition itself.
            # [class 3: seam definition, boot or migration step over every household]
            "SELECT u.* FROM user_up_next u JOIN items i": 1,
        },
        "app/services/up_next.py": {
            # add — the end of the queue. `position` is unique per user across
            # all their libraries, so a row the view hides (a trashed or
            # private item, another library's) still owns its position, and
            # the next one must be above it (G107). The scope user's own rows
            # only, and the answer is a bare number.
            # [class 4: an instance-wide number or lookup]
            "SELECT COALESCE(MAX(position), 0) FROM user_up_next WHERE user_id = ?": 1,
            # move — "to top", the same rule at the other end of the queue.
            # [class 4: an instance-wide number or lookup]
            "SELECT MIN(position) FROM user_up_next WHERE user_id = ?": 1,
            # reparent — the earlier of one reader's two positions. Every
            # reader's rows on both items, never the scope user's alone: the
            # merge may run as another member or, at boot, as nobody, and the
            # merged-away item may be trashed, so the view would hide rows
            # that must move. Both items are the caller's, from its
            # household-scoped merge.
            # [class 1: this household's row the view hides]
            "SELECT MIN(p.position) FROM user_up_next p": 1,
        },
    },
    "wishlist_claims": {
        "app/database.py": {
            # get_db — the wishlist_claims_live view definition itself, whose
            # predicate is the claim-secrecy rule (only a flagged viewer of
            # the library reads its claims).
            # [class 3: seam definition, boot or migration step over every household]
            "SELECT c.* FROM wishlist_claims c": 1,
        },
        "app/services/gifts.py": {
            # _claim_holder — claim's uniqueness prediction for
            # UNIQUE (item_id). Physical because the constraint is (G107):
            # the view filters on the reader's household and flag, the
            # constraint on nothing, so a slot the view hid would read empty
            # and the INSERT would collide. claim reads it only after
            # items_live showed the item in this library, and answers only
            # "held or not".
            # [class 2: predicts a per-item UNIQUE; names no other household's row]
            "SELECT claimed_by FROM wishlist_claims WHERE item_id = ?": 1,
        },
    },
    "saved_searches": {
        "app/database.py": {
            # get_db — the saved_searches_live view definition itself.
            # [class 3: seam definition, boot or migration step over every household]
            "SELECT s.* FROM saved_searches s": 1,
        },
    },
    # `authors` rows are global: the view shows one only where this
    # household's items use it, so a row its creator has not linked yet is
    # invisible through it. (`periodical_publications` became a direct table
    # in Households 1b.)
    "authors": {
        "app/database.py": {
            # get_db — the authors_live view definition itself.
            # [class 3: seam definition, boot or migration step over every household]
            "SELECT a.* FROM authors a WHERE EXISTS (": 1,
        },
        "app/services/author_index.py": {
            # _upsert_author — get-or-create by name_key, right after an
            # INSERT ... DO NOTHING that may have created an author nothing
            # links to yet. The view would not show that row, and the caller
            # would get None for an id it must link.
            # [class 2: predicts a global UNIQUE; names no other household's row]
            "SELECT id FROM authors WHERE name_key = ?": 1,
            # _ORPHANS — the sweep of authors no item of any household links;
            # also the boot step's, every household.
            # [class 3: seam definition, boot or migration step over every household]
            "FROM authors WHERE NOT EXISTS ": 1,
            # rebuild_all — the boot step's log line, every household.
            # [class 3: seam definition, boot or migration step over every household]
            "SELECT COUNT(*) FROM authors": 1,
        },
    },
}

#: repo-relative path -> {statement substring: writes it excuses}. A write to
#: a direct table that carries no household predicate, each with its reason.
WRITE_ALLOWLIST: dict[str, dict[str, int]] = {
    "app/database.py": {
        # Migration 87 (Households 1b): backfills every publication's household
        # from its issues' items, across every household on purpose.
        # [class 3: seam definition, boot or migration step over every household]
        "UPDATE periodical_publications SET household_id = COALESCE(": 1,
        # Migrations 20, 21 and 23 (append-only, never edited): they ran
        # before households existed and cover every row on purpose.
        # Migration 29's `UPDATE locations` — migration, covers every row on purpose.
        "UPDATE locations SET label = name WHERE label IS NULL": 1,
        "UPDATE items SET upc = '0' || upc WHERE upc IS NOT NULL AND length(upc) = 12": 1,
        "UPDATE items SET upc = isbn, isbn = NULL, isbn10 = NULL WHERE upc IS NULL": 1,
        "UPDATE items SET language = CASE WHEN substr(isbn, 1, 5) = '97910' THEN 'fr'": 1,
        # Migration 145 — a stored publication date becomes its year, in every
        # household and in Trash on purpose.
        # [class 3: seam definition, boot or migration step over every household]
        "UPDATE items SET publish_year = CAST(substr(": 1,
    },
    "app/routers/platforms.py": {
        # delete_platform — game platforms are instance-wide until 14, so
        # clearing a deleted platform's slug from every item is too.
        "UPDATE items SET platform = NULL WHERE platform = ?": 1,
    },
    "app/services/db_restore.py": {
        # _migrate — a restored backup shares nobody's finished items, in any
        # library: an old one must not undo a person's opting out.
        # [class 3: seam definition, boot or migration step over every household]
        "UPDATE household_members SET share_finished = 0": 1,
    },
}

# `REPLACE INTO` is SQLite's synonym for `INSERT OR REPLACE INTO`, and
# `UPDATE OR <conflict>` (IGNORE, REPLACE, ...) is still an update (diff
# review M3).
_INSERT = re.compile(
    r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?|REPLACE\s+)INTO\s+(\w+)\s*(\([^)]*\))?", re.I
)
_UPDATE = re.compile(r"\bUPDATE\s+(?:OR\s+\w+\s+)?(\w+)\s+SET\b", re.I)
_WHERE = re.compile(r"\bWHERE\b", re.I)
_UPSERT_SCOPED = re.compile(
    r"\bDO\s+UPDATE\b.*\bWHERE\b.*\bhousehold_id\s*=\s*excluded\.household_id\b", re.I | re.S
)
_DELETE = re.compile(r"\bDELETE\s+FROM\s+(\w+)\b", re.I)
_SCOPE_MENTION = re.compile(r"household_id|SCOPE_SQL|temp\._scope", re.I)

INSERT_VIOLATION_MSG = (
    "{path}:{line}: INSERT INTO {table} without household_id — name the column "
    "and bind household.scope_id(db) (Households 1a, decision 4)"
)
UPSERT_VIOLATION_MSG = (
    "{path}:{line}: upsert on {table} without `WHERE {table}.household_id = "
    "excluded.household_id` on its DO UPDATE — another household's row would "
    "be overwritten (decision 4)"
)
WRITE_VIOLATION_MSG = (
    "{path}:{line}: {verb} on {table} without the household predicate — add "
    "`AND household_id = (SELECT household_id FROM temp._scope)` (decision 4)"
)

#: The per-user reading columns (decision D20). The script cannot import
#: the app, so this is a literal; tests/test_items_live_lint.py asserts it
#: equals `household.PERSONAL_ITEM_COLUMNS`.
PERSONAL_ITEM_COLUMNS = (
    "reading_status", "date_started", "date_finished", "hardcover_user_book_id",
    "rating",
)
_PERSONAL_NAME = re.compile(r"\b(?:%s)\b" % "|".join(PERSONAL_ITEM_COLUMNS), re.I)
PERSONAL_VIOLATION_MSG = (
    "{path}:{line}: {verb} items writes a per-user reading column — those "
    "values live in user_item_state; write them through "
    "item_write.update_item_fields / insert_item (Households personal state, D20)"
)


def _normalise_file(path: Path) -> tuple[str, list[tuple[int, int]]]:
    """Return (joined_buffer, offsets) for one file.

    Comment-only lines are dropped first (G53). Each string literal's
    prefix is stripped together with its opening quote (see
    `_STRING_PREFIX_QUOTE`), then any remaining `"` characters are stripped,
    whitespace is collapsed to single spaces, and the surviving lines are
    joined with a single separating space — so a statement split across
    adjacent string literals or an f-string fragment that opens on `FROM`
    reads as one piece of text. `offsets` maps each surviving line's start
    position in the joined buffer to its 1-based source line number.
    """
    lines = path.read_text().splitlines()
    buf_parts: list[str] = []
    offsets: list[tuple[int, int]] = []
    pos = 0
    for i, raw_line in enumerate(lines, 1):
        if raw_line.lstrip().startswith("#"):
            continue
        unprefixed = _STRING_PREFIX_QUOTE.sub("", raw_line)
        collapsed = re.sub(r"\s+", " ", unprefixed.replace('"', "")).strip()
        if not collapsed:
            continue
        offsets.append((pos, i))
        buf_parts.append(collapsed)
        pos += len(collapsed) + 1  # +1 for the joining space
    return " ".join(buf_parts), offsets


def _line_for(offsets: list[tuple[int, int]], offset: int) -> int:
    line_no = offsets[0][1] if offsets else 1
    for start, ln in offsets:
        if start > offset:
            break
        line_no = ln
    return line_no


def _spanning(buf: str, sub: str, match: re.Match) -> bool:
    """True when some occurrence of `sub` in `buf` CONTAINS the whole match.

    This is the suppression rule, and it is deliberately not a proximity
    test. An earlier revision checked whether an allowlisted substring
    appeared anywhere in a ±200/300-character window around the match, which
    excused any new direct read that happened to land beside an allowlisted
    statement — two reads in the same short function, or a literal a few
    lines from the view's own CREATE, went unreported. Requiring the entry
    to span the match ties each exemption to the one statement it names.
    """
    idx = buf.find(sub)
    while idx != -1:
        if idx <= match.start() and match.end() <= idx + len(sub):
            return True
        idx = buf.find(sub, idx + 1)
    return False


def _find_violations(
    root: Path, pattern: re.Pattern, allowlist: dict[str, dict[str, int]], message: str
) -> list[str]:
    """Shared scan behind both find_violations() and find_copy_violations().

    One `_spanning` call, one normaliser (`_normalise_file`) — both
    relations scan the same normalised text and suppress the same way, they
    differ only in which pattern and which allowlist they carry (G88).
    """
    violations = []
    for path in sorted((root / "app").rglob("*.py")):
        rel = str(path.relative_to(root))
        buf, offsets = _normalise_file(path)
        allowed = allowlist.get(rel, {})
        for match in pattern.finditer(buf):
            if any(_spanning(buf, sub, match) for sub in allowed):
                continue
            line = _line_for(offsets, match.start())
            violations.append(message.format(path=rel, line=line))
    return violations


def find_violations(root: Path = ROOT) -> list[str]:
    return _find_violations(root, _ITEMS_READ, ALLOWLIST, VIOLATION_MSG)


def find_copy_violations(root: Path = ROOT) -> list[str]:
    """The item_copies twin of find_violations(). Deliberately not folded
    into it. Gates main() from this task onward — see the module docstring
    and main() below."""
    return _find_violations(root, _COPIES_READ, COPIES_ALLOWLIST, COPIES_VIOLATION_MSG)


def _allowlist_mismatches(
    root: Path, pattern: re.Pattern, allowlist: dict[str, dict[str, int]]
) -> list[str]:
    """Shared scan behind both allowlist_mismatches() and
    copy_allowlist_mismatches().

    Every allowlist entry must span exactly the number of reads declared
    beside it. A count of 0 is the stale case — an entry the code no longer
    produces, sitting there silently over-permissive (mirrors
    test_raw_update_allowlist_has_no_stale_entries in
    tests/test_item_write.py). A count ABOVE the declared one is the
    ride-along case: a new direct read written inside text an existing entry
    already covers, which would otherwise be exempted without anyone
    deciding it should be. Both are mismatches and both must fail.
    """
    buf_by_path: dict[str, str] = {}
    for path in sorted((root / "app").rglob("*.py")):
        rel = str(path.relative_to(root))
        buf_by_path[rel] = _normalise_file(path)[0]

    mismatches = []
    for rel, expected in allowlist.items():
        buf = buf_by_path.get(rel, "")
        matches = list(pattern.finditer(buf))
        for sub, want in expected.items():
            got = sum(1 for m in matches if _spanning(buf, sub, m))
            if got != want:
                mismatches.append(
                    f"{rel}: {sub!r} spans {got} read(s), expected {want}"
                )
    return mismatches


def allowlist_mismatches(root: Path = ROOT) -> list[str]:
    return _allowlist_mismatches(root, _ITEMS_READ, ALLOWLIST)


def copy_allowlist_mismatches(root: Path = ROOT) -> list[str]:
    """The item_copies twin of allowlist_mismatches(). Gates main() from
    this task onward, same as find_copy_violations() above — the copies
    allowlist must stay accurate and the copies census must stay at 0."""
    return _allowlist_mismatches(root, _COPIES_READ, COPIES_ALLOWLIST)



def _tenant_pattern(table: str) -> re.Pattern:
    return re.compile(rf"(?<!DELETE )\b(FROM|JOIN)\s+{table}\b", re.I)


def _tenant_message(table: str) -> str:
    return (
        "{path}:{line}: reads the " + table + " table directly — read through "
        + TENANT_VIEWS[table]
        + " (writes and the allowlisted lookups in scripts/check_items_live.py "
        "stay on the table; see G53 for prose that trips this)"
    )


def find_tenant_violations(root: Path = ROOT) -> list[str]:
    """Rule 1 for every table in TENANT_VIEWS."""
    out: list[str] = []
    for table in sorted(TENANT_VIEWS):
        out += _find_violations(
            root, _tenant_pattern(table), TENANT_READ_ALLOWLIST.get(table, {}),
            _tenant_message(table),
        )
    return out


def tenant_allowlist_mismatches(root: Path = ROOT) -> list[str]:
    out: list[str] = []
    for table in sorted(TENANT_VIEWS):
        out += _allowlist_mismatches(
            root, _tenant_pattern(table), TENANT_READ_ALLOWLIST.get(table, {})
        )
    return out


def _render(node) -> str | None:
    """The text of a string expression, or None when it is not one.

    Adjacent literals are already one Constant. An f-string's expression
    parts and a `+` operand that is not a literal render as their source, so
    `"... = " + household.SCOPE_SQL` still mentions the scope.
    """
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            return node.value
        if isinstance(node.value, bytes):
            return node.value.decode("utf-8", "replace")
        return None
    if isinstance(node, ast.JoinedStr):
        parts = []
        for v in node.values:
            if isinstance(v, ast.Constant):
                parts.append(str(v.value))
            else:
                parts.append("{" + ast.unparse(v.value) + "}")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _render(node.left), _render(node.right)
        if left is None and right is None:
            return None
        return (left if left is not None else ast.unparse(node.left)) + (
            right if right is not None else ast.unparse(node.right)
        )
    return None


def _statements(path: Path) -> list[tuple[int, str]]:
    """(line, text) for every maximal string expression that is not a docstring."""
    tree = ast.parse(path.read_text())
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    seen: set[int] = set()
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if id(node) in seen or id(node) in docstrings:
            continue
        text = _render(node)
        if text is None:
            continue
        for child in ast.walk(node):
            seen.add(id(child))
        out.append((node.lineno, " ".join(text.split())))
    return out


def _write_findings(root: Path) -> list[tuple[str, int, str, str]]:
    """(path, line, statement, message) for each rule 2 / rule 3 violation."""
    found = []
    for path in sorted((root / "app").rglob("*.py")):
        rel = str(path.relative_to(root))
        for line, text in _statements(path):
            for m in _INSERT.finditer(text):
                table = m.group(1).lower()
                if table not in DIRECT_TABLES or table == "items":
                    continue
                # The exact column, not a substring of another name.
                cols = {c.strip().lower() for c in (m.group(2) or "").strip("()").split(",")}
                if "household_id" not in cols:
                    found.append((rel, line, text, INSERT_VIOLATION_MSG.format(
                        path=rel, line=line, table=table)))
                elif re.search(r"\bDO\s+UPDATE\b", text, re.I) and \
                        not _UPSERT_SCOPED.search(text):
                    found.append((rel, line, text, UPSERT_VIOLATION_MSG.format(
                        path=rel, line=line, table=table)))
            for verb, pattern in (("UPDATE", _UPDATE), ("DELETE", _DELETE)):
                for m in pattern.finditer(text):
                    table = m.group(1).lower()
                    if table not in DIRECT_TABLES:
                        continue
                    # The predicate must sit in the statement's WHERE clause:
                    # a `SET household_id = ...` constrains nothing (M3/DR6).
                    where = _WHERE.search(text, m.end())
                    if where and _SCOPE_MENTION.search(text[where.end():]):
                        continue
                    found.append((rel, line, text, WRITE_VIOLATION_MSG.format(
                        path=rel, line=line, verb=verb, table=table)))
    return found


def _top_level_end(text: str, start: int) -> int:
    """Where a SET clause that opens at `start` ends.

    The first `WHERE` or `;` at paren depth 0, outside a quoted literal, or
    the end of the text. A subquery's own WHERE (`SET a = (SELECT ... WHERE
    ...)`) sits at depth 1 and so does not end the clause.
    """
    depth, i, n = 0, start, len(text)
    while i < n:
        ch = text[i]
        if ch in "'\"`":
            close = text.find(ch, i + 1)
            i = n if close < 0 else close + 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(depth - 1, 0)
        elif depth == 0:
            if ch == ";":
                return i
            if ch in "wW" and _WHERE.match(text, i) and (i == 0 or not (
                    text[i - 1].isalnum() or text[i - 1] == "_")):
                return i
        i += 1
    return n


def _split_top_level(text: str, sep: str) -> list[str]:
    """`text` split on `sep` where it sits at paren depth 0."""
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(depth - 1, 0)
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def _sets_personal(clause: str) -> bool:
    """True when a SET clause assigns a personal column.

    Each depth-0 assignment's target is checked — a plain column or a
    `(a, b) = (...)` tuple — so a personal column only *read* inside a
    subquery on the right-hand side is not a write.
    """
    for assignment in _split_top_level(clause, ","):
        target = _split_top_level(assignment, "=")
        if len(target) > 1 and _PERSONAL_NAME.search(target[0]):
            return True
    return False


# The table may be schema-qualified (`main.items`) or quoted; the name is
# compared exactly, so `items_live`, `items_fts` and `item_copies` never match.
_P_TABLE = r"(?:[\w\"`\[\]]+\.)?[\"`\[]?(\w+)[\"`\]]?"
_P_INSERT = re.compile(
    r"\b(?:INSERT\s+(?:OR\s+\w+\s+)?|REPLACE\s+)INTO\s+" + _P_TABLE + r"\s*(\([^)]*\))?",
    re.I,
)
_P_UPDATE = re.compile(r"\bUPDATE\s+(?:OR\s+\w+\s+)?" + _P_TABLE + r"\s+SET\b", re.I)
_P_DO_UPDATE = re.compile(r"\bDO\s+UPDATE\s+SET\b", re.I)


def _personal_findings(root: Path) -> list[str]:
    """Personal-state rule (D20): no SQL writes a frozen reading column.

    It has no allowlist — nothing may write those columns, migrations
    included. Text-only: item_write builds its statement from a dict, which
    no text rule can see; that path is covered by the funnel's own assertion
    and tests, not by this lint.
    """
    out = []
    for path in sorted((root / "app").rglob("*.py")):
        rel = str(path.relative_to(root))
        for line, text in _statements(path):
            hit = None
            for m in _P_INSERT.finditer(text):
                if m.group(1).lower() != "items":
                    continue
                if _PERSONAL_NAME.search(m.group(2) or ""):
                    hit = "INSERT INTO"
                    break
                # The upsert's DO UPDATE SET arm writes the existing row.
                do = _P_DO_UPDATE.search(text, m.end())
                if do and _sets_personal(text[do.end(): _top_level_end(text, do.end())]):
                    hit = "INSERT INTO"
                    break
            if hit is None:
                for m in _P_UPDATE.finditer(text):
                    if m.group(1).lower() == "items" and _sets_personal(
                            text[m.end(): _top_level_end(text, m.end())]):
                        hit = "UPDATE"
                        break
            if hit:
                out.append(PERSONAL_VIOLATION_MSG.format(path=rel, line=line, verb=hit))
    return out


def find_write_violations(root: Path = ROOT) -> list[str]:
    """Rules 2 and 3, less the writes WRITE_ALLOWLIST excuses, plus every
    personal-column write — which no allowlist entry excuses.

    A statement that breaks both the household rule and the personal rule is
    reported once per rule: the two messages name different fixes.
    """
    out = []
    for rel, _line, text, message in _write_findings(root):
        allowed = WRITE_ALLOWLIST.get(rel, {})
        if any(sub in text for sub in allowed):
            continue
        out.append(message)
    return out + _personal_findings(root)


def write_allowlist_mismatches(root: Path = ROOT) -> list[str]:
    """Every WRITE_ALLOWLIST entry excuses exactly its declared count."""
    findings = _write_findings(root)
    out = []
    for rel, expected in WRITE_ALLOWLIST.items():
        texts = [t for r, _l, t, _m in findings if r == rel]
        for sub, want in expected.items():
            got = sum(1 for t in texts if sub in t)
            if got != want:
                out.append(f"{rel}: write {sub!r} excuses {got} statement(s), expected {want}")
    return out


def main() -> int:
    violations = find_violations()
    mismatches = allowlist_mismatches()
    copy_violations = find_copy_violations()
    copy_mismatches = copy_allowlist_mismatches()
    tenant_violations = find_tenant_violations()
    tenant_mismatches = tenant_allowlist_mismatches()
    write_violations = find_write_violations()
    write_mismatches = write_allowlist_mismatches()

    if violations:
        print(f"items_live lint: {len(violations)} violation(s)\n")
        for v in violations:
            print(f"  {v}")
    if mismatches:
        print(f"items_live lint: {len(mismatches)} allowlist mismatch(es)\n")
        for m in mismatches:
            print(f"  {m}")
    if copy_violations:
        print(
            f"copies_live lint: {len(copy_violations)} violation(s) — reads the "
            "item_copies table directly instead of copies_live (the "
            "constraint-mirror exemptions in COPIES_ALLOWLIST — the reads "
            "that stay physical to predict a UNIQUE violation, since a "
            "trashed copy still holds its copy_number and copy_barcode — "
            "are the only reads excused)\n"
        )
        for v in copy_violations:
            print(f"  {v}")
    if copy_mismatches:
        print(f"copies_live lint: {len(copy_mismatches)} allowlist mismatch(es)\n")
        for m in copy_mismatches:
            print(f"  {m}")

    for label, rows in (
        ("tenant-view lint", tenant_violations),
        ("tenant-view lint allowlist", tenant_mismatches),
        ("household write lint", write_violations),
        ("household write lint allowlist", write_mismatches),
    ):
        if rows:
            print(f"{label}: {len(rows)} finding(s)\n")
            for row in rows:
                print(f"  {row}")

    if (violations or mismatches or copy_violations or copy_mismatches
            or tenant_violations or tenant_mismatches
            or write_violations or write_mismatches):
        return 1
    print("items_live lint: every read goes through the view.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
