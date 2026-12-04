"""Tests for the stats dashboard: SVG chart builders and page aggregations."""
import re
from unittest.mock import AsyncMock, patch

from app.currency import invalidate_cache
from app.services.charts import area_chart, column_chart, hbar_chart, _nice_step
from tests.conftest import _insert_item


def _kpi_text(html):
    """Plain text of the Finished-in-year KPI card, tags stripped."""
    card = html.split('data-testid="stats-finished-year"')[1].split("</div>")[0]
    return re.sub(r"<[^>]+>", "", card)


def _set_currency(db, code):
    """Write the currency setting straight to the test DB and drop the cache."""
    db.execute(
        "INSERT INTO settings (key, value) VALUES ('currency', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = ?",
        (code, code),
    )
    db.commit()
    invalidate_cache()


class TestChartBuilders:
    def test_column_chart_basic(self):
        svg = column_chart([("2023", 5), ("2024", 12), ("2025", 8)])
        assert svg.startswith("<svg")
        assert "<path" in svg
        assert "2023" in svg and "2025" in svg
        assert "<title>2024: 12</title>" in svg  # hover tooltip

    def test_column_chart_empty(self):
        svg = column_chart([], empty_message="Nothing here")
        assert "Nothing here" in svg
        assert "<path" not in svg

    def test_area_chart_endpoint_label(self):
        svg = area_chart([("2024-01", 10), ("2024-02", 25), ("2024-03", 40)])
        assert "polyline" in svg and "polygon" in svg
        assert ">40<" in svg  # endpoint value label
        assert 'opacity="0.1"' in svg  # area wash

    def test_area_chart_single_point(self):
        svg = area_chart([("2024-01", 10)])
        assert "<svg" in svg and "polyline" in svg

    def test_hbar_chart_values_and_prefix(self):
        svg = hbar_chart([("Frank Herbert", 6), ("Ursula K. Le Guin", 4)], value_prefix="")
        assert "Frank Herbert" in svg
        assert ">6<" in svg

    def test_labels_are_escaped(self):
        """Author names reach SVG text nodes — hostile input must arrive inert."""
        evil = '<script>alert(1)</script>'
        for svg in (
            hbar_chart([(evil, 3)]),
            column_chart([(evil, 3)]),
            area_chart([(evil, 3), (evil, 4)]),
        ):
            assert "<script>" not in svg
            assert "&lt;script&gt;" in svg

    def test_nice_step(self):
        assert _nice_step(9) in (2.5, 5) or _nice_step(9) == 2.5
        assert _nice_step(0) == 1
        assert _nice_step(400) == 100

    def test_value_suffix_empty_matches_no_suffix(self):
        """value_suffix="" (the USD derivation) must append nothing — tick labels
        stay identical to the no-suffix form, pinning the append mechanism rather
        than comparing against pre-T4 output (struck as untestable)."""
        pairs = [("2023", 5), ("2024", 12), ("2025", 8)]
        assert column_chart(pairs) == column_chart(pairs, value_suffix="")
        assert area_chart(pairs) == area_chart(pairs, value_suffix="")
        assert hbar_chart(pairs) == hbar_chart(pairs, value_suffix="")

    def test_value_suffix_appears_in_tick_and_title(self):
        svg = column_chart([("2023", 5), ("2024", 12), ("2025", 8)], value_suffix=" kr")
        assert "12 kr" in svg
        assert "<title>2024: 12 kr</title>" in svg


class TestStatsPage:
    def test_charts_render(self, admin_client, db):
        _insert_item(db, title="Read One", isbn="9789030000112", authors="Frank Herbert",
                     reading_status="read", date_finished="2024-03-01")
        _insert_item(db, title="Read Two", isbn="9789030000280", authors="Frank Herbert, Brian Herbert",
                     reading_status="read", date_finished="2025-01-15")
        _insert_item(db, title="Unread", isbn="9789030000358", authors="Ursula K. Le Guin")
        db.execute("COMMIT")

        html = admin_client.get("/stats").text
        assert "Books Read per Year" in html
        assert "Collection Growth" in html
        assert "Top Authors" in html
        assert html.count("<svg") >= 3
        # first-author aggregation: both books count toward Frank Herbert.
        # (Assert against SVG text nodes — the Recently Added list legitimately
        # shows the full "Frank Herbert, Brian Herbert" string elsewhere.)
        assert ">Frank Herbert<" in html
        assert ">Brian Herbert<" not in html

    def test_finished_this_year_kpi(self, admin_client, db):
        from datetime import date
        _insert_item(db, title="This Year", isbn="9789030000426",
                     reading_status="read", date_finished=f"{date.today().year}-02-01")
        db.execute("COMMIT")
        html = admin_client.get("/stats").text
        assert f"Finished in {date.today().year}" in html

    def test_finished_this_year_kpi_splits_by_verb(self, admin_client, db):
        from datetime import date
        year = date.today().year
        _insert_item(db, title="Book One", isbn="9789030000501", media_type="book",
                     reading_status="read", date_finished=f"{year}-01-05")
        _insert_item(db, title="Book Two", isbn="9789030000518", media_type="book",
                     reading_status="read", date_finished=f"{year}-02-05")
        _insert_item(db, title="A DVD", isbn="9789030000525", media_type="dvd",
                     reading_status="read", date_finished=f"{year}-03-05")
        _insert_item(db, title="A Game", isbn="9789030000532", media_type="video_game",
                     reading_status="read", date_finished=f"{year}-04-05")
        db.execute("COMMIT")
        html = admin_client.get("/stats").text
        kpi = _kpi_text(html)
        assert kpi.count("read") == 1
        assert kpi.count("watched") == 1
        assert kpi.count("played") == 1
        assert "2 read" in kpi
        assert "1 watched" in kpi
        assert "1 played" in kpi

    def test_finished_this_year_kpi_books_only_omits_watch_and_play(self, admin_client, db):
        from datetime import date
        year = date.today().year
        _insert_item(db, title="Only Book", isbn="9789030000549", media_type="book",
                     reading_status="read", date_finished=f"{year}-01-05")
        db.execute("COMMIT")
        html = admin_client.get("/stats").text
        kpi = _kpi_text(html)
        assert "read" in kpi
        assert "watched" not in kpi
        assert "played" not in kpi

    def test_books_read_chart_counts_books_only(self, admin_client, db):
        from datetime import date
        year = date.today().year
        _insert_item(db, title="Chart Book", isbn="9789030000556", media_type="book",
                     reading_status="read", date_finished=f"{year}-01-05")
        for i, media_type in enumerate(("dvd", "dvd", "dvd", "cd", "vinyl", "cassette",
                                         "digital_music", "magazine")):
            _insert_item(db, title=f"Non Book {i}", isbn=f"97890300006{i:02d}", media_type=media_type,
                         reading_status="read", date_finished=f"{year}-06-{(i % 27) + 1:02d}")
        db.execute("COMMIT")
        html = admin_client.get("/stats").text
        assert f"<title>{year}: 1</title>" in html

        kpi = _kpi_text(html)
        # 1 book + cd + vinyl + cassette + digital_music + magazine all default to "read".
        assert "6 read" in kpi
        # the 3 dvds default to "watch".
        assert "3 watched" in kpi

    def test_rating_chart_counts_each_half_star(self, admin_client, admin_user, db):
        for i, r in enumerate((7, 7, 10)):
            _insert_item(db, title=f"Rated {i}", isbn=f"97890300007{i:02d}", rating=r,
                         state_user=admin_user["id"])
        db.execute("COMMIT")
        html = admin_client.get("/stats").text
        assert 'data-testid="chart-rating"' in html and "Your Ratings" in html
        assert "<title>3\u00bd: 2</title>" in html
        assert "<title>5: 1</title>" in html
        assert "Rate items to build this chart" not in html

    def test_rating_chart_empty(self, admin_client, db):
        _insert_item(db, title="Unrated", isbn="9789030000800")
        db.execute("COMMIT")
        assert "Rate items to build this chart" in admin_client.get("/stats").text

    def test_rating_chart_is_per_member(self, client, admin_user, editor_user, db):
        from app.auth import create_token
        _insert_item(db, title="Mine", isbn="9789030000900", rating=7, state_user=admin_user["id"])
        db.execute("COMMIT")
        client.cookies.set("access_token", create_token(
            editor_user["id"], editor_user["username"], editor_user["role"], editor_user["display_name"]))
        html = client.get("/stats").text
        assert "Rate items to build this chart" in html
        assert "<title>3\u00bd: 1</title>" not in html

    def test_valuation_chart_needs_two_snapshots(self, admin_client, db):
        html = admin_client.get("/stats").text
        assert "Run batch valuations" in html

        db.execute("INSERT INTO valuation_history (total_value, priced_count) VALUES (100, 5)")
        db.execute("INSERT INTO valuation_history (total_value, priced_count) VALUES (150, 6)")
        db.execute("COMMIT")
        html = admin_client.get("/stats").text
        assert "Run batch valuations" not in html
        assert "$" in html

    def test_valuation_chart_ticks_use_configured_currency(self, admin_client, db):
        """The chart's own y-axis ticks (not just the KPI total) must carry the
        configured currency's symbol, positioned per that currency's suffix flag."""
        db.execute("INSERT INTO valuation_history (total_value, priced_count) VALUES (100, 5)")
        db.execute("INSERT INTO valuation_history (total_value, priced_count) VALUES (150, 6)")
        db.execute("COMMIT")
        _set_currency(db, "EUR")

        html = admin_client.get("/stats").text
        chart_section = html.split('data-testid="chart-valuation"')[1].split("</svg>")[0]
        assert "€" in chart_section
        assert "$" not in chart_section

    def test_stats_total_uses_manual_override(self, admin_client, db):
        _insert_item(db, title="Overridden", isbn="9789030000662",
                     estimated_value=10.00, manual_value=50.00)
        _insert_item(db, title="Estimated Only", isbn="9789030000730",
                     estimated_value=20.00)
        db.execute("COMMIT")

        html = admin_client.get("/stats").text
        # 50 (manual, overriding 10) + 20 (estimate) = 70
        assert "$70" in html

    def test_stats_total_renders_in_configured_currency(self, admin_client, db):
        _insert_item(db, title="Overridden", isbn="9789030000662",
                     estimated_value=10.00, manual_value=50.00)
        _insert_item(db, title="Estimated Only", isbn="9789030000730",
                     estimated_value=20.00)
        db.execute("COMMIT")
        _set_currency(db, "EUR")

        html = admin_client.get("/stats").text
        # 50 (manual, overriding 10) + 20 (estimate) = 70
        assert "€70" in html

    def test_stats_total_falls_back_when_override_cleared(self, admin_client, db):
        item_id = _insert_item(db, title="Overridden", isbn="9789030000808",
                                estimated_value=10.00, manual_value=50.00)
        _insert_item(db, title="Estimated Only", isbn="9789030000976",
                     estimated_value=20.00)
        db.execute("COMMIT")

        html = admin_client.get("/stats").text
        assert "$70" in html

        db.execute("UPDATE items SET manual_value = NULL WHERE id = ?", (item_id,))
        db.execute("COMMIT")

        html = admin_client.get("/stats").text
        # falls back to estimate: 10 + 20 = 30
        assert "$30" in html


class TestValuationSnapshot:
    def test_batch_valuation_writes_history(self, admin_client, db):
        _insert_item(db, title="Valuable", isbn="9789030000594")
        db.execute("INSERT INTO settings (key, value) VALUES ('isbndb_api_key', 'k')")
        db.execute("COMMIT")

        with patch("app.services.isbndb.lookup_price", new=AsyncMock(return_value={"book": {}})), \
             patch("app.services.isbndb.parse_price", return_value=12.5), \
             patch("app.services.isbndb._load_cache", return_value={}), \
             patch("app.services.isbndb._save_cache"):
            resp = admin_client.post("/api/valuate/all")
        assert resp.json()["priced"] == 1

        from app.database import get_db
        with get_db() as conn:
            rows = conn.execute("SELECT * FROM valuation_history").fetchall()
        assert len(rows) == 1
        assert rows[0]["total_value"] == 12.5
        assert rows[0]["priced_count"] == 1
