"""The cross-library read: one user's libraries, read one at a time.

A user may belong to several libraries (Households 2a). This module is the
one place that reads a library other than the active one. Two loops share
one body: `find` reads every library of the user's *except* the active one,
and `each_library` reads *every* one, the active library included, under the
same rules as the others. The rules hold for both:

- **The authority is `user["households"]` and nothing else.** That is the
  list `auth.resolve_memberships` built for this request, so a removed
  membership stops applying on the next request. Nothing here takes a
  library id: no query string, form field or cookie selects a library. A
  server admin reads nothing from a library they are not a member of.
- **One scoped connection per library, in id order.** Each connection is
  opened inside `household.household_scope`, `household.user_scope` and
  `household.public_scope()`, which *enclose* the `get_db()` (G174: the scope
  is fixed when the connection opens). Every read goes through the library's
  scoped `*_live` views, so the trash, household and visibility rules apply
  with no predicate of this module's own.
- **A private item never crosses.** `public_scope()` writes
  `sees_private = 0` on each connection, whatever the user's role in that
  library (owner, member or viewer). That holds in `each_library` for the
  active library too: an owner reading their own library through this module
  does not see its private items.
- **Token and share requests read nothing.** When `current_public` is already
  set on entry, both loops return `[]` and never call `fn`.
- **Nothing is written.** No row, no log line and no module-level cache
  records what another library holds (G13, G3).

The caller's `fn` decides which columns leave the connection; it selects only
the fields the cross-library surfaces show.

- **Minimal fields.** `search` returns title, authors and media type per row,
  and the library's id and name per group. `owned_codes` returns the ISBNs and
  barcodes of owned rows, reduced to match codes, plus the library's name:
  no title, author or item id. No item id, cover, location, loan state, price,
  tag, note or personal column is ever selected, so none can reach a template.
- **Owned rows only.** `search`, `owners` and `owned_codes` all require `owned = 1`:
  another library's wishlist is not shown and does not count as "also in".
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Callable

from app import household
from app.browse_filters import item_search
from app.database import get_db
from app.services import isbn as isbn_svc
from app.services import isbn_holder
from app.services import periodicals
from app.services import upc as upc_svc
from app.services import word_search

logger = logging.getLogger(__name__)

#: Rows shown per other library before "and N more".
GROUP_CAP = 5


def other_libraries(user: dict | None) -> list[dict]:
    """Every library in `user["households"]` except the active one, in id order.

    The entries are the membership dicts `auth.resolve_memberships` built
    (`id`, `name`, `role`). A falsy user, or one with no memberships, gives `[]`.
    """
    if not user:
        return []
    active = user.get("household_id")
    libs = [h for h in (user.get("households") or []) if h["id"] != active]
    return sorted(libs, key=lambda h: h["id"])


def find(
    user: dict | None, fn: Callable[[sqlite3.Connection], list]
) -> list[tuple[dict, list]]:
    """Run `fn` once per other library; return `(library, rows)` pairs.

    Each call gets its own connection, opened inside that library's household
    scope, the user's scope and `public_scope()`. A library whose `fn` returns
    nothing is left out. Returns `[]` without calling `fn` when there is no
    user or when the request already serves the public (a token or share
    request).
    """
    if not user or household.current_public.get():
        return []
    return _read(user, other_libraries(user), fn)


def each_library(
    user: dict | None, fn: Callable[[sqlite3.Connection], list]
) -> list[tuple[dict, list]]:
    """Run `fn` once per library the user belongs to, the active one included.

    The same contract as `find`, over every entry of `user["households"]` in
    id order instead of the others only. Each connection is opened inside the
    library's household scope, the user's scope and `public_scope()`, so
    `sees_private` is 0 in every library, the user's own included. A library
    whose `fn` returns nothing is left out. Returns `[]` without calling `fn`
    when there is no user or when the request already serves the public.
    """
    if not user or household.current_public.get():
        return []
    libs = sorted(user.get("households") or [], key=lambda h: h["id"])
    return _read(user, libs, fn)


def _read(user: dict, libs: list[dict], fn) -> list[tuple[dict, list]]:
    """The loop `find` and `each_library` share: one scoped connection per library."""
    found = []
    for lib in libs:
        with household.household_scope(lib["id"]), household.user_scope(user["id"]), \
                household.public_scope(), get_db() as db:
            rows = fn(db)
        if rows:
            found.append((lib, rows))
    return found


def search(user: dict | None, q: str | None) -> list[dict]:
    """Owned items matching `q` in each other library, capped per library.

    The condition is Browse's own, `browse_filters.item_search`, on alias `i`, so
    the two cannot drift. Only the contents of an issue are left out: a row here
    has no field to say which article fits. The caller passes the already-capped
    `q` (`values["q"]`, cut to 200 characters by `browse_query`), never the raw
    query-string value. An empty or blank `q` returns `[]` and opens nothing.

    Returns one `{"id", "name", "rows", "more"}` group per library with hits;
    each row is exactly `{"title", "authors", "media_type"}`. Errors propagate.
    """
    # Strip only to test for blank: the condition gets `q` exactly as Browse's
    # own `q` filter does, so the two cannot disagree at a leading/trailing space.
    if not q or not q.strip():
        return []
    where, params = item_search(q)
    # Ranked, or the cap could leave out the best match. By title when there is
    # nothing to rank by.
    order, order_params = word_search.order(q) or ("i.title COLLATE NOCASE, i.id", [])

    def fn(db):
        # One statement: the window count and the rows share one snapshot, so a
        # trash committed between two reads cannot make `more` negative.
        rows = db.execute(
            "SELECT i.title, i.authors, i.media_type, COUNT(*) OVER () AS total "
            f"FROM items_live i WHERE {where} AND i.owned = 1 "
            f"ORDER BY {order} LIMIT ?",
            [*params, *order_params, GROUP_CAP],
        ).fetchall()
        if not rows:
            return []
        total = rows[0]["total"]
        return [
            {"title": r["title"], "authors": r["authors"], "media_type": r["media_type"]}
            for r in rows
        ], total

    groups = []
    for lib, result in find(user, _unwrap(fn)):
        rows, total = result
        groups.append(
            {"id": lib["id"], "name": lib["name"], "rows": rows, "more": total - len(rows)}
        )
    return groups


def browse_context(user: dict | None, query_params, q: str | None, page: int = 1) -> dict:
    """The three Browse template keys for the other-libraries section.

    `all_libraries` is on only when the parameter is exactly `"1"` and the
    user has another library; the parameter never carries a library id, so
    `all_libraries=3` is off and `library=3` is never read. The section is
    searched on page 1 with a non-blank `q` only. Pass the capped
    `values["q"]` (cut to 200 characters by `browse_query`), never the raw
    query-string value.
    """
    on = query_params.get("all_libraries") == "1" and bool(other_libraries(user))
    searched = on and page <= 1 and bool((q or "").strip())
    return {
        "all_libraries": on,
        "other_libraries_searched": searched,
        "other_libraries": search(user, q) if searched else [],
    }


def _unwrap(fn):
    """`find` keeps a library when `fn` returns something truthy; a `(rows, total)`
    pair is truthy only when `rows` is, so wrap an empty result back to `[]`."""

    def run(db):
        out = fn(db)
        return out if out and out[0] else []

    return run


def _owner_key(isbn, media_type, upc, barcode):
    """One lookup key as `(column, value, media type or None)`, or None."""
    if isbn:
        return "isbn", isbn, media_type
    if upc:
        return "upc", upc, None
    if barcode:
        # A periodical carrier never identifies an issue (`find_periodical_item`'s
        # rule), so a 977 code is no key even if one was filed by hand.
        if periodicals.parse_barcode(barcode):
            return None
        # Same derivation as `barcode_resolve.resolve` after its copy leg. A
        # copy barcode is never a key: a copy label does not cross libraries.
        if upc_svc.detect_barcode_type(barcode) == "upc":
            norm = upc_svc.normalize_upc(barcode)
            return ("upc", norm, None) if norm else None
        isbn13 = isbn_svc.to_isbn13(barcode)
        return ("isbn", isbn13, None) if isbn13 else None
    return None


def owners(
    user: dict | None,
    *,
    isbn: str | None = None,
    media_type: str | None = None,
    upc: str | None = None,
    barcode: str | None = None,
) -> list[str]:
    """Names of the other libraries that own the key, in library id order.

    Keys: `isbn` (with `media_type` when given), `upc`, or a raw scanned
    `barcode`. No usable key returns `[]` and opens no connection. An ISBN is
    found in whichever form each library stored it (`isbn_holder`).

    **Best-effort by contract.** This answers a question asked *after* the
    caller's own result is settled, so a failed read of another library must
    not turn that result into an error: `sqlite3.Error` is swallowed, one
    warning is logged (naming no library, title or barcode), and `[]` is
    returned. Any caller that annotates an already-settled result depends on
    this swallow: today that is `items_common._also_in`, which every scan
    card's "Also in" line goes through (G47). Other exceptions propagate.
    """
    key = _owner_key(isbn, media_type, upc, barcode)
    if key is None:
        return []
    column, value, only_type = key

    def fn(db):
        values = isbn_holder.stored_forms(db, value) if column == "isbn" else [value]
        cond, params = f"{column} IN ({', '.join('?' for _ in values)})", list(values)
        if only_type:
            cond += " AND media_type = ?"
            params.append(only_type)
        return db.execute(
            f"SELECT 1 FROM items_live WHERE {cond} AND owned = 1 LIMIT 1", params
        ).fetchall()

    try:
        return [lib["name"] for lib, _ in find(user, fn)]
    except sqlite3.Error:
        # Outside every scoped block `find` opened (G3).
        logger.warning("Cross-library owner lookup failed; showing no annotation")
        return []


def owned_codes(user: dict | None) -> list[dict]:
    """Every barcode form of each other library's owned, coded items.

    One `{"name", "codes"}` entry per other library, in library id order:
    `name` is the library's name and `codes` the sorted union of
    `isbn_svc.match_codes(isbn, isbn10)` and `upc_svc.match_codes(upc)` over its
    owned rows, the same expansion `store.store_data` uses for its own items. No
    title, author
    or item id leaves the connection. A library with no codes has no entry.
    No `media_type` filter, because `store_data` has none.

    **Best-effort by contract.** The Store Mode dataset (`store.store_data`)
    calls this after its own items are read, and a failed read of another
    library must not fail that dataset: a `sqlite3.Error` in one library's
    read drops that library only, and one at connection open drops them all.
    Either way exactly one warning is logged, after every scoped connection
    has closed (G3), naming no library, title or code. A failed library
    yields no entry, never a failed dataset (G47). Other exceptions propagate.
    """
    failed = False

    def fn(db):
        nonlocal failed
        try:
            rows = db.execute(
                "SELECT isbn, isbn10, upc FROM items_live "
                "WHERE (isbn IS NOT NULL OR isbn10 IS NOT NULL OR upc IS NOT NULL) "
                "AND owned = 1"
            ).fetchall()
        except sqlite3.Error:
            # No log here: this runs inside the library's scoped connection (G3).
            failed = True
            return []
        codes = set()
        for r in rows:
            codes.update(isbn_svc.match_codes(r["isbn"], r["isbn10"]))
            codes.update(upc_svc.match_codes(r["upc"]))
        return sorted(codes)

    try:
        found = find(user, fn)
    except sqlite3.Error:
        found = []
        failed = True
    if failed:
        # Outside every scoped block `find` opened (G3).
        logger.warning("Cross-library owned-code read failed; leaving it out of the dataset")
    return [{"name": lib["name"], "codes": codes} for lib, codes in found]
