"""Tests for app/services/wrapups.py — period parsing and period summaries."""
from dataclasses import fields as _dc_fields
from datetime import date

import pytest

from app.database import get_db as _get_db
from app.services import finishes as _finishes
from app.services import journal as _journal
from app.services import reading
from app.services.wrapups import CloserLook, closer_look
from app.services import wrapups
from app.services.wrapups import Period, filled_periods, latest_period, parse_period, summarize
from tests.conftest import _insert_item


class TestParsePeriod:
    def test_missing_falls_back_to_current_month(self):
        today = date(2026, 9, 15)
        p = parse_period(None, today)
        assert p == Period(kind="month", key="2026-09", label="September 2026")

    def test_empty_string_falls_back_to_current_month(self):
        today = date(2026, 9, 15)
        p = parse_period("", today)
        assert p.kind == "month" and p.key == "2026-09"

    def test_malformed_falls_back_to_current_month(self):
        today = date(2026, 9, 15)
        for raw in ("banana", "2026-13", "2026-00", "26-09", "2026/09", "2026-9"):
            p = parse_period(raw, today)
            assert p.kind == "month" and p.key == "2026-09", raw

    def test_line_feed_and_other_script_digits_fall_back(self):
        # `$` lets a trailing line feed through; `\d` lets other scripts' digits through.
        today = date(2026, 9, 15)
        for raw in ("2026\n", "2026-03\n", "\u0662\u0660\u0662\u0666",
                    "\u0662\u0660\u0662\u0666-\u0660\u0663", "2026-0\u0663"):
            p = parse_period(raw, today)
            assert p.kind == "month" and p.key == "2026-09", repr(raw)

    def test_valid_month(self):
        today = date(2026, 9, 15)
        p = parse_period("2026-03", today)
        assert p == Period(kind="month", key="2026-03", label="March 2026")

    def test_valid_year(self):
        today = date(2026, 9, 15)
        p = parse_period("2025", today)
        assert p == Period(kind="year", key="2025", label="2025")

    def test_current_month_explicit(self):
        today = date(2026, 9, 15)
        p = parse_period("2026-09", today)
        assert p == Period(kind="month", key="2026-09", label="September 2026")

    def test_current_year_explicit(self):
        today = date(2026, 9, 15)
        p = parse_period("2026", today)
        assert p == Period(kind="year", key="2026", label="2026")

    def test_future_month_falls_back(self):
        today = date(2026, 9, 15)
        p = parse_period("2026-10", today)
        assert p.kind == "month" and p.key == "2026-09"

    def test_future_year_falls_back(self):
        today = date(2026, 9, 15)
        p = parse_period("2027", today)
        assert p.kind == "month" and p.key == "2026-09"

    def test_past_year_is_valid(self):
        today = date(2026, 1, 1)
        p = parse_period("2025-12", today)
        assert p == Period(kind="month", key="2025-12", label="December 2025")


class TestSummarizeMonthBoundaries:
    def test_membership_excludes_adjacent_days(self, reader, db):
        _insert_item(db, title="Too Early", isbn="9780000000001",
                      reading_status="read", date_finished="2026-08-31")
        _insert_item(db, title="In Bounds Start", isbn="9780000000002",
                      reading_status="read", date_finished="2026-09-01")
        _insert_item(db, title="In Bounds End", isbn="9780000000003",
                      reading_status="read", date_finished="2026-09-30")
        _insert_item(db, title="Too Late", isbn="9780000000004",
                      reading_status="read", date_finished="2026-10-01")

        period = Period(kind="month", key="2026-09", label="September 2026")
        summary = summarize(db, period)

        assert summary.finished_total == 2
        titles = {t["title"] for t in summary.tiles}
        assert titles == {"In Bounds Start", "In Bounds End"}

    def test_year_membership_excludes_adjacent_years(self, reader, db):
        _insert_item(db, title="Last Year", isbn="9780000000005",
                      reading_status="read", date_finished="2025-12-31")
        _insert_item(db, title="This Year Start", isbn="9780000000006",
                      reading_status="read", date_finished="2026-01-01")
        _insert_item(db, title="This Year End", isbn="9780000000007",
                      reading_status="read", date_finished="2026-12-31")
        _insert_item(db, title="Next Year", isbn="9780000000008",
                      reading_status="read", date_finished="2027-01-01")

        period = Period(kind="year", key="2026", label="2026")
        summary = summarize(db, period)

        assert summary.finished_total == 2
        titles = {t["title"] for t in summary.tiles}
        assert titles == {"This Year Start", "This Year End"}


class TestSummarizeTrash:
    def test_trashed_item_never_appears(self, reader, db):
        _insert_item(db, title="Trashed", isbn="9780000000009",
                      reading_status="read", date_finished="2026-09-05",
                      deleted_at="2026-09-06 00:00:00")
        _insert_item(db, title="Live", isbn="9780000000010",
                      reading_status="read", date_finished="2026-09-05")

        period = Period(kind="month", key="2026-09", label="September 2026")
        summary = summarize(db, period)

        assert summary.finished_total == 1
        titles = [t["title"] for t in summary.tiles]
        assert titles == ["Live"]

    def test_trashed_item_excluded_from_additions_fallback(self, reader, db):
        _insert_item(db, title="Trashed Add", isbn="9780000000011",
                      created_at="2026-09-05 00:00:00",
                      deleted_at="2026-09-06 00:00:00")
        _insert_item(db, title="Live Add", isbn="9780000000012",
                      created_at="2026-09-05 00:00:00")

        period = Period(kind="month", key="2026-09", label="September 2026")
        summary = summarize(db, period)

        assert summary.added_total == 1
        assert summary.showing == "added"
        titles = [t["title"] for t in summary.tiles]
        assert titles == ["Live Add"]


class TestSummarizeFallbacks:
    def test_nothing_finished_falls_back_to_additions(self, reader, db):
        _insert_item(db, title="Added One", isbn="9780000000013",
                      created_at="2026-09-01 00:00:00")
        _insert_item(db, title="Added Two", isbn="9780000000014",
                      created_at="2026-09-02 00:00:00")

        period = Period(kind="month", key="2026-09", label="September 2026")
        summary = summarize(db, period)

        assert summary.finished_total == 0
        assert summary.added_total == 2
        assert summary.showing == "added"
        assert len(summary.tiles) == 2
        assert summary.finished == []

    def test_neither_finished_nor_added_is_empty(self, reader, db):
        _insert_item(db, title="Elsewhere", isbn="9780000000015",
                      created_at="2020-01-01 00:00:00")

        period = Period(kind="month", key="2026-09", label="September 2026")
        summary = summarize(db, period)

        assert summary.finished_total == 0
        assert summary.added_total == 0
        assert summary.showing is None
        assert summary.tiles == []
        assert summary.top_author is None


class TestSummarizeCap:
    def test_more_than_cap_caps_tiles_but_not_totals(self, reader, db):
        for i in range(5):
            _insert_item(db, title=f"Book {i}", isbn=f"978000000030{i}",
                         reading_status="read", date_finished=f"2026-09-{i + 1:02d}")

        period = Period(kind="month", key="2026-09", label="September 2026")
        summary = summarize(db, period, cap=3)

        assert summary.finished_total == 5
        assert len(summary.tiles) == 3

    def test_tile_order_is_finished_desc_then_id_desc(self, reader, db):
        id1 = _insert_item(db, title="First", isbn="9780000000020",
                            reading_status="read", date_finished="2026-09-01")
        id2 = _insert_item(db, title="Second", isbn="9780000000021",
                            reading_status="read", date_finished="2026-09-15")
        id3 = _insert_item(db, title="Third Same Day", isbn="9780000000022",
                            reading_status="read", date_finished="2026-09-15")

        period = Period(kind="month", key="2026-09", label="September 2026")
        summary = summarize(db, period)

        ids = [t["id"] for t in summary.tiles]
        assert ids == [id3, id2, id1]


class TestSummarizeVerbs:
    def test_watched_and_played_count_under_their_own_verb(self, reader, db):
        _insert_item(db, title="A Book", isbn="9780000000023", media_type="book",
                      reading_status="read", date_finished="2026-09-01")
        _insert_item(db, title="A DVD", isbn="9780000000024", media_type="dvd",
                      reading_status="read", date_finished="2026-09-02")
        _insert_item(db, title="A Game", isbn="9780000000025", media_type="video_game",
                      reading_status="read", date_finished="2026-09-03")

        period = Period(kind="month", key="2026-09", label="September 2026")
        summary = summarize(db, period)

        assert summary.finished_total == 3
        by_word = dict((word, count) for count, word in summary.finished)
        assert by_word == {"read": 1, "watched": 1, "played": 1}
        # read/watch/play order
        assert [word for _, word in summary.finished] == ["read", "watched", "played"]

    def test_zero_verbs_are_dropped(self, reader, db):
        _insert_item(db, title="Only A Book", isbn="9780000000026", media_type="book",
                      reading_status="read", date_finished="2026-09-01")

        period = Period(kind="month", key="2026-09", label="September 2026")
        summary = summarize(db, period)

        assert summary.finished == [(1, "read")]


class TestSummarizeTopAuthor:
    def test_top_author_over_finished_items(self, reader, db):
        _insert_item(db, title="Book A", isbn="9780000000027",
                      authors="Ann Leckie", reading_status="read", date_finished="2026-09-01")
        _insert_item(db, title="Book B", isbn="9780000000028",
                      authors="Ann Leckie, Someone Else", reading_status="read",
                      date_finished="2026-09-02")
        _insert_item(db, title="Book C", isbn="9780000000029",
                      authors="N. K. Jemisin", reading_status="read", date_finished="2026-09-03")

        period = Period(kind="month", key="2026-09", label="September 2026")
        summary = summarize(db, period)

        assert summary.top_author == ("Ann Leckie", 2)

    def test_top_author_falls_back_to_additions_when_nothing_finished(self, reader, db):
        _insert_item(db, title="Book A", isbn="9780000000031",
                      authors="Becky Chambers", created_at="2026-09-01 00:00:00")
        _insert_item(db, title="Book B", isbn="9780000000032",
                      authors="Becky Chambers", created_at="2026-09-02 00:00:00")

        period = Period(kind="month", key="2026-09", label="September 2026")
        summary = summarize(db, period)

        assert summary.top_author == ("Becky Chambers", 2)

    def test_an_author_nobody_repeats_is_not_top(self, reader, db):
        """qa-wrapups Observation 2: with every count at 1, the alphabetical
        tie-break would crown an arbitrary name."""
        _insert_item(db, title="Book A", isbn="9780000000033",
                      authors="Zadie Smith", reading_status="read", date_finished="2026-09-01")
        _insert_item(db, title="Book B", isbn="9780000000034",
                      authors="Ann Leckie", reading_status="read", date_finished="2026-09-02")

        period = Period(kind="month", key="2026-09", label="September 2026")
        summary = summarize(db, period)

        assert summary.top_author is None


class TestSummarizeRereads:
    """The numbers count reads; the covers and the top author count items."""
    MONTH = Period(kind="month", key="2026-09", label="September 2026")

    @staticmethod
    def _read_twice(db, reader, **kw):
        """A book finished on 2 September and again on 20 September 2026."""
        item_id = _insert_item(db, title="Twice", isbn="9780000000040",
                               reading_status="read", date_finished="2026-09-02", **kw)
        reading.add_read(db, reader["id"], item_id, None, "2026-09-20")
        return item_id

    def test_one_tile_at_the_later_finish(self, reader, db):
        twice = self._read_twice(db, reader)
        between = _insert_item(db, title="Between", isbn="9780000000041",
                               reading_status="read", date_finished="2026-09-10")

        summary = summarize(db, self.MONTH)

        assert [t["id"] for t in summary.tiles] == [twice, between]
        assert (summary.finished_total, summary.finished_items) == (3, 2)
        assert summary.finished == [(3, "read")]

    def test_the_finish_that_orders_a_tile_is_inside_the_period(self, reader, db):
        """A later finish in October does not lift a tile in September."""
        twice = _insert_item(db, title="Twice", isbn="9780000000040",
                             reading_status="read", date_finished="2026-09-02")
        reading.add_read(db, reader["id"], twice, None, "2026-10-20")
        other = _insert_item(db, title="Other", isbn="9780000000041",
                             reading_status="read", date_finished="2026-09-10")

        assert [t["id"] for t in summarize(db, self.MONTH).tiles] == [other, twice]

    def test_one_book_read_twice_makes_no_top_author(self, reader, db):
        self._read_twice(db, reader, authors="Ann Leckie")
        assert summarize(db, self.MONTH).top_author is None

        _insert_item(db, title="Another", isbn="9780000000042", authors="Ann Leckie",
                     reading_status="read", date_finished="2026-09-11")
        assert summarize(db, self.MONTH).top_author == ("Ann Leckie", 2)


class TestLatestPeriod:
    TODAY = date(2026, 9, 15)

    def test_empty_library_is_the_current_month(self, reader, db):
        assert latest_period(db, self.TODAY).key == "2026-09"

    def test_newest_month_with_a_finish_or_an_addition(self, reader, db):
        _insert_item(db, title="Added", isbn="9780000000035", created_at="2026-05-02 00:00:00")
        _insert_item(db, title="Finished", isbn="9780000000036", created_at="2026-03-01 00:00:00",
                      reading_status="read", date_finished="2026-08-20")

        assert latest_period(db, self.TODAY) == Period(kind="month", key="2026-08", label="August 2026")

    def test_future_dates_and_undated_reads_are_ignored(self, reader, db):
        _insert_item(db, title="Past", isbn="9780000000037", created_at="2026-04-02 00:00:00")
        _insert_item(db, title="Future", isbn="9780000000038", created_at="2026-04-03 00:00:00",
                      reading_status="read", date_finished="2026-11-01")
        _insert_item(db, title="Want", isbn="9780000000039", created_at="2026-04-04 00:00:00",
                      reading_status="want_to_read", date_finished="2026-07-01")

        assert latest_period(db, self.TODAY).key == "2026-04"

    def test_a_bare_year_finish_does_not_hide_the_newest_month(self, reader, db):
        """codex-R3: as text "2026" sorts above "2025-10", but it names no month."""
        today = date(2026, 3, 15)
        item_id = _insert_item(db, title="Bare Year", isbn="9780000000043",
                               created_at="2024-05-01 00:00:00", reading_status="reading")
        reading.add_read(db, reader["id"], item_id, None, "2026")
        _insert_item(db, title="Added", isbn="9780000000044", created_at="2025-10-04 00:00:00")

        assert latest_period(db, today) == Period(kind="month", key="2025-10", label="October 2025")
        year = summarize(db, parse_period("2026", today))
        assert (year.finished_total, year.finished_items) == (1, 1)

    def test_a_finish_in_no_real_month_is_skipped(self, reader, db):
        """diff-review codex B3: an archive can carry `2026-00-15`."""
        today = date(2026, 3, 15)
        item_id = _insert_item(db, title="Odd Finish", isbn="9780000000046",
                               created_at="2024-05-01 00:00:00", reading_status="reading")
        for ended in ("2026-00-15", "2025-13-01"):
            reading.add_read(db, reader["id"], item_id, None, ended)
        _insert_item(db, title="Added", isbn="9780000000047", created_at="2025-10-04 00:00:00")
        assert latest_period(db, today).key == "2025-10"

    def test_an_addition_in_no_real_month_is_skipped(self, reader, db):
        _insert_item(db, title="Odd Added", isbn="9780000000048", created_at="2026-00-15 00:00:00")
        _insert_item(db, title="Added", isbn="9780000000049", created_at="2025-10-04 00:00:00")
        assert latest_period(db, date(2026, 3, 15)).key == "2025-10"


class TestFilledPeriods:
    def test_a_first_read_counts_after_a_reread(self, reader, db):
        item_id = _insert_item(db, title="Old Read", isbn="9780000000045",
                               created_at="2025-01-01 00:00:00",
                               reading_status="read", date_finished="2026-02-01")
        assert filled_periods(db) == {"2025", "2025-01", "2026", "2026-02"}
        reading.add_read(db, reader["id"], item_id, None, "2019-06-01")
        assert filled_periods(db) == {"2025", "2025-01", "2026", "2026-02", "2019", "2019-06"}

    @pytest.mark.parametrize("outcome", ["finished", "dnf"])
    @pytest.mark.parametrize("bad", [" c. 1999-01-02", " 1999-01-02", "n.d."])
    def test_a_date_that_names_no_year_is_skipped(self, reader, db, bad, outcome):
        """An imported archive can hold one. It must not hide the real years."""
        _insert_item(db, title="Old", isbn=None, created_at="2022-02-02 00:00:00")
        item = _insert_item(db, title="Odd", isbn=None, created_at="2026-01-01 00:00:00")
        db.execute("INSERT INTO user_reads (user_id, item_id, ended_at, outcome) "
                   "VALUES (?, ?, ?, ?)", (reader["id"], item, bad, outcome))
        _insert_item(db, title="Odd added", isbn=None, created_at=bad)
        db.commit()
        assert filled_periods(db) == {"2022", "2022-02", "2026", "2026-01"}

    def test_a_year_alone_and_a_month_that_does_not_exist_give_the_year_only(self, reader, db):
        for ended in ("2026-00-15", "2025", "2024-13-01"):
            item = _insert_item(db, title=f"Odd {ended}", isbn=None,
                                created_at="2026-01-01 00:00:00")
            db.execute("INSERT INTO user_reads (user_id, item_id, ended_at, outcome) "
                       "VALUES (?, ?, ?, 'finished')", (reader["id"], item, ended))
        db.commit()
        assert filled_periods(db) == {"2026", "2026-01", "2025", "2024"}

    def test_a_year_below_1000_keeps_its_zero(self, reader, db):
        _insert_item(db, title="Mistyped", isbn=None, created_at="0999-05-01 00:00:00")
        assert filled_periods(db) == {"0999", "0999-05"}

    def test_a_future_date_is_kept_as_stored(self, reader, db):
        """Dropping what lies after today is `period_options`' job."""
        _insert_item(db, title="Later", isbn=None, created_at="2031-02-01 00:00:00")
        assert filled_periods(db) == {"2031", "2031-02"}


@pytest.mark.parametrize("prefix, keys", [
    ("2026-05", {"2026", "2026-05"}), ("0999-05", {"0999", "0999-05"}),
    ("2026", {"2026"}), ("2026-00", {"2026"}), ("2026-13", {"2026"}),
    ("2010\n", {"2010"}), ("2010-05", {"2010", "2010-05"}), ("2010-0\n", {"2010"}),
    (" c. 199", set()), ("n.d.", set()), ("", set()),
])
def test_a_stored_prefix_gives_its_year_and_its_real_month(prefix, keys):
    assert wrapups._keys(prefix) == keys


class TestPeriodOptions:
    TODAY = date(2026, 3, 15)

    @staticmethod
    def _keys(today, filled, chosen=None):
        chosen = chosen or parse_period(None, today)
        return [k for k, _ in wrapups.period_options(today, filled, chosen)]

    def test_an_empty_library_lists_this_year_and_month(self):
        assert self._keys(self.TODAY, set()) == ["2026", "2026-03"]

    def test_a_year_then_its_months_newest_first(self):
        keys = self._keys(self.TODAY, {"2024-05", "2024-02", "2025", "2026-01"})
        assert keys == ["2026", "2026-03", "2026-01", "2025", "2024", "2024-05", "2024-02"]

    def test_a_month_brings_its_year(self):
        assert self._keys(self.TODAY, {"2019-06"})[-2:] == ["2019", "2019-06"]

    def test_nothing_after_today_is_listed(self):
        keys = self._keys(self.TODAY, {"2027", "2027-01", "2026-04", "2026-03"})
        assert keys == ["2026", "2026-03"]

    def test_a_chosen_empty_period_is_listed_beside_its_year(self):
        keys = self._keys(self.TODAY, set(), parse_period("2024-02", self.TODAY))
        assert keys == ["2026", "2026-03", "2024", "2024-02"]

    def test_labels_and_a_year_below_1000(self):
        options = wrapups.period_options(self.TODAY, {"0999-05"}, parse_period(None, self.TODAY))
        assert options[-2:] == [("0999", "999 — whole year"), ("0999-05", "May 999")]
        assert options[:2] == [("2026", "2026 — whole year"), ("2026-03", "March 2026")]


# --- the closer look ----------------------------------------------------------------------
#
# Keys are fixed past periods that nothing compares with today (G227). A fact
# is shown only when it has data, so most tests read which fields are set.

_YEAR = Period(kind="year", key="2025", label="2025")
_MONTH = Period(kind="month", key="2025-03", label="March 2025")


def _set_fields(look) -> set[str]:
    """The names of the fields of `look` that hold something."""
    return {f.name for f in _dc_fields(CloserLook) if getattr(look, f.name)}


def _finish(db, title, ended, **kw):
    item = _insert_item(db, title=title, isbn=None, reading_status="read",
                        date_finished=ended, **kw)
    db.commit()
    return item


def _raw_read(db, item_id, user_id, ended, outcome="finished"):
    read_id = db.execute(
        "INSERT INTO user_reads (user_id, item_id, ended_at, outcome) VALUES (?, ?, ?, ?) "
        "RETURNING id", (user_id, item_id, ended, outcome)).fetchone()[0]
    db.commit()
    return read_id


def _goal(db, user_id, year, value, library=1):
    db.execute("INSERT INTO user_settings (user_id, key, value) VALUES (?, ?, ?)",
               (user_id, f"reading_goal.{library}.{year}", str(value)))
    db.commit()


def _entry_on(db, read_id, entered_on, kind="note", body="text"):
    db.execute("INSERT INTO reading_entries (read_id, entered_on, kind, body) VALUES (?, ?, ?, ?)",
               (read_id, entered_on, kind, body))
    db.commit()


def _look(db, period=_YEAR, with_journal=True):
    return closer_look(db, period, with_journal=with_journal)


class TestCloserLook:
    def test_nothing_to_say_is_none_for_a_month_and_for_a_year(self, reader, db):
        assert _look(db, _MONTH) is None
        assert _look(db, _YEAR) is None
        # An addition is not a fact of the closer look.
        _insert_item(db, title="Added", isbn=None, created_at="2025-03-02 00:00:00")
        db.commit()
        assert _look(db, _MONTH) is None
        assert _look(db, _YEAR) is None

    def test_a_goal_alone_shows_at_zero_finishes(self, reader, db):
        _goal(db, reader["id"], 2025, 12)
        look = _look(db)
        assert _set_fields(look) == {"goal"}
        assert look.goal["goal"] == 12 and look.goal["count"] == 0
        assert not look.goal["reached"]
        assert look.months is None and look.no_month == 0

    def test_a_reached_goal_and_an_unreached_one(self, reader, db):
        _finish(db, "One", "2025-01-10")
        _finish(db, "Two", "2025-02-10")
        _goal(db, reader["id"], 2025, 2)
        assert _look(db).goal["reached"] is True
        db.execute("UPDATE user_settings SET value = '3'")
        db.commit()
        goal = _look(db).goal
        assert goal["reached"] is False and goal["count"] == 2

    def test_a_goal_is_for_a_year_period_only(self, reader, db):
        _goal(db, reader["id"], 2025, 12)
        assert _look(db, _MONTH) is None

    def test_another_years_and_another_librarys_goal_do_not_show(self, reader, db):
        _goal(db, reader["id"], 2024, 5)
        _goal(db, reader["id"], 2025, 9, library=2)
        assert _look(db) is None

    def test_a_stop_alone(self, reader, db):
        item = _insert_item(db, title="Stopped", isbn=None)
        db.commit()
        _raw_read(db, item, reader["id"], "2025-03-04", outcome="dnf")
        for period in (_MONTH, _YEAR):
            look = _look(db, period)
            assert _set_fields(look) == {"stopped"} and look.stopped == 1

    def test_a_re_read_alone_in_a_month(self, reader, db):
        item = _finish(db, "Again", "2025-03-04")
        _raw_read(db, item, reader["id"], "2025-03-20")
        look = _look(db, _MONTH)
        assert _set_fields(look) == {"again"} and look.again == 1

    def test_a_year_with_a_finish_gets_its_months(self, reader, db):
        _finish(db, "One", "2025-03-04")
        look = _look(db)
        assert _set_fields(look) == {"months"}
        assert look.months == [0, 0, 1] + [0] * 9 and look.no_month == 0

    def test_a_rating_alone(self, reader, db):
        _finish(db, "Loved", "2025-03-04", rating=9)
        look = _look(db, _MONTH)
        assert _set_fields(look) == {"rated"}
        assert [(r["title"], r["rating"]) for r in look.rated] == [("Loved", 9)]

    def test_lengths_alone(self, reader, db):
        _finish(db, "Long", "2025-03-04", page_count=700)
        _finish(db, "Short", "2025-03-05", page_count=90)
        look = _look(db, _MONTH)
        assert _set_fields(look) == {"lengths"}
        assert (look.lengths[0]["title"], look.lengths[1]["title"]) == ("Long", "Short")

    def test_a_journal_entry_alone_in_a_month_and_in_a_year(self, reader, db):
        item = _insert_item(db, title="Journalled", isbn=None)
        db.commit()
        read = _raw_read(db, item, reader["id"], None, outcome=None)
        _entry_on(db, read, "2025-03-04", kind="quote", body="a line")
        for period in (_MONTH, _YEAR):
            look = _look(db, period)
            assert _set_fields(look) == {"journal"}
            assert look.journal["count"] == 1
            assert look.journal["quotes"][0]["body"] == "a line"

    def test_the_journal_is_not_read_when_the_feature_is_off(self, reader, db, monkeypatch):
        asked = []
        real = _journal.in_period
        monkeypatch.setattr(_journal, "in_period",
                            lambda *a, **kw: asked.append(a) or real(*a, **kw))
        item = _insert_item(db, title="Journalled", isbn=None)
        db.commit()
        _entry_on(db, _raw_read(db, item, reader["id"], None, outcome=None), "2025-03-04")
        assert _look(db, _MONTH, with_journal=True).journal is not None
        assert len(asked) == 1
        assert _look(db, _MONTH, with_journal=False) is None
        assert len(asked) == 1

    def test_the_month_period_has_no_goal_and_no_months(self, reader, db):
        _finish(db, "One", "2025-03-04", rating=9)
        _goal(db, reader["id"], 2025, 1)
        look = _look(db, _MONTH)
        assert look.goal is None and look.months is None and look.no_month == 0

    def test_year_only_finishes_are_in_no_month(self, reader, db):
        _finish(db, "Year only", "2025")
        _finish(db, "No real month", "2025-00-15")
        # Neither is in any month, so there is no chart and nothing to explain.
        assert _look(db) is None
        _goal(db, reader["id"], 2025, 5)
        look = _look(db)
        assert look.goal["count"] == 2
        assert look.months is None and look.no_month == 0
        _finish(db, "March", "2025-03-04")
        look = _look(db)
        assert look.months == [0, 0, 1] + [0] * 9
        assert look.no_month == 2

    def test_the_months_and_the_rest_add_up_to_the_year(self, reader, db):
        for n, ended in enumerate(("2025-01-02", "2025-01-30", "2025-12-31", "2025", "2025-00-01")):
            _finish(db, f"Book {n}", ended)
        look = _look(db)
        with _get_db() as fresh:
            assert sum(look.months) + look.no_month == _finishes.books_in_year(fresh, 2025)
        assert (sum(look.months), look.no_month) == (3, 2)

    def test_a_film_is_in_neither_the_months_nor_the_count(self, reader, db):
        _finish(db, "Film", "2025-03-04", media_type="dvd")
        assert _look(db) is None

    def test_again_never_exceeds_the_finished_count(self, reader, db):
        item = _finish(db, "Thrice", "2025-01-04")
        _raw_read(db, item, reader["id"], "2025-02-04")
        _raw_read(db, item, reader["id"], "2025-03-04")
        _finish(db, "Once", "2025-03-05")
        for period in (_MONTH, _YEAR):
            summary = summarize(db, period)
            assert _look(db, period).again <= summary.finished_total
        assert _look(db, _YEAR).again == 2
