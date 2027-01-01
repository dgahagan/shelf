import logging
import re

import httpx

from app.services import authors as authors_svc
from app.services import isbn as isbn_svc
from app.services import outbound, provider_result, title_forms, title_match, volume_check
from app.services.bib_normalize import to_iso639_1
from app.services.provider_fields import first_text, first_whole, objects, record, text, texts, whole

logger = logging.getLogger(__name__)

# Open Library grants 3 req/s only to requests identifying themselves with an
# app name AND contact information (https://openlibrary.org/developers/api);
# without it the published rate is 1 req/s. A public project URL only — never
# a personal email — this directory is subtree-published to a public repo.
USER_AGENT = "Shelf/1.0 (+https://github.com/dgahagan/shelf)"

# Each author name is its own request, paced at HOST_RATE_LIMITS
# ["openlibrary.org"] (0.34 s), so five authors add at most four requests
# (~1.36 s) to an interactive scan. Pacing is per host, so fetching them
# concurrently would not be faster.
MAX_AUTHORS = 5

# Keys are spliced into the request URL, so only these shapes are fetched.
WORK_KEY = re.compile(r"/works/OL\d+W", re.ASCII)
AUTHOR_KEY = re.compile(r"/authors/OL\d+A", re.ASCII)


async def _rate_limit():
    await outbound.acquire("openlibrary.org")


async def lookup(isbn: str, client: httpx.AsyncClient) -> provider_result.ProviderResult:
    """Look up a book by ISBN via Open Library.

    Never raises: the request and the response parse are each wrapped in
    their own catch-all handler, matching `googlebooks.lookup`'s contract —
    this sits in the ISBN cascade (`items_common._lookup_metadata`), which
    stopped wrapping its legs in `except Exception` when the clients started
    returning outcomes, so nothing above here would catch one.

    Returns a `ProviderResult`: `found("openlibrary", metadata)` on a real
    hit; `no_match` for a 200 with no usable title, an unreadable body, or any
    other non-200, non-429, non-5xx status; `rate_limited` for a 429;
    `transport_failed` for a 5xx (carrying its status) or a dead socket or
    timeout on the *edition* request. The follow-up
    requests never undo the hit: a failed work fetch leaves both `authors`
    and `description` unset, and a failed author request drops only that
    author's name while the others are kept.
    """
    await _rate_limit()
    try:
        resp = await client.get(
            f"https://openlibrary.org/isbn/{isbn}.json",
            headers={"User-Agent": USER_AGENT},
            follow_redirects=False,
        )
        # `/isbn/…` answers with a redirect to the edition: paced like the rest.
        resp = await outbound.follow(client, resp)
    except httpx.HTTPError:
        logger.debug("Open Library lookup failed for ISBN %s: transport error", isbn, exc_info=True)
        return provider_result.transport_failed("openlibrary")

    classified = provider_result.classify_response("openlibrary", resp)
    if classified is not None:
        logger.debug("Open Library lookup failed for ISBN %s: HTTP %d", isbn, resp.status_code)
        return classified

    # The response parse is wrapped in its own catch-all, as
    # `googlebooks.lookup` does: this sits in the ISBN cascade
    # (`items_common._lookup_metadata`), which no longer wraps its legs, so an
    # unexpected body shape here would otherwise 500 the scan instead of
    # falling through to the next source.
    try:
        data = resp.json()
        title = text(data.get("title"))
        if not title:
            return provider_result.no_match("openlibrary", status=resp.status_code)

        result = {
            "title": title,
            "subtitle": text(data.get("subtitle")),
            "publisher": first_text(data.get("publishers")),
            "page_count": whole(data.get("number_of_pages")),
            "isbn10": first_text(data.get("isbn_10")),
        }

        # Extract publish year
        pub_date = text(data.get("publish_date")) or ""
        year_match = re.search(r"(\d{4})", pub_date)
        if year_match:
            result["publish_year"] = int(year_match.group(1))

        # Cover ID for URL construction
        cover_id = first_whole(data.get("covers"))
        if cover_id:
            result["cover_id"] = cover_id

        # Edition language, e.g. [{"key": "/languages/ger"}] -> "de"
        language = first_text([entry.get("key") for entry in objects(data.get("languages"))])
        if language:
            from app.services.national import to_iso639_1

            lang = to_iso639_1(language)
            if lang:
                result["language"] = lang
    except Exception:
        logger.debug("Open Library lookup: malformed response for ISBN %s", isbn, exc_info=True)
        return provider_result.no_match("openlibrary", status=resp.status_code)

    # Author and description are a *second and third* request each. They stay
    # outside the parse guard on purpose: a dead socket on the works/author
    # chain must not turn an edition we already hold into "no such book"
    # (G47). The edition is already a hit — a failed enrichment costs fields,
    # not the result.
    try:
        # The work record backs both the author chain and the description, so
        # fetch it once and share it. Two requests for the same document cost
        # a round trip plus a rate limiter gate on every ISBN add.
        work_key = _work_key(data)
        work = await _fetch_work(work_key, client) if work_key else None

        joined = authors_svc.join_names(await _resolve_authors(data, work, client))
        if joined:
            result["authors"] = joined

        desc = _work_description(work)
        if desc:
            result["description"] = desc
    except Exception:
        logger.debug("Open Library enrichment failed for ISBN %s", isbn, exc_info=True)

    return provider_result.found("openlibrary", result, status=resp.status_code)


def _work_key(edition_data: dict) -> str | None:
    """The key of the edition's primary work (e.g. '/works/OL27448W'), if any.

    A malformed key is no work, so the edition's own authors are read instead.
    """
    keys = texts([work.get("key") for work in objects(edition_data.get("works"))])
    return next((key for key in keys if WORK_KEY.fullmatch(key)), None)


async def _fetch_work(work_key: str, client: httpx.AsyncClient, *,
                      failed: list[str] | None = None) -> dict | None:
    """Fetch a work record (e.g. '/works/OL27448W'). Returns the object or None.

    The key is spliced into the URL, so a malformed one gets no request. A
    body that is not a JSON object is None too, without a raise (G47): the
    synopsis path calls this and catches only `httpx.HTTPError`. A transport
    error still raises.

    `failed`, a list the caller hands in, gets "openlibrary" for any status but
    200 and 404. A 404 is an answer.
    """
    if not isinstance(work_key, str) or not WORK_KEY.fullmatch(work_key):
        return None
    await _rate_limit()
    resp = await client.get(
        f"https://openlibrary.org{work_key}.json",
        headers={"User-Agent": USER_AGENT},
        follow_redirects=False,
    )
    resp = await outbound.follow(client, resp)
    if resp.status_code != 200:
        if failed is not None and resp.status_code != 404:
            failed.append("openlibrary")
        return None
    try:
        work = resp.json()
    except (ValueError, RecursionError):
        return None
    return work if isinstance(work, dict) else None


def _author_keys(edition_data: dict, work: dict | None) -> list[str]:
    """Usable author keys in payload order, repeats dropped, at most MAX_AUTHORS.

    An edition with no work of its own supplies its own `{"key": ...}`
    entries; otherwise the work's entries are read, which nest the key as
    `{"author": {"key": ...}}` (or occasionally carry it directly).
    """
    if _work_key(edition_data) is None:
        entries = objects(edition_data.get("authors"))
    elif work:
        entries = objects(work.get("authors"))
    else:
        return []

    keys: list[str] = []
    for entry in entries:
        candidates = texts([record(entry.get("author")).get("key"), entry.get("key")])
        key = next((k for k in candidates if AUTHOR_KEY.fullmatch(k)), None)
        if key and key not in keys:
            keys.append(key)
    return keys[:MAX_AUTHORS]


async def _resolve_authors(edition_data: dict, work: dict | None,
                           client: httpx.AsyncClient) -> list[str | None]:
    """Resolve every author name, in payload order.

    Each request is isolated: `_fetch_author_name` does not catch transport
    errors itself, and without this guard one dead socket would propagate to
    `lookup`'s enrichment handler and drop every name, not just its own (G47).
    """
    names: list[str | None] = []
    for key in _author_keys(edition_data, work):
        try:
            names.append(await _fetch_author_name(key, client))
        except Exception:
            logger.debug("Open Library author fetch failed for %s", key, exc_info=True)
    return names


async def _fetch_author_name(author_key: str, client: httpx.AsyncClient) -> str | None:
    if not isinstance(author_key, str) or not AUTHOR_KEY.fullmatch(author_key):
        return None
    await _rate_limit()
    resp = await client.get(
        f"https://openlibrary.org{author_key}.json",
        headers={"User-Agent": USER_AGENT},
        follow_redirects=False,
    )
    resp = await outbound.follow(client, resp)
    if resp.status_code != 200:
        return None
    return text(resp.json().get("name"))


def _work_description(work: dict | None) -> str | None:
    """Pull the description out of a work record, which Open Library returns
    either as a plain string or as a {type, value} object. Anything else is
    no description."""
    if not work:
        return None
    desc = work.get("description")
    return text(desc.get("value") if isinstance(desc, dict) else desc)


async def get_work_description(work_key: str, client: httpx.AsyncClient, *,
                               failed: list[str] | None = None) -> str | None:
    """Fetch a work record (e.g. '/works/OL27448W') and return its description.
    `failed` is `_fetch_work`'s."""
    return _work_description(await _fetch_work(work_key, client, failed=failed))


# `editions` holds one edition of each work, the one that fits the query and
# `lang` best. Its publisher, year and cover are its own; `publisher`,
# `language`, `isbn` and `cover_i` of the work are pools over all editions.
# No field gives an edition's number of pages.
_SEARCH_FIELDS = ("key,title,subtitle,author_name,first_publish_year,publisher,cover_i,isbn,"
                  "number_of_pages_median,language,edition_count,editions,editions.isbn,"
                  "editions.title,editions.subtitle,editions.publisher,editions.publish_year,"
                  "editions.language,editions.cover_i")

# Only works, and only editions, that have an ISBN. Without it Open Library
# often prefers a scanned edition from before ISBNs: 34 of 60 works by Agatha
# Christie came with such an edition, and with it all 60 had one with an ISBN,
# in the same order of works. The API page does not mention the parameter;
# seen on 2027-01-01 (G342).
_WITH_ISBN = {"isbn": "*"}


async def search_books(query: str, client: httpx.AsyncClient, limit: int = 10,
                        lang: str = "en") -> provider_result.ProviderResult:
    """Search Open Library by title, returning a `ProviderResult`
    (`provider="openlibrary"`) whose payload is a **list** of book summaries
    (G45 — a list, not a dict, unlike the ISBN-lookup clients).

    It asks for editions with an ISBN. Only when nothing at all is found does it
    ask once more without that wish, so a book from before ISBNs is still shown.
    """
    result = await _search({"q": query, **_WITH_ISBN}, client, limit, lang)
    if result.outcome == "no_match":
        result = await _search({"q": query}, client, limit, lang)
    return result


async def search_by_title_author(title: str, author: str | None, client: httpx.AsyncClient,
                                 limit: int = 5, lang: str = "en", *,
                                 with_isbn: bool = False,
                                 failed: list[str] | None = None) -> list[dict]:
    """Field-scoped search — Open Library matches the title itself (including
    alternate titles, so '1984' finds 'Nineteen Eighty-Four'). It matches words,
    not whole titles, so another volume or a longer title can come first, and
    adaptations and study guides of famous titles rank high. A caller that
    stores anything from an answer must go through `find_book`, which checks its
    author and its title. `synopsis.py` stores no ISBN and has its own check.

    Deliberately kept on the old `list[dict]` (`[]`-on-anything-wrong)
    contract, unlike `search_books`.

    `with_isbn` asks only for works and editions that have an ISBN. `failed`, a
    list the caller hands in, gets "openlibrary" when the search was not
    answered (`provider_result.unanswered`).
    """
    params = {"title": title}
    if author:
        params["author"] = author
    if with_isbn:
        params |= _WITH_ISBN
    result = await _search(params, client, limit, lang)
    if failed is not None and provider_result.unanswered(result):
        failed.append(result.provider)
    return result.payload or []


async def find_book(title: str, authors: str | None, client: httpx.AsyncClient, *,
                    lang: str = "en", refused_isbn13: str | None = None,
                    ) -> tuple[list[dict], list[dict]]:
    """`(answers, by the author)` of a title search for one book that is stored.

    `answers` are those `answers_for` lets through, best first. The second list
    holds every answer by the author, refused ones too, so that a caller can
    tell "declined" from "nothing found". The first search asks for editions
    with an ISBN. Only when it gives no answer does a second one ask without
    that wish: for a book from before ISBNs. An answer that is one of several
    books the title may mean (`_one_of_several`) is refused.

    When both gave nothing, the answers are read again for another form of the
    title (`_in_another_form`), and then one last search asks for a shorter one
    (`title_forms.shorter`). Its answers are judged by the whole title too.

    An author whose name stands there in two scripts is his (`authors.in_two_scripts`),
    but then the edition has to be in the search language: such records are often of a
    translation with the same title ("Vinland Saga (1)" in French).

    For a row that names one volume no answer may be a book with several
    (`volume_check.refuses`). When the strict rules found only such books, the answers
    are read again at once, because the right volume is often among them.
    """
    if volume_check.contradicts_itself(title):
        return [], []
    first_author = (authors or "").split(",")[0].strip() or None
    seen: list[dict] = []
    found: list[dict] = []
    shorter = title_forms.shorter(title)
    for question, with_isbn in ((title, True), (title, False), (shorter, True)):
        if question is None:
            break
        if question is shorter and (answers := _in_another_form(
                title, authors, found, lang=lang, refused_isbn13=refused_isbn13)):
            return answers, seen
        failed: list[str] = []
        results = await search_by_title_author(
            question, first_author, client, lang=lang, with_isbn=with_isbn, failed=failed)
        found += results
        matches = [r for r in results if _is_by(authors, r)]
        answers = answers_for(title, matches, has_author=bool(first_author),
                              refused_isbn13=refused_isbn13)
        seen += matches
        accepted = len(answers)
        answers = [a for a in answers if (authors_svc.matches(authors, a.get("authors")) or _speaks(lang, a))
                   and not volume_check.refuses(title, a, matches)]
        sure = [a for a in answers if not _one_of_several(title, a, matches)]
        if sure:
            return sure, seen
        # Several books of this title: another question does not make them fewer.
        if answers:
            return [], seen
        if accepted and (answers := _in_another_form(
                title, authors, found, lang=lang, refused_isbn13=refused_isbn13)):
            return answers, seen
        if failed:  # no answer at all: the next question would meet the same
            break
    return _in_another_form(title, authors, found, lang=lang, refused_isbn13=refused_isbn13), seen


def _is_by(authors: str | None, result: dict) -> bool:
    return authors_svc.matches(authors, result.get("authors")) or authors_svc.in_two_scripts(
        authors, result.get("authors"))


def _in_another_form(title: str, authors: str | None, results: list[dict], *, lang: str,
                     refused_isbn13: str | None) -> list[dict]:
    """The `results` that are the book under a title written in another way.

    `title_forms.is_form_of` needs an author. One whose name is in another script
    counts as his here ("岸本斉史"): the search asked for the author, and Open Library
    knows both spellings, but shows one.
    """
    if not (authors or "").strip():
        return []
    by_author = [r for r in results if _is_by(authors, r)
                 or authors_svc.in_another_script(authors, r.get("authors"))]
    return [r for r in by_author
            if _speaks(lang, r) and _has_not(refused_isbn13, r)
            and (title_forms.is_form_of(title, r, [
                other for other in by_author if other.get("work_key") != r.get("work_key")])
                 or _agrees_whole(title, r))
            and not volume_check.refuses(title, r, by_author)
            and not _one_of_several(title, r, by_author)]


# The start of an ISBN-13 from the countries where a language is spoken.
_ISBN_AREAS = {"en": ("9780", "9781", "9798"), "de": ("9783",), "fr": ("9782", "97910"),
               "it": ("97888", "97912"), "es": ("97884", "97913"), "nl": ("97890", "97894"),
               "pl": ("97883",), "pt": ("97885", "978972", "978989"), "hu": ("978615", "978963"),
               "ja": ("9784",), "zh": ("9787", "978957", "978986", "978626"), "ru": ("9785",)}


def _speaks(lang: str, result: dict) -> bool:
    """Whether the edition of a `result` is in the language `lang`.

    Open Library does not always say. Then its ISBN must come from where the language
    is spoken. The word for a volume counts always: "Saga, Tome 1" is not English.
    """
    if title_forms.speaks_another_language((result.get("isbn_titles") or [""])[-1], lang):
        return False
    if languages := result.get("languages"):
        return lang in [to_iso639_1(code) for code in languages]
    isbn13 = (isbn_svc.canonical_isbn_pair(result.get("isbn")) or ("",))[0]
    return isbn13.startswith(_ISBN_AREAS.get(lang, ("none",)))


def best_answer(answers: list[dict], lang: str) -> dict | None:
    """The first of `find_book`'s answers with an edition in the language `lang`, so that
    a translation does not win by standing first, or else the first one."""
    return next((a for a in answers if lang in [to_iso639_1(code) for code in a.get("languages") or []]),
                answers[0] if answers else None)


def _agrees_whole(title: str, result: dict) -> bool:
    """Whether the fullest name of the edition is `title` by the strict rules. Not for a
    volume, where `title_forms` also looks at the other answers."""
    return not title_forms.volume(title) and not result.get("edition_contradicts_work") and _is_called(
        title, (result.get("isbn_titles") or [])[-1:])


def _record_names(found: dict) -> list[str]:
    """The names of a work or an edition: its title, alone and with its subtitle."""
    title, subtitle = text(found.get("title")), text(found.get("subtitle"))
    return [] if title is None else title_match.names(title, subtitle)


# What a search answer says about one edition. All of it comes from the same one.
_NO_EDITION = {"isbn": None, "publisher": None, "publish_year": None, "page_count": None,
               "languages": [], "cover_url": None}


def without_edition(answer: dict) -> dict:
    """A copy of `answer` with only what is true of every edition of the work."""
    return {**answer, **_NO_EDITION}


def _one_of_several(title: str, answer: dict, results: list[dict]) -> bool:
    """Whether `results` hold two different books of the author of `answer` that
    `title` fits equally well.

    Open Library has works that are all called "Dune", and only their subtitle, or
    that of their edition, says which book each one is. A row that is called "Dune"
    and nothing more may then be any of them, `answer` too when it has no subtitle.
    Two records of one book do not contradict each other, and then nothing is refused.
    """
    if title_match.names_a_book_of_its_own(title):
        return False
    named = []
    for result in results:
        if not (authors_svc.matches(answer.get("authors"), result.get("authors"))
                or authors_svc.matches(result.get("authors"), answer.get("authors"))):
            continue
        # The work's own subtitle says it, and only without one that of its edition.
        names = (result.get("work_title_with_subtitle"), *result.get("other_titles", ()))
        at, name = next(((i, n) for i, n in enumerate(names)
                         if n and title_match.names_a_book_of_its_own(n)), (None, None))
        if name and _is_called(title, result.get("titles", ())):
            named.append((name, at == 0, result.get("languages") or []))
    # Two editions alone prove nothing: one book is sold with several subtitles
    # ("A Dragon Tattoo Story").
    return any(title_match.subtitles_contradict(a, b, same_language=_may_share_a_language(x, y))
               for at, (a, of_a_work, x) in enumerate(named)
               for b, of_another, y in named[at + 1:] if of_a_work or of_another)


def _may_share_a_language(ours: list[str], theirs: list[str]) -> bool:
    return not (ours and theirs) or bool(set(ours) & set(theirs))


def _first_edition(doc: dict) -> dict:
    """The edition Open Library ranked first for this work, or {} without one."""
    return next(iter(objects(record(doc.get("editions")).get("docs"))), {})


def _has_not(refused_isbn13: str | None, result: dict) -> bool:
    return not (refused_isbn13 and refused_isbn13 in (
        isbn_svc.canonical_isbn_pair(result.get("isbn")) or ()))


def _is_called(title: str, names) -> bool:
    """Whether one of `names` is `title`, or only adds an edition or a place in a series."""
    return title_match.search_title_agrees(title, names) or any(
        title_match.edition_agrees(title, name) for name in names if name)


def answer_for(title: str, result: dict, *, has_author: bool = False, others=()) -> dict | None:
    """What a search `result` may tell us about a book called `title`.

    None when no name of its work or edition is `title`: it is another book,
    and nothing of it may be used. When only the record the ISBN came from has
    another name, it is the right work in another edition or volume, so the
    answer comes back as a copy without its ISBN and without what else belongs
    to that edition (`_NO_EDITION`). A result that lacks the name lists is
    judged by its `title`; an empty list agrees with nothing (G87).

    A name is `title` when it is equal, or when it only adds the edition or the
    place in a series (`title_match.edition_agrees`). With `has_author`, which
    says that the author was checked, an edition of the work may also have a
    subtitle, unless that is one of `others`, the titles of the other answers.

    An edition whose subtitle contradicts that of its work is filed under the wrong
    one. It counts only for a `title` that is its full name.
    """
    fallback = [result.get("title")]
    names, edition_names = result.get("titles", fallback), result.get("isbn_titles", fallback)
    if not _is_called(title, names):
        return None
    if result.get("edition_contradicts_work") and not title_match.search_title_agrees(
            title, edition_names[-1:]):
        return without_edition(result)
    if title_match.search_title_agrees(title, edition_names) or any(
            title_match.edition_agrees(title, name, known_work=has_author, others=others)
            for name in edition_names[-1:]):
        return result
    return without_edition(result)


def answers_for(title: str, results: list[dict], *, has_author: bool,
                refused_isbn13: str | None = None) -> list[dict]:
    """The answers of a title search that may be used for a book, best first.

    `results` have passed the caller's author check. `answer_for` judges each
    one, and one that carries `refused_isbn13` is dropped whole.

    Without an author the list ends at the first answer refused by its title.
    That one is often the right work under a longer title, and the next one a
    book *about* it that says so only in its subtitle. Nothing is left that
    could tell the two apart, so no later answer is taken.
    """
    answers = []
    for result in results:
        answer = answer_for(title, result, has_author=has_author,
                            others=[r.get("title") for r in results if r is not result])
        if answer is None:
            if not has_author:
                break
        elif _has_not(refused_isbn13, answer):
            answers.append(answer)
    return answers


def cover_without_isbn(title: str, answer: dict, lang: str) -> str | None:
    """The cover of an `answer` for a book called `title` that has no ISBN.

    Nobody chose the edition that came with the answer, and its picture may be a
    scanned title page. The work's picture is the one readers see first on Open
    Library, so it goes first. Open Library does not say which language it is in, so
    the edition's goes first where it may well be a foreign one: in a search that is
    not in English, and when only the edition has this title, as a translation does.
    """
    own, works = answer.get("cover_url"), answer.get("work_cover_url")
    names = [answer.get("title"), answer.get("work_title_with_subtitle")]
    if lang == "en" and (_is_called(title, names) or any(
            title_match.edition_agrees(title, name, known_work=True) for name in names if name)):
        return works or own
    return own or works


def _best_isbn(isbns: list[str]) -> str | None:
    """The first ISBN-13, else the first number."""
    return next((i for i in isbns if len(i) == 13), isbns[0] if isbns else None)


def _cover(cover_id: int | None) -> str | None:
    return f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg" if cover_id else None


def _edition_details(doc: dict, edition: dict) -> dict:
    """The `_NO_EDITION` fields of one search hit, all of one edition.

    A work with a single edition is that edition, so the work's record fills what
    the edition's leaves out, the pages too. With several, the work's fields are
    pools, and a value from them may belong to any edition. Then only the
    edition's own count. When it has no ISBN but the work has some, the hit keeps
    one of those, because a book is added by it, and says nothing about the
    edition it belongs to.
    """
    edition_isbns, work_isbns = texts(edition.get("isbn")), texts(doc.get("isbn"))
    single = whole(doc.get("edition_count")) == 1
    if not edition_isbns and work_isbns and not single:
        return {**_NO_EDITION, "isbn": _best_isbn(work_isbns)}
    details = {
        "isbn": _best_isbn(edition_isbns),
        "publisher": first_text(edition.get("publisher")),
        "publish_year": first_whole(edition.get("publish_year")),
        "page_count": None,
        "languages": texts(edition.get("language")),
        "cover_url": _cover(whole(edition.get("cover_i"))),
    }
    if single:
        of_the_work = {
            "isbn": _best_isbn(work_isbns),
            "publisher": first_text(doc.get("publisher")),
            "publish_year": whole(doc.get("first_publish_year")),
            "page_count": whole(doc.get("number_of_pages_median")),
            "languages": texts(doc.get("language")),
            "cover_url": _cover(whole(doc.get("cover_i"))),
        }
        details = {name: value or of_the_work[name] for name, value in details.items()}
    return details


def _contradicts(doc: dict, work_names: list[str], edition: dict, edition_names: list[str]) -> bool:
    """Whether the subtitles of a work and its edition name two different books.

    An edition in another language has a translated subtitle. The record does not
    say which language the work's is in: it is taken for that of an English edition
    and for that of the only language the work has.

    A work may have its subtitle in the title, without a colon: "Dune House Corrino"
    with the edition "Dune: House Atreides". Such a tail can be a part of the title,
    so there the two must have a word in common.
    """
    if not edition_names:
        return False
    if len(work_names) < 2:
        start = edition_names[0] + " "
        tail = work_names[0][len(start):] if work_names[0].casefold().startswith(start.casefold()) else ""
        return bool(tail) and title_match.subtitles_contradict(
            f"{edition_names[0]}: {tail}", edition_names[-1], same_language=False)
    languages = set(texts(edition.get("language")))
    return title_match.subtitles_contradict(
        work_names[1], edition_names[-1],
        same_language=not languages or "eng" in languages or set(texts(doc.get("language"))) == languages)


def _search_result(doc: dict) -> dict | None:
    """One hit of a search, or None for a record without a title."""
    title = text(doc.get("title"))
    if not title:
        return None
    edition = _first_edition(doc)
    edition_isbns = texts(edition.get("isbn"))
    work_names, edition_names = _record_names(doc), _record_names(edition)
    details = _edition_details(doc, edition)
    first_year = whole(doc.get("first_publish_year"))
    year = details["publish_year"]
    return {
        "title": title,
        # Every name the answer has, and those of the record its ISBN
        # came from. `answer_for` reads both.
        "titles": work_names + edition_names,
        # Only when the work has a subtitle: which book of a series it is.
        # An edition's name does not say that of the work.
        **({"work_title_with_subtitle": work_names[1]} if len(work_names) == 2 else {}),
        "isbn_titles": (edition_isbns and edition_names) or work_names,
        "edition_contradicts_work": _contradicts(doc, work_names, edition, edition_names),
        # For `synopsis.usable_answers`. The edition's fullest name only: an
        # edition of "Dune: House Atreides" is also called "Dune", and that
        # does not prove the book "Dune".
        "other_titles": edition_names[-1:],
        "isbns": list(dict.fromkeys(edition_isbns + texts(doc.get("isbn")))),
        "work_key": text(doc.get("key")),
        # author_name is a list in the search API. A bare string is
        # not taken as a name: the book is kept without authors.
        "authors": authors_svc.join_names(texts(doc.get("author_name"))),
        **details,
        # Of the work, and named so. Never stored: the year tells a person which
        # book it is, the cover is the cover job's last choice. A year that is
        # the edition's own, or later than it, says nothing.
        "first_published": first_year if first_year and not (year and first_year >= year) else None,
        "work_cover_url": _cover(whole(doc.get("cover_i"))),
        # What the edition is called, where that is not the work's name: the add
        # looks the ISBN up and stores the edition's title.
        "edition_title": (edition_names[0] if edition_isbns and edition_names
                          and not title_match.search_title_agrees(title, edition_names[:1])
                          else None),
    }


async def _search(
    params: dict, client: httpx.AsyncClient, limit: int, lang: str = "en",
) -> provider_result.ProviderResult:
    """Shared search request for `search_books` and `search_by_title_author`.

    Never raises — the request **and** the response parse each get their own
    handler, the shape `lookup` above uses. Both halves are load-bearing and
    both were the same HTTP 500 before: a dead socket answers
    `transport_failed("openlibrary")`, and a body this client cannot read — a
    proxy page returned as 200, say — answers `no_match`, instead of reaching
    `search_books`' caller as a raised exception.

    The `classify_response` call below takes no `auth_statuses`: Open Library
    needs no API key, so nothing it returns can be a rejected credential. A
    429 is `rate_limited`, a 5xx is `transport_failed` with its status, and any
    other non-200 is `no_match`.
    """
    await _rate_limit()
    try:
        resp = await client.get(
            "https://openlibrary.org/search.json",
            # lang makes the `editions` subquery surface the best edition per
            # work in the caller's configured search language, so translations
            # in other languages don't win the ISBN pick
            params={**params, "limit": str(limit), "fields": _SEARCH_FIELDS, "lang": lang},
            headers={"User-Agent": USER_AGENT},
        )
    except httpx.HTTPError:
        logger.debug("Open Library search failed for %r: transport error", params, exc_info=True)
        return provider_result.transport_failed("openlibrary")

    classified = provider_result.classify_response("openlibrary", resp)
    if classified is not None:
        logger.debug("Open Library search failed for %r: HTTP %d", params, resp.status_code)
        return classified

    # The response parse gets its own catch-all, exactly as `lookup` above
    # does: this function's contract is now "never raises", and an
    # unexpected body shape would otherwise reach `items_catalog.search_books`
    # as the very HTTP 500 the transport handler above was added to close.
    try:
        docs = objects(resp.json().get("docs"))
        results = []
        for doc in docs:
            if found := _search_result(doc):
                results.append(found)
        if not results:
            return provider_result.no_match("openlibrary", status=resp.status_code)
        return provider_result.found("openlibrary", results, status=resp.status_code)
    except Exception:
        logger.debug("Open Library search body unreadable for %r", params, exc_info=True)
        return provider_result.no_match("openlibrary", status=resp.status_code)
