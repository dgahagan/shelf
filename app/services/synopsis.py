"""Synopsis (description) lookup for items that are missing one.

New items get descriptions from the scan pipeline; this covers the rest —
ABS-synced ebooks whose ABS metadata has no description, and CSV imports.
"""

import logging
import re
import unicodedata

import httpx

from app.database import get_db
from app.services import authors as authors_svc
from app.services import googlebooks, hardcover, item_write, openlibrary, title_match

logger = logging.getLogger(__name__)

# Media types the book-metadata sources can answer for. Games/movies get
# descriptions from IGDB/TMDb at scan time and aren't backfilled here.
SYNOPSIS_MEDIA_TYPES = ("book", "ebook", "audiobook")


_STOPWORDS = frozenset({"the", "a", "an", "of", "and", "to", "in", "for"})


def _searchable_title(title: str) -> str:
    """ABS-synced ebooks often carry filename-slug titles
    ('mark-hatmaker-no-holds-barred-fighting', 'Winter_Time_Camping') that
    no search index can match — convert separators to spaces."""
    t = title.strip()
    if " " not in t and re.search(r"[-_]", t):
        t = re.sub(r"[-_]+", " ", t).strip()
    return t


# Written out before the split: a free-standing Japanese voicing mark belongs to
# its letter, and an enclosed sign stands for the first, middle or last volume.
_WRITTEN_OUT = str.maketrans({
    "\u309b": "\u3099", "\u309c": "\u309a",
    "\u32a4": "上", "\u32a5": "中", "\u32a6": "下",
})

# The first, middle or last volume of a Japanese or Chinese title.
_VOLUME_MARK = re.compile(r"([上中下])巻?(?!\S)")


def _title_words(title: str) -> str:
    """A title as `title_match.title_key` words, split at every sign.

    The signs become spaces before the key is made, because the key alone drops
    them: "No-Holds-Barred" would be one word, and a title made from a file name
    holds three. The split goes by Unicode category. `\\W` would cut a Hindi word
    at its vowel signs.
    """
    out = []
    for c in title.translate(_WRITTEN_OUT):
        written_out = unicodedata.normalize("NFKC", c)
        if "\u2044" in written_out:  # a fraction: "7\u00bd" holds 7, 1 and 2, not 712
            out.append(f" {written_out} ")
        else:
            out.append(c)
    return title_match.title_key("".join(
        " " if unicodedata.category(c)[0] in "PSZ" else c for c in "".join(out)))


def _numbers_agree(query_title: str, found_title: str) -> bool:
    """False when both titles hold numbers and the found title's are not in ours.

    They must be there in the same order, so "Volume 2 Part 1" is not "Volume 1
    Part 2". Ours may hold more: a file name often carries a year. Each title is
    read twice, as it stands and with its thousands separators taken out, so
    "20,000" is 20 and 0 or 20000. One reading of the found title has to fit.
    """
    ours, found = (
        [title_match.key_numbers(_title_words(t))
         for t in (title, title_match._GROUPED.sub("", title))]
        for title in (query_title, found_title))
    if not any(ours) or not found[0]:
        return True

    def in_order(part: list[str], whole: list[str]) -> bool:
        rest = iter(whole)
        return bool(part) and all(number in rest for number in part)

    return any(in_order(part, whole) for part in found for whole in ours)


def _volume_marks_agree(query_title: str, found_title: str) -> bool:
    """False when both titles hold a volume mark and one of the found title's is
    not in ours. In a long title one differing word would pass the word rule."""
    ours, found = (set(_VOLUME_MARK.findall(_title_words(t)))
                   for t in (query_title, found_title))
    return not ours or found <= ours


def _title_close_enough(query_title: str, found_title: str | None) -> bool:
    """Fallback guard for items with no author metadata: most of the found
    title's significant words must appear in our (de-slugged) title, and its
    numbers and volume marks must be ours."""
    query_words = set(_title_words(query_title).split())
    found_words = [w for w in _title_words(found_title or "").split() if w not in _STOPWORDS]
    if not found_words:
        return False
    if not _numbers_agree(query_title, found_title) or not _volume_marks_agree(query_title, found_title):
        return False
    hits = sum(1 for w in found_words if w in query_words)
    return hits / len(found_words) >= 0.7


def _result_ok(authors: str | None, query_title: str, res: dict,
               subtitle: str | None = None) -> bool:
    """Accept a search result: author match when we have an author,
    strict title overlap when we don't.

    Another book of the same series (`title_match.another_of_the_series`) is refused
    first, whatever its author. `subtitle` is the item's stored one. Each side is
    read with and without its separate subtitle (`title_match.names`), and any two
    names may refuse.

    Without an author, an answer called exactly "title: subtitle" is the item too.
    """
    ours = title_match.names(query_title, subtitle)
    found = [name for name in (res.get("title"), res.get("work_title_with_subtitle")) if name]
    if any(title_match.another_of_the_series(a, b) for a in ours for b in found):
        return False
    if authors:
        return authors_svc.matches(authors, res.get("authors"))
    whole = title_match.fold_title(ours[-1]) if len(ours) == 2 else ""
    if whole and any(title_match.fold_title(name) == whole for name in found):
        return True
    return _title_close_enough(query_title, res.get("title"))


async def fetch_description(isbn: str | None, title: str | None, authors: str | None,
                            client: httpx.AsyncClient, hc_token: str | None = None,
                            google_api_key: str | None = None,
                            subtitle: str | None = None) -> str | None:
    """Find a description via Google Books (ISBN), then Hardcover (when a
    token is configured), then Open Library work search, then Google Books
    title/author search. Returns None if nothing credible is found.
    `subtitle`, the item's stored one, only refuses answers (`_result_ok`): no
    search asks for it, and the ISBN answer is not checked.

    Hardcover sits early in the chain because Google Books' anonymous quota
    is per-IP and exhausts under bulk backfills, and Open Library work
    records are frequently description-less even when the search matches."""
    if isbn:
        meta = (await googlebooks.lookup(isbn, client, api_key=google_api_key)).payload
        if meta and meta.get("description"):
            return meta["description"]

    if not title:
        return None
    search_title = _searchable_title(title)
    first_author = (authors or "").split(",")[0].strip() or None

    if hc_token:
        try:
            query = f"{search_title} {first_author}" if first_author else search_title
            for res in await hardcover.search_books(query, client, token=hc_token):
                if _result_ok(authors, search_title, res, subtitle) and res.get("description"):
                    return res["description"]
        except httpx.HTTPError:
            logger.debug("Hardcover synopsis search failed for %r", title)

    try:
        results = await openlibrary.search_by_title_author(search_title, first_author, client)
        for res in results:
            if not _result_ok(authors, search_title, res, subtitle):
                continue
            work_key = res.get("work_key")
            if not work_key:
                continue
            desc = await openlibrary.get_work_description(work_key, client)
            if desc:
                return desc
    except httpx.HTTPError:
        logger.debug("Open Library synopsis search failed for %r", title)

    try:
        results = await googlebooks.search_by_title_author(
            search_title, first_author, client, api_key=google_api_key
        )
        for res in results:
            if _result_ok(authors, search_title, res, subtitle) and res.get("description"):
                return res["description"]
    except httpx.HTTPError:
        logger.debug("Google Books synopsis search failed for %r", title)

    return None


_READ = ("SELECT isbn, title, subtitle, authors, media_type, description "
         "FROM items_live WHERE id = ?")


def read(item_id: int):
    """What a lookup for the item needs and `store_if_empty` compares, or `None`
    when the item is gone or in Trash. Opens its own connection."""
    with get_db() as db:
        return db.execute(_READ, (item_id,)).fetchone()


def store_if_empty(item_id: int, seen, text: str) -> bool:
    """Store a found synopsis, if the item still has none and is still the one
    `seen` (`read`'s answer) looked up. True when the item has a synopsis
    afterwards, a person's own included.

    The lookup takes seconds, so the item is read again under the write lock
    that covers the write (G18). It opens its own connection: call it outside
    any other `get_db()` block with a statement on it (G112).
    """
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        now = db.execute(_READ, (item_id,)).fetchone()
        if now is None:
            return False
        if now["description"]:
            return True
        if any(now[c] != seen[c] for c in ("isbn", "title", "subtitle", "authors", "media_type")):
            return False  # the text belongs to the old values
        item_write.update_item_fields(db, item_id, {"description": text})
    return True
