"""Synopsis (description) lookup for items that are missing one.

New items get descriptions from the scan pipeline; this covers the rest —
ABS-synced ebooks whose ABS metadata has no description, and CSV imports.
"""

import logging
import re
import unicodedata

import httpx

from app import i18n
from app.database import get_db
from app.services import authors as authors_svc
from app.services import googlebooks, hardcover, item_write, openlibrary, provider_result, title_forms, title_match
from app.services import isbn as isbn_svc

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

    return any(part and title_match.contained_in_order(part, whole)
               for part in found for whole in ours)


def _volume_marks_agree(query_title: str, found_title: str) -> bool:
    """False when both titles hold a volume mark and one of the found title's is
    not in ours. In a long title one differing word would pass the word rule."""
    ours, found = (set(_VOLUME_MARK.findall(_title_words(t)))
                   for t in (query_title, found_title))
    return not ours or found <= ours


def _title_close_enough(query_title: str, found_title: str | None) -> bool:
    """The last chance of an answer for an item with no author, and never a yes
    (`usable_answers`): most of the found title's significant words must appear in
    our (de-slugged) title, and its numbers and volume marks must be ours."""
    query_words = set(_title_words(query_title).split())
    found_words = [w for w in _title_words(found_title or "").split() if w not in _STOPWORDS]
    if not found_words:
        return False
    if not _numbers_agree(query_title, found_title) or not _volume_marks_agree(query_title, found_title):
        return False
    hits = sum(1 for w in found_words if w in query_words)
    return hits / len(found_words) >= 0.7


def _isbn13s(isbns) -> set[str]:
    """The valid ones of some ISBNs, each as an ISBN-13."""
    return {pair[0] for isbn in isbns if (pair := isbn_svc.canonical_isbn_pair(isbn))}


def _without_authors(title: str, authors: str | None) -> list[str]:
    """The words of a title made from a file name that are no part of an author's name."""
    names = {word for name in (authors or "").split(",") for word in authors_svc.normalize(name)}
    return [word for word in _title_words(title).split() if word not in names]


def _fullest_title(answer: dict) -> str:
    return answer.get("work_title_with_subtitle") or answer.get("title") or ""


def usable_answers(answers: list[dict], title: str, authors: str | None, *,
                   isbn: str | None = None, subtitle: str | None = None,
                   series_name: str | None = None) -> list[dict]:
    """The answers of one provider's search whose synopsis may be the item's, in
    the provider's order. The arguments after `answers` are the item's own fields.

    An answer by another author is dropped, whatever its title or ISBN. Each of the
    others is judged once (`judge`): yes, no, or None for "cannot tell". All titles
    are read without an edition in brackets at the end (`title_match.plain_title`).

    - If any is a yes, only those are returned, also when none of them has a text. A
      record of the right book exists, so an unsure answer is probably another one.
    - Otherwise the unsure ones are, except those that share the item's main title
      while the answers, refused ones included, hold a second book of that title
      which could be meant as well (`title_match.no_other_fits`).
    - If that leaves none, the ones that hold the title in another form
      (`title_forms.is_form_of`).
    """
    search_title = _searchable_title(title)
    from_file_name = search_title != title.strip()

    def plain(name: str) -> str:
        return title_match.plain_title(name, series_name)

    our_names = [plain(name) for name in title_match.names(title_match.plain_title(search_title), subtitle)]
    ours = our_names[-1]
    isbns = _isbn13s([isbn])

    def judge(answer: dict) -> bool | None:
        if isbns & _isbn13s(answer.get("isbns") or []):
            return True
        bare, whole = plain(answer.get("title") or ""), plain(_fullest_title(answer))
        # Each side with and without its subtitle, and any two may refuse. This
        # comes before the other names, because the text belongs to the work: an
        # edition of volume 2 may bear the name of volume 1.
        if any(title_match.another_of_the_series(a, b, series_name) or title_match.another_number(a, b)
               for a in our_names for b in {bare, whole}):
            return False
        if title_match.search_title_agrees(ours, map(plain, answer.get("other_titles") or [])):
            # Unless the work names another volume itself, with more words or numbers.
            mains = [title_match.split_subtitle(name)[0] for name in (ours, whole)]
            return not (title_match.volumes_differ(ours, whole) or title_match.another_number(*mains))
        if from_file_name and (words := _without_authors(search_title, authors)):
            stored = _title_words(subtitle).split() if len(our_names) == 2 else []
            found = _title_words(whole).split()
            if found == words + stored:
                return True
            if found == words:
                return None  # the stored subtitle is missing
        same = title_match.names_one_book(ours, whole, series_name)
        if same is not False:
            return same
        if title_match.search_title_agrees(ours, map(plain, answer.get("titles") or [])):
            return None  # an edition's bare title, which its subtitle may take back
        # Without an author nothing else speaks for the book.
        return None if not authors and _title_close_enough(search_title, bare) else False

    def place(name: str) -> tuple[str, tuple[str, str]]:
        main, tail = title_match.split_subtitle(name)
        return title_match.fold_title(main), title_match.place_keys(tail, series_name)

    judged = [(answer, judge(answer)) for answer in answers
              if authors_svc.matches(authors, answer.get("authors"))]
    if sure := [answer for answer, same in judged if same]:
        return sure
    main, keys = place(ours)
    placed = [(answer, same, *place(plain(_fullest_title(answer)))) for answer, same in judged]
    known = [their_keys for *_, their_main, their_keys in placed if their_main == main]
    unsure = [answer for answer, same, their_main, their_keys in placed
              if same is None and (their_main != main
                                   or title_match.no_other_fits(keys, their_keys, known))]
    return unsure or (_in_another_form(answers, ours, authors) if authors else [])


def _in_another_form(answers: list[dict], title: str, authors: str) -> list[dict]:
    """The answers that `openlibrary.find_book` takes for a title in another form.
    Only Open Library's answers say what an edition is called, so no other has any."""
    by_author = [answer for answer in answers if authors_svc.matches(authors, answer.get("authors"))
                 or authors_svc.in_another_script(authors, answer.get("authors"))]
    return [answer for answer in by_author if title_forms.is_form_of(
        title, answer, [other for other in by_author if other is not answer])]


async def fetch_description(isbn: str | None, title: str | None, authors: str | None,
                            client: httpx.AsyncClient, hc_token: str | None = None,
                            google_api_key: str | None = None,
                            subtitle: str | None = None,
                            series_name: str | None = None,
                            refused: list[str] | None = None,
                            failed: list[str] | None = None) -> str | None:
    """Find a description via Google Books (ISBN), then Hardcover (when a
    token is configured), then Open Library work search, then Google Books
    title/author search. Returns None if nothing credible is found.

    `usable_answers` picks from what each search returns, and the first of them
    with a text wins. When none has one, the next provider is asked. The item's
    stored `subtitle` and `series_name` are read there; no search asks for them.
    The answer to the ISBN is not checked.

    `refused`, a list the caller hands in, gets the title of each answer that had a
    text and was not used, in the order met (`closest_answer`). Only answers by the
    item's author count, so nothing is named for an item without one. Open Library
    is left out: it would cost a request to learn whether its answer has a text.

    `failed`, a list the caller hands in, gets the provider's name for each request
    that was not answered (`provider_result.unanswered`, or a transport error), so
    that None can be told from "nobody has one" (`miss_message`).

    Hardcover sits early in the chain because Google Books' anonymous quota
    is per-IP and exhausts under bulk backfills, and Open Library work
    records are frequently description-less even when the search matches."""
    if isbn:
        answered = await googlebooks.lookup(isbn, client, api_key=google_api_key)
        if failed is not None and provider_result.unanswered(answered):
            failed.append(answered.provider)
        meta = answered.payload
        if meta and meta.get("description"):
            return meta["description"]

    if not title:
        return None
    search_title = _searchable_title(title)
    first_author = (authors or "").split(",")[0].strip() or None

    def usable(answers: list[dict]) -> list[dict]:
        return usable_answers(answers, title, authors, isbn=isbn, subtitle=subtitle,
                              series_name=series_name)

    def key(name: str) -> str:
        return title_match.title_key(title_match.plain_title(name, series_name))

    own = {key(name) for name in title_match.names(search_title, subtitle)}

    def note(provider: str) -> None:
        if failed is not None:
            failed.append(provider)

    def first_text(answers: list[dict]) -> str | None:
        for res in usable(answers):
            if res.get("description"):
                return res["description"]
        if refused is not None and authors:
            refused.extend(
                name for res in answers if res.get("description")
                and authors_svc.matches(authors, res.get("authors"))
                and key(name := _fullest_title(res)) not in own)
        return None

    if hc_token:
        try:
            query = f"{search_title} {first_author}" if first_author else search_title
            results = await hardcover.search_books(query, client, token=hc_token, for_match=True,
                                                   failed=failed)
            if desc := first_text(results):
                return desc
        except httpx.HTTPError:
            logger.debug("Hardcover synopsis search failed for %r", title)
            note("hardcover")

    try:
        # A title with a note in brackets, or with the name of a volume, is asked a
        # second time without it, as `openlibrary.find_book` does.
        answers: list[dict] = []
        for question in filter(None, (search_title, title_forms.shorter(search_title))):
            unanswered: list[str] = []
            answers = usable(await openlibrary.search_by_title_author(
                question, first_author, client, failed=unanswered))
            if failed is not None:
                failed.extend(unanswered)
            if answers or unanswered:
                break
        for res in answers:
            work_key = res.get("work_key")
            if not work_key:
                continue
            desc = await openlibrary.get_work_description(work_key, client, failed=failed)
            if desc:
                return desc
    except httpx.HTTPError:
        logger.debug("Open Library synopsis search failed for %r", title)
        note("openlibrary")

    try:
        results = await googlebooks.search_by_title_author(
            search_title, first_author, client, api_key=google_api_key, failed=failed
        )
        if desc := first_text(results):
            return desc
    except httpx.HTTPError:
        logger.debug("Google Books synopsis search failed for %r", title)
        note("google")

    return None


def miss_message(failed: list[str]) -> str:
    """What to say when `fetch_description` found no text. `failed` is its list."""
    if failed:
        return i18n.gettext("Not every source answered, so there may still be a synopsis. Try again later.")
    return i18n.gettext("No synopsis found")


def closest_answer(refused: list[str]) -> str | None:
    """The sentence that names the first of the titles `fetch_description` refused."""
    if not refused:
        return None
    return i18n.gettext("The closest answer was “%(title)s”. Its title is different, "
                        "so its synopsis was not used.") % {"title": refused[0]}


_READ = ("SELECT isbn, title, subtitle, series_name, authors, media_type, description "
         "FROM items_live WHERE id = ?")


def read(item_id: int):
    """What a lookup for the item needs and `store_if_empty` compares, or `None`
    when the item is gone or in Trash. Opens its own connection."""
    with get_db() as db:
        return db.execute(_READ, (item_id,)).fetchone()


def store_if_empty(item_id: int, seen, text: str | None) -> bool:
    """Store a found synopsis, if the item still has none and is still the one
    `seen` (`read`'s answer) looked up. True when the item has a synopsis
    afterwards, a person's own included.

    Call it after a search that found nothing too, without a `text`: a person may
    have typed one meanwhile. That writes nothing, so it does not wait for the lock.

    The lookup takes seconds, so the item is read again under the write lock
    that covers the write (G18). A changed series name does not count: it names no
    other book. It opens its own connection: call it outside any other `get_db()`
    block with a statement on it (G112).
    """
    if not text:
        now = read(item_id)
        return bool(now and now["description"])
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
