"""The messages of series, periodicals, libraries and readers, in the reader's language."""
import re
from unittest.mock import AsyncMock, patch

import pytest

from app.services import periodicals, provider_result
from tests.conftest import _insert_item, in_language
from tests.test_release_watch_routes import HX, _meta, _series, _toast, _watch

BARCODE = "977016173700805"


# ── The Series page ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("language, page, menu", [
    ("de", "Reihen", "Reihe"), ("fr", "Série", "Série"), ("it", "Serie", "Serie"),
    ("zh_Hans", "系列", "系列"), ("", "Series", "Series"),
])
def test_the_series_page_has_a_name_of_its_own(admin_client, db, language, page, menu):
    _insert_item(db, title="Dune", series_name="Dune Saga")
    db.commit()
    admin_client.post("/api/account/language", data={"language": language})
    text = admin_client.get("/series").text
    assert f"<title>{page} — Shelf</title>" in text
    assert re.search(rf'<h1 class="text-2xl font-bold">{page} <span', text)
    assert re.search(rf'href="/series"[^>]*>(?:(?!</a>).)*\b{menu}\s*<', text, re.S)
    assert f"<title>Dune Saga — {page} — Shelf</title>" in admin_client.get("/series/Dune%20Saga").text
    assert f"&larr; {page}</a>" in admin_client.get("/upcoming").text


@pytest.mark.parametrize("language, one, two, watched_one, watched_two", [
    ("de", "1 weitere Reihe wird beobachtet", "2 weitere Reihen werden beobachtet",
     "1 vollständige Reihe wird schon beobachtet", "Alle 2 vollständigen Reihen werden schon beobachtet"),
    ("", "Watching 1 more series", "Watching 2 more series",
     "1 complete series is already watched", "All 2 complete series are already watched"),
])
@pytest.mark.parametrize("count", [1, 2])
def test_watching_all_counts_correctly(admin_client, db, language, one, two, watched_one, watched_two, count):
    admin_client.post("/api/account/language", data={"language": language})
    for name in ("Dune", "Emma")[:count]:
        _series(db, name)
        _meta(db, name, 0)
    db.commit()
    added = _toast(admin_client.post("/api/series/watch-all", headers=HX))["message"]
    again = _toast(admin_client.post("/api/series/watch-all", headers=HX))["message"]
    assert (added, again) == ((one, watched_one) if count == 1 else (two, watched_two))


def test_series_refusals_are_german(german):
    assert _toast(german.post("/api/series/watch-all", headers=HX))["message"].startswith(
        "Keine geprüfte, vollständige Reihe")
    assert _toast(_watch(german, "Gone", "1", headers=HX))["message"] == "Reihe nicht gefunden"
    assert _watch(german, " ", "1").json()["message"] == "Name der Reihe erforderlich"
    assert _toast(german.post("/api/upcoming/999/dismiss"))["message"] == "Diese Ankündigung gibt es nicht mehr"


# ── Periodicals ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("result, words", [
    (provider_result.rate_limited("issn"), "Die ISSN-Quelle begrenzt gerade die Anfragen."),
    (provider_result.transport_failed("issn"), "Die ISSN-Quelle war nicht erreichbar."),
    (provider_result.rejected("issn", status=401), "Die ISSN-Quelle hat die Abfrage abgelehnt."),
    (provider_result.no_match("issn"), "Zu dieser ISSN gibt es keine Angaben."),
    (provider_result.no_credential("issn"), "Angaben zur Publikation waren nicht verfügbar;"),
])
def test_a_lookup_that_fails_says_why_in_german(german, result, words):
    with patch("app.routers.periodicals.periodical_scan.resolve_barcode", new=AsyncMock(return_value=result)):
        assert words in german.post("/api/scan", data={"isbn": BARCODE, "mode": "add"}).text


def test_the_assisted_search_is_german(german):
    url = "/api/periodicals/assist/"
    refused = {"raw_barcode": "123", "volume_id": "x"}
    assert "Ein gültiger Zeitschriften-Barcode ist erforderlich" in german.get(url + "search", params=refused).text
    assert "Ein gültiger Zeitschriften-Barcode ist erforderlich" in german.get(url + "select", params=refused).text
    asked = {"raw_barcode": BARCODE, "volume_id": "x"}
    lookup = "app.routers.periodicals.periodical_google.lookup_issue"
    with patch(lookup, new=AsyncMock(return_value=provider_result.no_match("google"))):
        assert "Dieser Treffer ist nicht mehr verfügbar." in german.get(url + "select", params=asked).text
    with patch(lookup, new=AsyncMock(return_value=provider_result.found("google", {"title": "Popular Science"}))):
        assert "Treffer von Google Books übernommen." in german.get(url + "select", params=asked).text


def test_a_failed_magazine_search_says_why_in_german(german):
    failed = AsyncMock(return_value=provider_result.transport_failed("google"))
    with patch("app.routers.periodicals.periodical_google.search_issues", new=failed):
        text = german.get("/api/periodicals/assist/search",
                          params={"q": "Popular Science", "raw_barcode": BARCODE}).text
    assert "Google Books war nicht erreichbar." in text


@pytest.mark.parametrize("issn, german_text, english", [
    ("2049-3631", "Das Prüfzeichen der ISSN ist ungültig", "ISSN check digit is invalid"),
    ("12", "Eine ISSN besteht aus sieben Ziffern und einem gültigen Prüfzeichen",
     "ISSN must contain seven digits and a valid check character"),
])
def test_a_wrong_issn(german, issn, german_text, english):
    resp = german.post("/api/periodicals/confirm", data={
        "raw_barcode": BARCODE, "publication_title": "Popular Science", "publication_issn": issn, "mode": "add"})
    assert resp.status_code == 200
    [shown] = re.findall(r"<p[^>]*data-scan-error>(.*?)</p>", resp.text)
    assert shown == german_text
    with in_language("en"), pytest.raises(ValueError, match=english):
        periodicals.normalise_issn(issn)


# ── Libraries and readers ─────────────────────────────────────────────────────

def test_a_library_or_a_reader_that_is_gone(german):
    resp = german.post("/api/libraries/999/switch")
    assert resp.status_code == 404 and "Bibliothek nicht gefunden" in resp.text
    resp = german.post("/reading-as", data={"reader_id": "999"})
    assert resp.status_code == 404 and "Leserprofil nicht gefunden" in resp.text
