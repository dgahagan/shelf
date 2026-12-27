"""Deutsche Nationalbibliothek (DNB) SRU client — MARC21-xml metadata for
German-language ISBNs.

Authors are for display/storage only. The `authors` value returned here is a
comma-joined, display-order string built from MARC 100/700 $a subfields
("Lastname, Firstname" inverted to "Firstname Lastname"). Any future code
that needs to compare an author name against this data must use
app.services.authors.matches() (G22) — a plain substring/equality check
rejects the same person written with different diacritics or an abbreviated
given name, and the only symptom is missing cover art.

`language` is mapped from the record's MARC bibliographic code to ISO 639-1
via app.services.bib_normalize.to_iso639_1 (unmappable codes are stored
lowercased as received rather than dropped). The name inversion, year and
extent parsing come from the same module — it is the format-independent
half of national-bibliography parsing, shared with the other national
providers, so a new one reuses it rather than copying this file's regexes.

Series: `_parse_record` reads the two statements that never mean a publisher's
paperback line. 800 is the series entry under an author's name, and 245 $n is a
volume number in the title itself ("Black butler", "26"). 490 and 830 of a
printed book stay unread, because they mostly name that line ("rororo 24305").
The e-book of the same book has no such line; there 490 is the story's series
("Monkeewrench", "2"), and `ebook_series` reads it.
"""

import logging
import re
import xml.etree.ElementTree as ET

import httpx

from app.services import authors, bib_normalize, outbound, provider_result, title_match

logger = logging.getLogger(__name__)

SRU_URL = "https://services.dnb.de/sru/dnb"
SRU_NS = "http://www.loc.gov/zing/srw/"
MARC_NS = "http://www.loc.gov/MARC21/slim"
HEADERS = {"User-Agent": "Shelf/1.0 (home library catalog)"}

# "5", "[Band 2]", "5. Roman", "6,5.". Four digits or more are a year or the
# running number of a paperback line, not a volume.
_VOLUME = re.compile(r"(?<!\d)0*([1-9]\d{0,2}(?:[.,]\d)?)(?!\d)")

# Names that say what kind of book it is, not which series: "Ausgewählte Werke",
# "Einzelbände", "Die Bücher zum Film". They would put unrelated books together.
# "Die Rochus-Rose-Romane" is a series: \w stops at its hyphens.
_NO_SERIES_NAME = re.compile(
    r"(die |das )?(\w+ )?\w*(werke|schriften|texte|briefe|briefwechsel|romane|erzählungen"
    r"|gedichte|klassiker|bücher|bände)( zum film| der weltliteratur)?",
    re.IGNORECASE,
)

# Words that many publishers' names share. The others tell the house, so "Knaur
# Taschenbuch" and "Knaur eBook" are one.
_ANY_PUBLISHER = frozenset(
    "verlag verl verlags verlagsgesellschaft verlagsgruppe buchverlag taschenbuch "
    "ebook ebooks book books digital edition media audio gmbh mbh und der die das".split()
)


async def _rate_limit():
    await outbound.acquire("services.dnb.de")


def _datafields(record: ET.Element, tag: str) -> list[ET.Element]:
    return record.findall(f"{{{MARC_NS}}}datafield[@tag='{tag}']")


def _text(raw: str) -> str:
    # DNB's MARC21-xml uses decomposed (NFD) Unicode for diacritics (e.g.
    # "o" + combining diaeresis rather than "ö") — canonicalize to NFC so
    # stored/displayed text matches what other sources and users type.
    return bib_normalize.nfc(raw)


def _subfield(datafield: ET.Element, code: str) -> str | None:
    el = datafield.find(f"{{{MARC_NS}}}subfield[@code='{code}']")
    if el is not None and el.text and el.text.strip():
        return _text(el.text)
    return None


def _all_subfields(datafield: ET.Element, code: str) -> list[str]:
    return [
        _text(el.text)
        for el in datafield.findall(f"{{{MARC_NS}}}subfield[@code='{code}']")
        if el.text and el.text.strip()
    ]


def _is_author_relator(datafield: ET.Element) -> bool:
    """True when a 700 added entry is an actual author (not translator/editor)."""
    codes = _all_subfields(datafield, "4")
    if codes:
        return "aut" in codes
    terms = [t.casefold() for t in _all_subfields(datafield, "e")]
    if terms:
        return any(t.startswith(("verfasser", "author")) for t in terms)
    return True


def _bare_name(name: str) -> str:
    """A series' name without the words German publishers put around it: "Ein Fall
    für Tommy Bergmann", "Julia Durant ermittelt", "Die Marshall-Grade-Reihe".

    Hardcover files most series under the bare name, and one name in both sources
    keeps the series on one card.
    """
    worded = re.fullmatch(r'(?:Die )?"?(.+?)"?-(?:Reihe|Serie)', name)
    if worded:
        name = worded[1]
        if " " not in name:  # "-Reihe" brought the hyphens of "Marshall-Grade"
            name = name.replace("-", " ")
    name = re.sub(r"^Ein Fall für (?=[A-ZÄÖÜ])", "", name)
    # After an article the verb stays: "Die Schule der magischen Tiere ermittelt" is a
    # series of its own, beside the one without it
    return name if re.match(r"D(er|ie|as) ", name) else re.sub(r" ermittel[nt]$", "", name)


def _series(record: ET.Element, tag: str, name_code: str, volume_code: str) -> dict:
    """Series name and volume from the first `tag` field that has both, or {}."""
    for df in _datafields(record, tag):
        name = _bare_name(_subfield(df, name_code) or "")
        volume = _VOLUME.search(_subfield(df, volume_code) or "")
        if name and volume and not _NO_SERIES_NAME.fullmatch(name):
            return {
                "series_name": name,
                "series_position": float(volume.group(1).replace(",", ".")),
            }
    return {}


def _house(publisher: str | None) -> set[str]:
    return set(re.findall(r"\w{3,}", (publisher or "").casefold())) - _ANY_PUBLISHER


def _parse_record(record: ET.Element) -> dict | None:
    """Map one MARC21-xml <record> to a metadata dict, or None if it has no title."""
    title_fields = _datafields(record, "245")
    if not title_fields:
        return None
    title = _subfield(title_fields[0], "a")
    if not title:
        return None

    result: dict = {"title": title}

    subtitle = _subfield(title_fields[0], "b")
    if subtitle:
        result["subtitle"] = subtitle

    # Authors: 100 (main entry) $a, plus 700 (added entries) $a — but 700
    # covers translators/editors too, so keep only entries whose relator
    # marks an author ($4 "aut", or $e "Verfasser"). A 700 with no relator
    # at all gets the benefit of the doubt — unless it carries $t, which
    # makes it a name/title entry for a *related work* (the original of a
    # translation, say), whose name is the 100 author again. Names are also
    # de-duplicated through authors.matches (G22), never by string equality,
    # so the same person under two spellings still collapses to one.
    author_names: list[str] = []

    def _add_author(raw_name: str) -> None:
        name = bib_normalize.invert_name(raw_name)
        if name and not any(authors.matches(name, seen) for seen in author_names):
            author_names.append(name)

    for df in _datafields(record, "100"):
        a = _subfield(df, "a")
        if a:
            _add_author(a)
    for df in _datafields(record, "700"):
        a = _subfield(df, "a")
        if a and _subfield(df, "t") is None and _is_author_relator(df):
            _add_author(a)
    if author_names:
        result["authors"] = ", ".join(author_names)

    # Publisher / publish year: 264 (RDA), falling back to 260 (pre-RDA).
    pub_fields = _datafields(record, "264") or _datafields(record, "260")
    if pub_fields:
        publisher = _subfield(pub_fields[0], "b")
        if publisher:
            result["publisher"] = publisher
        pub_date = _subfield(pub_fields[0], "c") or ""
        year = bib_normalize.first_year(pub_date)
        if year is not None:
            result["publish_year"] = year

    # Page count: 300 $a, e.g. "252 Seiten" / "758 S." — leading integer.
    extent_fields = _datafields(record, "300")
    if extent_fields:
        extent = _subfield(extent_fields[0], "a")
        if extent:
            pages = bib_normalize.leading_int(extent)
            if pages is not None:
                result["page_count"] = pages

    # Language: 041 $a, falling back to 008 positions 35-37.
    language = None
    lang_fields = _datafields(record, "041")
    if lang_fields:
        language = _subfield(lang_fields[0], "a")
    if not language:
        cf008 = record.find(f"{{{MARC_NS}}}controlfield[@tag='008']")
        if cf008 is not None and cf008.text and len(cf008.text) >= 38:
            code = cf008.text[35:38].strip()
            language = code or None
    if language:
        result["language"] = bib_normalize.to_iso639_1(language)

    # ISBN-10: the 020 field whose $a is 10 characters.
    for df in _datafields(record, "020"):
        for a in _all_subfields(df, "a"):
            if len(a) == 10:
                result["isbn10"] = a
                break
        if "isbn10" in result:
            break

    result.update(_series(record, "800", "t", "v") or _series(record, "245", "a", "n"))
    return result


async def lookup(isbn13: str, client: httpx.AsyncClient) -> provider_result.ProviderResult:
    """Look up a book by ISBN-13 via the DNB SRU catalog.

    Never raises: the request and the response parse are each wrapped in
    their own catch-all handler, matching `googlebooks.lookup`'s contract —
    this sits in the ISBN cascade (`items_common._lookup_metadata`), which
    stopped wrapping its legs in `except Exception` when the clients started
    returning outcomes, so nothing above here would catch one.

    Returns a `ProviderResult`: `found("dnb", metadata)` on a real hit;
    `no_match` for a 200 with no title-bearing MARC record, malformed XML, a
    MARC record the field mapping cannot read, or any other non-200, non-429,
    non-5xx status; `rate_limited` for a 429; `transport_failed` for a 5xx
    (carrying its status) or any `httpx.HTTPError`.
    """
    await _rate_limit()
    try:
        resp = await client.get(
            SRU_URL,
            params={
                "version": "1.1",
                "operation": "searchRetrieve",
                "query": f"num={isbn13}",
                "recordSchema": "MARC21-xml",
            },
            headers=HEADERS,
        )
    except httpx.HTTPError as exc:
        logger.debug("DNB SRU lookup failed for ISBN %s: %s", isbn13, exc)
        return provider_result.transport_failed("dnb")

    classified = provider_result.classify_response("dnb", resp)
    if classified is not None:
        logger.debug("DNB SRU lookup failed for ISBN %s: HTTP %d", isbn13, resp.status_code)
        return classified

    # The whole parse — not just `fromstring` — is wrapped in one catch-all,
    # as `googlebooks.lookup` does. `_parse_record` makes no requests, so this
    # cannot swallow a transport failure; what it catches is a MARC record
    # shaped in a way the field mapping did not anticipate, which must fall
    # through to the next cascade source rather than 500 the scan.
    try:
        root = ET.fromstring(resp.text)

        # Multiple records can come back for one ISBN (reprints/editions) —
        # take the first with a usable title, as googlebooks.lookup does.
        marc_records = root.findall(f".//{{{SRU_NS}}}recordData/{{{MARC_NS}}}record")
        for marc_record in marc_records:
            parsed = _parse_record(marc_record)
            if parsed:
                return provider_result.found("dnb", parsed, status=resp.status_code)
        return provider_result.no_match("dnb", status=resp.status_code)
    except Exception:
        logger.debug("DNB SRU lookup: malformed response for ISBN %s", isbn13, exc_info=True)
        return provider_result.no_match("dnb", status=resp.status_code)


async def ebook_series(metadata: dict, client: httpx.AsyncClient) -> dict:
    """Series name and volume of a printed book, read from its e-book, or {}.

    `metadata` is what `lookup` found. An edition counts only when title, author
    and house agree: another publisher's "Der kleine Prinz" is volume 2 of that
    publisher's classics. When the editions name different volumes, none is taken.

    Never raises. The book is already found, so a failure here costs the series only.
    """
    surname = (metadata.get("authors") or "").split(",")[0].split()[-1:]
    if not surname:
        return {}
    title = re.sub(r'["*?]', " ", metadata["title"])  # * and ? are wildcards in CQL
    await _rate_limit()
    try:
        resp = await client.get(
            SRU_URL,
            params={
                "version": "1.1",
                "operation": "searchRetrieve",
                "query": f'tit="{title}" and atr="{surname[0]}" and mat=online',
                "recordSchema": "MARC21-xml",
                "maximumRecords": "50",
            },
            headers=HEADERS,
            timeout=5,  # on the scan path, for a book that is already found
        )
        resp.raise_for_status()
        found = []
        for record in ET.fromstring(resp.text).iter(f"{{{MARC_NS}}}record"):
            ebook = _parse_record(record) or {}
            if (
                title_match.titles_match_exactly(metadata["title"], ebook.get("title"))
                and authors.matches(metadata["authors"], ebook.get("authors"))
                and _house(metadata.get("publisher")) & _house(ebook.get("publisher"))
            ):
                found.append(_series(record, "800", "t", "v") or _series(record, "490", "a", "v"))
    except Exception as exc:
        logger.debug("DNB series lookup failed for %r: %s", title, exc)
        return {}
    found = [series for series in found if series]
    return found[0] if len({series["series_position"] for series in found}) == 1 else {}
