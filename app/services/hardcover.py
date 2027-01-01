"""Hardcover.app GraphQL API client for book metadata and library sync."""

import asyncio
import json
import logging
import re
from datetime import date
from typing import NamedTuple

import httpx

from app import live_user
from urllib.parse import urlsplit

from app import config, i18n, numbers
from app.config import BOOK_MEDIA_TYPES
from app.i18n import N_
from app.row_ids import SQLITE_INT_MAX, SQLITE_INT_MIN
from app.services import authors as authors_svc
from app.services import item_write, outbound, provider_result, reading, sendable, title_match, user_settings
from app.services.provider_fields import first_text, number, objects, record, text, texts, whole
from app.services.isbn import canonical_isbn_pair, isbn13_to_isbn10, validate_isbn10
from app.services import rating as rating_svc
from app.services.item_write import fill_personal_if_unset, update_item_fields

logger = logging.getLogger(__name__)

API_URL = config.HARDCOVER_API_URL_DEFAULT

# Marks a keyword the caller did not pass: no field is sent. None is a real
# value (clear the rating), so it cannot be the default.
UNSENT = object()

# What Hardcover answers with when it will not accept the credential.
# Measured against the live API (GOTCHAS G64): a bad bearer token comes back
# as 401 Unauthorized. 403 is kept alongside it as a defensive fallback — the
# same shape googlebooks.py's _AUTH_STATUSES takes for its own measurement —
# in case Hardcover ever splits "bad token" from "token lacks scope".
_AUTH_STATUSES = (401, 403)


async def _rate_limit():
    # Paced on the endpoint's host, so the real host keeps its one-a-second
    # limit and a test stub on 127.0.0.1 is unpaced (config.py).
    await outbound.acquire(urlsplit(config.hardcover_api_url()).hostname or "api.hardcover.app")


async def _graphql_outcome(
    query: str,
    variables: dict | None = None,
    token: str | None = None,
    client: httpx.AsyncClient | None = None,
    *,
    failed: list[str] | None = None,
) -> provider_result.ProviderResult:
    """Execute a GraphQL query against Hardcover, classified as a `ProviderResult`.

    Every Hardcover query and mutation requires a bearer token — unlike Open
    Library/DNB (no auth at all) or Google Books (an anonymous request is a
    legitimate, if unkeyed, call) — so a missing token is `no_credential`
    rather than an anonymous request left to fail against the API.

    On a real 200, `found`'s payload is the GraphQL `data` object itself
    (which may still hold an empty result set — `lookup_by_isbn` is the layer
    that decides whether that counts as a hit): an object, or None when
    Hardcover sent null. GraphQL `errors` inside a 200 body is `no_match`, and
    so is a `data` that is neither, so no caller has to check it; a dead socket or any other exception is
    `transport_failed`.

    `failed`, a list the caller hands in, gets "hardcover" for those GraphQL
    `errors` only: the outcome cannot tell them from an answer without a book.
    """
    if not token:
        return provider_result.no_credential("hardcover")
    if sendable.problem(token):
        return provider_result.rejected("hardcover", status=None)

    await _rate_limit()
    headers = {"Content-Type": "application/json"}
    # Handle tokens pasted with or without the "Bearer " prefix
    if token.lower().startswith("bearer "):
        headers["Authorization"] = token
    else:
        headers["Authorization"] = f"Bearer {token}"

    payload = {"query": query}
    if variables:
        payload["variables"] = variables

    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=30)
    try:
        resp = await client.post(config.hardcover_api_url(), json=payload, headers=headers)
        classified = provider_result.classify_response(
            "hardcover", resp, auth_statuses=_AUTH_STATUSES
        )
        if classified is not None:
            logger.debug("Hardcover API returned HTTP %d", resp.status_code)
            return classified
        body = resp.json()
        if body.get("errors"):
            logger.debug("Hardcover GraphQL errors: %s", body["errors"])
            if failed is not None:
                failed.append("hardcover")
            return provider_result.no_match("hardcover", status=resp.status_code)
        data = body.get("data")
        if data is not None and not isinstance(data, dict):
            logger.debug("Hardcover answered with data that is not an object")
            return provider_result.no_match("hardcover", status=resp.status_code)
        return provider_result.found("hardcover", data, status=resp.status_code)
    except Exception as e:
        # The type only: an exception's text or traceback can carry the
        # Authorization header (httpcore's "Illegal header value b'Bearer …'"
        # for a token pasted across two lines), and logs never hold a
        # credential (G76; diff review M4).
        logger.warning("Hardcover API request failed: %s", type(e).__name__)
        return provider_result.transport_failed("hardcover")
    finally:
        if own_client:
            await client.aclose()


async def _graphql(
    query: str,
    variables: dict | None = None,
    token: str | None = None,
    client: httpx.AsyncClient | None = None,
    *,
    failed: list[str] | None = None,
) -> dict | None:
    """Execute a GraphQL query against Hardcover. Returns data dict or None on error.

    `failed`, a list the caller hands in, gets "hardcover" when it did not answer
    (`provider_result.unanswered`, or GraphQL `errors`).
    """
    # Only when asked for: many tests stand in for it with the four arguments (G61).
    note = {} if failed is None else {"failed": failed}
    outcome = await _graphql_outcome(query, variables, token, client, **note)
    if failed is not None and provider_result.unanswered(outcome):
        failed.append(outcome.provider)
    return outcome.payload


async def test_connection(token: str) -> dict:
    """Test a Hardcover API token. Returns {ok, username} or {ok, message}."""
    if why := sendable.problem(token):
        return {"ok": False, "message": why}
    data = await _graphql("query { me { id username } }", token=token)
    if data and data.get("me"):
        me = data["me"]
        # Hasura may return `me` as a list
        if isinstance(me, list):
            if not me:
                return {"ok": False, "message": i18n.gettext("No user found for this token")}
            me = me[0]
        return {"ok": True, "username": me["username"], "user_id": me["id"]}
    return {"ok": False, "message": i18n.gettext("Invalid token or connection failed")}


# --- Reading one book's answer ---
#
# A title is required; any other field of the wrong type is left out, and a
# list entry of the wrong type is skipped (`provider_fields`).


# Hardcover lists everybody who worked on a book, each with a role. These did not
# write it. An Illustrator stays: on a comic or a picture book it is a creator.
_NOT_AUTHORS = frozenset({
    "translator", "narrator", "reader", "editor", "foreword", "afterword", "introduction", "cover artist",
})


def _author_names(book: dict) -> str | None:
    """The stored author string from `contributions { contribution author { name } }`.

    A row without a role, or with one not listed above, is an author. When nobody
    is left (an anthology that names only its editor), every name stays.
    """
    rows = objects(book.get("contributions"))
    wrote = [c for c in rows if (text(c.get("contribution")) or "").strip().lower() not in _NOT_AUTHORS]
    return next(filter(None, (
        authors_svc.join_names(text(record(c.get("author")).get("name")) for c in some)
        for some in (wrote, rows)
    )), None)


def _first_series(book: dict) -> tuple[str | None, int | float | None]:
    """The name and position of a book's first `book_series` row."""
    rows = objects(book.get("book_series"))
    if not rows:
        return None, None
    return text(record(rows[0].get("series")).get("name")), number(rows[0].get("position"))


def _cached_image(book: dict) -> str | None:
    """`cached_image` is an object with a `url`, or the address itself."""
    image = book.get("cached_image")
    return text(image.get("url") if isinstance(image, dict) else image)


def _usable_editions(value) -> list[dict]:
    """The editions that carry an id: one without it cannot be stored or chosen."""
    return [e for e in objects(value) if whole(e.get("id")) is not None]


def _edition_year(edition: dict, book: dict) -> int | None:
    """The year the edition came out. `release_year` is that of the book's first
    edition, so it stands in only where the edition has no date."""
    m = re.search(r"(\d{4})", text(edition.get("release_date")) or "")
    return int(m.group(1)) if m else whole(book.get("release_year"))


async def lookup_by_isbn(
    isbn: str, client: httpx.AsyncClient, token: str | None = None,
) -> provider_result.ProviderResult:
    """Look up a book by ISBN via Hardcover editions table.

    Returns a `ProviderResult` (`provider="hardcover"`): `found` with today's
    metadata dict; `no_credential` when no token was given; `no_match` when
    neither the ISBN-13 attempt nor the ISBN-10 retry turns up an edition
    with a titled book. A `rejected` / `rate_limited` / `transport_failed`
    outcome from the ISBN-13 attempt short-circuits before the ISBN-10
    retry — the same credential or the same dead connection cannot answer
    differently on a second try.
    """
    # Try ISBN-13 first, then ISBN-10
    query = """
    query ($isbn: String!) {
      editions(where: { isbn_13: { _eq: $isbn } }, limit: 1) {
        id
        isbn_13
        isbn_10
        pages
        release_date
        publisher { name }
        image { url }
        book {
          id
          title
          subtitle
          description
          cached_image
          release_year
          contributions { contribution author { name } }
          book_series { series { name } position }
        }
      }
    }
    """

    result = await _graphql_outcome(query, {"isbn": isbn}, token=token, client=client)
    if not result.found and result.outcome != "no_match":
        return result
    editions = _usable_editions(record(result.payload).get("editions"))
    if not editions:
        # Try as ISBN-10
        isbn10 = isbn13_to_isbn10(isbn) or isbn
        query_10 = query.replace("isbn_13", "isbn_10")
        result = await _graphql_outcome(query_10, {"isbn": isbn10}, token=token, client=client)
        if not result.found and result.outcome != "no_match":
            return result
        editions = _usable_editions(record(result.payload).get("editions"))
        if not editions:
            return provider_result.no_match("hardcover")

    edition = editions[0]
    book = record(edition.get("book"))
    title = text(book.get("title"))
    if not title:
        return provider_result.no_match("hardcover")

    series_name, series_position = _first_series(book)

    return provider_result.found("hardcover", {
        "title": title,
        "subtitle": text(book.get("subtitle")),
        "authors": _author_names(book),
        "publisher": text(record(edition.get("publisher")).get("name")),
        "publish_year": _edition_year(edition, book),
        "page_count": whole(edition.get("pages")),
        "description": text(book.get("description")),
        # Prefer the edition's image, fall back to the book's.
        "cover_url": text(record(edition.get("image")).get("url")) or _cached_image(book),
        "series_name": series_name,
        "series_position": series_position,
        "isbn10": text(edition.get("isbn_10")),
        "hardcover_book_id": whole(book.get("id")),
        "hardcover_edition_id": edition["id"],
    })


async def get_user_id(token: str) -> int | None:
    """Get the authenticated user's Hardcover ID."""
    data = await _graphql("query { me { id } }", token=token)
    if data and data.get("me"):
        me = data["me"]
        if isinstance(me, list):
            me = me[0] if me else None
        if me:
            return me["id"]
    return None


_ACCOUNT_KEY = "hardcover_account_id"


async def bind_account(token: str, user_id: int) -> int | None:
    """The Hardcover account (`me.id`) `token` answers for, bound to the reader.

    A stored `hardcover_user_book_id` is an id in one Hardcover account's
    library. `user_settings.hardcover_account_id` names that account. Every
    per-account path calls this before it reads a stored id (#285):

    - no binding yet → store `me.id`, keep the ids (every reader on upgrade);
    - the same account → write nothing;
    - a different account → clear every one of the reader's user-book ids,
      in every household, and store the new `me.id` — one transaction.

    Returns `None` when `me` cannot be read; the caller refuses the run.
    Raises `live_user.UserGone` for a deleted reader.

    The network call comes before any connection opens, and the log after
    the write commits (G3). It opens its own connection, so call it outside
    any `with get_db()` block of the caller's (G112). Never logs the token.
    """
    from app.database import get_db

    hc_id = await get_user_id(token)
    if hc_id is None:
        return None

    cleared = 0
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        live_user.require_live_user(db, user_id)
        # A plain key: no decrypt, so nothing logs under the lock.
        bound = user_settings.get(db, user_id, _ACCOUNT_KEY)
        if bound == str(hc_id):
            return hc_id
        if bound:
            cleared = item_write.clear_hardcover_user_book_ids(db, user_id)
        user_settings.put(db, user_id, _ACCOUNT_KEY, str(hc_id))

    if bound:
        logger.info(
            "Hardcover account changed for user %s (%s -> %s): cleared %d stored user-book ids",
            user_id, bound, hc_id, cleared,
        )
    return hc_id


def ids_still_bound(db, user_id: int, hc_id: int) -> bool:
    """Whether the reader's binding still names `hc_id`, on the caller's
    connection (it opens none).

    A run binds once, at its start; a second run under another account can
    rebind while it is still writing. A pull (the scheduled sync, the import)
    asks this under its write lock, before any write, and stops when the
    answer is no: what it fetched describes another account's library. A push
    asks under the write lock that would store its Hardcover id, and on a no
    drops only that id. Raises `live_user.UserGone` for a deleted reader
    rather than answering no.
    """
    live_user.require_live_user(db, user_id)
    return user_settings.get(db, user_id, _ACCOUNT_KEY) == str(hc_id)


async def get_user_books(
    token: str,
    user_id: int,
    status_ids: list[int] | None = None,
    client: httpx.AsyncClient | None = None,
) -> list[dict] | None:
    """Fetch a user's library from Hardcover.

    Returns a list of book dicts with reading status when Hardcover answered
    with a `user_books` list: an empty list means the account really has no
    matching books. Returns `None` when the library could not be read at all
    (no credential, rejected token, rate limit, dead socket, a GraphQL error,
    or a reply with no `user_books` list). Callers must treat `None` as a
    failure, never as an empty library (G87).
    """
    # Build where clause — filter by status if requested
    # Validate inputs are integers to prevent GraphQL injection
    where_parts = [f'user_id: {{ _eq: {int(user_id)} }}']
    if status_ids:
        safe_ids = [int(s) for s in status_ids]
        ids_str = ", ".join(str(s) for s in safe_ids)
        where_parts.append(f'status_id: {{ _in: [{ids_str}] }}')
    where = ", ".join(where_parts)

    query = f"""
    query {{
      user_books(where: {{ {where} }}, limit: 5000) {{
        id
        book_id
        status_id
        rating
        edition_id
        user_book_reads(order_by: {{ id: asc }}) {{
          id
          started_at
          finished_at
          finished_at_precision
        }}
        book {{
          id
          title
          subtitle
          description
          cached_image
          release_year
          contributions {{ contribution author {{ name }} }}
          book_series {{ series {{ name }} position }}
          editions(limit: 5, order_by: {{ release_date: desc }}) {{
            id
            isbn_13
            isbn_10
            pages
            release_date
            publisher {{ name }}
            image {{ url }}
          }}
        }}
      }}
    }}
    """

    outcome = await _graphql_outcome(query, token=token, client=client)
    data = outcome.payload if outcome.found else None
    if not isinstance(data, dict) or not isinstance(data.get("user_books"), list):
        return None

    results = []
    for ub in objects(data["user_books"]):
        book = record(ub.get("book"))
        title = text(book.get("title"))
        if not title:
            continue

        series_name, series_position = _first_series(book)

        # Find best edition: the one matching the user's edition_id, else the
        # first with an ISBN-13, else the first with a valid ISBN-10. `isbn` is
        # always the ISBN-13, so an ISBN-10 alone is converted.
        isbn13 = None
        isbn10 = None
        page_count = None
        publisher = None
        edition_id = whole(ub.get("edition_id"))
        cover_url = _cached_image(book)
        best_edition_id = None
        publish_year = whole(book.get("release_year"))
        isbn10_edition = None  # (edition, its ISBN pair), used after the loop

        for ed in _usable_editions(book.get("editions")):
            ed_image_url = text(record(ed.get("image")).get("url"))
            ed_publisher = text(record(ed.get("publisher")).get("name"))
            ed_pages = whole(ed.get("pages"))
            ed_isbn13 = text(ed.get("isbn_13"))
            ed_isbn10 = text(ed.get("isbn_10"))
            if edition_id and ed["id"] == edition_id:
                isbn13 = ed_isbn13
                isbn10 = ed_isbn10
                if not isbn13:
                    # A bad number stays raw in `isbn10`, for the import to log.
                    isbn13, isbn10 = canonical_isbn_pair(isbn10) or (None, isbn10)
                page_count = ed_pages
                publisher = ed_publisher
                best_edition_id = ed["id"]
                publish_year = _edition_year(ed, book)
                if ed_image_url:
                    cover_url = ed_image_url
                break
            if not isbn13 and ed_isbn13:
                isbn13 = ed_isbn13
                isbn10 = ed_isbn10
                page_count = ed_pages
                publisher = ed_publisher
                best_edition_id = ed["id"]
                publish_year = _edition_year(ed, book)
                if ed_image_url:
                    cover_url = ed_image_url
            elif not isbn13 and isbn10_edition is None:
                # Ten digits only: a 13-digit number here may be another book's.
                if validate_isbn10(ed_isbn10):
                    isbn10_edition = (ed, canonical_isbn_pair(ed_isbn10))

        if best_edition_id is None and isbn10_edition:
            ed, (isbn13, isbn10) = isbn10_edition
            page_count = whole(ed.get("pages"))
            publisher = text(record(ed.get("publisher")).get("name"))
            best_edition_id = ed["id"]
            publish_year = _edition_year(ed, book)
            cover_url = text(record(ed.get("image")).get("url")) or cover_url

        # Map status_id to Shelf reading_status
        reading_status = HC_TO_STATUS.get(whole(ub.get("status_id")))

        results.append({
            "title": title,
            "subtitle": text(book.get("subtitle")),
            "authors": _author_names(book),
            "publisher": publisher,
            "publish_year": publish_year,
            "page_count": page_count,
            "description": text(book.get("description")),
            "cover_url": cover_url,
            "series_name": series_name,
            "series_position": series_position,
            "isbn": isbn13,
            "isbn10": isbn10,
            "reading_status": reading_status,
            # As it came: `rating.from_stars` takes any value and never raises.
            "rating": ub.get("rating"),
            "hardcover_book_id": whole(book.get("id")),
            "hardcover_edition_id": best_edition_id or edition_id,
            "hardcover_user_book_id": whole(ub.get("id")),
            "reads": _parse_reads(ub.get("user_book_reads")),
        })

    return results


def _parse_reads(raw) -> list[dict] | None:
    """Hardcover's `user_book_reads` as a list of read dicts, or None.

    None means the reply carried no reads data (key absent or not a list);
    `[]` means the entry really has no reads (G87). Rows without a usable id
    are dropped; a date or a precision of the wrong type is None.
    """
    if not isinstance(raw, list):
        return None
    return [
        {
            "id": r["id"],
            "started_at": text(r.get("started_at")),
            "finished_at": text(r.get("finished_at")),
            "precision": whole(r.get("finished_at_precision")),
        }
        for r in objects(raw)
        if whole(r.get("id")) is not None
    ]


# The results page posts the id back through the browser, which rounds a whole
# number above this one.
_MAX_BOOK_ID = 2**53 - 1


def _whole_or_text(value, low: int = SQLITE_INT_MIN, high: int = SQLITE_INT_MAX) -> int | None:
    """A whole number, or one written in text: the search index sends its ids so."""
    if isinstance(value, str):
        return numbers.whole(value, low, high)
    value = whole(value)
    return value if value is not None and low <= value <= high else None


async def search_books(query_str: str, client: httpx.AsyncClient, token: str | None = None,
                       *, for_match: bool = False,
                       failed: list[str] | None = None) -> list[dict]:
    """Search Hardcover for books by title/author. Returns list of book summaries.

    With `for_match` each one also carries what tells whether it is a given book:
    `other_titles`, `isbns` and, when it has a subtitle, `work_title_with_subtitle`.
    Only `synopsis.fetch_description` asks for them. The results page writes each
    result into a button, where lists of ISBNs do not belong. `failed` is
    `_graphql`'s: it tells an empty list from no answer.
    """
    query = """
    query ($q: String!) {
      search(query: $q, query_type: "Book", per_page: 12, page: 1) {
        results
      }
    }
    """
    data = await _graphql(query, {"q": query_str}, token=token, client=client, failed=failed)
    # Results is a Typesense-style response with hits[].document
    results = record(record(data).get("search")).get("results")
    if isinstance(results, str):
        try:
            results = json.loads(results)
        except (ValueError, RecursionError):
            return []

    books = []
    for hit in objects(results.get("hits") if isinstance(results, dict) else results):
        doc = record(hit.get("document", hit))
        title = text(doc.get("title"))
        if not title:
            continue

        # The cover is an object with the address, or the address itself
        img = doc.get("image")
        cover_url = text(img.get("url") if isinstance(img, dict) else img)

        # Authors — this search index's author_names is a list for most docs
        # but a bare string for some, so wrap the string case before the funnel.
        # Any other shape is dropped by `texts`: join_names raises on it.
        names = doc.get("author_names")
        if isinstance(names, str):
            names = [names]
        authors = authors_svc.join_names(texts(names))

        # Series
        series = doc.get("featured_series")
        if isinstance(series, dict):
            series_name = text(record(series.get("series")).get("name"))
            series_position = number(series.get("position"))
        else:
            series_name, series_position = first_text(doc.get("series_names")), None

        books.append({
            "hardcover_book_id": _whole_or_text(doc.get("id"), 1, _MAX_BOOK_ID),
            "title": title,
            "authors": authors,
            "cover_url": cover_url,
            "year": _whole_or_text(doc.get("release_year")),
            "description": text(doc.get("description")),
            "series_name": series_name,
            "series_position": series_position,
            "isbn": first_text(doc.get("isbns")),
            "rating": number(doc.get("rating")),
            "pages": whole(doc.get("pages")),
        })
        if for_match:
            full = title_match.names(title, text(doc.get("subtitle")))
            books[-1].update({
                "other_titles": texts(doc.get("alternative_titles")),
                "isbns": texts(doc.get("isbns")),
                **({"work_title_with_subtitle": full[1]} if len(full) == 2 else {}),
            })
    return books


# --- Mutations (Phase 3: Export to Hardcover) ---

# Hardcover status_id -> Shelf reading_status
HC_TO_STATUS = {1: "want_to_read", 2: "reading", 3: "read", 4: "paused", 5: "dnf"}

# Shelf reading_status -> Hardcover status_id. The map is one-to-one now
# (Hardcover's Paused and Did Not Finish have Shelf states of their own), so
# the inverse is derived rather than kept in step by hand.
STATUS_TO_HC = {v: k for k, v in HC_TO_STATUS.items()}


async def find_book_id_by_isbn(isbn: str, token: str, client: httpx.AsyncClient) -> int | None:
    """Look up a Hardcover book_id by ISBN. Returns book_id or None."""
    meta = (await lookup_by_isbn(isbn, client, token=token)).payload
    if meta:
        return meta.get("hardcover_book_id")
    return None


async def create_user_book(
    token: str, book_id: int, status_id: int | None = None, *, rating=UNSENT
) -> dict:
    """Add a book to the user's Hardcover library. Returns {ok, user_book_id} or {ok, message}.

    `rating` is stars out of 5 (see `rating.to_stars`): a number sends it,
    None sends `rating: null`, `UNSENT` sends no rating field. The rating
    travels as a GraphQL variable. Failure contract: any failed call (no
    credential, rejected token, transport error, an empty reply, a reply
    with no integer `id`) returns `{"ok": False, "message": ...}`; it never
    raises for a bad reply (diff review M3).
    """
    # Coerce to int to prevent injection if callers ever pass non-integer values
    obj_parts = [f"book_id: {int(book_id)}"]
    if status_id:
        obj_parts.append(f"status_id: {int(status_id)}")
    variables = None
    head = "mutation"
    if rating is not UNSENT:
        obj_parts.append("rating: $rating")
        variables = {"rating": rating}
        head = "mutation($rating: numeric)"
    obj = ", ".join(obj_parts)

    query = f"""
    {head} {{
      insert_user_book(object: {{ {obj} }}) {{
        id
      }}
    }}
    """
    data = await _graphql(query, variables, token=token)
    if data and data.get("insert_user_book"):
        result = data["insert_user_book"]
        if isinstance(result, list):
            result = result[0] if result else None
        ubid = result.get("id") if isinstance(result, dict) else None
        if isinstance(ubid, int) and not isinstance(ubid, bool):
            return {"ok": True, "user_book_id": ubid}
    # The messages of a push stay English here: the export counts by their text
    # and the log prints them. The route translates them for the reader.
    return {"ok": False, "message": N_("Failed to add book to Hardcover")}


async def update_user_book(
    token: str, user_book_id: int, status_id: int | None = None, *, rating=UNSENT
) -> dict:
    """Update a book in the user's Hardcover library. Returns {ok} or {ok, message}.

    ok only when the reply carries an ``id`` equal to ``user_book_id``: Hardcover
    answers an update on a row the token does not own with ``null``, and a
    truthy reply for some other row is not this update either. The reply may be
    a dict or a one-element list (the Hasura shape ``create_user_book`` reads).
    With nothing to send (no status, rating `UNSENT`) it returns ok without a
    call. `rating` follows `create_user_book`: a number, None to clear, or
    `UNSENT`. Any failed call returns `{"ok": False, "message": ...}`.
    """
    obj_parts = []
    if status_id is not None:
        # Coerce to int to prevent injection if callers ever pass non-integer values
        obj_parts.append(f"status_id: {int(status_id)}")
    variables = None
    head = "mutation"
    if rating is not UNSENT:
        obj_parts.append("rating: $rating")
        variables = {"rating": rating}
        head = "mutation($rating: numeric)"
    if not obj_parts:
        return {"ok": True}
    obj = ", ".join(obj_parts)

    query = f"""
    {head} {{
      update_user_book(id: {int(user_book_id)}, object: {{ {obj} }}) {{
        id
      }}
    }}
    """
    data = await _graphql(query, variables, token=token)
    result = data.get("update_user_book") if data else None
    if isinstance(result, list):
        result = result[0] if result else None
    if isinstance(result, dict) and result.get("id") is not None:
        try:
            if int(result["id"]) == int(user_book_id):
                return {"ok": True}
        except (TypeError, ValueError):
            pass
    return {"ok": False, "message": N_("Failed to update book on Hardcover")}


async def get_latest_user_book_read(token: str, user_book_id: int) -> provider_result.ProviderResult:
    """The newest read of one Hardcover entry, as a `ProviderResult`.

    `found` with a dict `{"id", "started_at", "finished_at"}` when the entry
    has a read (the start too, so a same-day match can tell whether Shelf's
    start still has to go out — diff review M1);
    `found` with None when the entry exists and has no reads. Anything else
    (no credential, rejected token, transport failure, a GraphQL error, a
    null entry, a reply of the wrong shape) is not found, and the caller
    writes nothing (G87).
    """
    query = f"""
    query {{
      user_books_by_pk(id: {int(user_book_id)}) {{
        user_book_reads(order_by: {{ id: desc }}, limit: 1) {{
          id
          started_at
          finished_at
        }}
      }}
    }}
    """
    outcome = await _graphql_outcome(query, token=token)
    if not outcome.found:
        return outcome
    data = outcome.payload
    entry = data.get("user_books_by_pk") if isinstance(data, dict) else None
    reads = entry.get("user_book_reads") if isinstance(entry, dict) else None
    if not isinstance(reads, list):
        return provider_result.no_match("hardcover", status=outcome.status)
    if not reads:
        return provider_result.found("hardcover", None, status=outcome.status)
    row = reads[0]
    if not isinstance(row, dict) or row.get("id") is None:
        return provider_result.no_match("hardcover", status=outcome.status)
    return provider_result.found(
        "hardcover",
        {"id": row["id"], "started_at": row.get("started_at"),
         "finished_at": row.get("finished_at")},
        status=outcome.status,
    )


def _read_reply_id(data, key: str) -> int | None:
    """The `id` of a `UserBookReadIdType` reply, or None when it failed."""
    result = data.get(key) if isinstance(data, dict) else None
    if isinstance(result, list):
        result = result[0] if result else None
    if not isinstance(result, dict) or result.get("error"):
        return None
    rid = result.get("id")
    return rid if isinstance(rid, int) and not isinstance(rid, bool) else None


async def insert_user_book_read(
    token: str, user_book_id: int, *, started_at: str | None, finished_at: str | None
) -> int | None:
    """Add a read to a Hardcover entry; return the new read's id, or None.

    Dates are `YYYY-MM-DD` strings or None, sent as the `DatesReadInput`
    variable. Failure contract: None for any failure (no credential, rejected
    token, transport error, an `error` in the reply, no `id`); never raises
    for a bad reply.
    """
    query = f"""
    mutation($read: DatesReadInput!) {{
      insert_user_book_read(user_book_id: {int(user_book_id)}, user_book_read: $read) {{
        error
        id
      }}
    }}
    """
    read = {"started_at": started_at, "finished_at": finished_at}
    data = await _graphql(query, {"read": read}, token=token)
    return _read_reply_id(data, "insert_user_book_read")


async def update_user_book_read(
    token: str, read_id: int, *, started_at=UNSENT, finished_at: str | None
) -> bool:
    """Set the dates of an existing Hardcover read; True when Hardcover accepted.

    `finished_at` is a `YYYY-MM-DD` string, or None to clear it. `started_at`
    is sent only when passed (`UNSENT` leaves it alone). Failure contract:
    False for any failure (no credential, rejected token, transport error, an
    `error` in the reply, no `id`); never raises for a bad reply.
    """
    query = f"""
    mutation($read: DatesReadInput!) {{
      update_user_book_read(id: {int(read_id)}, object: $read) {{
        error
        id
      }}
    }}
    """
    read = {"finished_at": finished_at}
    if started_at is not UNSENT:
        read["started_at"] = started_at
    data = await _graphql(query, {"read": read}, token=token)
    return _read_reply_id(data, "update_user_book_read") is not None


async def find_user_book(
    token: str,
    hc_user_id: int,
    book_id: int,
    client: httpx.AsyncClient | None = None,
) -> provider_result.ProviderResult:
    """Look one book up in a Hardcover account's library (plan R5).

    Three answers, and callers must keep them apart:

    - `found` with an `int` payload — the account already holds this book;
      adopt that user-book id;
    - `found` with a `None` payload — Hardcover answered and the book is not
      in this library; creating an entry is safe;
    - anything else (no credential, rejected token, rate limit, dead socket,
      a GraphQL error, a reply with no `user_books` list) — the library could
      not be read; refuse rather than create, or the book is added twice.

    Both ids are `int()`-coerced and sent as GraphQL variables, never
    interpolated into the query text.
    """
    variables = {"uid": int(hc_user_id), "bid": int(book_id)}
    query = """
    query ($uid: Int!, $bid: Int!) {
      user_books(where: {user_id: {_eq: $uid}, book_id: {_eq: $bid}}, limit: 1) {
        id
      }
    }
    """
    outcome = await _graphql_outcome(query, variables, token=token, client=client)
    if not outcome.found:
        return outcome
    data = outcome.payload
    rows = data.get("user_books") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return provider_result.no_match("hardcover", status=outcome.status)
    if not rows:
        return outcome.with_payload(None)
    first = rows[0]
    try:
        return outcome.with_payload(int(first["id"]))
    except (TypeError, KeyError, ValueError):
        return provider_result.no_match("hardcover", status=outcome.status)


async def push_item_to_hardcover(
    token: str,
    item: dict,
    client: httpx.AsyncClient,
    *,
    hc_user_id: int,
    library: dict | None = None,
) -> dict:
    """Push a single Shelf item to `hc_user_id`'s Hardcover library.

    Returns {ok, status, hardcover_book_id, hardcover_user_book_id} or
    {ok, message}.

    `hc_user_id` is the account the caller bound (`bind_account`), so a
    stored `hardcover_user_book_id` is that account's. With a stored id the
    entry is updated. Without one, the book is adopted before it is created
    (#285): looked up in `library` (a `book_id -> user_book_id` map the
    export built from one `get_user_books`), and on a miss there, or with no
    map, by `find_user_book`. A book already in the library is updated on
    the adopted id; a book Hardcover says is absent is created; a look-up
    that failed refuses the push and creates nothing.
    """
    hc_book_id = item.get("hardcover_book_id")
    hc_user_book_id = item.get("hardcover_user_book_id")
    isbn = item.get("isbn")
    reading_status = item.get("reading_status")
    hc_status_id = STATUS_TO_HC.get(reading_status)

    # Step 1: Resolve hardcover_book_id if we don't have one
    if not hc_book_id:
        if not isbn:
            return {"ok": False, "message": N_("No ISBN — cannot find on Hardcover")}
        hc_book_id = await find_book_id_by_isbn(isbn, token, client)
        if not hc_book_id:
            return {"ok": False, "message": N_("Book not found on Hardcover")}

    # Step 2: Adopt the account's own entry before creating one (#285)
    if not hc_user_book_id:
        adopted = library.get(int(hc_book_id)) if library is not None else None
        if adopted is None:
            found = await find_user_book(token, hc_user_id, hc_book_id, client)
            if not found.found:
                return {"ok": False, "message": N_("Could not read your Hardcover library")}
            adopted = found.payload
        hc_user_book_id = adopted

    # Step 3: Create or update user_book. Shelf's rating goes with the
    # status when it holds one; a missing one is never sent as a clear, or
    # the export would wipe every rating given on Hardcover (design § 1).
    # A `.get`: a caller's dict may carry no rating at all.
    rating = _rating_to_send(item.get("rating"), rating_changed=False)
    if hc_user_book_id:
        result = await update_user_book(token, hc_user_book_id, status_id=hc_status_id,
                                        rating=rating)
        if not result.get("ok"):
            logger.warning("Hardcover refused the status/rating update for item %s: %s",
                           item.get("id"), result.get("message") or "no reason given")
        return {
            **result,
            "status": "updated",
            "hardcover_book_id": hc_book_id,
            "hardcover_user_book_id": hc_user_book_id,
        }
    else:
        result = await create_user_book(token, hc_book_id, status_id=hc_status_id,
                                        rating=rating)
        if not result.get("ok"):
            logger.warning("Hardcover refused adding item %s: %s",
                           item.get("id"), result.get("message") or "no reason given")
        if result.get("ok"):
            return {
                **result,
                "status": "added",
                "hardcover_book_id": hc_book_id,
                "hardcover_user_book_id": result.get("user_book_id"),
            }
        return result


def apply_remote_reads(db, user_id: int, item_id: int, reads, *,
                       current: str | None, target: str | None) -> bool:
    """One linked entry's reads, then its summary, for both pulls (design § 3,
    plan R4). Returns whether anything was written.

    `reads` is the entry's non-empty `reads` list; `current` is the reader's
    status before the pull and `target` the status the pull resolved for it.
    The caller holds `BEGIN IMMEDIATE`, has asked `ids_still_bound` and got
    yes (G18; a no ends the pull before it gets here), and logs nothing until
    its block ends (G3).

    Reads first, so the status hook makes no extra read: merge, then write
    `reading.remote_projection` inside `reading.writing_back()`. When that is
    None and the status must still change, today's status write runs and its
    hook reconciles against the merged reads. The projection is asked only
    when the merge wrote or the status changes: with nothing new from
    Hardcover, a summary the reader set on an older read stays as it is.
    """
    merged = reading.merge_remote_reads(db, user_id, item_id, reads, status=target)
    if merged or target != current:
        projection = reading.remote_projection(db, user_id, item_id, target)
        if projection is not None:
            with reading.writing_back():
                update_item_fields(db, item_id, projection)
            return True
    if target and target != current:
        update_item_fields(db, item_id, {"reading_status": target})
        return True
    return merged


async def sync_reading_statuses(token: str) -> dict:
    """Pull reading status changes, ratings and reads from Hardcover onto
    Shelf items. Only updates items that are already linked (have
    hardcover_book_id). Returns {updated, unchanged, total}.

    The reader is the one in scope (plan R11), read on a short connection
    closed before `bind_account` opens its own (G112). With none it answers
    an error and calls nothing. When the binding no longer names the account
    this run bound, checked once under the write lock (G18, G214), it writes
    nothing and answers an error with `account_changed`, on which the pass
    stops for this reader and tries again at its next poll.
    """
    from app import household
    from app.database import get_db

    with get_db() as db:
        uid = household.scope_user(db)
    if uid is None:
        return {"updated": 0, "unchanged": 0, "total": 0, "error": "No reader in scope"}  # i18n: ok — the nightly pull logs it
    if why := sendable.problem(token):
        return {"updated": 0, "unchanged": 0, "total": 0, "error": why}

    hc_id = await bind_account(token, uid)
    if not hc_id:
        return {"updated": 0, "unchanged": 0, "total": 0, "error": "Could not get user ID"}  # i18n: ok — the nightly pull logs it

    async with httpx.AsyncClient(timeout=30) as client:
        hc_books = await get_user_books(token, hc_id, client=client)

    if hc_books is None:
        return {"updated": 0, "unchanged": 0, "total": 0, "error": "Could not read Hardcover library"}  # i18n: ok — the nightly pull logs it

    # Build lookup: hardcover_book_id -> the book's entry
    hc_book_map = {}
    for hb in hc_books:
        bid = hb.get("hardcover_book_id")
        if bid:
            hc_book_map[bid] = hb

    updated = 0
    unchanged = 0

    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not ids_still_bound(db, uid, hc_id):
            # The caller logs it, outside this block (G3).
            return {"updated": 0, "unchanged": 0, "total": 0,
                    "error": "Hardcover account changed during the sync",  # i18n: ok — the nightly pull logs it
                    "account_changed": True}
        # Book-family rows only: an item retyped to a disc or game keeps its
        # Hardcover IDs, and its status must stay in Shelf.
        family = sorted(BOOK_MEDIA_TYPES)
        linked = db.execute(
            "SELECT id, hardcover_book_id, reading_status FROM items_live "
            f"WHERE hardcover_book_id IS NOT NULL AND media_type IN ({','.join('?' * len(family))})",
            family,
        ).fetchall()

        for item in linked:
            book = hc_book_map.get(item["hardcover_book_id"]) or {}
            hc_reading = book.get("reading_status")
            shelf_reading = item["reading_status"]
            # Absent (a stub's dict, an old reply) is None, not [] (G87).
            reads = book.get("reads")

            changed = False
            if reads:
                changed = apply_remote_reads(db, uid, item["id"], reads,
                                             current=shelf_reading,
                                             target=hc_reading or shelf_reading)
            elif hc_reading and hc_reading != shelf_reading:
                update_item_fields(db, item["id"], {"reading_status": hc_reading})
                changed = True

            # Fill-only (R6, codex-R10): the NULL test is inside the write.
            # A filled rating is a change too, so the item counts as updated.
            # R8: Hardcover's scale (0-5 stars, halves) is coded from its docs
            # and confirmed against a real pull at /test-drive.
            hc_rating = rating_svc.from_stars(book.get("rating"))
            if hc_rating is not None and fill_personal_if_unset(db, item["id"], "rating", hc_rating):
                changed = True

            if changed:
                updated += 1
            else:
                unchanged += 1

    return {"updated": updated, "unchanged": unchanged, "total": len(linked)}


# --- Series completeness (see .devdocs/archive/completed/SERIES_TRACKING.md) ---


# What the queries for a series' books ask for. A translation is a row of its own,
# with the original's id in `canonical_id`, and both parsers below drop it. Without
# the filter those rows use up the limit: Discworld ended at volume 10 of 41.
_OWN_BOOKS = "book: { canonical_id: { _is_null: true } }"
_SERIES_ROWS = 1000

_ONE_VOLUME = re.compile(r"\d+(?:\.\d+)?")
_SEVERAL_VOLUMES = re.compile(r"\d\s*(?:[-\u2013,;&+]|and)\s*\d")


def _is_collection(entry: dict, book: dict) -> bool:
    """Whether a `book_series` row is an omnibus or a box set, not one volume.

    `details` is the volume as text: "1", or "1-2" for an omnibus. It is asked first,
    because `book.compilation` is set by mistake on some single books: on "Every Heart
    a Doorway", which left a Spanish edition as volume 1 (#355).
    """
    details = (text(entry.get("details")) or "").strip()
    if _ONE_VOLUME.fullmatch(details):
        return False
    return bool(_SEVERAL_VOLUMES.search(details)) or book.get("compilation") is True


def _parse_series_entries(entries: list) -> list[dict]:
    """Normalize book_series rows ({position, book{...}}) to book summaries.

    Hardcover series listings mix in translated editions, box sets, and
    split-volume foreign serializations as separate book rows. Three filters
    reduce that to the canonical run (validated live against Dungeon Crawler
    Carl, Hyperion Cantos, and Ender's Saga — 24/36/23 raw rows -> 9/8/10):
      1. drop rows with canonical_id (translations/dupes of another row)
         and collections (`_is_collection`: box sets, omnibus editions),
      2. collapse rows sharing an integer position to the most-shelved one,
      3. drop rows below 1% of the series' max users_count (catches foreign
         split volumes at unique fractional positions, which nothing above
         removes). Relative floor only — an obscure series where every book
         has a handful of readers keeps all its rows.
    """
    books = []
    seen_ids = set()
    for entry in objects(entries):
        book = record(entry.get("book"))
        title, book_id = text(book.get("title")), whole(book.get("id"))
        if not title or not book_id:
            continue
        if book_id in seen_ids:
            continue
        if whole(book.get("canonical_id")) is not None or _is_collection(entry, book):
            continue
        seen_ids.add(book_id)

        books.append({
            "hardcover_book_id": book_id,
            "title": title,
            "authors": _author_names(book),
            "cover_url": _cached_image(book),
            "year": whole(book.get("release_year")),
            "series_position": number(entry.get("position")),
            "_users": whole(book.get("users_count")) or 0,
        })

    # Collapse integer-position ties to the most-shelved row (the canonical
    # entry dwarfs stray editions that escaped the canonical_id filter).
    by_pos: dict = {}
    unpositioned = []
    for b in books:
        pos = b["series_position"]
        if pos is None:
            unpositioned.append(b)
        elif pos not in by_pos or b["_users"] > by_pos[pos]["_users"]:
            by_pos[pos] = b
    books = list(by_pos.values()) + unpositioned

    max_users = max((b["_users"] for b in books), default=0)
    floor = max_users * 0.01
    books = [b for b in books if b["_users"] >= floor]

    for b in books:
        del b["_users"]
    books.sort(key=lambda b: (b["series_position"] is None, b["series_position"] or 0))
    return books


def _series_list(rows) -> list[dict] | None:
    """The books of a series' rows, None when there are none. When the query gave as
    many rows as it may, the last book says so with `list_cut`: the route stores the
    list as it is, and `series_completeness.build_result` reads the mark back."""
    rows = objects(rows)
    books = _parse_series_entries(rows)
    if books and len(rows) >= _SERIES_ROWS:
        books[-1]["list_cut"] = True
    return books or None


async def get_series_books(series_name: str, token: str, client: httpx.AsyncClient | None = None) -> list[dict] | None:
    """Fetch all books in a named series from Hardcover, ordered by position.

    Returns None when the series can't be found or the API fails — callers
    must treat that as "couldn't check", not "series is complete".

    Tries two query shapes (the exact root exposure of the join table isn't
    documented): root book_series filtered through the series relationship,
    then a series-rooted fallback.
    """
    book_fields = """
          book {
            id
            title
            release_year
            cached_image
            canonical_id
            compilation
            users_count
            contributions { contribution author { name } }
          }
    """

    query_root = f"""
    query ($name: String!) {{
      book_series(
        where: {{ series: {{ name: {{ _eq: $name }} }}, {_OWN_BOOKS} }},
        order_by: {{ position: asc }},
        limit: {_SERIES_ROWS}
      ) {{
          position
          details
          {book_fields}
      }}
    }}
    """
    data = await _graphql(query_root, {"name": series_name}, token=token, client=client)
    rows = objects(record(data).get("book_series"))
    if rows:
        return _series_list(rows)

    query_fallback = f"""
    query ($name: String!) {{
      series(where: {{ name: {{ _eq: $name }} }}, limit: 1) {{
        name
        book_series(
          where: {{ {_OWN_BOOKS} }},
          order_by: {{ position: asc }},
          limit: {_SERIES_ROWS}
        ) {{
          position
          details
          {book_fields}
        }}
      }}
    }}
    """
    data = await _graphql(query_fallback, {"name": series_name}, token=token, client=client)
    series = objects(record(data).get("series"))
    if series:
        return _series_list(series[0].get("book_series"))

    return None


def _parse_series_upcoming(entries: list, today: date) -> list[dict]:
    """Normalize book_series rows for the release radar.

    A sibling of `_parse_series_entries` (which is unchanged, as is the
    completeness check that calls it). Same canonical/collection drop and
    same most-shelved collapse of equal positions; the difference is the 1%
    `users_count` floor, applied only to rows whose parsed `release_date` is
    before `today`. An announced volume has no readers yet, so a future or
    undated row is kept whatever its count.
    """
    books = []
    seen_ids = set()
    for entry in objects(entries):
        book = record(entry.get("book"))
        title, book_id = text(book.get("title")), whole(book.get("id"))
        if not title or not book_id:
            continue
        if book_id in seen_ids:
            continue
        if whole(book.get("canonical_id")) is not None or _is_collection(entry, book):
            continue
        seen_ids.add(book_id)

        release_date = None
        raw_date = book.get("release_date")
        if isinstance(raw_date, str):
            try:
                release_date = date.fromisoformat(raw_date[:10])
            except ValueError:
                release_date = None

        books.append({
            "hardcover_book_id": book_id,
            "title": title,
            "authors": _author_names(book),
            "cover_url": _cached_image(book),
            "series_position": number(entry.get("position")),
            "_date": release_date,
            "release_year": whole(book.get("release_year")),
            "_users": whole(book.get("users_count")) or 0,
        })

    by_pos: dict = {}
    unpositioned = []
    for b in books:
        pos = b["series_position"]
        if pos is None:
            unpositioned.append(b)
        elif pos not in by_pos or b["_users"] > by_pos[pos]["_users"]:
            by_pos[pos] = b
    books = list(by_pos.values()) + unpositioned

    max_users = max((b["_users"] for b in books), default=0)
    floor = max_users * 0.01
    books = [
        b for b in books
        if (b["_date"] is None or b["_date"] >= today or b["_users"] >= floor)
    ]

    for b in books:
        d = b.pop("_date")
        b["release_date"] = d.isoformat() if d else None
        del b["_users"]
    books.sort(key=lambda b: (b["series_position"] is None, b["series_position"] or 0))
    return books


async def get_series_upcoming(
    series_name: str,
    token: str,
    client: httpx.AsyncClient | None = None,
    *,
    today: date | None = None,
) -> provider_result.ProviderResult:
    """Fetch a series' books with release dates, for the release radar.

    Returns a `ProviderResult` (`provider="hardcover"`), by exit path:
      * no token: `no_credential`, with no request made.
      * shape 1 (`book_series` filtered by series name) `found` with rows:
        `found(payload=parsed rows)`. A series whose rows all filter away
        is still `found([])`: the series exists, it has no usable rows.
      * shape 1 `no_match` (a GraphQL `errors` body, or no rows): try shape 2
        (`series { book_series }`). Shape 2 `found` with a series row is
        `found(parsed)`; `found([])` when that series has no rows left.
      * both shapes `no_match`: `no_match`.
      * any other outcome (`rejected`, `rate_limited`, `transport_failed`,
        `no_credential`) from either shape is returned as-is, and no further
        call follows it.
    `_graphql_outcome` catches every request and parse error itself, and the
    parsing here reads each field through `provider_fields`, so nothing raises
    on a bad response body: a row that is not an object, or has no title or
    id, is skipped, and any other odd field is left out.
    """
    today = today or date.today()
    book_fields = """
          book {
            id
            title
            release_date
            release_year
            cached_image
            canonical_id
            compilation
            users_count
            contributions { contribution author { name } }
          }
    """

    query_root = f"""
    query ($name: String!) {{
      book_series(
        where: {{ series: {{ name: {{ _eq: $name }} }}, {_OWN_BOOKS} }},
        order_by: {{ position: asc }},
        limit: {_SERIES_ROWS}
      ) {{
          position
          details
          {book_fields}
      }}
    }}
    """
    first = await _graphql_outcome(query_root, {"name": series_name}, token=token, client=client)
    entries = objects(record(first.payload).get("book_series"))
    if first.found and entries:
        return first.with_payload(_parse_series_upcoming(entries, today))
    if first.outcome not in ("found", "no_match"):
        return first

    query_fallback = f"""
    query ($name: String!) {{
      series(where: {{ name: {{ _eq: $name }} }}, limit: 1) {{
        name
        book_series(
          where: {{ {_OWN_BOOKS} }},
          order_by: {{ position: asc }},
          limit: {_SERIES_ROWS}
        ) {{
          position
          details
          {book_fields}
        }}
      }}
    }}
    """
    second = await _graphql_outcome(query_fallback, {"name": series_name}, token=token, client=client)
    if second.found:
        series = objects(record(second.payload).get("series"))
        if series:
            return second.with_payload(
                _parse_series_upcoming(series[0].get("book_series"), today))
        return provider_result.no_match("hardcover", status=second.status)
    return second


async def get_series_description(series_name: str, token: str, client: httpx.AsyncClient | None = None) -> str | None:
    """Fetch a series' own synopsis from Hardcover, if any.

    Deliberately separate from get_series_books rather than threading a second
    return value through its intricate parsing pipeline (_parse_series_entries).
    Best-effort only: schema drift (Hardcover rejects the `description` field),
    a lookup failure, or a missing/blank synopsis all fall through to None via
    _graphql's existing error handling — never raises, and never disturbs the
    book-listing completeness check.

    Hardcover routinely carries SEVERAL series rows under the same name (three
    "Hyperion Cantos", three "Dune", ...), and usually only one of them — not
    necessarily the first — has a description. So fetch the matches and take the
    first non-empty one rather than trusting `limit: 1`; verified against a real
    library where limit-1 missed a synopsis that did exist.

    Returns None when no match has a description. Most Hardcover series simply
    have none (44 of 49 in that same library), so a None here is the normal
    case, not a malfunction — callers should say so rather than reporting an
    error.
    """
    query = """
    query ($name: String!) {
      series(where: { name: { _eq: $name } }, limit: 25) {
        description
      }
    }
    """
    data = await _graphql(query, {"name": series_name}, token=token, client=client)
    for entry in objects(record(data).get("series")):
        description = text(entry.get("description"))
        if description:
            return description.strip()
    return None


# One lock per (user, item): pushes for one entry reach Hardcover in turn.
# A lock is dropped once nobody holds or waits for it, so the dict holds only
# entries with a push in flight and stays bounded by concurrent toggles.
_status_locks: dict[tuple, asyncio.Lock] = {}
_status_waiters: dict[tuple, int] = {}


class _status_lock:
    """`async with _status_lock(key)`: serialise per key, discard idle locks."""

    def __init__(self, key):
        self.key = key

    async def __aenter__(self):
        _status_waiters[self.key] = _status_waiters.get(self.key, 0) + 1
        lock = _status_locks.setdefault(self.key, asyncio.Lock())
        try:
            await lock.acquire()
        except BaseException:
            self._leave()
            raise

    async def __aexit__(self, *exc):
        _status_locks[self.key].release()
        self._leave()

    def _leave(self):
        n = _status_waiters[self.key] - 1
        if n:
            _status_waiters[self.key] = n
        else:
            del _status_waiters[self.key]
            _status_locks.pop(self.key, None)


#: A full day, `YYYY-MM-DD`: the only finish the push sends (plan R8). A
#: month- or year-precise date that came from Hardcover is not sent back.
_FULL_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def is_full_day(value) -> bool:
    """Whether `value` is a date string that names exactly one day."""
    return isinstance(value, str) and _FULL_DAY.fullmatch(value) is not None


def _rating_to_send(half_stars, rating_changed: bool):
    """The `rating` keyword for `update_user_book`: Shelf's rating in stars
    when it holds one; None (a clear) only when the reader just cleared it;
    otherwise `UNSENT`, so a book never rated in Shelf keeps the rating the
    reader gave it on Hardcover (design § 1)."""
    if half_stars is not None:
        return rating_svc.to_stars(half_stars)
    return None if rating_changed else UNSENT


class FinishOutcome(NamedTuple):
    """What `_push_finish` did with the finish date (diff review B2).

    `state` is one of `FINISH_OK` (Hardcover holds the date, or already
    did), `FINISH_NOTHING` (no full-day finish to send: not `read`, a month-
    or year-precise date, the item gone, a shared read) or `FINISH_REFUSED`
    (the read-back or the read write failed; `reason` says which, for logs,
    not for users).
    """

    state: str
    reason: str | None = None


FINISH_OK = "ok"
FINISH_NOTHING = "nothing"
FINISH_REFUSED = "refused"


async def _push_finish(token: str, uid: int, hc_id: int, item_id: int,
                       user_book_id: int) -> FinishOutcome:
    """Put the reader's finish date on the matching Hardcover read (design § 2).

    The caller holds `_status_lock((uid, item_id))` and has seen the entry
    update succeed; this function never takes that lock itself (an
    `asyncio.Lock` is not re-entrant, so it would deadlock the caller).
    Reads the item's current summary on a short connection and does nothing
    unless it is a book, `read` with a full-day finish (R8). It also does nothing,
    with no request, when the summary's read is shared: a finish recorded for
    several people is not sent to Hardcover. Then:

    1. the summary's read already linked to a Hardcover read → update that
       read's dates; nothing else;
    2. otherwise read the entry's latest read: not found → stop; an open
       one, or one finished on another day, that no other read of this
       reader holds (R6) → update it; one whose every date Shelf would send
       already matches (the finish, and Shelf's full-day start when it has
       one) → adopt it with no write (M1); none, or one held elsewhere →
       insert a new read;
    3. store the updated, adopted or inserted id on the summary's read,
       under `BEGIN IMMEDIATE`, only while `ids_still_bound` says yes
       (G18, G214).

    Returns a `FinishOutcome`; the background push ignores it, the manual
    route reports a refusal as a partial success (B2). At most two requests
    (read-back, read write). No connection is held across an await (G112).
    Never raises: a failure is logged after every connection has closed
    (G3) and returned as refused.
    """
    from app.database import get_db
    from app.services import reading

    try:
        with get_db() as db:
            item = db.execute(
                "SELECT media_type, reading_status, date_started, date_finished "
                "FROM items_live WHERE id = ?", (item_id,)
            ).fetchone()
            link = reading.summary_read_link(db, uid, item_id) if item else None
        if not item or item["media_type"] not in BOOK_MEDIA_TYPES:
            return FinishOutcome(FINISH_NOTHING)
        if item["reading_status"] != "read" or not is_full_day(item["date_finished"]):
            return FinishOutcome(FINISH_NOTHING)
        if link and link["shared"]:
            return FinishOutcome(FINISH_NOTHING)
        finished = item["date_finished"]
        started = item["date_started"] if is_full_day(item["date_started"]) else None
        if started and started > finished:
            started = None  # never push an inverted pair; the finish goes alone

        if link and link["hardcover_read_id"] is not None:
            ok = await update_user_book_read(
                token, link["hardcover_read_id"],
                started_at=started if started else UNSENT, finished_at=finished)
            if ok:
                return FinishOutcome(FINISH_OK)
            return FinishOutcome(FINISH_REFUSED, "update of the linked read refused")

        latest = await get_latest_user_book_read(token, user_book_id)
        if not latest.found:
            return FinishOutcome(FINISH_REFUSED, "could not read the entry's reads")
        remote = latest.payload
        held = False
        if remote is not None:
            # Physical read by design: a trashed item's read still holds the
            # id under `idx_user_reads_hardcover` (G107).
            with get_db() as db:
                held = reading._read_holding(db, uid, remote["id"]) is not None
        if remote is None or held:
            hr_id = await insert_user_book_read(
                token, user_book_id, started_at=started, finished_at=finished)
            if hr_id is None:
                return FinishOutcome(FINISH_REFUSED, "insert of a new read refused")
        elif remote.get("finished_at") == finished and (
                started is None or remote.get("started_at") == started):
            hr_id = remote["id"]
        else:
            ok = await update_user_book_read(
                token, remote["id"], started_at=started if started else UNSENT,
                finished_at=finished)
            if not ok:
                return FinishOutcome(FINISH_REFUSED, "update of the latest read refused")
            hr_id = remote["id"]
        if link is None:
            return FinishOutcome(FINISH_OK)

        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            if ids_still_bound(db, uid, hc_id):
                reading.link_hardcover_read(db, uid, link["id"], hr_id)
        return FinishOutcome(FINISH_OK)
    except Exception:
        logger.warning("Failed to push the finish date to Hardcover for item %d", item_id,
                       exc_info=True)
        return FinishOutcome(FINISH_REFUSED, "error")


async def push_reading_state(item_id: int, *, rating_changed: bool = False) -> None:
    """Push the reader's current status, rating and finish date to their
    Hardcover account.

    Called, fire-and-forget, by the status toggle
    (`items._push_status_to_hardcover`) and, through
    `items_common.schedule_hardcover_push`, by the star control, quick rate
    and the edit form. `rating_changed=True` is for a
    caller that just changed the rating: only then does a missing Shelf
    rating go out as a clear (`rating: null`). An item that is no longer a
    book sends nothing.

    Order matters (#285): the stored id is read only after `bind_account`
    has checked that the token's account is the one the id came from, so a
    token swapped since the id was stored cannot update another account's
    entry. Status and rating travel in one `update_user_book`; after it
    succeeds on a `read` book with a full-day finish, `_push_finish` puts
    the date on a Hardcover read, still inside the per-entry lock. At most
    four requests: `me`, the update, the read-back, the read write. Never
    raises; a failure is logged after every connection has closed (G3).
    """
    from app import household
    from app.database import get_db
    from app.features import feature_enabled
    if not feature_enabled("hardcover"):
        return  # turned off: no outbound call, whoever's token it is (diff review M5)
    try:
        with get_db() as db:
            uid = household.scope_user(db)
            token = user_settings.effective_hardcover_token(db, uid) or None
        if not token:
            return
        # Own connection, outside the one above (G112): the token read is closed first.
        hc_id = await bind_account(token, uid)
        if hc_id is None:
            return
        # Two quick toggles race through the awaits above. Take the per-entry
        # lock, then send the item's *current* state, not the captured one,
        # so the last change wins whatever order the tasks arrive in. No
        # connection is held across an await: the read closes before the send.
        async with _status_lock((uid, item_id)):
            with get_db() as db:
                item = db.execute(
                    "SELECT media_type, hardcover_user_book_id, reading_status, rating, "
                    "date_started, date_finished FROM items_live WHERE id = ?", (item_id,)
                ).fetchone()
            if (not item or not item["hardcover_user_book_id"]
                    or item["media_type"] not in BOOK_MEDIA_TYPES):
                return
            status = item["reading_status"]
            ubid = item["hardcover_user_book_id"]
            result = await update_user_book(
                token, ubid, status_id=STATUS_TO_HC.get(status),
                rating=_rating_to_send(item["rating"], rating_changed))
            if not result.get("ok"):
                logger.warning("Hardcover refused the status/rating update for item %d: %s",
                               item_id, result.get("message") or "no reason given")
                return
            if status == "read" and is_full_day(item["date_finished"]):
                outcome = await _push_finish(token, uid, hc_id, item_id, ubid)
                if outcome.state == FINISH_REFUSED:
                    logger.warning("Hardcover refused the finish date for item %d: %s",
                                   item_id, outcome.reason)
                    return
        logger.debug("Pushed reading state '%s' to Hardcover for item %d", status, item_id)
    except Exception:
        logger.warning("Failed to push reading state to Hardcover for item %d", item_id,
                       exc_info=True)
