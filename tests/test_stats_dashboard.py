"""Tests for the stats dashboard: SVG chart builders and page aggregations."""
import re
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.currency import invalidate_cache
from app import household
from app.database import get_db
from app.services import finishes, reading, reading_goals, shared_reads, wrapups
from app.services.charts import area_chart, column_chart, hbar_chart, _nice_step
from app.services.wrapups import Period, summarize
from tests.conftest import _insert_item

_CARD = 'data-testid="chart-read-month"'
_MONTHS = ["Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan"]
_isbn_seq = iter(range(9789030007000, 9789030008000))


def _read_book(db, date_finished, media_type="book", **kw):
    """One finished item with a unique ISBN; the window is pinned by the fixture."""
    n = next(_isbn_seq)
    return _insert_item(db, title=f"Read {n}", isbn=str(n), media_type=media_type,
                        reading_status="read", date_finished=date_finished, **kw)


def _month_card(html):
    """The Books-read-per-month card, up to the start of the next card."""
    return html.split(_CARD)[1].split('data-testid="chart-rating"')[0]


def _card_text(html):
    return re.sub(r"<[^>]+>", "", _month_card(html))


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

    @pytest.mark.parametrize("chart", [column_chart, area_chart, hbar_chart])
    def test_a_chart_is_hidden_from_a_screen_reader_that_gets_its_numbers(self, chart):
        html = chart([("A & B", 5), ("2024", 1200)], value_prefix="$", name="Price <now>")
        assert html.startswith("<svg") and 'aria-hidden="true"' in html.split(">")[0]
        assert 'role="img"' not in html
        assert html.endswith('<ul class="sr-only" aria-label="Price &lt;now&gt;">'
                             '<li>A &amp; B: $5</li><li>2024: $1,200</li></ul>')

    @pytest.mark.parametrize("chart", [column_chart, area_chart, hbar_chart])
    def test_an_empty_chart_has_its_words_outside_the_picture(self, chart):
        html = chart([], empty_message="No items yet", name="Growth")
        assert html.split("</svg>")[1] == '<p class="sr-only">No items yet</p>'

    def test_a_single_point_is_told_once(self):
        assert area_chart([("2024-01", 10)], name="Growth").count("<li>") == 1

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
        assert _nice_step(9) == 2.5
        assert _nice_step(0) == 1
        assert _nice_step(400) == 100

    def test_nice_step_whole_is_a_whole_number(self):
        for m in range(1, 1001):
            step = _nice_step(m, whole=True)
            assert step == int(step), m
        assert _nice_step(9, whole=True) == 5
        assert _nice_step(10, whole=True) == 5

    def test_whole_charts_have_no_fractional_ticks(self):
        for m in (9, 10):
            col = column_chart([("a", m), ("b", 1)])
            area = area_chart([("a", 1), ("b", m)], whole=True)
            for svg in (col, area):
                assert "2.50" not in svg and "7.50" not in svg, m
        # default area chart keeps fractions (valuation)
        assert "2.50" in area_chart([("a", 1), ("b", 9)])

    @staticmethod
    def _value_labels(svg):
        return re.findall(r'<text data-chart-value [^>]*>([^<]*)<', svg)

    def test_the_charts_take_every_colour_from_the_theme(self):
        """A fixed colour is right in one theme only: the numbers over the bars
        all but vanished on a light page."""
        pairs = [("2024", 5), ("2025", 12)]
        for svg in (column_chart(pairs), area_chart(pairs), hbar_chart(pairs), column_chart([])):
            assert not re.search(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b", svg)
            painted = set(re.findall(r'(?:fill|stroke)="([^"]+)"', svg)) - {"none", "transparent"}
            assert painted
            assert all(re.fullmatch(r"var\(--shelf-[a-z]+\)", c) for c in painted), painted

    def test_the_colours_the_charts_name_exist(self):
        css = (Path(__file__).parent.parent / "static/css/input.css").read_text(encoding="utf-8")
        pairs = [("2024", 5), ("2025", 12)]
        named = set(re.findall(r"var\((--shelf-[a-z]+)\)", column_chart(pairs) + area_chart(pairs)))
        assert len(named) == 5
        assert all(f"\n  {name}: var(--light" in css for name in named), named

    def test_area_and_bar_charts_mark_their_values(self):
        assert self._value_labels(area_chart([("2024", 5), ("2025", 12)])) == ["12"]
        assert self._value_labels(hbar_chart([("Ann", 5), ("Ben", 12)])) == ["5", "12"]

    def test_twelve_columns_label_every_nonzero_column(self):
        vals = [3, 0, 5, 1, 0, 7, 2, 4, 0, 6, 8, 9]
        svg = column_chart([(f"m{i}", v) for i, v in enumerate(vals)])
        assert self._value_labels(svg) == [str(v) for v in vals if v]

    def test_thirteen_columns_label_only_tallest_and_last(self):
        vals = [3, 1, 5, 1, 2, 9, 2, 4, 1, 6, 8, 7, 4]
        svg = column_chart([(f"m{i}", v) for i, v in enumerate(vals)])
        assert self._value_labels(svg) == ["9", "4"]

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

    def test_growth_chart_ticks_are_whole_numbers(self, admin_client, db):
        # 9 items put the axis max at 9; a 2.5 step would draw 2.50 and 7.50.
        for n in range(9):
            _insert_item(db, title=f"Grow {n}", isbn=f"97890301{n:04d}0")
        db.execute("COMMIT")
        html = admin_client.get("/stats").text
        chart = html.split('data-testid="chart-growth"', 1)[1].split("</svg>", 1)[0]
        assert ">5<" in chart  # the chart has ticks at all
        assert "2.50" not in chart
        assert "7.50" not in chart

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


class TestBooksReadPerMonth:
    """The 12-month window is pinned to 2025-02 .. 2026-01, which crosses a year."""

    @staticmethod
    def _get(client, db):
        db.commit()
        return client.get("/stats").text

    @pytest.fixture(autouse=True)
    def _pin_today(self, monkeypatch):
        from app.routers import pages
        monkeypatch.setattr(pages, "_today", lambda: date(2026, 1, 15))

    def test_twelve_labels_in_order_and_month_titles(self, admin_client, db):
        _read_book(db, "2025-06-10")
        card = _month_card(self._get(admin_client, db))
        svg = card[card.index("<svg"):card.index("</svg>")]
        # x-axis labels are the <text> nodes without a bar value; bar value labels
        # (font-size 10, fill TEXT) also exist, so match by the muted label fill.
        labels = re.findall(r'<text[^>]*font-size="10">([A-Za-z]{3})</text>', svg)
        assert labels == _MONTHS
        assert "<title>Jun: 1</title>" in svg

    def test_empty_month_keeps_its_label_but_has_no_title(self, admin_client, db):
        _read_book(db, "2025-06-10")
        card = _month_card(self._get(admin_client, db))
        svg = card[card.index("<svg"):card.index("</svg>")]
        labels = re.findall(r'<text[^>]*font-size="10">([A-Za-z]{3})</text>', svg)
        assert "Mar" in labels
        assert "<title>Mar:" not in svg

    def test_window_bounds(self, admin_client, db):
        _read_book(db, "2025-01-31")   # 13 months back
        _read_book(db, "2026-03-01")   # future; a different label from the window's first month
        _read_book(db, "2025-02-01")   # first day of the window
        html = self._get(admin_client, db)
        card = _month_card(html)
        assert "<title>Feb: 1</title>" in card
        assert "<title>Jan:" not in card
        assert "<title>Mar:" not in card
        assert "1 book in the last 12 months" in _card_text(html)

    def test_bare_year_counts_nowhere(self, admin_client, db):
        _read_book(db, "2025")
        _read_book(db, "2026")
        html = self._get(admin_client, db)
        assert "<title>" not in _month_card(html)
        assert 'data-testid="stats-read-month-figures"' not in html
        assert "No books finished in the last 12 months" in _card_text(html)

    def test_book_family_only(self, admin_client, db):
        _read_book(db, "2025-07-04", media_type="dvd")
        _read_book(db, "2025-07-05", media_type="cd")
        _read_book(db, "2025-08-04", media_type="audiobook")
        _read_book(db, "2025-09-04", media_type="comic")
        html = self._get(admin_client, db)
        card = _month_card(html)
        assert "<title>Jul:" not in card
        assert "<title>Aug: 1</title>" in card
        assert "<title>Sep: 1</title>" in card
        assert "2 books in the last 12 months" in _card_text(html)

    def test_per_user(self, admin_client, admin_user, editor_user, db):
        _read_book(db, "2025-06-10", state_user=editor_user["id"])
        html = self._get(admin_client, db)
        assert "<title>Jun:" not in _month_card(html)
        assert "No books finished in the last 12 months" in _card_text(html)

    def test_figures_plural(self, admin_client, db):
        for _ in range(18):
            _read_book(db, "2025-10-10")
        text = _card_text(self._get(admin_client, db))
        assert "18 books in the last 12 months" in text
        assert "1.5 a month on average" in text

    def test_figures_singular(self, admin_client, db):
        _read_book(db, "2025-10-10")
        text = _card_text(self._get(admin_client, db))
        assert "1 book in the last 12 months" in text
        assert "1 books" not in text
        assert "0.1 a month on average" in text

    def test_empty(self, admin_client, db):
        html = self._get(admin_client, db)
        assert "No books finished in the last 12 months" in _card_text(html)
        assert 'data-testid="stats-read-month-figures"' not in html


def test_the_year_bar_the_wrapup_and_the_goal_count_agree(admin_client, admin_user, db):
    """One number for one year, on a library that holds a re-read."""
    year = date.today().year
    twice = _read_book(db, f"{year}-01-01")
    reading.add_read(db, admin_user["id"], twice, None, f"{year}-01-01")
    _read_book(db, f"{year}-01-01", media_type="audiobook")
    _read_book(db, f"{year - 1}-05-05")
    db.commit()

    html = admin_client.get("/stats").text
    assert f"<title>{year}: 3</title>" in html
    assert "3 read" in _kpi_text(html)
    with household.household_scope(1), household.user_scope(admin_user["id"]), get_db() as conn:
        assert finishes.books_in_year(conn, year) == 3
        assert summarize(conn, Period(kind="year", key=str(year), label=str(year))).finished_total == 3


@pytest.mark.parametrize("count_shared, total", [(None, 1), (False, 1), (True, 2)])
def test_they_agree_with_a_shared_read_present(admin_client, admin_user, db, count_shared, total):
    """The year bar, the tile, the wrap-up and the goal follow one choice."""
    year = date.today().year
    _read_book(db, f"{year}-01-01")
    together = _read_book(db, f"{year}-01-01")
    db.execute("UPDATE user_reads SET shared = 1 WHERE item_id = ?", (together,))
    db.commit()
    with household.household_scope(1), household.user_scope(admin_user["id"]), get_db() as conn:
        if count_shared is not None:
            shared_reads.set_counts(conn, count_shared)
        assert reading_goals.card(conn, year)["count"] == total
        assert summarize(
            conn, Period(kind="year", key=str(year), label=str(year))).finished_total == total

    html = admin_client.get("/stats").text
    assert f"<title>{year}: {total}</title>" in html
    assert f"{total} read" in _kpi_text(html)


class TestOneSnapshot:
    """Every count on a page is read at one moment (diff-review codex B2)."""

    def test_stats_chart_and_goal_agree_when_a_finish_lands_between_them(
            self, admin_client, admin_user, db, monkeypatch):

        year = date.today().year
        _insert_item(db, title="First", isbn=None, reading_status="read", date_finished=f"{year}-01-01")
        second = _insert_item(db, title="Second", isbn=None)
        db.commit()
        with household.household_scope(1), household.user_scope(admin_user["id"]), get_db() as conn:
            reading_goals.save(conn, year, 10)
        real = finishes.by_year

        def count_then_finish(conn):
            rows = real(conn)
            with get_db() as writer:
                reading.add_read(writer, admin_user["id"], second, None, f"{year}-01-01")
            return rows

        monkeypatch.setattr(finishes, "by_year", count_then_finish)
        html = admin_client.get("/stats").text
        chart = html.split('data-testid="chart-read"', 1)[1].split("</svg>", 1)[0]
        assert f"<title>{year}: 1</title>" in chart
        assert f"1 of 10 books in {year}" in html

    def test_wrapup_total_and_tiles_agree_when_the_read_is_deleted_between_them(
            self, admin_client, admin_user, db, monkeypatch):
        item = _insert_item(db, title="Only Finish", isbn=None, reading_status="read",
                            date_finished="2025-09-09")
        read_id = db.execute("SELECT id FROM user_reads WHERE item_id = ?", (item,)).fetchone()["id"]
        db.commit()
        real = finishes.by_type

        def count_then_delete(conn, key):
            counts = real(conn, key)
            with get_db() as writer:
                reading.delete_read(writer, admin_user["id"], item, read_id)
            return counts

        monkeypatch.setattr(finishes, "by_type", count_then_delete)
        html = admin_client.get("/stats/wrapup?period=2025-09").text
        assert 'data-count="1" data-word="read"' in html
        assert 'data-tile-total="1"' in html

    def test_wrapup_facts_miss_a_finish_that_lands_after_the_counts(
            self, admin_client, admin_user, db, monkeypatch):
        _insert_item(db, title="First", isbn=None, reading_status="read", date_finished="2025-09-09")
        second = _insert_item(db, title="Second", isbn=None, rating=10)
        db.commit()
        real = wrapups.summarize

        def count_then_finish(conn, period):
            summary = real(conn, period)
            with get_db() as writer:
                reading.add_read(writer, admin_user["id"], second, None, "2025-09-10")
            return summary

        with monkeypatch.context() as patched:
            patched.setattr(wrapups, "summarize", count_then_finish)
            html = admin_client.get("/stats/wrapup?period=2025-09").text
        assert 'data-testid="closer-rated"' not in html
        assert 'data-count="1" data-word="read"' in html
        html = admin_client.get("/stats/wrapup?period=2025-09").text
        assert 'data-testid="closer-rated"' in html
        assert 'data-count="2" data-word="read"' in html
