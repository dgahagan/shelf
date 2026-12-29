"""Synthetic journal envelopes: no live provider calls or inferred issue identity."""

import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app import config
from app.services import crossref_journals as crossref
from app.services import issn_portal, periodical_scan, provider_result


def journal(**fields):
    return {"status": "ok", "message-type": "journal", "message": {
        "ISSN": ["2280-1472"], "title": "Synthetic Journal", "publisher": "Test Press", **fields,
    }}


async def lookup(payload=None, *, status=200, content=None, headers=None):
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(status, headers=headers, content=content if content is not None else json.dumps(payload).encode())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await crossref.lookup("2280-1472", client)
    return result, requests


@pytest.mark.asyncio
@pytest.mark.parametrize("identifiers", [["2280-1472"], ["22801472"], ["0953-6167", "2280-1472"]])
async def test_exact_checksum_valid_issn_only(identifiers):
    result, requests = await lookup(journal(ISSN=identifiers, URL="https://not-followed.invalid", issue="99"))
    assert result.found and result.provider == "crossref" and result.status == 200
    assert result.payload == {"title": "Synthetic Journal", "publisher": "Test Press", "issn": "2280-1472",
                              "series_name": "Synthetic Journal", "description": None, "language": None}
    assert [str(r.url) for r in requests] == [config.CROSSREF_JOURNAL_URL_DEFAULT.format(issn="2280-1472")]
    assert requests[0].headers["accept"] == "application/json"
    assert "Shelf" in requests[0].headers["user-agent"]


@pytest.mark.asyncio
async def test_valid_wrong_publication_is_a_real_miss():
    result, requests = await lookup(journal(ISSN=["0953-6167"]))
    assert (result.outcome, result.status) == ("no_match", 200)
    assert len(requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("identifier", ["2280-1473", "", "bad", "0000-000X"])
async def test_invalid_input_makes_no_request(identifier):
    fetch = AsyncMock()
    with patch.object(crossref.outbound, "fetch_capped", fetch):
        result = await crossref.lookup(identifier, object())
    assert result.outcome == "no_match" and result.status is None
    fetch.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("status,outcome", [(404, "no_match"), (429, "rate_limited"), (301, "transport_failed"),
                                           (302, "transport_failed"), (401, "transport_failed"), (403, "transport_failed"),
                                           (500, "transport_failed"), (502, "transport_failed"), (503, "transport_failed")])
async def test_http_outcomes_and_redirects_are_not_hits_or_retried(status, outcome):
    result, requests = await lookup(journal(), status=status, headers={"Location": "https://not-followed.invalid/"})
    assert (result.outcome, result.status) == (outcome, status)
    assert len(requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [None, [], {}, {"status": "ok"}, {"status": "error", "message-type": "journal", "message": {}},
    {"status": "ok", "message-type": "work", "message": {}}, journal(ISSN=None), journal(ISSN="2280-1472"),
    journal(ISSN=[]), journal(ISSN=["2280-1473"]), journal(ISSN=["ISSN 2280-1472"]), journal(ISSN=[None]),
    journal(ISSN=["2280-1472"] * 17), journal(title=None), journal(title=[]), journal(title="  "), journal(publisher={})])
async def test_malformed_envelopes_are_failures_with_http_status(payload):
    result, _ = await lookup(payload)
    assert (result.outcome, result.status) == ("transport_failed", 200)


@pytest.mark.asyncio
@pytest.mark.parametrize("content", [b"not JSON", b"\xff", b"[" * 2000, b"x" * (crossref.MAX_RESPONSE_BYTES + 1)])
async def test_bad_json_encoding_depth_and_oversized_body_are_failures(content):
    result, requests = await lookup(content=content)
    assert (result.outcome, result.status) == ("transport_failed", 200)
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_declared_oversize_is_not_consumed():
    class Unreadable(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise AssertionError("Oversized declared body was read")
            yield b""  # pragma: no cover

    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, headers={"Content-Length": str(crossref.MAX_RESPONSE_BYTES + 1)}, stream=Unreadable(),
    ))) as client:
        result = await crossref.lookup("2280-1472", client)
    assert (result.outcome, result.status) == ("transport_failed", 200)


@pytest.mark.asyncio
async def test_text_is_normalised_and_bounded_without_importing_arbitrary_fields():
    result, _ = await lookup(journal(title="  Cafe\u0301\n " + "a" * 400, publisher=" ", link=[{"URL": "https://not-followed.invalid"}]))
    assert result.payload["title"].startswith("Café ")
    assert len(result.payload["title"]) == crossref.MAX_TEXT_CHARS
    assert result.payload["publisher"] is None and "link" not in result.payload


@pytest.mark.asyncio
async def test_non_sorting_marks_are_dropped():
    result, _ = await lookup(journal(title="\x98The \x9cJournal", publisher="\x98The \x9cPress"))
    assert (result.payload["title"], result.payload["publisher"]) == ("The Journal", "The Press")


@pytest.mark.asyncio
async def test_call_time_stub_override_pacing_and_capped_fetch_contract(monkeypatch):
    monkeypatch.setenv("SHELF_CROSSREF_JOURNAL_URL", "http://127.0.0.1:1234/journals/{issn}")
    fetch = AsyncMock(return_value=(httpx.Response(200), json.dumps(journal()).encode()))
    with patch.object(crossref.outbound, "fetch_capped", fetch):
        assert (await crossref.lookup("22801472", object())).found
    assert fetch.await_args.args[1] == "http://127.0.0.1:1234/journals/2280-1472"
    assert fetch.await_args.kwargs == {"max_bytes": crossref.MAX_RESPONSE_BYTES, "headers": crossref._HEADERS,
                                     "timeout": 10, "follow_redirects": False, "retries": 0}
    assert config.HOST_RATE_LIMITS["api.crossref.org"] == 1.0


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [httpx.ConnectError("offline"), httpx.ReadTimeout("slow"), RuntimeError("unavailable")])
async def test_fetch_failures_remain_provider_failures(error):
    with patch.object(crossref.outbound, "fetch_capped", AsyncMock(side_effect=error)):
        result = await crossref.lookup("2280-1472", object())
    assert result.outcome == "transport_failed" and result.status is None


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [None, 7, {}, {"@graph": {}}, {"@graph": [None]},
    {"@graph": [{}]}, {"identifier": "2280-1472"}])
async def test_malformed_portal_is_failure_not_fallback_permission(payload):
    with patch.object(issn_portal.outbound, "fetch", AsyncMock(return_value=httpx.Response(200, json=payload))):
        result = await issn_portal.lookup("2280-1472", object())
    assert (result.outcome, result.status) == ("transport_failed", 200)


@pytest.mark.asyncio
@pytest.mark.parametrize("portal", [provider_result.no_match("issn_portal", status=200),
                                  provider_result.no_match("issn_portal", status=404)])
@pytest.mark.parametrize("code", ["9772280147904", "977228014790405", "977228014790460066"])
async def test_only_genuine_miss_cascades_and_preserves_carrier_and_addon(portal, code):
    fallback = AsyncMock(return_value=provider_result.found("crossref", journal()["message"]))
    with patch.object(issn_portal, "lookup", AsyncMock(return_value=portal)), patch.object(crossref, "lookup", fallback):
        result = await periodical_scan.resolve_barcode(code, object())
    fallback.assert_awaited_once()
    assert fallback.await_args.args[0] == "2280-1472"
    assert result.provider == "crossref" and result.found
    assert result.payload["barcode_ean"] == code[:13]
    assert result.payload["barcode_supplement"] == (code[13:] or None)
    assert result.payload["issue_number"] is None and result.payload["issue_date"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("portal", [provider_result.found("issn_portal", {"title": "Portal"}),
    provider_result.no_match("issn_portal"), provider_result.no_match("issn_portal", status=403),
    provider_result.transport_failed("issn_portal", status=200), provider_result.transport_failed("issn_portal", status=500),
    provider_result.rate_limited("issn_portal", status=429)])
async def test_found_invalid_refused_and_failed_portal_never_cascade(portal):
    fallback = AsyncMock()
    with patch.object(issn_portal, "lookup", AsyncMock(return_value=portal)), patch.object(crossref, "lookup", fallback):
        result = await periodical_scan.resolve_barcode("977228014790460066", object())
    fallback.assert_not_awaited()
    assert result.outcome == portal.outcome and result.provider == portal.provider


@pytest.mark.parametrize("status", [200, 404, 429, 500])
def test_real_dispatch_reads_only_until_explicit_confirmation(editor_client, db, status):
    fallback = provider_result.found("crossref", {"title": "Synthetic Journal", "publisher": "Test Press"}) if status == 200 else (
        provider_result.no_match("crossref", status=404) if status == 404 else
        provider_result.rate_limited("crossref", status=429) if status == 429 else
        provider_result.transport_failed("crossref", status=500))
    with patch.object(issn_portal, "lookup", AsyncMock(return_value=provider_result.no_match("issn_portal", status=404))), \
            patch.object(crossref, "lookup", AsyncMock(return_value=fallback)):
        response = editor_client.post("/api/scan", data={"isbn": "977228014790460066", "mode": "add"})
    assert response.status_code == 200 and 'data-scan-status="periodical_confirm"' in response.text
    db.commit()
    for table in ("items", "item_copies", "periodical_publications", "periodical_issues", "item_links"):
        assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    if status == 200:
        assert 'value="Synthetic Journal"' in response.text
    elif status == 429:
        assert "rate-limiting requests" in response.text
    elif status == 500:
        assert "could not be reached" in response.text
    response = editor_client.post("/api/periodicals/confirm", data={
        "raw_barcode": "977228014790460066", "publication_title": "Reviewed publication", "issue_number": "7",
    })
    assert response.status_code == 200 and 'data-scan-status="added"' in response.text
    db.commit()
    row = db.execute("SELECT barcode_ean, barcode_supplement, issue_number FROM periodical_issues").fetchone()
    assert tuple(row) == ("9772280147904", "60066", "7")
