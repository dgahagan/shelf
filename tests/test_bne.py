"""Tests for the BNE national ISBN SRU provider.

Live catalogue responses are pinned as bibliographic fixtures; all automated
tests use mocked HTTP and do not contact BNE.
"""
import importlib
import unicodedata
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://catalogo.bne.es/view/sru/34BNE_INST"
ISBN = "9788496689091"


def fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def bne():
    return importlib.import_module("app.services.bne")


@pytest.fixture
def pace_mock(monkeypatch, bne):
    acquire = AsyncMock()
    monkeypatch.setattr(bne.outbound, "acquire", acquire)
    return acquire


async def lookup(bne, isbn=ISBN):
    async with httpx.AsyncClient() as client:
        return await bne.lookup(isbn, client)


@pytest.mark.asyncio
@respx.mock
async def test_user_confirmed_garras_y_colmillos_regression(bne, pace_mock):
    route = respx.get(URL).mock(return_value=httpx.Response(200, text=fixture("bne_sru_9788496689091.xml")))
    result = await lookup(bne)
    assert result.outcome == "found" and result.provider == "bne"
    assert route.called
    meta = result.payload
    assert meta["title"] == "Garras y colmillos"
    assert meta["authors"] == "Jo Walton"
    assert meta["publisher"] == "Puzzle"
    assert meta["publish_year"] == 2007
    assert meta["page_count"] == 379
    assert meta["language"] == "es"
    assert "Texto impreso" not in meta["title"]
    assert "isbn10" not in meta or meta["isbn10"] == "8496689093"
    pace_mock.assert_awaited_once_with("catalogo.bne.es")


@pytest.mark.asyncio
@respx.mock
async def test_request_is_bounded_normalized_sru_marcxml(bne):
    route = respx.get(URL).mock(return_value=httpx.Response(200, text=fixture("bne_sru_9788496689091.xml")))
    await lookup(bne, "978-84-96689-09-1")
    params = route.calls.last.request.url.params
    assert params["version"] == "1.2"
    assert params["operation"] == "searchRetrieve"
    assert params["query"] == 'alma.isbn="9788496689091"'
    assert params["recordSchema"] == "marcxml"
    assert params["startRecord"] == "1"
    assert params["maximumRecords"] == "5"


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [
    "<not xml",
    "<html><body>unavailable</body></html>",
    '<s:searchRetrieveResponse xmlns:s="http://www.loc.gov/zing/srw/" '
    'xmlns:d="http://www.loc.gov/zing/srw/diagnostic/" '
    'xmlns:m="http://www.loc.gov/MARC21/slim"><s:diagnostics><d:diagnostic>'
    '<d:uri>info:srw/diagnostic/1/1</d:uri><d:details>invalid query</d:details>'
    '</d:diagnostic></s:diagnostics><s:records><s:record><s:recordData>'
    '<m:record><m:datafield tag="020"><m:subfield code="a">84-96689-09-3'
    '</m:subfield></m:datafield><m:datafield tag="245"><m:subfield code="a">Must not be accepted'
    '</m:subfield></m:datafield></m:record></s:recordData></s:record></s:records>'
    '</s:searchRetrieveResponse>',
])
@respx.mock
async def test_malformed_html_and_sru_diagnostic_are_not_hits(bne, body):
    respx.get(URL).mock(return_value=httpx.Response(200, text=body))
    assert (await lookup(bne)).outcome == "no_match"


@pytest.mark.asyncio
@pytest.mark.parametrize("status,outcome", [
    (429, "rate_limited"),
    (503, "transport_failed"),
    (500, "transport_failed"),
])
@respx.mock
async def test_http_failures_are_nonfatal_provider_outcomes(bne, status, outcome):
    respx.get(URL).mock(return_value=httpx.Response(status))
    result = await lookup(bne)
    assert result.provider == "bne" and result.outcome == outcome


@pytest.mark.asyncio
@respx.mock
async def test_429_with_retry_after_remains_rate_limited(bne):
    respx.get(URL).mock(return_value=httpx.Response(429, headers={"Retry-After": "60"}))
    result = await lookup(bne)
    assert result.provider == "bne" and result.outcome == "rate_limited"


@pytest.mark.asyncio
@respx.mock
async def test_transport_error_is_reported(bne):
    respx.get(URL).mock(side_effect=httpx.ConnectError("offline"))
    result = await lookup(bne)
    assert result.provider == "bne" and result.outcome == "transport_failed"


@pytest.mark.asyncio
@respx.mock
async def test_timeout_is_transport_failure(bne):
    respx.get(URL).mock(side_effect=httpx.TimeoutException("slow"))
    result = await lookup(bne)
    assert result.provider == "bne" and result.outcome == "transport_failed"


def _sru(records):
    return ('<s:searchRetrieveResponse xmlns:s="http://www.loc.gov/zing/srw/" '
            'xmlns:m="http://www.loc.gov/MARC21/slim"><s:numberOfRecords>' + str(len(records)) +
            '</s:numberOfRecords><s:records>' + ''.join('<s:record><s:recordData>' + r +
            '</s:recordData></s:record>' for r in records) + '</s:records></s:searchRetrieveResponse>')


def _marc(*fields):
    return '<m:record xmlns:m="http://www.loc.gov/MARC21/slim">' + ''.join(fields) + '</m:record>'


def _df(tag, subs, i1=" ", i2=" "):
    return f'<m:datafield tag="{tag}" ind1="{i1}" ind2="{i2}">' + ''.join(f'<m:subfield code="{k}">{v}</m:subfield>' for k,v in subs) + '</m:datafield>'


def _candidate(isbn, title="Título", extras=()):
    return _marc(_df("020", [("a", isbn)]), _df("245", [("a", title)]), *extras)


@pytest.mark.asyncio
@pytest.mark.parametrize("candidate,expected", [("9788496689091", "found"), ("84-96689-09-3", "found"), ("84-96689-09-4", "no_match"), ("9780000000002", "no_match"), ("84-96689-09-3 (invalid)", "found")])
@respx.mock
async def test_exact_validated_isbn_forms_only(bne, candidate, expected):
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([_candidate(candidate)])))
    assert (await lookup(bne)).outcome == expected


@pytest.mark.asyncio
@respx.mock
async def test_cancelled_020z_never_counts_as_match(bne):
    rec = _marc(_df("020", [("z", "84-96689-09-3")]), _df("245", [("a", "Wrong")]))
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([rec])))
    assert (await lookup(bne)).outcome == "no_match"


@pytest.mark.asyncio
@respx.mock
async def test_selects_first_exact_title_candidate_not_first_record(bne):
    wrong = _candidate("9780000000002", "Wrong")
    missing_title = _marc(_df("020", [("a", "84-96689-09-3")]))
    good = _candidate("84-96689-09-3", "Right")
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([wrong, missing_title, good])))
    result = await lookup(bne)
    assert result.outcome == "found" and result.payload["title"] == "Right"


@pytest.mark.asyncio
@respx.mock
async def test_marc_mapping_publication_date_pages_languages_and_roles(bne):
    fields = [
        _df("100", [("a", "Walton, Jo"), ("d", "1964-")]),
        _df("700", [("a", "Traductor, Uno"), ("e", "traductor")]),
        _df("700", [("a", "Walton, Jo"), ("e", "autora")]),
        _df("700", [("a", "Otra, Autora"), ("4", "aut")]),
        _df("700", [("a", "Traductor, Uno"), ("4", "trl")]),
        _df("700", [("a", "Editor, Dos"), ("4", "edt")]),
        _df("700", [("a", "Ilustrador, Tres"), ("4", "ill")]),
        _df("700", [("a", "Obra relacionada"), ("t", "Otro título"), ("4", "aut")]),
        _df("264", [("b", "Editorial"), ("c", "[2019]")], i2="1"),
        _df("264", [("c", "©2018")], i2="4"),
        _df("017", [("a", "DL 2017")]),
        _df("300", [("a", "XII, 379 páginas")]),
        _df("041", [("a", "spa"), ("h", "eng")]),
    ]
    rec = _marc(_df("020", [("a", "84-96689-09-3")]),
                _df("245", [("a", "Título /"), ("b", "un subtítulo :"), ("h", "[Texto impreso]"), ("c", "Jo Walton")]),
                *fields)
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([rec])))
    meta = (await lookup(bne)).payload
    assert meta["title"] == "Título" and meta["subtitle"] == "un subtítulo"
    assert meta["authors"] == "Jo Walton, Autora Otra"
    assert meta["publisher"] == "Editorial" and meta["publish_year"] == 2019
    assert meta["page_count"] == 379 and meta["language"] == "es"


@pytest.mark.asyncio
@pytest.mark.parametrize("extent,expected", [("XII, 379 p.", 379), ("1 vol. (XII, 379 pages)", 379), ("2 volumes", None), ("unpaginated", None), ("379 p. : ill. ; 24 cm", 379)])
@respx.mock
async def test_extent_only_yields_explicit_page_count(bne, extent, expected):
    extra = _df("300", [("a", extent)])
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([_candidate("84-96689-09-3", extras=[extra])])))
    meta = (await lookup(bne)).payload
    assert meta.get("page_count") == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "extent",
    ["300 p., 120 p.", "2 vol. (300 p.)", "2 v. (300 p.)", "300, 120 p.", "10-300 p."],
)
@respx.mock
async def test_ambiguous_or_multi_volume_extent_omits_page_count(bne, extent):
    extra = _df("300", [("a", extent)])
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([_candidate("84-96689-09-3", extras=[extra])])))
    meta = (await lookup(bne)).payload
    assert "page_count" not in meta


@pytest.mark.asyncio
@respx.mock
async def test_title_and_subtitle_keep_meaningful_terminal_periods(bne):
    rec = _marc(_df("020", [("a", "84-96689-09-3")]),
                _df("245", [("a", "Dr. Jekyll and Mr. Hyde."), ("b", "S. A.")]))
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([rec])))
    meta = (await lookup(bne)).payload
    assert meta["title"] == "Dr. Jekyll and Mr. Hyde."
    assert meta["subtitle"] == "S. A."


@pytest.mark.asyncio
@respx.mock
async def test_title_cataloguing_delimiters_are_removed(bne):
    rec = _marc(_df("020", [("a", "84-96689-09-3")]),
                _df("245", [("a", "Title / "), ("b", "Subtitle : ")]))
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([rec])))
    meta = (await lookup(bne)).payload
    assert meta["title"] == "Title" and meta["subtitle"] == "Subtitle"


@pytest.mark.asyncio
@pytest.mark.parametrize("language,expected", [("cat", "ca"), ("glg", "gl"), ("eus", "eu"), ("baq", "eu"), ("eng", "en"), ("", None)])
@respx.mock
async def test_language_041_preserves_supported_code_and_excludes_original_language(bne, language, expected):
    fields = [_df("041", [("h", "eng")])] if language == "" else [_df("041", [("a", language), ("h", "eng")])]
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([_candidate("84-96689-09-3", extras=fields)])))
    meta = (await lookup(bne)).payload
    assert meta.get("language") == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("leader_language,field_language,expected", [("cat", None, "ca"), ("spa", "eng", "en"), ("eng", "spa", "es"), ("|||", None, None)])
@respx.mock
async def test_language_008_fallback_and_041_precedence(bne, leader_language, field_language, expected):
    rec = _candidate("84-96689-09-3")
    # MARC 008 is controlfield content, and language is offsets 35–37.
    start = "00000nam a2200000   4500" + " " * (35 - 24) + leader_language
    control = f'<m:controlfield tag="008">{start}</m:controlfield>'
    extras = [] if field_language is None else [_df("041", [("a", field_language), ("h", "eng")])]
    raw = rec.replace("</m:record>", control + ''.join(extras) + "</m:record>")
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([raw])))
    meta = (await lookup(bne)).payload
    assert meta.get("language") == expected


@pytest.mark.asyncio
@respx.mock
async def test_empty_sru_result_is_a_genuine_no_match(bne):
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([])))
    result = await lookup(bne)
    assert result.provider == "bne" and result.outcome == "no_match"


@pytest.mark.asyncio
@respx.mock
async def test_97913_hit_has_no_isbn10_equivalent(bne):
    # Checksum-valid 979-13 ISBN, with no ISBN-10 equivalent.
    rec = _candidate("9791300000005", "Contemporary title")
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([rec])))
    result = await lookup(bne, "9791300000005")
    assert result.outcome == "found"
    assert "isbn10" not in result.payload


@pytest.mark.asyncio
@respx.mock
async def test_mismatched_valid_isbn10_is_not_emitted(bne):
    rec = _candidate("84-96689-09-3", "Same metadata")
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([rec])))
    result = await lookup(bne, "9780000000002")
    assert result.outcome == "no_match"


@pytest.mark.asyncio
@respx.mock
async def test_unrelated_valid_isbn10_is_not_emitted_from_exact_isbn13_record(bne):
    rec = _marc(_df("020", [("a", ISBN)]), _df("020", [("a", "0-306-40615-2")]),
                _df("245", [("a", "Exact edition")]))
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([rec])))
    result = await lookup(bne)
    assert result.outcome == "found"
    assert "isbn10" not in result.payload


@pytest.mark.asyncio
@respx.mock
async def test_unicode_title_and_compound_spanish_surname_are_preserved(bne):
    decomposed_author = unicodedata.normalize("NFD", "García Márquez, Gabriel")
    decomposed_title = unicodedata.normalize("NFD", "Cien años de soledad /")
    rec = _marc(_df("020", [("a", "84-96689-09-3")]),
                _df("100", [("a", decomposed_author)]),
                _df("245", [("a", decomposed_title)]))
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([rec])))
    meta = (await lookup(bne)).payload
    assert meta["title"] == "Cien años de soledad"
    assert meta["authors"] == "Gabriel García Márquez"
    assert unicodedata.is_normalized("NFC", meta["authors"])
    assert unicodedata.is_normalized("NFC", meta["title"])


@pytest.mark.asyncio
@respx.mock
async def test_numeric_edition_qualification_does_not_break_isbn_match(bne):
    rec = _candidate("84-96689-09-3 (edición 2007)", "Qualified ISBN")
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([rec])))
    result = await lookup(bne)
    assert result.outcome == "found"
    assert result.payload["title"] == "Qualified ISBN"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "isbn,fixture_name,title_prefix,year,language",
    [
        ("9791370090036", "bne_sru_9791370090036.xml", "Pájaros de Hispanoamérica", 2025, "es"),
        ("9791387564001", "bne_sru_9791387564001.xml", "Què diem els catalans", 2025, "ca"),
        ("9788411105026", "bne_sru_9788411105026.xml", "Pan galego", 2024, "gl"),
        ("9788410332836", "bne_sru_9788410332836.xml", "Gazako oin-oharrak", 2025, "eu"),
    ],
)
@respx.mock
async def test_live_gap_fixtures_parse_exact_edition_metadata(
    bne, monkeypatch, isbn, fixture_name, title_prefix, year, language
):
    monkeypatch.setattr(bne.outbound, "acquire", AsyncMock())
    respx.get(URL).mock(return_value=httpx.Response(200, text=fixture(fixture_name)))
    result = await lookup(bne, isbn)
    assert result.outcome == "found" and result.provider == "bne"
    assert result.payload["title"].startswith(title_prefix)
    assert result.payload["publish_year"] == year
    assert result.payload["language"] == language
    if isbn.startswith("979"):
        assert "isbn10" not in result.payload


@pytest.mark.asyncio
@pytest.mark.parametrize("publication,copyright,expected", [("[2007]", "©2019", 2007), ("2019", "©2007", 2019)])
@respx.mock
async def test_publication_date_precedes_copyright_date(bne, publication, copyright, expected):
    extras = [_df("264", [("c", copyright)], i2="4"), _df("264", [("b", "Publisher"), ("c", publication)], i2="1")]
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([_candidate("84-96689-09-3", extras=extras)])))
    assert (await lookup(bne)).payload["publish_year"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("tag", ["260", "264"])
@respx.mock
async def test_260_publication_fallback_when_no_264_publication(bne, tag):
    if tag == "260":
        extras = [_df("260", [("b", "Old Publisher"), ("c", "1998")])]
    else:
        extras = [_df("264", [("c", "©2000")], i2="4"), _df("260", [("b", "Old Publisher"), ("c", "1998")])]
    respx.get(URL).mock(return_value=httpx.Response(200, text=_sru([_candidate("84-96689-09-3", extras=extras)])))
    meta = (await lookup(bne)).payload
    assert meta["publisher"] == "Old Publisher" and meta["publish_year"] == 1998


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["no_match", "transport_failed"])
async def test_national_miss_or_failure_falls_through_to_general_provider(monkeypatch, outcome):
    from app.routers import items_common
    from app.services import provider_result as pr

    national = AsyncMock(return_value=pr.ProviderResult(outcome, "bne"))
    general_meta = {"title": "Fallback", "authors": "Writer"}
    monkeypatch.setattr(items_common.national, "provider_for", lambda isbn: type("P", (), {"lookup": national})())
    monkeypatch.setattr(items_common.openlibrary, "lookup", AsyncMock(return_value=pr.found("openlibrary", general_meta)))
    monkeypatch.setattr(items_common.hardcover, "lookup_by_isbn", AsyncMock(return_value=pr.no_match("hardcover")))
    monkeypatch.setattr(items_common.googlebooks, "lookup", AsyncMock(return_value=pr.no_match("googlebooks")))
    async with httpx.AsyncClient() as client:
        metadata, source, ids, cascade = await items_common._lookup_metadata(ISBN, None, client)
    assert metadata is general_meta and source == "openlibrary"
    assert cascade.provider == "openlibrary"  # found leg is preserved by combine
    national.assert_awaited_once()


@pytest.mark.asyncio
async def test_bne_hit_keeps_source_and_runs_hardcover_enrichment(monkeypatch):
    from app.routers import items_common
    from app.services import provider_result as pr

    bne_meta = {"title": "Garras y colmillos", "authors": "Jo Walton"}
    hc_meta = {"description": "Enriched", "series_name": "Cycle", "series_position": 2,
               "title": "Tooth and Claw", "subtitle": "A Novel",
               "hardcover_book_id": 7, "hardcover_edition_id": 8,
               "cover_url": "https://hc.invalid/cover"}
    provider = type("P", (), {"lookup": AsyncMock(return_value=pr.found("bne", bne_meta))})()
    monkeypatch.setattr(items_common.national, "provider_for", lambda isbn: provider)
    hc = AsyncMock(return_value=pr.found("hardcover", hc_meta))
    monkeypatch.setattr(items_common.hardcover, "lookup_by_isbn", hc)
    monkeypatch.setattr(items_common.openlibrary, "lookup", AsyncMock(side_effect=AssertionError("BNE hit must short circuit")))
    monkeypatch.setattr(items_common.googlebooks, "lookup", AsyncMock(side_effect=AssertionError("BNE hit must short circuit")))
    async with httpx.AsyncClient() as client:
        metadata, source, ids, _ = await items_common._lookup_metadata(ISBN, "token", client)
        hc.assert_awaited_once_with(ISBN, client, token="token")
    assert source == "bne" and metadata["title"] == "Garras y colmillos"
    assert "cover_url" not in metadata  # BNE response has no cover URL
    assert metadata["description"] == "Enriched"
    assert metadata["series_name"] == "Cycle" and metadata["series_position"] == 2
    assert ids == {"hardcover_book_id": 7, "hardcover_edition_id": 8,
                   "cover_url": "https://hc.invalid/cover",
                   "title": "Tooth and Claw", "subtitle": "A Novel"}


@pytest.mark.asyncio
@respx.mock
async def test_actual_bne_fixture_cascade_selects_bne_source(bne, monkeypatch):
    from app.routers import items_common
    monkeypatch.setattr(bne.outbound, "acquire", AsyncMock())
    respx.get(URL).mock(return_value=httpx.Response(200, text=fixture("bne_sru_9788496689091.xml")))
    monkeypatch.setattr(items_common.openlibrary, "lookup", AsyncMock(side_effect=AssertionError("unexpected fallback")))
    monkeypatch.setattr(items_common.googlebooks, "lookup", AsyncMock(side_effect=AssertionError("unexpected fallback")))
    async with httpx.AsyncClient() as client:
        metadata, source, _, cascade = await items_common._lookup_metadata(ISBN, None, client)
    assert source == "bne" and cascade.provider == "bne"
    assert metadata["title"] == "Garras y colmillos"


@pytest.mark.asyncio
async def test_non_spain_isbn_does_not_consult_national_provider(monkeypatch):
    from app.routers import items_common
    from app.services import provider_result as pr

    bne_module = importlib.import_module("app.services.bne")
    bne_lookup = AsyncMock(side_effect=AssertionError("non-Spain ISBN must not call BNE"))
    monkeypatch.setattr(bne_module, "lookup", bne_lookup)
    openlibrary_lookup = AsyncMock(return_value=pr.no_match("openlibrary"))
    google_lookup = AsyncMock(return_value=pr.no_match("googlebooks"))
    monkeypatch.setattr(items_common.openlibrary, "lookup", openlibrary_lookup)
    monkeypatch.setattr(items_common.googlebooks, "lookup", google_lookup)
    async with httpx.AsyncClient() as client:
        await items_common._lookup_metadata("9780306406157", None, client)
    bne_lookup.assert_not_awaited()
    openlibrary_lookup.assert_awaited_once()
    google_lookup.assert_awaited_once()


def test_bne_registry_prefixes_neighbours_and_labels():
    from app.services import browse_counts, national, scan_outcome
    bne_module = importlib.import_module("app.services.bne")
    assert national.provider_for("9788496689091") is bne_module
    assert national.provider_for("9791300000005") is bne_module
    assert national.provider_for("9780306406157") is None
    assert national.provider_for("9791221200454").__name__.endswith("sbn")
    assert scan_outcome.PROVIDER_LABELS["bne"] == "BNE"
    assert browse_counts.SOURCE_LABELS["bne"] == "BNE"


def test_bne_host_has_one_second_shelf_pacing_policy():
    from app.config import HOST_RATE_LIMITS
    assert HOST_RATE_LIMITS["catalogo.bne.es"] == 1.0


def test_bne_source_persists_on_saved_item(admin_client, db):
    from app.routers.items_common import _save_item
    metadata = {"title": "Garras y colmillos", "authors": "Jo Walton", "publisher": "Puzzle",
                "publish_year": 2007, "page_count": 379, "language": "es"}
    item_id = _save_item(metadata, ISBN, "book", None, "bne", {})
    row = db.execute("SELECT title, source, language FROM items_live WHERE id = ?", (item_id,)).fetchone()
    assert tuple(row) == ("Garras y colmillos", "bne", "es")
