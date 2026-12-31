"""Settings renders each card for the capability its routes demand
(Households 2a, decision D11).

A card follows the gate of the routes its controls call, and a tab shows only
when it holds a visible card. The library's owner and the server admin are two
different principals here: `owner_only` is not a server admin, and
`server_admin_viewer` is only a viewer of the library.
"""

import re

import pytest

#: Context keys that exist only for the instance half of the page.
INSTANCE_KEYS = {
    "shelf_build",
    "settings", "secrets_saved", "secrets_present", "abs_url_present", "item_count",
    "game_platforms_list", "hideable_nav_tab_states", "feature_rows", "profile_rows",
    "current_profile", "price_alert_last_run_display", "price_alert_default_threshold",
    "price_alert_max_threshold", "price_alert_default_cap", "price_alert_max_cap",
    "release_radar_last_run_display", "release_radar_default_cap", "release_radar_max_cap",
    "buy_links_bookshop_hosts", "buy_links_amazon_hosts", "price_links_ebay_hosts",
    "custom_links_rows", "custom_links_max_name", "custom_links_max_url",
}
LIBRARY_KEYS = {"locations", "share_links", "borrowers", "tags", "missing_covers", "cover_queue_stats"}

LIBRARY_HEADINGS = ("Locations", "Tags", "Borrowers", "Maintenance", "Import / Export", "Sharing",
                    "Portable archive")
INSTANCE_HEADINGS = ("Collection", "Navigation", "Game Platforms", "Lending", "Buy links", "Used price links", "Custom links",
                     "Copy labels", "Public address", "Audiobookshelf Sync", "Google Books", "Photo Intake (Vision)",
                     "Backup &amp; Restore", "Users", "API tokens", "Features")


def _has_heading(html, name):
    return re.search(rf"<h2[^>]*>\s*{re.escape(name)}\s*</h2>", html) is not None


@pytest.fixture
def seen_context(monkeypatch):
    """The context dict each `settings.html` render was given."""
    from app.main import app
    templates = app.state.templates
    original = templates.TemplateResponse
    seen = []

    def spy(*args, **kwargs):
        context = args[2] if len(args) > 2 else kwargs.get("context")
        if context is not None:
            seen.append(dict(context))
        return original(*args, **kwargs)

    monkeypatch.setattr(templates, "TemplateResponse", spy)
    return seen


def test_an_owner_who_is_not_a_server_admin_sees_the_library_cards_only(owner_only_client, seen_context):
    r = owner_only_client.get("/settings")
    assert r.status_code == 200
    html = r.text
    for name in LIBRARY_HEADINGS:
        assert _has_heading(html, name), name
    for name in INSTANCE_HEADINGS:
        assert not _has_heading(html, name), name
    for testid in ("tab-users", "tab-features", "buy-links-block", "custom-links-block", "admin-tokens-card",
                   "price-alerts-block", "release-radar-block"):
        assert f'data-testid="{testid}"' not in html, testid
    assert 'data-testid="tab-library"' in html and 'data-testid="tab-data"' in html
    assert html.count('id="import-export"') == 1


def test_the_owner_context_holds_no_instance_key(owner_only_client, seen_context):
    assert owner_only_client.get("/settings").status_code == 200
    context = seen_context[-1]
    assert not INSTANCE_KEYS & context.keys(), INSTANCE_KEYS & context.keys()
    assert LIBRARY_KEYS <= context.keys()


def test_an_owner_gets_working_valuation_and_hardcover_run_controls(owner_only_client, owner_only):
    from app.database import get_db
    from app.services import user_settings
    with get_db() as db:  # Hardcover's streams run on the owner's own account (T11, D14)
        user_settings.put(db, owner_only["id"], "hardcover_token", "owner-token")
    html = owner_only_client.get("/settings").text
    # The run controls render, enabled: valuation's root does not read the key,
    # and Hardcover's reads the owner's own token, never the instance one.
    assert 'data-testid="valuation-run"' in html
    assert 'data-testid="hc-import"' in html and 'data-testid="hc-export"' in html
    assert html.count('data-can-manage-key="0"') == 1
    assert 'data-hc-personal="1"' in html and 'data-testid="hc-connect-notice"' not in html
    assert "data-api-key-saved" not in html and "data-hc-saved" not in html
    # None of the key or token fields is on the page.
    for field in ("isbndb_api_key", "hardcover_token", "clear_isbndb_api_key"):
        assert field not in html, field
    assert "api/hardcover/schedule" not in html


def test_the_run_controls_ignore_the_key_when_the_owner_cannot_manage_it():
    from pathlib import Path
    js = Path("static/js/components-settings.js").read_text()
    # Valuation only: Hardcover's import and export gate on hcPersonal (T11).
    assert js.count("dataset.canManageKey === '0'") == 1
    assert js.count("if (!this.hcPersonal) return;") == 2


def test_an_owner_without_a_token_of_their_own_gets_the_connect_notice(owner_only_client, monkeypatch):
    monkeypatch.setenv("HARDCOVER_TOKEN", "instance-token")
    html = owner_only_client.get("/settings").text
    assert 'data-testid="hc-import"' in html and 'data-testid="hc-export"' in html
    assert 'data-hc-personal=""' in html
    assert html.count('data-testid="hc-connect-notice"') == 2
    assert "instance-token" not in html


def test_a_server_admin_viewer_sees_the_instance_cards_and_no_library_control(
        server_admin_viewer_client, seen_context):
    r = server_admin_viewer_client.get("/settings")
    assert r.status_code == 200
    html = r.text
    for name in INSTANCE_HEADINGS:
        assert _has_heading(html, name), name
    for name in LIBRARY_HEADINGS:
        assert not _has_heading(html, name), name
    # No control that opens a library stream: valuation run, Hardcover
    # import and export, series lookup, cover retry and synopsis backfill.
    for testid in ("valuation-run", "hc-import", "hc-export", "series-backfill"):
        assert f'data-testid="{testid}"' not in html, testid
    for stream in ("startValuation", "startImport", "startExport", "startRetry", "startSynopses"):
        assert stream not in html, stream
    assert not LIBRARY_KEYS & seen_context[-1].keys()
    # Their token and key fields are theirs to manage.
    assert "isbndb_api_key" in html and "hardcover_token" in html
    assert html.count('data-testid="tab-') == 5
    assert 'id="import-export"' not in html


def test_a_user_who_is_both_sees_every_card(admin_client):
    html = admin_client.get("/settings").text
    assert html.count('data-testid="tab-') == 5
    for name in LIBRARY_HEADINGS + INSTANCE_HEADINGS:
        assert _has_heading(html, name), name
    assert 'data-testid="valuation-run"' in html and 'data-api-key-saved' in html


@pytest.mark.parametrize("fixture", ["editor_client", "viewer_client"])
def test_a_member_or_viewer_who_is_not_a_server_admin_is_sent_to_browse(fixture, request):
    r = request.getfixturevalue(fixture).get("/settings", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/browse"


def test_the_integrations_tab_is_hidden_from_an_owner_with_nothing_on_it(owner_only_client):
    from app.database import get_db
    from app.features import set_feature_enabled
    html = owner_only_client.get("/settings").text
    assert 'data-testid="tab-integrations"' in html
    with get_db() as db:
        for key in ("hardcover", "valuation"):
            set_feature_enabled(db, key, False)
    off = owner_only_client.get("/settings").text
    assert 'data-testid="tab-integrations"' not in off
    assert not _has_heading(off, "Collection Valuation") and not _has_heading(off, "Hardcover")
    assert "Turned off in Features" not in off
