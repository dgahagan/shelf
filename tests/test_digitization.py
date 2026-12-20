"""Whether a disc or tape is digitized: the vocabulary, the parsers, the filter
SQL, and the two columns (migrations 133 and 134). The write funnel's check is
pinned in `test_item_value_funnel.py`.
"""

import sqlite3

import pytest

from app.config import MEDIA_TYPES
from app.database import MIGRATIONS, SCHEMA, _run_migrations
from app.services import digitization, item_copies
from app.services.item_write import insert_item, update_item_fields
from tests.conftest import (
    _insert_location,
    bootstrap_sql_before,
    personal_state,
    replay_entry,
)

TYPES = {"cassette", "cd", "dvd", "vinyl"}
STORED = ["done", "verified", "skipped"]
CHOICES = ["todo", *STORED]


class TestParseState:
    @pytest.mark.parametrize("value", [None, "", "   ", "\t\n"])
    def test_blank_is_not_done(self, value):
        assert digitization.parse_state(value) is None

    @pytest.mark.parametrize("key", STORED)
    def test_a_stored_key_in_any_case(self, key):
        assert digitization.parse_state(key) == key
        assert digitization.parse_state(f"  {key.upper()}\n") == key

    @pytest.mark.parametrize("value", [
        "todo", "Digitized", "none", "ripped", "done,verified", "do ne",
        1, 0, True, False, ["done"], b"done",
    ])
    def test_anything_else_is_refused(self, value):
        with pytest.raises(ValueError):
            digitization.parse_state(value)


class TestFromChoice:
    def test_todo_stores_nothing(self):
        assert digitization.from_choice("todo") is None

    @pytest.mark.parametrize("key", STORED)
    def test_a_state_is_itself(self, key):
        assert digitization.from_choice(key) == key

    @pytest.mark.parametrize("value", [
        None, "", "  ", "Done", " done", "TODO", "ripped", 0, True, ["done"], {},
    ])
    def test_anything_else_is_refused(self, value):
        with pytest.raises(ValueError):
            digitization.from_choice(value)


class TestParseNote:
    @pytest.mark.parametrize("value", [None, "", "   ", "\r\n \r\n"])
    def test_blank_is_none(self, value):
        assert digitization.parse_note(value) is None

    @pytest.mark.parametrize("value, stored", [
        ("disc 2 missing", "disc 2 missing"),
        ("  disc 2\r\nmissing \r\n", "disc 2\nmissing"),
        ("x" * 500, "x" * 500),
        ("é" * 500, "é" * 500),
        (" " * 20 + "x" * 500 + "\r\n", "x" * 500),
        # 750 characters as a browser sends them, 500 as a person counts them.
        ("x\r\n" * 249 + "xy", "x\n" * 249 + "xy"),
        ("x" + "\r\n" * 498 + "x", "x" + "\n" * 498 + "x"),
    ], ids=["plain", "trimmed", "500", "500-accented", "500-after-trim",
            "500-short-lines", "500-blank-lines"])
    def test_text_is_cleaned(self, value, stored):
        assert digitization.parse_note(value) == stored

    @pytest.mark.parametrize("value", [
        "x" * 501, "x" + "\r\n" * 499 + "x", 3, 0, False, ["x"], b"x",
    ], ids=["501", "501-with-breaks", "3", "0", "False", "list", "bytes"])
    def test_too_long_or_not_text_is_refused(self, value):
        with pytest.raises(ValueError):
            digitization.parse_note(value)


class TestDisplay:
    def test_the_types(self):
        assert digitization.MEDIA_TYPES == TYPES

    @pytest.mark.parametrize("media_type", sorted(MEDIA_TYPES))
    def test_takes_owned_discs_and_tapes(self, media_type):
        item = {"media_type": media_type, "owned": 1}
        assert digitization.takes(item) is (media_type in TYPES)
        assert digitization.takes({**item, "owned": 0}) is False

    def test_options_in_order(self):
        assert digitization.options() == [
            ("todo", "Not digitized"),
            ("done", "Digitized"),
            ("verified", "Digitized and checked"),
            ("skipped", "Skipped"),
        ]

    def test_a_label_is_the_option_word(self):
        for choice, word in digitization.options():
            assert digitization.label(digitization.from_choice(choice)) == word


class TestCondition:
    @pytest.fixture
    def found(self, db):
        """Titles a filter value lists, one per row returned."""
        for media_type in sorted(TYPES):
            for state in (None, *STORED):
                insert_item(db, title=f"{media_type} {state}", media_type=media_type,
                            digitization=state)
        two_copies = insert_item(db, title="Two copies", media_type="cd",
                                 location_id=_insert_location(db))
        item_copies.add_copy(db, two_copies)
        assert db.execute("SELECT COUNT(*) FROM item_copies WHERE item_id = ?",
                          (two_copies,)).fetchone()[0] == 2
        for cut in ("theatrical", "director's"):
            insert_item(db, title="Two cuts", media_type="dvd", subtitle=cut)
        for state in (None, *STORED):
            insert_item(db, title="never: wishlist", media_type="cd", owned=0,
                        wishlisted=True, digitization=state)
            sold = insert_item(db, title="never: sold", media_type="cd", digitization=state)
            update_item_fields(db, sold, {"owned": 0})
            for media_type in ("book", "digital_music"):
                insert_item(db, title=f"never: {media_type}", media_type=media_type,
                            digitization=state)
        db.commit()

        def found(value):
            sql, params = digitization.condition(value)
            return sorted(r["title"] for r in db.execute(
                f"SELECT i.title FROM items_live i WHERE {sql}", params))
        return found

    def test_each_value_finds_its_own_discs_and_tapes(self, found):
        assert found("todo") == sorted(
            [f"{t} None" for t in TYPES] + ["Two copies", "Two cuts", "Two cuts"])
        for state in STORED:
            assert found(state) == sorted(f"{t} {state}" for t in TYPES)

    def test_the_four_values_split_the_owned_discs_and_tapes(self, found, db):
        listed = [r["id"] for value in CHOICES
                  for sql, params in [digitization.condition(value)]
                  for r in db.execute(
                      f"SELECT i.id FROM items_live i WHERE {sql}", params)]
        owned = {r["id"] for r in db.execute("SELECT * FROM items_live")
                 if digitization.takes(r)}
        assert len(listed) == len(set(listed)) == 4 * 4 + 3
        assert set(listed) == owned

    @pytest.mark.parametrize("value", [None, "", "ripped", "Done", "%", 0, ["done"], {}])
    def test_any_other_value_is_no_filter(self, value):
        assert digitization.condition(value) is None


def _v132(tmp_path):
    """A database at version 132 holding one film."""
    conn = sqlite3.connect(str(tmp_path / "v132.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > 132:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)",
                     (version, description))
    conn.executescript(bootstrap_sql_before(132))
    conn.execute("INSERT OR IGNORE INTO households (id, name) VALUES (1, 'Home')")
    conn.execute(
        "INSERT INTO items (title, media_type, upc, notes, disc_format, household_id) "
        "VALUES ('Old Film', 'dvd', '012345678905', 'kept', 'bluray', 1)")
    conn.commit()
    return conn


class TestMigration:
    def test_the_entries(self):
        got = {v: (d, sql) for v, d, sql in MIGRATIONS if v in (133, 134)}
        assert got == {
            133: ("Add items digitization",
                  "ALTER TABLE items ADD COLUMN digitization TEXT"),
            134: ("Add items digitization note",
                  "ALTER TABLE items ADD COLUMN digitization_note TEXT"),
        }

    def test_an_upgrade_adds_both_columns_and_changes_no_row(self, tmp_path):
        conn = _v132(tmp_path)
        try:
            before = dict(conn.execute("SELECT * FROM items").fetchone())
            assert before["disc_format"] == "bluray"
            assert not {"digitization", "digitization_note"} & set(before)
            _run_migrations(conn)
            after = dict(conn.execute("SELECT * FROM items").fetchone())
            assert after["digitization"] is None
            assert after["digitization_note"] is None
            assert {k: after[k] for k in before} == before
        finally:
            conn.close()


def _stored(db, item_id):
    return tuple(db.execute("SELECT digitization, digitization_note FROM items WHERE id = ?",
                            (item_id,)).fetchone())


class TestChangingIt:
    @pytest.mark.parametrize("away, back", [
        ({"media_type": "book"}, {"media_type": "cd"}),
        ({"owned": 0}, {"owned": 1}),
    ])
    def test_selling_or_retyping_keeps_both_and_going_back_finds_them(self, db, away, back):
        item_id = insert_item(db, title="Album", media_type="cd", digitization="verified",
                              digitization_note="disc 2 missing")
        sql, params = digitization.condition("verified")
        query = f"SELECT COUNT(*) FROM items_live i WHERE {sql}"
        for change, listed in ((away, 0), (back, 1)):
            update_item_fields(db, item_id, change)
            assert _stored(db, item_id) == ("verified", "disc 2 missing")
            assert db.execute(query, params).fetchone()[0] == listed

    def test_it_leaves_status_reads_rating_copies_and_tags_alone(self, reader, db):
        item_id = insert_item(
            db, title="Film", media_type="dvd", location_id=_insert_location(db),
            reading_status="read", date_finished="2026-01-02", rating=4)
        tag_id = db.execute(
            "INSERT INTO tags (name, household_id) VALUES ('ripped', 1)").lastrowid
        db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item_id, tag_id))
        db.commit()

        def around():
            return (
                personal_state(db, item_id),
                *([tuple(r) for r in db.execute(
                    f"SELECT * FROM {table} WHERE item_id = ?", (item_id,))]
                  for table in ("user_reads", "item_copies", "item_tags")),
            )

        before = around()
        assert all(before)
        assert before[0]["reading_status"] == "read" and before[0]["rating"]
        for state in (*STORED, None):
            update_item_fields(db, item_id, {"digitization": state, "digitization_note": "n"})
            assert _stored(db, item_id) == (state, "n")
            assert around() == before
