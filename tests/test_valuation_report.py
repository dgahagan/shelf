"""Tests for the insurance valuation report (routers/valuation.py)."""
import json
import re
from unittest.mock import AsyncMock, patch

from app.currency import invalidate_cache
from tests.conftest import _insert_item, _insert_location


def _set_currency(db, code):
    """Write the currency setting straight to the test DB and drop the cache."""
    db.execute(
        "INSERT INTO settings (key, value) VALUES ('currency', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = ?",
        (code, code),
    )
    db.commit()
    invalidate_cache()


class TestValuationReport:
    def _seed(self, db):
        office = _insert_location(db, "Office")
        attic = _insert_location(db, "Attic")
        _insert_item(db, title="Priced Office Book", isbn="9789000005017",
                     location_id=office, estimated_value=25.50)
        _insert_item(db, title="Unpriced Office Book", isbn="9789000005185",
                     location_id=office)
        _insert_item(db, title="Attic Book", isbn="9789000005253",
                     location_id=attic, estimated_value=10.00)
        _insert_item(db, title="Homeless Book", isbn="9789000005321",
                     estimated_value=5.00)
        db.execute("COMMIT")

    def test_groups_by_location_with_subtotals(self, admin_client, db):
        self._seed(db)
        html = admin_client.get("/api/valuation/report").text
        assert "Office" in html and "Attic" in html
        assert "Office subtotal (1 priced)" in html
        assert "$25.50" in html
        assert "Attic subtotal (1 priced)" in html

    def test_renders_in_configured_currency(self, admin_client, db):
        self._seed(db)
        _set_currency(db, "EUR")
        html = admin_client.get("/api/valuation/report").text
        assert "€25.50" in html

    def test_includes_unpriced_items(self, admin_client, db):
        self._seed(db)
        html = admin_client.get("/api/valuation/report").text
        assert "Unpriced Office Book" in html
        assert "&mdash;" in html

    def test_unlocated_group_last(self, admin_client, db):
        self._seed(db)
        html = admin_client.get("/api/valuation/report").text
        assert "No location" in html
        assert html.index("No location") > html.index("Attic")
        assert html.index("No location") > html.index("Office")

    def test_a_shelf_called_no_location_is_not_the_unlocated_group(self, admin_client, db):
        shelf = _insert_location(db, "No location")
        _insert_item(db, title="Shelved Book", isbn=None, location_id=shelf, estimated_value=7.00)
        _insert_item(db, title="Homeless Book", isbn=None, estimated_value=5.00)
        db.execute("COMMIT")

        def subtotals(**kwargs):
            html = admin_client.get("/api/valuation/report", **kwargs).text
            return [foot.split("(")[0].rsplit(">", 1)[1].strip()
                    for foot in html.split("<tfoot")[1:]], html

        labels, html = subtotals()
        assert labels == ["No location subtotal", "No location subtotal"]
        assert "$7.00" in html and "$5.00" in html
        _, html = subtotals(headers={"Accept-Language": "it"})
        assert re.findall(r'<h2 class="text-lg font-semibold">([^<]*)</h2>', html)[:2] == [
            "No location", "Nessuna posizione"]

    def test_total_value_sums_priced_only(self, admin_client, db):
        self._seed(db)
        html = admin_client.get("/api/valuation/report").text
        assert "$40.50" in html  # 25.50 + 10.00 + 5.00

    def test_empty_library(self, admin_client):
        html = admin_client.get("/api/valuation/report").text
        assert "No items in the library yet." in html


class TestManualValueOverride:
    def test_totals_and_sort_use_effective_value(self, admin_client, db):
        office = _insert_location(db, "Office")
        # Manual value lower than estimate — effective value should be the manual one.
        _insert_item(db, title="Alpha High Estimate Low Manual", isbn="9789000006014",
                     location_id=office, estimated_value=100.00, manual_value=10.00)
        # Manual value higher than estimate — effective value should be the manual one.
        _insert_item(db, title="Beta Low Estimate High Manual", isbn="9789000006182",
                     location_id=office, estimated_value=5.00, manual_value=90.00)
        db.execute("COMMIT")

        html = admin_client.get("/api/valuation/report").text

        # Effective total is 10 + 90 = 100.00, not the estimated_value sum (105.00) —
        # a wrong column here would give the wrong total.
        assert "$100.00" in html
        assert "$105.00" not in html

        # Sort is by effective value descending: Beta (effective 90) must rank
        # above Alpha (effective 10) — sorting by estimated_value would reverse this.
        assert html.index("Beta Low Estimate High Manual") < html.index("Alpha High Estimate Low Manual")

    def test_manual_value_of_zero_is_priced_not_estimated(self, admin_client, db):
        # A declared value of 0 is a price. Treating it as unpriced added the
        # average price (20.00) for it and reported a 40.00 grand total.
        _insert_item(db, title="Priced Twenty", isbn="9789000006014",
                     estimated_value=20.00)
        _insert_item(db, title="Declared Worthless", isbn="9789000006182",
                     estimated_value=50.00, manual_value=0)
        db.execute("COMMIT")

        html = admin_client.get("/api/valuation/report").text

        assert "$40.00" not in html
        assert "$20.00" in html
        assert "$0.00" in html

    def test_manual_badge_marks_overridden_rows_only(self, admin_client, db):
        _insert_item(db, title="Manual Priced Book", isbn="9789000006250",
                     estimated_value=15.00, manual_value=99.00)
        _insert_item(db, title="Plain Estimated Book", isbn="9789000006328",
                     estimated_value=15.00)
        db.execute("COMMIT")

        html = admin_client.get("/api/valuation/report").text
        assert "$99.00" in html
        # Badge shows once, for the manually-overridden row only.
        assert html.count(">manual<") == 1

    def test_estimated_only_item_unaffected_by_manual_value_feature(self, admin_client, db):
        """Regression guard: an item with no manual override behaves exactly
        as before the feature — same displayed value, no badge."""
        _insert_item(db, title="Estimate Only Book", isbn="9789000006496",
                     estimated_value=42.00)
        db.execute("COMMIT")

        html = admin_client.get("/api/valuation/report").text
        assert "$42.00" in html
        assert html.count(">manual<") == 0


class TestValuateStream:
    """GET /api/valuate/stream — all money formatting is server-side, so the
    client never hardcodes a currency symbol (issue #26)."""

    def _events(self, resp):
        return [json.loads(line[6:]) for line in resp.text.splitlines()
                if line.startswith("data: ")]

    def _run(self, admin_client, db, price=12.5):
        """Drive one streamed valuation over a single priced item."""
        _insert_item(db, title="Streamed Book", isbn="9789000007004")
        db.execute("INSERT INTO settings (key, value) VALUES ('isbndb_api_key', 'k')")
        db.commit()
        with patch("app.services.isbndb.lookup_price",
                   new=AsyncMock(return_value={"book": {}})), \
             patch("app.services.isbndb.parse_price", return_value=price), \
             patch("app.services.isbndb._load_cache", return_value={}), \
             patch("app.services.isbndb._save_cache"):
            return self._events(admin_client.get("/api/valuate/stream"))

    def test_progress_carries_a_priced_flag_and_formatted_status(self, admin_client, db):
        events = self._run(admin_client, db)
        progress = [e for e in events if e["type"] == "progress"]
        assert progress and progress[0]["priced"] is True
        # Server-formatted — the client no longer builds the symbol itself.
        assert progress[0]["status"] == "$12.50"

    def test_unpriced_item_reports_priced_false(self, admin_client, db):
        events = self._run(admin_client, db, price=None)
        progress = [e for e in events if e["type"] == "progress"]
        assert progress and progress[0]["priced"] is False
        assert progress[0]["status"] == "no price"

    def test_done_carries_a_formatted_total(self, admin_client, db):
        events = self._run(admin_client, db)
        done = events[-1]
        assert done["type"] == "done"
        assert done["total_display"] == "$12.50"
        # The raw count/total keys the panel still reads are untouched.
        assert done["priced"] == 1 and done["total_value"] == 12.5

    def test_amounts_render_in_the_configured_currency(self, admin_client, db):
        _set_currency(db, "EUR")
        events = self._run(admin_client, db)
        progress = [e for e in events if e["type"] == "progress"]
        assert progress[0]["status"] == "\u20ac12.50"
        assert events[-1]["total_display"] == "\u20ac12.50"


class TestISBNdbUSDCaveat:
    """ISBNdb prices are USD list prices with no conversion applied \u2014 the
    settings page and the report footer must each show a caveat, but only
    when the configured currency is not USD (issue #26)."""

    CAVEAT_TEXT = "ISBNdb prices are USD list prices"

    def test_settings_page_shows_caveat_under_non_usd_currency(self, admin_client, db):
        _set_currency(db, "EUR")
        html = admin_client.get("/settings").text
        assert self.CAVEAT_TEXT in html

    def test_settings_page_hides_caveat_under_usd_default(self, admin_client):
        html = admin_client.get("/settings").text
        assert self.CAVEAT_TEXT not in html

    def test_report_footer_shows_caveat_under_non_usd_currency(self, admin_client, db):
        self._seed_priced_item(db)
        _set_currency(db, "EUR")
        html = admin_client.get("/api/valuation/report").text
        assert self.CAVEAT_TEXT in html

    def test_report_footer_hides_caveat_under_usd_default(self, admin_client, db):
        self._seed_priced_item(db)
        html = admin_client.get("/api/valuation/report").text
        assert self.CAVEAT_TEXT not in html

    def _seed_priced_item(self, db):
        _insert_item(db, title="Priced Book", isbn="9789000007004", estimated_value=9.99)
        db.execute("COMMIT")


class TestValuationIsOwnedOnly:
    """The valuation concerns what you own (#125) — a wishlisted or neither
    row must not appear on the report, count toward its totals, be swept for
    a price by either batch sweep, or feed the Stats snapshot / Est. Value
    tile."""

    def _seed_partition(self, db):
        owned_id = _insert_item(db, title="Owned Book", isbn="9789000007011",
                                 estimated_value=40.00)
        wishlisted_id = _insert_item(db, title="Wishlisted Book", isbn="9789000007028",
                                      owned=0, wishlisted=True, estimated_value=15.00)
        neither_id = _insert_item(db, title="Neither Book", isbn="9789000007035",
                                   owned=0, estimated_value=25.00)
        db.execute("COMMIT")
        return owned_id, wishlisted_id, neither_id

    def test_report_lists_owned_and_omits_wishlisted_and_neither(self, admin_client, db):
        self._seed_partition(db)
        html = admin_client.get("/api/valuation/report").text
        assert "Owned Book" in html
        assert "Wishlisted Book" not in html
        assert "Neither Book" not in html
        # Total is the owned row alone (40.00) — not 40 + 15 + 25 = 80.
        assert "$40.00" in html
        assert "$80.00" not in html

    def test_report_total_with_isbn_excludes_them(self, admin_client, db):
        self._seed_partition(db)
        html = admin_client.get("/api/valuation/report").text
        # All three rows carry an ISBN, but only the owned one counts.
        assert "/ 1 with ISBN" in html

    def test_snapshot_total_value_excludes_them(self, admin_client, db):
        self._seed_partition(db)
        from app.database import get_db
        from app.routers.valuation import _snapshot_valuation

        _snapshot_valuation()
        with get_db() as conn:
            row = conn.execute(
                "SELECT * FROM valuation_history ORDER BY id DESC LIMIT 1"
            ).fetchone()
        assert row["total_value"] == 40.00
        assert row["priced_count"] == 1

    def test_valuate_all_prices_only_owned_isbns(self, admin_client, db):
        self._seed_partition(db)
        db.execute("INSERT INTO settings (key, value) VALUES ('isbndb_api_key', 'k')")
        db.commit()

        with patch("app.services.isbndb.lookup_price",
                   new=AsyncMock(return_value={"book": {}})) as mock_lookup, \
             patch("app.services.isbndb.parse_price", return_value=12.5), \
             patch("app.services.isbndb._load_cache", return_value={}), \
             patch("app.services.isbndb._save_cache"):
            resp = admin_client.post("/api/valuate/all")

        assert resp.json()["total"] == 1
        requested_isbns = [call.args[0] for call in mock_lookup.await_args_list]
        assert requested_isbns == ["9789000007011"]

    def test_valuate_all_stream_prices_only_owned_isbns(self, admin_client, db):
        self._seed_partition(db)
        db.execute("INSERT INTO settings (key, value) VALUES ('isbndb_api_key', 'k')")
        db.commit()

        with patch("app.services.isbndb.lookup_price",
                   new=AsyncMock(return_value={"book": {}})) as mock_lookup, \
             patch("app.services.isbndb.parse_price", return_value=12.5), \
             patch("app.services.isbndb._load_cache", return_value={}), \
             patch("app.services.isbndb._save_cache"):
            resp = admin_client.get("/api/valuate/stream")
            resp.text  # drain the stream so the sweep completes

        requested_isbns = [call.args[0] for call in mock_lookup.await_args_list]
        assert requested_isbns == ["9789000007011"]

    def test_stats_page_est_value_excludes_them(self, admin_client, db):
        self._seed_partition(db)
        html = admin_client.get("/stats").text
        assert "$40" in html
        assert "$80" not in html
