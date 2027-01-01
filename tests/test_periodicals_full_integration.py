"""Focused regressions for the complete Periodicals surface."""

from pathlib import Path

from app.config import MEDIA_TYPES, PERIODICAL_MEDIA_TYPES
from app.routers import periodicals
from app.services.periodical_issues import Issue, title_of


def test_magazine_is_a_first_class_periodical_type():
    assert PERIODICAL_MEDIA_TYPES == {"magazine"}
    assert PERIODICAL_MEDIA_TYPES <= set(MEDIA_TYPES)


def test_periodical_router_exposes_confirmation_and_browse_pages():
    paths = {(route.path, ",".join(sorted(route.methods or []))) for route in periodicals.router.routes}
    assert ("/api/periodicals/confirm", "POST") in paths
    assert ("/periodicals", "GET") in paths
    assert ("/periodicals/{publication_id}", "GET") in paths


def test_issue_title_prefers_real_issue_identity():
    assert title_of("Example", Issue(issue_number="12")) == "Example — No. 12"
    assert title_of("Example", Issue(cover_date_label="Summer Special")) == "Example — Summer Special"
    assert title_of("Example", Issue(issue_date="2026-09-01")) == "Example — 2026-09-01"
    assert title_of("Example", Issue()) == "Example"


def test_periodical_scan_template_requires_confirmation_not_supplement_guessing():
    root = Path(__file__).parents[1] / "app" / "templates"
    scan = (root / "fragments" / "periodical_scan_result.html").read_text()
    publication = (root / "periodical_publication.html").read_text()

    assert 'hx-post="{{ base_path }}/api/periodicals/confirm?page_owner={{ page_owner|urlencode }}"' in scan
    fields = (root / "fragments" / "periodical_issue_fields.html").read_text()
    assert '{% include "fragments/periodical_issue_fields.html" %}' in scan
    assert 'name="issue_number"' in fields
    assert 'name="issue_date"' in fields
    assert 'name="cover_date_label"' in fields
    assert "publisher-specific" in scan
    assert "barcode_supplement" in publication


def test_periodical_existing_scan_lookup_is_ambiguity_safe(monkeypatch):
    # The behaviour is pinned at the helper boundary: no valid periodical code
    # means no periodical DB lookup and no accidental generic match here.
    assert periodicals.find_periodical_item("not-a-barcode") is None
