"""Talk to a Kavita server and turn its answers into books. No database.

**One Kavita chapter is one book**, also a book that is in no series: the
chapter holds the title, the ISBN and the authors. A volume number of ±100000
means that Kavita knows no number, and it stands in several text fields too, so
those are never shown.

The auth key goes in a header, never in an address, where a log would keep it.
No redirect is followed: httpx takes only `Authorization` off a request that
goes to another host, so the key would go along.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx

from app import i18n
from app.services import bib_normalize, isbn as isbn_svc, provider_fields, publish_year
from app.services.authors import join_names

#: Kavita's library types that hold ebooks: Book and Light Novel.
BOOK_LIBRARY_TYPES = frozenset({2, 4})
PAGE_SIZE = 200
_NO_NUMBER = 100000
_PDF = 4
#: Series in a row that may fail before the rest of the library is given up.
_MAX_FAILURES = 3


class KavitaError(Exception):
    """Something went wrong with Kavita. The text is safe to show."""


class KavitaRefused(KavitaError):
    """Kavita did not accept the auth key."""


class KavitaUnreachable(KavitaError):
    """No answer came back."""


@dataclass(frozen=True)
class Book:
    """One chapter. `fields` has an entry for every column the sync may write,
    None where Kavita has nothing. A book without a title cannot be stored."""

    chapter_id: int
    library_id: int
    series_id: int
    paths: tuple[str, ...]
    hashes: tuple[str, ...]
    fields: dict[str, Any]

    @property
    def title(self) -> str | None:
        return self.fields["title"]

    @property
    def several_files(self) -> bool:
        """Kavita takes the title and the ISBN from any one of the files, and a
        later scan may take another."""
        return len(self.paths) > 1


@dataclass(frozen=True)
class LibraryBooks:
    books: list[Book]
    #: Series that could not be read. Not 0 means the list is not complete.
    failed: int


class Kavita:
    """One Kavita server and the key for it, for the time of one job."""

    def __init__(self, http: httpx.AsyncClient, server: str, key: str) -> None:
        # httpx would put a character it cannot send into the text of its error.
        if not key.isascii() or not key.isprintable():
            raise KavitaRefused(_refused_text())
        self.http = http
        self.server = server
        self.headers = {"x-api-key": key}

    async def _ask(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            response = await self.http.request(
                method, f"{self.server}{path}", follow_redirects=False,
                headers={**self.headers, "Accept": "application/json"}, **kwargs)
        except (httpx.HTTPError, httpx.InvalidURL):
            # `from None`: the text of such an error can hold the header.
            raise KavitaUnreachable(i18n.gettext(
                "Shelf could not reach Kavita. Check the Kavita URL, and that Kavita is running."
            )) from None
        status = response.status_code
        if status == 401:
            raise KavitaRefused(_refused_text())
        if 300 <= status < 400:
            raise KavitaError(i18n.gettext(
                "The Kavita URL leads to another address, and Shelf does not follow it with the key. "
                "Enter the address that Kavita really has."
            ))
        return response

    async def _json(self, method: str, path: str, **kwargs) -> tuple[Any, httpx.Headers]:
        response = await self._ask(method, path, **kwargs)
        if response.status_code != 200:
            raise KavitaError(i18n.gettext("Kavita answered with the error HTTP %(code)s")
                              % {"code": response.status_code})
        return _parsed(response), response.headers

    async def libraries(self) -> list[dict[str, Any]]:
        """Every library this user may see: `id`, `name`, and `books` (whether it
        holds ebooks), sorted by name."""
        raw, _headers = await self._json("GET", "/api/Library/libraries")
        rows = []
        for entry in _list(raw):
            library_id = provider_fields.whole(entry.get("id"))
            if library_id is None:
                continue
            rows.append({
                "id": library_id,
                "name": provider_fields.text(entry.get("name")) or i18n.gettext("Unnamed library"),
                "books": entry.get("type") in BOOK_LIBRARY_TYPES,
            })
        return sorted(rows, key=lambda row: (row["name"].casefold(), row["id"]))

    async def series(self, library_id: int) -> list[tuple[int, str | None]]:
        """The id and name of every series in one library.

        Raises when the pages do not add up to the number Kavita gives: a short
        list would make the books that are not in it look removed.
        """
        found: dict[int, str | None] = {}
        page = 1
        while True:
            raw, headers = await self._json(
                "POST", "/api/Series/all-v2",
                params={"PageNumber": page, "PageSize": PAGE_SIZE},
                json=_series_filter(library_id),
            )
            rows = _list(raw)
            before = len(found)
            for row in rows:
                series_id = provider_fields.whole(row.get("id"))
                if series_id is not None:
                    # A Kavita that does not know the filter would answer with
                    # its comics too. They count for the total and are not read.
                    mine = row.get("libraryId", library_id) == library_id
                    found[series_id] = (provider_fields.text(row.get("name")) or "") if mine else None
            total = _total(headers)
            if len(found) >= total if total is not None else len(rows) < PAGE_SIZE:
                return [(i, name or None) for i, name in found.items() if name is not None]
            if len(found) == before:
                raise KavitaError(i18n.gettext("Kavita did not send its whole list of series"))
            page += 1

    async def volumes(self, series_id: int) -> list[dict[str, Any]]:
        """The volumes of one series. None are left when the series is gone, or
        when this user may no longer see it."""
        response = await self._ask("GET", "/api/Series/volumes", params={"seriesId": series_id})
        if response.status_code == 404:
            return []
        if response.status_code != 200:
            raise KavitaError(i18n.gettext("Kavita answered with the error HTTP %(code)s")
                              % {"code": response.status_code})
        return _list(_parsed(response))

    async def books(self, library_id: int) -> LibraryBooks:
        """Every book of one library. One series that cannot be read does not stop
        the rest; a server that stops answering does."""
        books: list[Book] = []
        failed = in_a_row = 0
        for series_id, name in await self.series(library_id):
            try:
                volumes = await self.volumes(series_id)
            except KavitaRefused:
                raise
            except KavitaError:
                failed += 1
                in_a_row += 1
                if in_a_row == _MAX_FAILURES:
                    raise
                continue
            in_a_row = 0
            books += books_of(volumes, library_id=library_id, series_id=series_id, series_name=name)
        return LibraryBooks(books, failed)

    def cover_request(self, chapter_id: int) -> dict[str, Any]:
        """What `outbound.fetch_capped` needs to fetch the cover of one book."""
        return {
            "url": f"{self.server}/api/Image/chapter-cover",
            "params": {"chapterId": chapter_id},
            "headers": self.headers,
            "follow_redirects": False,
        }


def _refused_text() -> str:
    return i18n.gettext(
        "Kavita did not accept the auth key. Copy it again from Kavita, under User Settings → "
        "Manage Auth Keys, and check that it has not expired. Kavita 0.8.9 or newer is needed."
    )


def _parsed(response: httpx.Response) -> Any:
    # Kavita answers an address it does not know with its start page and 200.
    try:
        return json.loads(response.content)
    except (ValueError, RecursionError):
        raise KavitaError(_not_kavita_text()) from None


def _list(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise KavitaError(_not_kavita_text())
    return provider_fields.objects(raw)


def _not_kavita_text() -> str:
    return i18n.gettext(
        "The answer did not come from Kavita. Check the Kavita URL: it is the address of Kavita's "
        "start page, with the base URL if Kavita has one."
    )


def _series_filter(library_id: int) -> dict[str, Any]:
    return {
        "combination": 1,
        "limitTo": 0,
        "statements": [
            {"comparison": 0, "field": 19, "value": str(library_id)},
            # Without this one, a setting of the user can hide the sequels.
            {"comparison": 0, "field": 34, "value": "false"},
        ],
        # Oldest first, so that a new book does not move the pages.
        "sortOptions": {"sortField": 2, "isAscending": True},
    }


def _total(headers: httpx.Headers) -> int | None:
    try:
        value = json.loads(headers.get("pagination") or "null")
    except ValueError:
        return None
    return provider_fields.whole(provider_fields.record(value).get("totalItems"))


def _known_number(value: Any) -> float | None:
    number = provider_fields.number(value)
    return None if number is None or abs(number) >= _NO_NUMBER else float(number)


def _title(chapter: dict[str, Any], series_name: str | None, number: float | None) -> str | None:
    title = provider_fields.text(chapter.get("titleName"))
    if title is None and chapter.get("isSpecial") is True:
        title = provider_fields.text(chapter.get("title"))
        if title in (str(_NO_NUMBER), str(-_NO_NUMBER)):
            title = None
    if title is None and series_name is not None:
        number = _known_number(chapter.get("minNumber")) if number is None else number
        title = series_name if number is None else f"{series_name} {number:g}"
    return title.strip() if title else None


def _names(people: Any) -> str | None:
    return join_names(provider_fields.text(person.get("name")) for person in provider_fields.objects(people))


def _isbn(value: Any) -> str | None:
    pair = isbn_svc.canonical_isbn_pair(provider_fields.text(value))
    return pair[0] if pair else None


def _language(value: Any) -> str | None:
    language = bib_normalize.to_iso639_1(provider_fields.text(value))
    return None if language == "und" else language


def books_of(volumes: list[dict[str, Any]], *, library_id: int, series_id: int,
             series_name: str | None) -> list[Book]:
    """The books of one series, from what `volumes` answered."""
    books = []
    for volume in volumes:
        number = _known_number(volume.get("minNumber"))
        for chapter in provider_fields.objects(volume.get("chapters")):
            chapter_id = provider_fields.whole(chapter.get("id"))
            if chapter_id is None:
                continue
            files = provider_fields.objects(chapter.get("files"))
            pdf = chapter.get("format") == _PDF
            year = publish_year.parse(chapter.get("releaseDate"))
            books.append(Book(
                chapter_id=chapter_id,
                library_id=library_id,
                series_id=series_id,
                paths=tuple(provider_fields.texts([f.get("filePath") for f in files])),
                hashes=tuple(provider_fields.texts([f.get("koreaderHash") for f in files])),
                fields={
                    "title": _title(chapter, series_name, number),
                    "authors": _names(chapter.get("writers")),
                    "isbn": _isbn(chapter.get("isbn")),
                    # Without a number the name is the title of the book.
                    "series_name": series_name if number is not None else None,
                    "series_position": number if series_name is not None else None,
                    "publisher": _names(chapter.get("publishers")),
                    # Year 1 means no date. A PDF has the day the file was made.
                    "publish_year": None if pdf or year == 1 else year,
                    "language": _language(chapter.get("language")),
                    "description": provider_fields.text(chapter.get("summary")),
                    # Kavita counts the parts inside an EPUB, not its pages.
                    "page_count": (provider_fields.whole(chapter.get("pages")) or None)
                    if pdf and len(files) == 1 else None,
                },
            ))
    return books


def page_url(base: str, library_id: int, series_id: int, chapter_id: int) -> str:
    """The page of one book in Kavita. Right for a book that is in no series too,
    whose volume page says "Volume -100000"."""
    return f"{base}/library/{library_id}/series/{series_id}/chapter/{chapter_id}"
