"""`app/services/release_notes.py`: which version ran before this one, and the
notes of the versions since."""

import asyncio
import logging
import time
from contextlib import contextmanager

import pytest

from app import version
from app.database import get_db, set_setting
from app.services import release_notes
from app.version import Build, Release


def _build(number):
    return Build(number, True, ())


def _start(number):
    release_notes.record_start(_build(number))


def _rows():
    with get_db() as db:
        return tuple(
            row["value"] if row else None
            for row in (
                db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
                for key in ("app_version", "app_version_previous")
            )
        )


def _store(**rows):
    with get_db() as db:
        for key, value in rows.items():
            set_setting(db, key, value)


def _from(number):
    with get_db() as db:
        return release_notes.updated_from(db, _build(number))


def _warnings(caplog):
    return [r for r in caplog.records if r.name == "app.services.release_notes"]


class TestWhichVersionRanBefore:
    def test_the_first_start_claims_no_update(self):
        _start("1.0.0")
        assert _rows() == ("1.0.0", None)
        assert _from("1.0.0") is None

    def test_the_same_version_again_writes_nothing(self, monkeypatch):
        _start("1.0.0")
        _start("1.1.0")
        written = []

        @contextmanager
        def counting():
            with get_db() as db:
                before = db.total_changes
                yield db
                written.append(db.total_changes - before)

        monkeypatch.setattr(release_notes, "get_db", counting)
        _start("1.1.0")
        assert written == [0]
        assert _rows() == ("1.1.0", "1.0.0")
        assert _from("1.1.0") == "1.0.0"

    def test_each_update_moves_the_old_version_across(self):
        for number in ("1.0.0", "1.1.0", "1.4.2"):
            _start(number)
        assert _rows() == ("1.4.2", "1.1.0")
        assert _from("1.4.2") == "1.1.0"

    def test_versions_compare_as_numbers(self):
        _start("0.9.0")
        _start("0.10.0")
        assert _from("0.10.0") == "0.9.0"

    def test_a_downgrade_claims_no_update_and_the_next_update_does(self):
        _start("1.2.0")
        _start("1.1.0")
        assert _rows() == ("1.1.0", "1.2.0")
        assert _from("1.1.0") is None
        _start("1.3.0")
        assert _from("1.3.0") == "1.1.0"

    def test_an_unknown_version_keeps_the_rows(self):
        _start("1.0.0")
        _start("1.1.0")
        _start(None)
        assert _rows() == ("1.1.0", "1.0.0")
        assert _from(None) is None

    @pytest.mark.parametrize("previous", ["", "1.0", "1.0.0+source", "1.0.0\n", "<b>1.0.0</b>", "١.0.0",
                                          b"1.0.0", pytest.param("1.0." + "9" * 5000, id="long")])
    def test_a_stored_value_that_is_no_version_is_not_shown(self, previous):
        _store(app_version="1.1.0", app_version_previous=previous)
        assert _from("1.1.0") is None

    @pytest.mark.parametrize("key", ["app_version", "app_version_previous"])
    def test_a_stored_text_that_is_not_utf8_reads_as_absent(self, key):
        """The bell reads both rows on every page; the driver would raise."""
        _store(app_version="1.1.0", app_version_previous="1.0.0")
        with get_db() as db:
            db.execute("UPDATE settings SET value = CAST(x'80' AS TEXT) WHERE key = ?", (key,))
        assert _from("1.1.0") is None

    def test_a_restored_backup_counts_from_the_next_start(self):
        # The backup was made by 1.1.0, which had been updated from 1.0.0.
        _store(app_version="1.1.0", app_version_previous="1.0.0")
        assert _from("1.5.0") is None
        _start("1.5.0")
        assert _from("1.5.0") == "1.1.0"

    def test_both_rows_come_from_one_statement(self, db):
        _store(app_version="1.1.0", app_version_previous="1.0.0")
        seen = []
        db.set_trace_callback(seen.append)
        assert release_notes.updated_from(db, _build("1.1.0")) == "1.0.0"
        db.set_trace_callback(None)
        assert len(seen) == 1

    def test_a_failing_write_changes_nothing_and_does_not_raise(self, monkeypatch, caplog):
        _start("1.0.0")
        _start("1.1.0")

        def fails_on_the_second(db, key, value):
            if key == "app_version":
                raise OSError("disk full")
            set_setting(db, key, value)

        monkeypatch.setattr(release_notes, "set_setting", fails_on_the_second)
        with caplog.at_level(logging.WARNING):
            _start("1.2.0")
        assert _rows() == ("1.1.0", "1.0.0")
        assert len(_warnings(caplog)) == 1

    def test_the_warning_is_logged_after_the_transaction(self, monkeypatch):
        """A log line inside it would wait on its own lock (the database log
        writes on a second connection)."""
        open_blocks = []

        @contextmanager
        def tracked():
            with get_db() as db:
                open_blocks.append(db)
                try:
                    yield db
                finally:
                    open_blocks.pop()

        def fails(db, key, value):
            raise OSError("disk full")

        at_the_warning = []
        monkeypatch.setattr(release_notes, "get_db", tracked)
        monkeypatch.setattr(release_notes, "set_setting", fails)
        monkeypatch.setattr(release_notes.logger, "warning",
                            lambda *args: at_the_warning.append(len(open_blocks)))
        _start("1.0.0")
        assert at_the_warning == [0]


class TestReduceNotes:
    def test_every_version_in_the_changelog_reduces(self):
        releases = version.current().releases
        assert len(releases) > 200
        for release in releases:
            notes = release_notes.reduce_notes(release.body)
            assert notes, release.number
            for kind, text in notes:
                assert kind in ("heading", "item", "subitem", "text")
                assert text.strip() and "](" not in text and "**" not in text, (release.number, text)

    def test_lines_that_belong_together_are_joined(self):
        body = "One\ntwo.\n\nThree.\n\n### Added\nFour\n- Five\n  six.\n- Seven.\n\n  Eight."
        assert release_notes.reduce_notes(body) == [
            ("text", "One two."), ("text", "Three."), ("heading", "Added"), ("text", "Four"),
            ("item", "Five six."), ("item", "Seven."), ("text", "Eight."),
        ]

    def test_a_link_and_a_bold_phrase_may_cross_a_line_end(self):
        body = "- **Bold over\n  two lines.** See [the\n  page](https://example.test/a#b) and\n  [x](\n  https://example.test)."
        assert release_notes.reduce_notes(body) == [
            ("item", "Bold over two lines. See the page and x."),
        ]

    def test_an_address_may_hold_parentheses(self):
        assert release_notes.reduce_notes("- See [Foo](https://x/Foo_(bar)) (twice).") == [
            ("item", "See Foo (twice)."),
        ]

    def test_many_open_brackets_do_not_stall(self):
        body = "[" * 65_000
        started = time.monotonic()
        assert release_notes.reduce_notes(body) == [("text", body)]
        assert time.monotonic() - started < 2

    def test_nested_items(self):
        assert release_notes.reduce_notes("- One\n  - Two\n    more\n- Three") == [
            ("item", "One"), ("subitem", "Two more"), ("item", "Three"),
        ]

    def test_each_table_row_is_its_own_line(self):
        assert release_notes.reduce_notes("- Item\n\n  | a | `b` |\n  | 1 | 2 |\nAfter") == [
            ("item", "Item"), ("text", "| a | b |"), ("text", "| 1 | 2 |"), ("text", "After"),
        ]

    def test_single_stars_around_words_go(self):
        assert release_notes.reduce_notes("- The page *What\n  changed*, and *here*.") == [
            ("item", "The page What changed, and here."),
        ]

    def test_anything_else_stays_as_written(self):
        body = "> A quote & <b>tag</b>, 2 * 3 * 4, a*b*c\n\n1. One [not a link] _x_\n\n#### Deep\n\n```\n"
        assert release_notes.reduce_notes(body) == [
            ("text", "> A quote & <b>tag</b>, 2 * 3 * 4, a*b*c"), ("text", "1. One [not a link] _x_"),
            ("text", "#### Deep"),
        ]


class TestReleasesToShow:
    @staticmethod
    def _shown(total, previous):
        releases = tuple(Release(f"1.{n}.0", "2026-01-01", "- x") for n in range(total, 0, -1))
        return release_notes.releases_to_show(Build(f"1.{total}.0", True, releases), previous)

    @pytest.mark.parametrize("total, previous, shown, new", [
        (70, None, 5, 0),
        (70, "1.67.0", 5, 3),
        (70, "1.63.0", 7, 7),
        (70, "1.10.0", 50, 50),
        (3, None, 3, 0),
        (3, "1.1.0", 3, 2),
        (12, "1.9.0", 5, 3),
    ])
    def test_how_many_and_which_are_new(self, total, previous, shown, new):
        got = self._shown(total, previous)
        assert [r.number for r in got] == [f"1.{total - i}.0" for i in range(shown)]
        assert [r.is_new for r in got] == [True] * new + [False] * (shown - new)

    def test_each_carries_its_date_notes_and_link(self):
        first = self._shown(2, None)[0]
        assert (first.date, first.notes) == ("2026-01-01", [("item", "x")])
        assert first.url == "https://github.com/dgahagan/shelf/releases/tag/v1.2.0"

    def test_an_unknown_version_has_nothing_to_show(self):
        assert release_notes.releases_to_show(Build(None, False, ()), None) == []


async def _forever():
    await asyncio.Event().wait()


@pytest.fixture
def main(monkeypatch):
    """`app.main` whose background loops only wait."""
    from app import main

    monkeypatch.setenv("SHELF_DISABLE_COVER_ENRICH", "1")
    for name in ("abs_sync", "hardcover_sync", "loan_reminders", "price_alerts", "release_radar",
                 "update_check"):
        monkeypatch.setattr(main, f"_periodic_{name}", _forever)
    return main


async def test_a_real_start_records_the_version(main):
    async with main.lifespan(main.app):
        assert _rows() == (version.current().number, None)


async def test_a_start_without_a_changelog_still_starts(main, monkeypatch, tmp_path):
    monkeypatch.setattr(version, "CHANGELOG_PATH", tmp_path / "none.md")
    async with main.lifespan(main.app):
        assert _rows() == (None, None)
