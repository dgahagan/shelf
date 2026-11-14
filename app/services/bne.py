"""Biblioteca Nacional de España public SRU client (MARC21 XML).

The ISBN index can return related editions. Only a checksum-valid 020 $a
that matches the requested ISBN identifies a hit; a cancelled 020 $z never
does. BNE supplies bibliographic metadata, not series, synopses or covers.
"""

import logging
import re
import xml.etree.ElementTree as ET

import httpx

from app.services import authors, bib_normalize, isbn, outbound, provider_result

logger = logging.getLogger(__name__)
SRU_URL = "https://catalogo.bne.es/view/sru/34BNE_INST"
SRU_NS = "http://www.loc.gov/zing/srw/"
MARC_NS = "http://www.loc.gov/MARC21/slim"
DIAG_NS = "http://www.loc.gov/zing/srw/diagnostic/"
_ISBN_TOKEN = re.compile(r"(?<![0-9X])[0-9X][0-9X -]{8,18}[0-9X](?![0-9X])", re.I)


def _fields(record: ET.Element, tag: str) -> list[ET.Element]:
    return record.findall(f"{{{MARC_NS}}}datafield[@tag='{tag}']")


def _subs(field: ET.Element, code: str) -> list[str]:
    return [
        bib_normalize.nfc(element.text or "")
        for element in field.findall(f"{{{MARC_NS}}}subfield[@code='{code}']")
        if (element.text or "").strip()
    ]


def _sub(field: ET.Element, code: str) -> str | None:
    values = _subs(field, code)
    return values[0] if values else None


def _identifiers(field: ET.Element):
    # Extract ISBN-shaped tokens independently; qualifier text is never folded
    # into the identifier (including qualifiers that happen to contain digits).
    for raw in _subs(field, "a"):
        for match in _ISBN_TOKEN.finditer(raw.upper()):
            candidate = isbn.normalize_isbn(match.group())
            pair = isbn.canonical_isbn_pair(candidate)
            if pair:
                yield pair


def _is_author(field: ET.Element) -> bool:
    relators = [v.casefold().strip().rstrip(".") for v in _subs(field, "4")]
    if relators:
        return "aut" in relators
    terms = [v.casefold() for v in _subs(field, "e")]
    if terms:
        return any(v.startswith(("author", "aut", "autor", "autora", "verfasser")) for v in terms)
    return True


def _pages(extent: str | None) -> int | None:
    if not extent:
        return None
    # Read only a single anchored extent: optional Roman preliminaries, then
    # one Arabic pagination total and unit. Any trailing description may give
    # dimensions, but cannot introduce another page total or a numeric range.
    value = extent.strip()
    wrapper = re.fullmatch(r"(?is)1\s+(?:v|vol|volume)\.?\s*\((.*)\)", value)
    if wrapper:
        value = wrapper.group(1).strip()
    elif re.match(r"(?i)\d+\s+(?:v|vol|volume)\b", value):
        return None

    page_extent = re.fullmatch(
        r"(?is)(?:[ivxlcdm]+\s*,\s*)?(\d+)\s*"
        r"(?:pages?|pp?\.?|seiten|s\.?|p[aá]ginas?)(?=\s|$)"
        r"((?:\s*(?::|;)\s*[^;:]*?)*)",
        value,
    )
    if not page_extent:
        return None
    tail = page_extent.group(2)
    if re.search(r"(?i)(?:\d+\s*(?:pages?|pp?\.?|seiten|s\.?|p[aá]ginas?)\b|\d+\s*[-–—]\s*\d+)", tail):
        return None
    return int(page_extent.group(1))


def _matching_isbn10(record: ET.Element, requested: str) -> str | None:
    for field in _fields(record, "020"):
        for raw in _subs(field, "a"):
            for match in _ISBN_TOKEN.finditer(raw.upper()):
                candidate = isbn.normalize_isbn(match.group())
                if (
                    len(candidate) == 10
                    and isbn.validate_isbn10(candidate)
                    and isbn.isbn10_to_isbn13(candidate) == requested
                ):
                    return candidate
    return None


def _parse(record: ET.Element, requested: str) -> dict | None:
    if not any(pair[0] == requested for df in _fields(record, "020") for pair in _identifiers(df)):
        return None
    titles = _fields(record, "245")
    if not titles:
        return None
    title = _sub(titles[0], "a")
    if not title:
        return None
    title = bib_normalize.nfc(title.rstrip(" /:;"))
    if not title:
        return None
    result = {"title": title}
    subtitle = _sub(titles[0], "b")
    if subtitle:
        result["subtitle"] = bib_normalize.nfc(subtitle.rstrip(" /:;"))
    names: list[str] = []

    def add(raw: str) -> None:
        name = bib_normalize.invert_name(raw)
        if name and not any(authors.matches(name, seen) for seen in names):
            names.append(name)

    for field in _fields(record, "100"):
        if _sub(field, "a"):
            add(_sub(field, "a"))
    for field in _fields(record, "700"):
        if _sub(field, "a") and not _sub(field, "t") and _is_author(field):
            add(_sub(field, "a"))
    if names:
        result["authors"] = ", ".join(names)
    pub = [df for df in _fields(record, "264") if df.get("ind2") == "1"] or _fields(record, "260")
    for field in pub:
        publisher = _sub(field, "b")
        year = bib_normalize.first_year(_sub(field, "c") or "")
        if publisher:
            result["publisher"] = bib_normalize.nfc(publisher.rstrip(" /:;,."))
        if year:
            result["publish_year"] = year
        if publisher or year:
            break
    for field in _fields(record, "300"):
        pages = _pages(_sub(field, "a"))
        if pages is not None:
            result["page_count"] = pages
            break
    lang = next((v for field in _fields(record, "041") for v in _subs(field, "a") if v), None)
    if not lang:
        cf = record.find(f"{{{MARC_NS}}}controlfield[@tag='008']")
        if cf is not None and cf.text and len(cf.text) >= 38:
            lang = cf.text[35:38].strip() or None
    if lang and lang not in {"|||", "und", "zxx"}:
        result["language"] = bib_normalize.to_iso639_1(lang)
    isbn10 = _matching_isbn10(record, requested)
    if isbn10:
        result["isbn10"] = isbn10
    return result


async def lookup(isbn13: str, client: httpx.AsyncClient) -> provider_result.ProviderResult:
    canonical = isbn.canonical_isbn_pair(isbn13)
    requested = canonical[0] if canonical else isbn.normalize_isbn(isbn13)
    await outbound.acquire("catalogo.bne.es")
    try:
        response = await client.get(
            SRU_URL,
            params={
                "version": "1.2",
                "operation": "searchRetrieve",
                "query": f'alma.isbn="{requested}"',
                "recordSchema": "marcxml",
                "startRecord": "1",
                "maximumRecords": "5",
            },
            headers={"User-Agent": "Shelf/1.0 (home library catalog)"},
        )
    except httpx.HTTPError as exc:
        logger.debug("BNE SRU request failed for ISBN %s: %s", requested, exc)
        return provider_result.transport_failed("bne")
    classified = provider_result.classify_response("bne", response)
    if classified is not None:
        return classified
    try:
        root = ET.fromstring(response.text)
        if root.find(f".//{{{DIAG_NS}}}diagnostic") is not None or root.tag != f"{{{SRU_NS}}}searchRetrieveResponse":
            return provider_result.no_match("bne", status=response.status_code)
        for record in root.findall(f".//{{{SRU_NS}}}recordData/{{{MARC_NS}}}record")[:5]:
            metadata = _parse(record, requested)
            if metadata:
                return provider_result.found("bne", metadata, status=response.status_code)
        return provider_result.no_match("bne", status=response.status_code)
    except (ET.ParseError, ValueError, TypeError):
        logger.debug("BNE SRU returned malformed response", exc_info=True)
        return provider_result.no_match("bne", status=response.status_code)
