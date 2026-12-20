"""Disc formats on a film: the vocabulary, the title reader, the filter SQL,
and the column (migration 132). The write funnel's check is pinned in
`test_item_value_funnel.py`.
"""

import itertools
import sqlite3

import pytest

from app.database import MIGRATIONS, SCHEMA, _run_migrations
from app.services import detect, disc_format
from app.services.item_write import insert_item, update_item_fields
from tests.conftest import (
    _insert_location,
    bootstrap_sql_before,
    personal_state,
    replay_entry,
)

ALL_SETS = [
    "dvd", "bluray", "uhd",
    "dvd,bluray", "bluray,uhd", "dvd,uhd", "dvd,bluray,uhd",
]

BLURAY = ["bluray", "blu-ray", "blu ray", "bd"]
UHD = ["uhd", "4k", "ultra hd", "4k uhd", "4k ultra hd"]


class TestFromTitle:
    @pytest.mark.parametrize("title, expected", [
        ("Ghost in the Shell [Blu-ray]", "bluray"),
        ("X [DVD]", "dvd"),
        ("X Bluray", "bluray"),
        ("X Blu-ray/DVD Combo", "dvd,bluray"),
        ("Dune (4K Ultra HD + Blu-ray + Digital)", "bluray,uhd"),
        ("X 4K UHD/Blu-ray", "bluray,uhd"),
        ("X 4K Ultra HD, Blu-ray & DVD", "dvd,bluray,uhd"),
        # One run of words names one disc, the 4K one.
        ("X Ultra HD Blu-ray", "uhd"),
        ("X [4K Blu-ray]", "uhd"),
        ("X UHD Blu-ray", "uhd"),
        ("X 4K   ultra hd\tBLURAY", "uhd"),
        ("X 4K Ultra HD Blu-ray + Blu-ray", "bluray,uhd"),
        ("X Ultra-HD Blu-ray", "uhd"),
        ("X 4K-Ultra-HD Blu-ray", "uhd"),
        ("X 4K-UHD + Blu-ray", "bluray,uhd"),
        ("X Ultra-HD DVD", "dvd,uhd"),
        # HD DVD is a format Shelf does not record.
        ("X HD DVD", None),
        ("X [HD-DVD]", None),
        ("X HD DVD + DVD", "dvd"),
        ("X Ultra HD DVD", "dvd,uhd"),
        ("X UHD DVD", "dvd,uhd"),
        # A bare 4K describes the transfer, not the disc.
        ("X 4K Remaster Blu-ray", "bluray"),
        ("X 4K Remaster", None),
        # Joined to Blu-ray by a separator, it names a second disc.
        ("X 4K + Blu-ray", "bluray,uhd"),
        ("X 4K+Blu-ray", "bluray,uhd"),
        ("X 4K / Blu-ray", "bluray,uhd"),
        ("X 4K & Bluray", "bluray,uhd"),
        ("X 4K, Blu-ray", "bluray,uhd"),
        ("X [Blu-ray + 4K]", "bluray,uhd"),
        ("X Blu-ray/4K", "bluray,uhd"),
        ("X Blu-ray & 4K", "bluray,uhd"),
        ("X Blu-ray, 4K", "bluray,uhd"),
        ("X Blu-ray + 4K UHD", "bluray,uhd"),
        ("X Blu-ray/4K/DVD", "dvd,bluray,uhd"),
        ("X 4K/DVD/Blu-ray", "dvd,bluray,uhd"),
        ("X Blu-ray/DVD/4K", "dvd,bluray,uhd"),
        ("X 4K Ultra HD/Blu-ray/DVD", "dvd,bluray,uhd"),
        ("X 4K Blu-ray + Blu-ray", "bluray,uhd"),
        ("X Blu-ray, 4K Remaster", "bluray"),
        ("X Blu-ray, 4K-Restored", "bluray"),
        ("X (Blu-ray, New 4K Digital Restoration)", "bluray"),
        ("X (Blu-ray, 4K Digital Restoration)", "bluray"),
        ("X 14K + Blu-ray", "bluray"),
        # An invented title, with no marker at all.
        ("Copper Meridian Sealed", None),
        ("Copper Meridian DVDs", None),
        ("", None),
        (None, None),
    ])
    def test_the_title_states_the_set(self, title, expected):
        assert disc_format.from_title(title) == expected

    def test_every_format_marker_detection_knows_has_a_key(self):
        for marker in detect._FORMAT_MARKERS:
            assert marker in disc_format._TITLE_MARKERS, marker
            assert disc_format.from_title(f"X {marker}") in disc_format.KEYS, marker


class TestParse:
    @pytest.mark.parametrize("value", [None, "", "   ", "\t\n"])
    def test_blank_is_unspecified(self, value):
        assert disc_format.parse(value) is None

    @pytest.mark.parametrize("spelling, key", [
        ("dvd", "dvd"),
        *[(b, "bluray") for b in BLURAY],
        *[(u, "uhd") for u in UHD],
        *[(f"{u} {b}", "uhd") for u in UHD for b in BLURAY],
    ])
    def test_every_spelling(self, spelling, key):
        assert disc_format.parse(spelling) == key
        assert disc_format.parse(f"  {spelling.upper().replace(' ', '   ')} ") == key

    @pytest.mark.parametrize("sep", [",", ";", "+", "/", " + ", ", "])
    @pytest.mark.parametrize("order", list(itertools.permutations(["DVD", "Blu-ray", "4K UHD"])))
    def test_any_separator_and_order(self, sep, order):
        assert disc_format.parse(sep.join(order)) == "dvd,bluray,uhd"

    @pytest.mark.parametrize("value, expected", [
        ("dvd,", "dvd"), ("dvd,,bluray", "dvd,bluray"), ("uhd/uhd", "uhd"),
    ])
    def test_empty_and_repeated_parts_are_ignored(self, value, expected):
        assert disc_format.parse(value) == expected

    @pytest.mark.parametrize("value", [
        "VHS", "dvd, vhs", ",", " / ", "3", "none", "dvd bluray", "HD DVD", "dvds",
        3, 0, False, ["dvd"], b"dvd",
    ])
    def test_anything_else_is_refused_whole(self, value):
        with pytest.raises(ValueError):
            disc_format.parse(value)

    @pytest.mark.parametrize("stored", ALL_SETS)
    def test_a_stored_value_and_its_label_read_back(self, stored):
        assert disc_format.parse(stored) == stored
        assert disc_format.parse(disc_format.label(stored)) == stored


class TestDisplay:
    def test_options_are_the_seven_sets_in_order(self):
        assert disc_format.options() == [
            ("dvd", "DVD"),
            ("bluray", "Blu-ray"),
            ("uhd", "4K UHD"),
            ("dvd,bluray", "Blu-ray + DVD"),
            ("bluray,uhd", "4K UHD + Blu-ray"),
            ("dvd,uhd", "4K UHD + DVD"),
            ("dvd,bluray,uhd", "4K UHD + Blu-ray + DVD"),
        ]

    @pytest.mark.parametrize("stored, keys", [
        (None, []), ("", []), ("uhd", ["uhd"]), ("bluray,uhd", ["bluray", "uhd"]),
    ])
    def test_keys(self, stored, keys):
        assert disc_format.keys(stored) == keys

    def test_an_unspecified_label_is_empty(self):
        assert disc_format.label(None) == ""


class TestCondition:
    @pytest.fixture
    def rows(self, db):
        for title, media_type, stored in [
            ("plain", "dvd", None), ("dvd", "dvd", "dvd"), ("bluray", "dvd", "bluray"),
            ("combo", "dvd", "bluray,uhd"), ("album", "cd", "dvd,bluray,uhd"),
            ("plain album", "cd", None),
        ]:
            insert_item(db, title=title, media_type=media_type, disc_format=stored)
        db.commit()

        def found(value):
            sql, params = disc_format.condition(value)
            return {r["title"] for r in db.execute(
                f"SELECT i.title FROM items_live i WHERE {sql}", params)}
        return found

    @pytest.mark.parametrize("value, titles", [
        ("dvd", {"dvd"}),
        ("bluray", {"bluray", "combo"}),
        ("uhd", {"combo"}),
        ("none", {"plain"}),
    ])
    def test_it_finds_films_only(self, rows, value, titles):
        assert rows(value) == titles

    @pytest.mark.parametrize("value", [None, "", "vhs", "dvd,bluray", "DVD", "%", ["dvd"]])
    def test_any_other_value_is_no_filter(self, value):
        assert disc_format.condition(value) is None


def _v131(tmp_path):
    """A database at version 131 holding one film."""
    conn = sqlite3.connect(str(tmp_path / "v131.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > 131:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)",
                     (version, description))
    conn.executescript(bootstrap_sql_before(131))
    conn.execute("INSERT OR IGNORE INTO households (id, name) VALUES (1, 'Home')")
    conn.execute(
        "INSERT INTO items (title, media_type, upc, notes, household_id) "
        "VALUES ('Old Film', 'dvd', '012345678905', 'kept', 1)")
    conn.commit()
    return conn


class TestMigration:
    def test_the_entry(self):
        got = [(d, sql) for v, d, sql in MIGRATIONS if v == 132]
        assert got == [("Add items disc format",
                        "ALTER TABLE items ADD COLUMN disc_format TEXT")]

    def test_an_upgrade_adds_the_column_and_changes_no_row(self, tmp_path):
        conn = _v131(tmp_path)
        try:
            before = dict(conn.execute("SELECT * FROM items").fetchone())
            assert "disc_format" not in before
            _run_migrations(conn)
            after = dict(conn.execute("SELECT * FROM items").fetchone())
            assert after["disc_format"] is None
            assert {k: after[k] for k in before} == before
        finally:
            conn.close()


def _stored(db, item_id):
    return db.execute(
        "SELECT disc_format FROM items WHERE id = ?", (item_id,)).fetchone()[0]


class TestChangingIt:
    def test_a_type_change_keeps_it_and_changing_back_still_has_it(self, db):
        item_id = insert_item(db, title="Film", media_type="dvd", disc_format="uhd")
        sql, params = disc_format.condition("uhd")
        query = f"SELECT COUNT(*) FROM items_live i WHERE {sql}"
        update_item_fields(db, item_id, {"media_type": "cd"})
        assert _stored(db, item_id) == "uhd"
        assert db.execute(query, params).fetchone()[0] == 0
        update_item_fields(db, item_id, {"media_type": "dvd"})
        assert _stored(db, item_id) == "uhd"
        assert db.execute(query, params).fetchone()[0] == 1

    def test_it_leaves_status_reads_copies_and_tags_alone(self, reader, db):
        item_id = insert_item(
            db, title="Film", media_type="dvd", location_id=_insert_location(db),
            reading_status="read", date_finished="2026-01-02")
        tag_id = db.execute(
            "INSERT INTO tags (name, household_id) VALUES ('Blu-ray', 1)").lastrowid
        db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item_id, tag_id))
        db.commit()

        def around():
            return (
                personal_state(db, item_id),
                [tuple(r) for r in db.execute(
                    "SELECT * FROM user_reads WHERE item_id = ?", (item_id,))],
                [tuple(r) for r in db.execute(
                    "SELECT * FROM item_copies WHERE item_id = ?", (item_id,))],
                [tuple(r) for r in db.execute(
                    "SELECT * FROM item_tags WHERE item_id = ?", (item_id,))],
            )

        before = around()
        assert all(before) and before[0]["reading_status"] == "read"
        for value in ("uhd", "bluray,uhd", None):
            update_item_fields(db, item_id, {"disc_format": value})
            assert _stored(db, item_id) == value
            assert around() == before
