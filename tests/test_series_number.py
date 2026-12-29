"""The series number rule (#206): parse, display, natural sort, the filter,
and migration 64 on the upgrade path."""

import itertools
import sqlite3

import pytest

from app.database import MIGRATIONS, SCHEMA, _run_migrations
from app.services import series_number as sn
from app.services.item_write import update_item_fields
from tests.conftest import _insert_item


@pytest.mark.parametrize("text, expected", [
    (None, (None, None)),
    ("", (None, None)),
    ("   ", (None, None)),
    ("3", (3.0, None)),
    ("3.0", (3.0, "3.0")),
    ("03", (3.0, "03")),
    ("3.10", (3.1, "3.10")),
    ("44a", (44.0, "44a")),
    ("3.6-8", (3.6, "3.6-8")),
    (" 2 ", (2.0, None)),
    ("-1", (-1.0, None)),
    ("1e3", (1.0, "1e3")),
    ("2.5", (2.5, None)),
])
def test_parse_accepts(text, expected):
    assert sn.parse(text) == expected


@pytest.mark.parametrize("text", [
    "Prequel", "vol. 3", "nan", "inf", ".5", "A", "1" + "x" * 32,
])
def test_parse_refuses(text):
    with pytest.raises(ValueError):
        sn.parse(text)


def test_a_label_at_the_cap_is_accepted():
    text = "1" + "x" * 31
    assert sn.parse(text) == (1.0, text)


def test_display():
    assert sn.display(None, None) is None
    assert sn.display(None, "44a") is None
    assert sn.display(3.0, None) == "3"
    assert sn.display(2.25, None) == "2.25"
    assert sn.display(3.1, "3.10") == "3.10"
    assert sn.display(44.0, "44a") == "44a"


def test_a_stale_label_falls_back_to_the_number():
    """The invariant: a provider overwrote the number, the label no longer matches."""
    assert sn.display(12.0, "44a") == "12"


def test_a_hand_stored_bad_label_falls_back_to_the_number():
    assert sn.display(3.0, "abc") == "3"


def _sorted(values):
    pairs = [sn.parse(v) if v is not None else (None, None) for v in values]
    return [sn.display(p, lbl) for p, lbl in sorted(pairs, key=lambda x: sn.sort_key(*x))]


@pytest.mark.parametrize("expected", [
    ["3.1", "3.2", "3.9", "3.10"],
    ["44", "44a", "44b", "45"],
    ["3.5a", "3.5b", "3.5c", "3.6-8"],
    ["1", "1.5", "2"],
    ["2.5", "2.25"],  # the accepted cost of natural order
    ["-2", "-1", "0", "1"],
])
def test_natural_order(expected):
    assert _sorted(list(reversed(expected))) == expected


def test_none_sorts_last():
    assert _sorted([None, "2", "1"]) == ["1", "2", None]


# Stored pairs, as a row holds them: typed numbers, a stale label, a label
# only an old writer could store, and text in the REAL column.
_STORED = [
    sn.parse(v) for v in (
        "3.9", "3.10", "44", "44a", "44b", "3.6-8", "1", "1.5", "2", "-1", "-2",
        "-1.5", "0", "1e3", "9", "10", "100", "3a", "3A", "3ab", "3a2", "3a10", "3a 1",
    )
] + [
    (1e300, None), (None, None), (None, "4"), (12.0, "44a"), (3.0, "3\u00b2"),
    ("two", None), ("", None), ("two", "44a"),
    # Control characters, which only a crafted request can store.
    (3.0, "3a\x00B"), (3.0, "3a\x01B"), (3.0, "3a\u00e9"), (3.0, "3a\U0001f4d6"),
]


def test_sort_text_orders_every_pair_as_sort_key_does():
    for a, b in itertools.product(_STORED, repeat=2):
        ka, kb = sn.sort_key(*a), sn.sort_key(*b)
        # Bytes: the binary order SQLite compares TEXT in.
        ta, tb = sn.sort_text(*a).encode(), sn.sort_text(*b).encode()
        assert (ka < kb, ka == kb) == (ta < tb, ta == tb), (a, b)


def test_a_superscript_digit_in_a_label_is_text():
    """`isdigit()` accepts it and `int()` does not."""
    assert sn.sort_key(3.0, "3\u00b2") > sn.sort_key(3.0, None)


@pytest.mark.parametrize("position", ["two", ""])
def test_a_position_that_is_not_a_number_counts_as_none(position):
    assert sn.display(position, "44a") is None
    assert sn.sort_key(position, None) == sn.sort_key(None, None)


def test_for_row_tolerates_a_row_without_the_label():
    assert sn.for_row({"series_position": 3.0}) == "3"
    assert sn.for_row({"series_position": None, "series_label": None}) == ""
    assert sn.for_row({}) == ""


def test_for_row_reads_a_sqlite_row(db):
    item_id = _insert_item(db, series_name="S", series_position=3.1)
    db.execute("UPDATE items SET series_label = '3.10' WHERE id = ?", (item_id,))
    row = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
    assert isinstance(row, sqlite3.Row)
    assert sn.for_row(row) == "3.10"
    narrow = db.execute(
        "SELECT series_position FROM items_live WHERE id = ?", (item_id,)
    ).fetchone()
    assert sn.for_row(narrow) == "3.1"


def test_a_provider_overwrite_through_the_funnel_drops_the_label(db):
    item_id = _insert_item(db, series_name="S")
    update_item_fields(db, item_id, {"series_position": 44.0, "series_label": "44a"})
    update_item_fields(db, item_id, {"series_position": 12.0})
    row = db.execute("SELECT * FROM items_live WHERE id = ?", (item_id,)).fetchone()
    assert sn.for_row(row) == "12"


# --- migration 64 on the upgrade path (G98) ---------------------------------

def _columns(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _legacy_db(tmp_path, up_to):
    """SCHEMA plus the numbered entries up to `up_to` — never MIGRATION_TABLES,
    whose CREATEs would bake in later columns (G98)."""
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > up_to:
            continue
        try:
            conn.execute(sql)
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO schema_version (version, description) VALUES (?, ?)",
            (version, description),
        )
    conn.commit()
    return conn


def test_migration_64_adds_a_null_label_and_keeps_every_number(tmp_path):
    conn = _legacy_db(tmp_path, up_to=63)
    try:
        assert "series_label" not in _columns(conn, "items")
        for pos in (2.5, 3.0, None):
            conn.execute(
                "INSERT INTO items (title, series_name, series_position) VALUES (?, 'S', ?)",
                (f"t{pos}", pos),
            )
        conn.commit()

        _run_migrations(conn)
        conn.commit()

        assert "series_label" in _columns(conn, "items")
        rows = conn.execute(
            "SELECT series_position, series_label FROM items ORDER BY id"
        ).fetchall()
        assert all(r["series_label"] is None for r in rows)
        assert [sn.for_row(r) for r in rows] == ["2.5", "3", ""]
    finally:
        conn.close()
