from collections.abc import Callable
from contextlib import contextmanager
import logging
import os
import re
import tempfile
import threading
from urllib.parse import urlparse

import httpx

from app import i18n
from app.config import COVERS_DIR, MUSIC_MEDIA_TYPES
from app.services import audnexus, book_cover_search, igdb, national, outbound, porbase, provider_result, tmdb

logger = logging.getLogger(__name__)

# Trusted domains for cover image downloads
ALLOWED_COVER_DOMAINS = {
    "covers.openlibrary.org",
    "openlibrary.org",
    "books.google.com",
    "books.googleapis.com",
    "www.googleapis.com",
    "lh3.googleusercontent.com",  # Google Books CDN redirect target
    "images-na.ssl-images-amazon.com",
    "m.media-amazon.com",
    "hardcover.app",
    "assets.hardcover.app",
    "images.igdb.com",
    "image.tmdb.org",  # TMDb posters (tmdb.TMDB_IMAGE_BASE)
    "portal.dnb.de",  # DNB/MVB cover service for German (978-3) ISBNs
    "rnod.bnportugal.gov.pt",  # PORBASE cover scans for Portuguese (978-989, 978-972) ISBNs
    "neodb.social",  # NeoDB cover images for Chinese (978-7, Taiwan, Hong Kong) ISBNs
    "coverartarchive.org",  # Cover Art Archive entry point for music releases
    "cf.geekdo-images.com",  # BoardGameGeek box art (bgg.py, GameUPC candidates)
}

# Suffix-matched domains (subdomain rotates): covers.openlibrary.org serves
# images via redirects to Internet Archive hosts like ia800505.us.archive.org;
# Cover Art Archive's images now land on hosts like dn710309.ca.archive.org.
ALLOWED_COVER_SUFFIXES = (".us.archive.org", ".ca.archive.org")

# Accepted only as a redirect hop, `https` only, exact host only. Open Library
# and the Cover Art Archive both pass through it on the way to the hosts above.
# It stays off `ALLOWED_COVER_DOMAINS`, which also admits addresses a caller
# supplies.
_REDIRECT_HOP_DOMAINS = {"archive.org"}
_MAX_COVER_REDIRECTS = 5


class Staged:
    """The image a download found, kept in memory until its caller may store it.

    Pass one as `into` to a download, then hand `content` to
    `cover_fill.attach`, which checks the item again before it stores.
    """

    content: bytes | None = None


async def download_cover(item_id: int, isbn: str | None, cover_url: str | None, cover_id: int | None, client: httpx.AsyncClient, hardcover_cover_url: str | None = None, *, into: "Staged | None" = None) -> str | None:
    """Download a cover image and return the relative path, or None on failure.

    With `into`, the image is kept there and nothing is written (`Staged`).
    """
    name = f"{item_id}.jpg"

    # Try Open Library cover by cover ID first (best quality)
    if cover_id:
        url = f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"
        if await _download(url, name, client, into=into):
            return f"covers/{item_id}.jpg"

    # Try Open Library cover by ISBN
    if isbn:
        url = f"https://covers.openlibrary.org/b/isbn/{isbn}-L.jpg"
        if await _download(url, name, client, into=into):
            return f"covers/{item_id}.jpg"

    # Try Hardcover cover image
    if hardcover_cover_url and is_allowed_cover_url(hardcover_cover_url):
        if await _download(hardcover_cover_url, name, client, into=into):
            return f"covers/{item_id}.jpg"

    # Try the DNB/MVB cover service for German-group ISBNs (probe 2026-08-20:
    # stable ISBN-keyed URL, image/jpeg on hit, 404 on miss, no redirects) —
    # non-German ISBNs never pay the extra call
    if isbn and isbn.startswith("9783"):
        url = f"https://portal.dnb.de/opac/mvb/cover?isbn={isbn}"
        if await _download(url, name, client, into=into):
            return f"covers/{item_id}.jpg"

    # Try Amazon product image (reliable for most books, but only for 978-prefix ISBNs)
    if isbn and isbn.startswith("978"):
        isbn10 = _isbn13_to_isbn10_for_amazon(isbn)
        if isbn10 != isbn:  # only if conversion succeeded
            url = f"https://images-na.ssl-images-amazon.com/images/P/{isbn10}.01._SCLZZZZZZZ_SX500_.jpg"
            if await _download(url, name, client, into=into):
                return f"covers/{item_id}.jpg"

    # Try provided cover URL (e.g., from Google Books)
    if cover_url and is_allowed_cover_url(cover_url):
        if await _download(cover_url, name, client, into=into):
            return f"covers/{item_id}.jpg"

    # Last resort for Portuguese-group ISBNs: the National Library's own scan
    # of the cover, linked from the PORBASE record. The link carries record
    # ids, so it costs one resolver request to find; other ISBNs never pay it.
    # The registry decides which ISBNs these are, so the prefixes live in one
    # place.
    if isbn and national.provider_for(isbn) is porbase:
        url = await porbase.cover_url(isbn, client)
        if url and await _download(url, name, client, into=into):
            return f"covers/{item_id}.jpg"

    return None


MAX_COVER_SIZE = 10 * 1024 * 1024  # 10 MB
MIN_COVER_SIZE = 100  # bytes

# JPEG, PNG, GIF, WebP magic bytes
_IMAGE_SIGNATURES = [
    b"\xff\xd8\xff",      # JPEG
    b"\x89PNG\r\n\x1a\n", # PNG
    b"GIF87a", b"GIF89a", # GIF
    b"RIFF",              # WebP (RIFF container)
]


def _looks_like_image(content: bytes) -> bool:
    """Check if content starts with known image magic bytes."""
    return any(content.startswith(sig) for sig in _IMAGE_SIGNATURES)


def acceptable_image(content: bytes, *, min_size: int) -> bool:
    """True if `content` may be stored as a cover: its size and its magic bytes.

    The one test, for a body that is written and for one kept in memory.
    """
    return min_size <= len(content) <= MAX_COVER_SIZE and _looks_like_image(content)


def validate_uploaded_cover(content: bytes) -> bool:
    """True if `content` is an acceptable cover upload (size and image magic).

    Pure: no mkdir, no write. Safe to call before a route knows whether it
    will go on to save.
    """
    return acceptable_image(content, min_size=MIN_COVER_SIZE)


# The only file names a cover may have: an item's cover, or a scan preview
# keyed by its ISBN-13. Anything else — a traversal, another extension, a temp
# file — is refused before a byte is written.
_COVER_NAME = re.compile(r"(\d+|preview_\d{13})\.jpg")


_publish_lock = threading.RLock()
_publishing = threading.local()


@contextmanager
def publication_lock():
    """Serialise the final file swap, including any rollback, not downloads.

    Uploads and previews can reach the file before acquiring a SQLite lock.
    A picker holding a DB write transaction enters here before its last
    version check. Ordinary writers leave before touching the database.
    """
    with _publish_lock:
        if os.name != "posix" or getattr(_publishing, "active", False):
            yield
            return
        import fcntl

        COVERS_DIR.mkdir(parents=True, exist_ok=True)
        fd = os.open(COVERS_DIR, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            _publishing.active = True
            yield
        finally:
            _publishing.active = False
            os.close(fd)


def store_cover(name: str, content: bytes, *, min_size: int = MIN_COVER_SIZE,
                commit: Callable[[], None] | None = None) -> str | None:
    """Validate `content` and write it as `COVERS_DIR/<name>`. The one cover writer.

    Every byte that lands in the covers directory comes through here (a test
    pins it). Refuses — returns None and writes nothing — a name outside
    `_COVER_NAME`, a body under `min_size` or over `MAX_COVER_SIZE`, and a
    body without image magic bytes. On accept, writes a temp file in the same
    directory and `os.replace`s it onto the target, so a reader (a `/covers/`
    revalidation mid-download) never sees half a file, and a failed write
    leaves the previous cover intact. A caller holding the catalogue write
    lock can pass its commit to keep the old file until the pointer sticks.
    Returns `covers/<name>`.

    Logs at DEBUG only (G3): the archive import calls this inside
    `apply_plan`'s write transaction, where an INFO+ record would stall on
    the log handler's second connection.
    """
    if not _COVER_NAME.fullmatch(name):
        logger.debug("Cover write refused: bad name %r", name)
        return None
    if not acceptable_image(content, min_size=min_size):
        logger.debug("Cover write refused for %s: size=%d bytes or not an image", name, len(content))
        return None
    COVERS_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=COVERS_DIR, prefix=".", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
        # mkstemp creates 0600; the files it replaces were written 0644.
        os.chmod(tmp, 0o644)
        target = COVERS_DIR / name
        with publication_lock():
            if commit is None:
                os.replace(tmp, target)
                return f"covers/{name}"
            # The new bytes are staged. Keep the original inode (even for
            # old, non-standard artwork) until the transaction succeeds.
            with tempfile.TemporaryDirectory(dir=COVERS_DIR) as backup:
                old = os.path.join(backup, name)
                if target.is_symlink():
                    raise OSError("Unexpected cover symlink")
                if target.exists():
                    os.link(target, old)
                installed = os.stat(tmp)
                os.replace(tmp, target)
                try:
                    commit()
                except BaseException:
                    # A re-entrant writer may already have replaced our file.
                    # Only roll back the exact inode we published.
                    if not target.exists() or not os.path.samestat(installed, target.lstat()):
                        raise
                    if os.path.exists(old):
                        os.replace(old, target)
                    else:
                        target.unlink()
                    raise
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return f"covers/{name}"


def cover_file(cover_path: str):
    """The file a stored `cover_path` names, or None.

    Accepts only `covers/<name>` with a name `store_cover` could have written,
    and only when that file exists — so a route serving a stored path never
    serves anything outside the covers directory.
    """
    prefix = "covers/"
    if not cover_path.startswith(prefix):
        return None
    name = cover_path[len(prefix):]
    if not _COVER_NAME.fullmatch(name):
        return None
    path = COVERS_DIR / name
    return path if path.is_file() else None


def file_version(item_id: int) -> tuple[int, int, int] | None:
    """What tells one cover file of an item from the next, or None with no file.

    Inode, modification time and size: a person's cover can be on disk before
    `cover_path` names it. Only a missing file is None; a folder that cannot be
    read raises.
    """
    try:
        st = os.stat(COVERS_DIR / f"{item_id}.jpg")
    except FileNotFoundError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_size


def promote_preview(isbn13: str, item_id: int) -> str | None:
    """Move a scan's preview cover onto the item's cover. Returns the path, or None.

    The preview's bytes were validated when `store_cover` wrote them, so this
    is a rename within the directory, not a second write.
    """
    preview = COVERS_DIR / f"preview_{isbn13}.jpg"
    if not _COVER_NAME.fullmatch(preview.name) or not preview.is_file():
        return None
    with publication_lock():
        os.replace(preview, COVERS_DIR / f"{item_id}.jpg")
    return f"covers/{item_id}.jpg"


def set_item_cover(db, item_id: int, cover_path: str | None, *, touch: bool) -> None:
    """The one writer of `items.cover_path` (the remove route aside).

    Points the item at `cover_path` and clears the edition provenance columns,
    which described the old cover. `touch` also stamps `updated_at`, which
    Cover Review orders by. Runs on the caller's `db`: it opens no connection
    (the archive import calls it inside one transaction) and logs nothing.
    Two literal statements so the raw-UPDATE guard in tests can read them.
    """
    if isinstance(cover_path, str) and not cover_path.strip():
        cover_path = None
    if touch:
        db.execute(
            "UPDATE items SET cover_path = ?, cover_edition_isbn = NULL, cover_edition_language = NULL, "
            "updated_at = datetime('now') WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)",
            (cover_path, item_id),
        )
    else:
        db.execute(
            "UPDATE items SET cover_path = ?, cover_edition_isbn = NULL, cover_edition_language = NULL WHERE id = ? AND household_id = (SELECT household_id FROM temp._scope)",
            (cover_path, item_id),
        )


def write_uploaded_cover(item_id: int, content: bytes) -> str:
    """Write already-validated cover bytes to `{item_id}.jpg`. Returns the relative path.

    The caller has passed `content` through `validate_uploaded_cover` first.
    The two are separate so a route that may still refuse the save (#127) can
    validate early and write last, leaving the existing cover untouched when
    it refuses. `store_cover` validates again; a refusal here means the
    caller skipped that step, so it raises rather than return None.
    """
    path = store_cover(f"{item_id}.jpg", content)
    if path is None:
        raise ValueError("cover refused")
    return path


def save_uploaded_cover(item_id: int, content: bytes) -> str | None:
    """Save an uploaded cover image. Returns relative path or None."""
    return store_cover(f"{item_id}.jpg", content)


async def search_book_covers(
    title: str, author: str | None, isbn: str | None,
    client: httpx.AsyncClient, *, google_api_key: str | None = None,
) -> provider_result.ProviderResult:
    """Search exact ISBN editions first, then offer title matches for review."""
    return await book_cover_search.search(
        title, author, isbn, client, google_api_key=google_api_key,
    )

# --- Media-type dispatch for the cover picker -------------------------------
#
# The picker searches book endpoints for every media type unless it is told
# otherwise. These two tables are the one place that says which media type
# reaches which service and what that service needs to be configured with.
#
# G49: the router's "which credential is missing?" gate derives its key list
# from `required_credentials()` rather than keeping its own copy, so the gate
# and the dispatch cannot disagree about what "configured" means. IGDB's
# two-field credential is exactly the shape that entry documents.

MEDIA_TYPE_PROVIDERS: dict[str, str] = {
    "dvd": "tmdb",
    "video_game": "igdb",
    "board_game": "bgg",
}

# Types nobody has covers for. Without this, the book search would answer.
NO_COVER_SOURCE = frozenset({"puzzle"})

CREDENTIAL_KEYS: dict[str, tuple[str, ...]] = {
    "tmdb": ("tmdb_api_key",),
    "igdb": ("igdb_client_id", "igdb_client_secret"),
    "bgg": ("bgg_api_token",),
}

# Six rows of the picker's two-column grid. Comparable to the book path's 10
# (5 Google Books + 5 Open Library).
MAX_CANDIDATES = 12

# How much of a game's title fits the tile caption before it is cut.
_LABEL_CHARS = 24


def required_credentials(media_type: str | None) -> tuple[str, ...]:
    """Settings keys the given media type's cover provider needs.

    `()` for the book default — the book endpoints need no credential.
    """
    provider = MEDIA_TYPE_PROVIDERS.get(media_type or "")
    return CREDENTIAL_KEYS.get(provider or "", ())


def _col(item, name: str):
    """Read an optional column off a `sqlite3.Row` *or* a plain dict.

    `sqlite3.Row` raises `IndexError` for a column that is not in the SELECT
    and has no `.get()`, so `item.get(name)` is not available here and a bare
    subscript would turn a narrow SELECT into a 500.
    """
    try:
        return item[name]
    except (IndexError, KeyError):
        return None


def _label(text: str | None, limit: int = _LABEL_CHARS) -> str:
    """Truncate a game title to the tile caption's width, ellipsis when cut."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


async def search_covers(
    item, query: str, client: httpx.AsyncClient, *, creds: dict
) -> provider_result.ProviderResult:
    """Find cover candidates for `item`, dispatching on its media type.

    Returns a `ProviderResult` whose payload is a `list[dict]`, each
    `{"url", "thumbnail", "source"}` — the shape `fragments/cover_search.html`
    renders. **Never raises**, which is the half of the old contract that
    stays; what went is `[]`-for-everything, which is why a rejected TMDb key
    and a film with no posters were the same thing on screen (G47's
    `_search_note` face).

    A provider's non-`found` outcome is carried out as it stands, so the route
    can project it through `scan_outcome.not_found_status`. `found` with an
    **empty** payload is a real answer and stays the generic "No covers found"
    line: the provider replied, and nothing survived the filter.

    `item` is a mapping with `media_type`, `title` and `authors`, plus
    `publish_year` and `platform` for the two new branches. It is a
    `sqlite3.Row` in production and a plain dict in tests, so optional columns
    are read through `_col`.

    Music needs the item page's exact release. Otherwise anything not in
    `MEDIA_TYPE_PROVIDERS` — an unrecognised string, `None`,
    or `""` — takes the book branch. `media_type` has no CHECK constraint in
    the schema (`app/database.py:19`), so that default is load-bearing: an
    unknown value must reach the book path, not raise.

    G11: every candidate is a URL string handed to `_download_to_item` later,
    so the post-redirect allowlist re-check stays on the path. No provider
    fetches an image itself.
    """
    if _col(item, "media_type") in MUSIC_MEDIA_TYPES:
        # A free-text search (including Cover Review) must never interpret
        # a music title or catalogue number as a book.
        return provider_result.no_match("coverartarchive")
    if _col(item, "media_type") in NO_COVER_SOURCE:
        return provider_result.no_match("none")
    provider = MEDIA_TYPE_PROVIDERS.get(_col(item, "media_type") or "")
    if provider == "tmdb":
        return await _tmdb_candidates(item, query, client, creds)
    if provider == "igdb":
        return await _igdb_candidates(item, query, client, creds)
    if provider == "bgg":
        return await _bgg_candidates(item, query, client, creds)
    typed = query.strip() != (_col(item, "title") or "").strip()
    result = await search_book_covers(
        query,
        None if typed else _col(item, "authors"),
        None if typed else _col(item, "isbn"),
        client,
        google_api_key=creds.get("google_books_api_key"),
    )
    audible = await _audible_asin_candidate(item, typed, client, creds)
    merged = await _book_leg_candidates(item, typed, client, creds, result)
    if audible is None:
        return merged
    if audible.found:
        candidates = _dedupe_by_url(audible.payload + (merged.payload if merged.found else []))
        return provider_result.found(merged.provider if merged.found else "audnexus", candidates)
    if merged.found:
        return merged
    # Neither leg has a cover: an Audnexus outage must not read as a genuine
    # miss (issue #190, G47), so its outcome competes with the book legs'.
    return provider_result.combine([merged, audible], provider=merged.provider)


async def _audible_asin_candidate(
    item, typed: bool, client, creds: dict
) -> provider_result.ProviderResult | None:
    """The Audible edition's own cover, first in the grid, by ASIN.

    Audiobook with an ASIN and an untyped query only: a typed query searches
    its text alone, and any other item returns None (the leg was not asked).
    Otherwise the Audnexus outcome is returned as it stands, so a failure can
    reach the picker's notice; `found` without an image is a `no_match`. The
    image is fetched later through `_download_to_item` (G11).
    """
    asin = (_col(item, "asin") or "").strip()
    if typed or _col(item, "media_type") != "audiobook" or not asin:
        return None
    found = await audnexus.lookup(asin, client, region=creds.get("audible_region") or "us")
    if not found.found:
        return found
    url = found.payload.get("cover_url")
    if not url:
        return provider_result.no_match("audnexus")
    return provider_result.found(
        "audnexus",
        [{"url": url, "thumbnail": url, "source": i18n.gettext("Audible · ASIN match"),
          "match": "asin"}],
    )


async def _book_leg_candidates(item, typed: bool, client, creds: dict, result):
    from app.services import librarything
    # A typed query searches on that text alone (docs/user-guide/items.md), so
    # the stored ISBN must not reach LibraryThing either.
    if (not typed and _col(item, "media_type") in librarything.BOOK_TYPES
            and _col(item, "isbn") and creds.get("librarything_token")):
        mapped = await librarything.search_covers(
            _col(item, "isbn"), creds["librarything_token"], client,
            creds.get("google_books_api_key"))
        candidates = _dedupe_by_url((result.payload if result.found else []) + (mapped.payload if mapped.found else []))
        if candidates:
            return provider_result.found("librarything", candidates)
        return provider_result.combine(
            [provider_result.no_match(result.provider) if result.found else result, mapped],
            provider="librarything",
        )
    if result.found:
        return result.with_payload(_dedupe_by_url(result.payload))
    return result


async def _bgg_candidates(
    item, query: str, client: httpx.AsyncClient, creds: dict
) -> provider_result.ProviderResult:
    """Box art from BoardGameGeek, as a `ProviderResult`. Never raises.

    A game filed from BGG knows its `bgg_id`, so the untyped search asks for
    that game's printings: its main image, then every edition with box art,
    those in the viewer's language first, so a German reader sees the German
    boxes before the American one. A typed query, or a game added by hand
    without a BGG id, searches BGG by title and offers each hit's main image.
    """
    from app import i18n
    from app.services import bgg

    token = (creds.get("bgg_api_token") or "").strip()
    if not token:
        return provider_result.no_credential(bgg.PROVIDER)
    try:
        typed = query.strip() != (_col(item, "title") or "").strip()
        bgg_id = _col(item, "bgg_id")
        candidates: list[dict] = []
        if bgg_id and not typed:
            result = await bgg.lookup_game(int(bgg_id), token, client, versions=True)
            if not result.found:
                return result
            game = result.payload
            if game.get("cover_url"):
                candidates.append({"url": game["cover_url"],
                                   "thumbnail": game.get("thumbnail_url") or game["cover_url"],
                                   "source": f"BGG · {_label(game.get('title'))}"})
            for version in bgg.versions_in_language(game.get("versions") or [],
                                                    i18n.current_locale.get()):
                label = version.get("name") or version.get("title")
                candidates.append({"url": version["cover_url"],
                                   "thumbnail": version.get("thumbnail_url") or version["cover_url"],
                                   "source": f"BGG · {_label(label, 32)}"})
        else:
            result = await bgg.search_games(query, token, client, limit=MAX_CANDIDATES)
            if not result.found:
                return result
            for game in result.payload:
                if game.get("cover_url"):
                    year = f" ({game['publish_year']})" if game.get("publish_year") else ""
                    candidates.append({"url": game["cover_url"],
                                       "thumbnail": game.get("thumbnail_url") or game["cover_url"],
                                       "source": f"BGG · {_label(game.get('title'))}{year}"})
        return provider_result.found(bgg.PROVIDER, _dedupe_by_url(candidates)[:MAX_CANDIDATES])
    except Exception:
        logger.debug("BGG cover search failed", exc_info=True)
        return provider_result.transport_failed("bgg")


def _dedupe_by_url(candidates: list[dict]) -> list[dict]:
    """Drop later candidates repeating an earlier URL, keeping the first's position.

    A later duplicate that carries `edition_isbn` lends it (and
    `edition_language`) to the kept candidate, so picking that URL still records
    the LibraryThing provenance. Never onto an exact `match == "isbn"` tile:
    Open Library editions share cover IDs, so a LibraryThing tile can repeat
    the exact tile's URL, and lending there would store "English cover from
    another edition" against the item's own edition. `label` is never copied:
    the kept tile keeps its own second line. Kept dicts are copied before any
    key is added.
    """
    kept: dict[str, dict] = {}
    for candidate in candidates:
        url = candidate.get("url")
        first = kept.get(url)
        if first is None:
            kept[url] = candidate
        elif (candidate.get("edition_isbn") and not first.get("edition_isbn")
              and first.get("match") != "isbn"):
            kept[url] = {**first, "edition_isbn": candidate["edition_isbn"],
                         "edition_language": candidate.get("edition_language")}
    return list(kept.values())


async def _tmdb_candidates(
    item, query: str, client: httpx.AsyncClient, creds: dict
) -> provider_result.ProviderResult:
    """TMDb's poster set for a film, as a `ProviderResult`. Never raises.

    Two upstream calls, because `items` stores no `tmdb_id`: find the film,
    then list its posters. `tmdb.search_movies` returns a `ProviderResult`
    whose payload is a **list** (G45), so the `[0]` unwrap below is explicit
    at this call site rather than hidden in a shared helper.

    A non-`found` search outcome is returned as it stands — that is what lets
    the picker say "TMDb rejected the configured key" instead of "no covers".
    Everything after a successful search is `found` with whatever survived:
    an empty poster list is a genuine miss, not a failure.

    Labelled by language: TMDb's poster sets are largely the same film in
    different languages and are otherwise indistinguishable at tile size.
    """
    key = (creds.get("tmdb_api_key") or "").strip()
    if not key:
        # Unreachable from the two picker routes, which check credentials
        # first — but it is the honest value, and `_search_note` still wins on
        # screen for the unconfigured case.
        return provider_result.no_credential("tmdb")
    try:
        result = await tmdb.search_movies(query, key, client, limit=5)
        # Never `if not result:` — `ProviderResult.__bool__` raises, and the
        # `except Exception` below would swallow it into a miss: green and wrong.
        if not result.found:
            return result
        results = result.payload

        hit = None
        year = _col(item, "publish_year")
        if year:
            hit = next((r for r in results if r.get("publish_year") == year), None)
        if hit is None:
            hit = results[0] if results else None
        if hit is None:
            return provider_result.found("tmdb", [])

        tmdb_id = hit.get("tmdb_id")
        if not tmdb_id:
            return provider_result.found("tmdb", [])

        posters = await tmdb.search_posters(tmdb_id, key, client, limit=MAX_CANDIDATES)
        candidates = []
        for poster in posters:
            file_path = poster.get("file_path")
            if not file_path:
                continue
            lang = poster.get("iso_639_1")
            label = f"TMDb · {lang.upper()}" if isinstance(lang, str) and lang.strip() else "TMDb"
            candidates.append({
                "url": tmdb.image_url(file_path, "w500"),
                "thumbnail": tmdb.image_url(file_path, "w185"),
                "source": label,
            })
            if len(candidates) >= MAX_CANDIDATES:
                break
        return provider_result.found("tmdb", candidates)
    except Exception:
        logger.debug("TMDb cover search failed", exc_info=True)
        return provider_result.transport_failed("tmdb")


async def _igdb_candidates(
    item, query: str, client: httpx.AsyncClient, creds: dict
) -> provider_result.ProviderResult:
    """IGDB cover art and artwork for a game, as a `ProviderResult`. Never raises.

    One upstream call. `igdb.search_game_art` returns a `ProviderResult` whose
    payload is a **list** (G45), one entry per game; this emits one candidate
    per *image*, each game's cover before its artwork. A non-`found` outcome is
    returned as it stands, so a rejected Twitch credential reaches the picker
    as a rejection rather than as an empty gallery.

    The label carries provider, which game, and cover-versus-artwork, because
    region-variant covers and key art are indistinguishable at thumbnail size.
    """
    cid = (creds.get("igdb_client_id") or "").strip()
    secret = (creds.get("igdb_client_secret") or "").strip()
    if not cid or not secret:
        # Unreachable from the routes (G49: they check both fields first), but
        # the honest value; `_search_note` is what the user actually sees.
        return provider_result.no_credential("igdb")
    try:
        result = await igdb.search_game_art(
            query, cid, secret, client,
            platform=_col(item, "platform"),
            limit=5,
        )
        # Never `if not result:` — `ProviderResult.__bool__` raises, and the
        # `except Exception` below would swallow it into `[]`: green and wrong.
        if not result.found:
            return result
        games = result.payload
        candidates = []
        for game in games:
            name = _label(game.get("title"))
            cover_id = game.get("cover_image_id")
            if cover_id:
                candidates.append({
                    "url": igdb.image_url(cover_id, "t_cover_big"),
                    "thumbnail": igdb.image_url(cover_id, "t_cover_small"),
                    "source": i18n.gettext("IGDB · %(name)s · cover") % {"name": name},
                })
            for art_id in game.get("artwork_image_ids") or []:
                candidates.append({
                    "url": igdb.image_url(art_id, "t_720p"),
                    "thumbnail": igdb.image_url(art_id, "t_screenshot_med"),
                    "source": i18n.gettext("IGDB · %(name)s · art") % {"name": name},
                })
        return provider_result.found("igdb", candidates[:MAX_CANDIDATES])
    except Exception:
        logger.debug("IGDB cover search failed", exc_info=True)
        return provider_result.transport_failed("igdb")


def _isbn13_to_isbn10_for_amazon(isbn13: str) -> str:
    """Convert ISBN-13 to ISBN-10 for Amazon image URLs."""
    from app.services.isbn import isbn13_to_isbn10
    result = isbn13_to_isbn10(isbn13)
    return result if result else isbn13


def is_allowed_cover_url(url: str) -> bool:
    """Check if a URL is from a trusted cover image domain."""
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        if parsed.scheme != "https" or not host:
            return False
        return host in ALLOWED_COVER_DOMAINS or host.endswith(ALLOWED_COVER_SUFFIXES)
    except Exception:
        return False


def _is_allowed_redirect_hop(url: str) -> bool:
    """Check if a cover download may request this redirect target."""
    if is_allowed_cover_url(url):
        return True
    try:
        parsed = urlparse(url)
        return parsed.scheme == "https" and parsed.hostname in _REDIRECT_HOP_DOMAINS
    except Exception:
        return False


async def _download_to_item(item_id: int, url: str, client: httpx.AsyncClient, *,
                            into: Staged | None = None) -> str | None:
    """Download a URL as the cover for an item. Returns relative path or None.

    With `into`, the image is kept there and nothing is written (`Staged`).
    """
    if not is_allowed_cover_url(url):
        return None
    if await _download(url, f"{item_id}.jpg", client, into=into):
        return f"covers/{item_id}.jpg"
    return None


# Open Library answers a missing cover with a 1x1 pixel, so a provider
# download needs a real floor; an upload keeps the lower MIN_COVER_SIZE.
_DOWNLOAD_MIN_SIZE = 1000


async def _download(
    url: str,
    name: str,
    client: httpx.AsyncClient,
    *,
    min_size: int = _DOWNLOAD_MIN_SIZE,
    retry_timeouts: bool = True,
    into: Staged | None = None,
) -> bool:
    """Download an image URL as `COVERS_DIR/<name>`. Returns True on success.

    The body is read with a running cap (`outbound.fetch_capped`), so nothing
    past `MAX_COVER_SIZE` is buffered, and written through `store_cover`,
    which refuses a non-image (an allow-listed host's HTML error page) and
    writes atomically. With `into`, an acceptable image goes there instead and
    nothing is written, not even the folder.

    Redirects are followed here, not by httpx, so that each address is
    checked before it is requested (G11).
    """
    try:
        target = url
        allowed = is_allowed_cover_url(target)
        for _ in range(_MAX_COVER_REDIRECTS + 1):
            if not allowed:
                logger.warning("Cover redirect to untrusted domain: %s -> %s", url, target)
                return False
            resp, content = await outbound.fetch_capped(
                client, target, max_bytes=MAX_COVER_SIZE,
                follow_redirects=False, retry_timeouts=retry_timeouts,
            )
            if not (resp.is_redirect and resp.next_request):
                break
            # httpx has already resolved a relative Location.
            target = str(resp.next_request.url)
            allowed = _is_allowed_redirect_hop(target)
        else:
            logger.warning("Cover redirect limit reached: %s -> %s", url, target)
            return False
        if resp.status_code != 200:
            logger.debug("Cover download failed for %s: HTTP %d", url, resp.status_code)
            return False
        # A hop-only host may pass a download on, but never supply the image
        final_url = str(resp.url)
        if not is_allowed_cover_url(final_url):
            logger.warning("Cover redirect to untrusted domain: %s -> %s", url, final_url)
            return False
        if content is None:
            logger.debug("Cover download rejected for %s: over %d bytes", url, MAX_COVER_SIZE)
            return False
        if into is not None:
            if not acceptable_image(content, min_size=min_size):
                logger.debug("Cover download rejected for %s: size=%d bytes or not an image", url, len(content))
                return False
            into.content = content
            return True
        return store_cover(name, content, min_size=min_size) is not None
    except Exception:
        logger.debug("Cover download error for %s", url, exc_info=True)
        return False
