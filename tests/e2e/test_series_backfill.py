"""Settings → Data → Maintenance → Fetch Missing Series, in a real browser."""

import json

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


def _stream(page, *events):
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    page.route("**/api/hardcover/series-backfill/stream", lambda route: route.fulfill(
        status=200, content_type="text/event-stream", body=body))


def test_the_button_reports_the_run_and_a_refusal(live_server, authed_page):
    page = authed_page
    page.goto(f"{live_server['url']}/settings?tab=data")
    panel = page.get_by_test_id("series-backfill")
    button = panel.get_by_role("button", name="Fetch Missing Series")

    _stream(page,
            {"type": "progress", "current": 1, "total": 2, "title": "Fourth Case", "status": "found"},
            {"type": "progress", "current": 2, "total": 2, "title": "Standalone", "status": "no series"},
            {"type": "done", "success": 1, "failed": 0, "total": 2})
    button.click()
    expect(panel.get_by_role("status")).to_have_text("Series added to 1 of 2 books.")
    panel.get_by_role("button", name="Show details").click()
    expect(panel.get_by_text("Fourth Case", exact=True).last).to_be_visible()
    expect(button).to_be_enabled()

    page.unroute("**/api/hardcover/series-backfill/stream")
    _stream(page, {"type": "error", "message": "Hardcover refused the token."})
    button.click()
    expect(panel.get_by_role("status")).to_have_text("Hardcover refused the token.")
    expect(button).to_be_enabled()
