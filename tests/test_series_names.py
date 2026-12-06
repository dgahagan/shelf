"""app.services.series_names: Python's key() must agree with SQLite's NOCASE."""
import sqlite3

import pytest

from app.services import series_names
from app.services.series_names import JOIN_SQL, MATCH_SQL, key

PAIRS = [
    ("Dune", "DUNE"),
    (" Dune ", "dune"),
    ("Dune  Saga", "Dune Saga"),
    ("Straße", "STRASSE"),
    ("Straße", "straße"),
    ("Élan", "élan"),
    ("Élan", "ÉLAN"),
    ("\tDune", "Dune"),
    ("Dune\t", "Dune"),
    ("Dune\n", "Dune"),
    ("", "   "),
    ("İstanbul", "istanbul"),
]


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    yield c
    c.close()


@pytest.mark.parametrize("a,b", PAIRS)
def test_key_agrees_with_sqlite(conn, a, b):
    sql = conn.execute("SELECT TRIM(?) = TRIM(?) COLLATE NOCASE", (a, b)).fetchone()[0]
    assert (key(a) == key(b)) == bool(sql)


def test_match_sql_agrees_with_key(conn):
    stored = " Élan Saga "
    conn.execute("CREATE TABLE t (series_name TEXT)")
    conn.execute("INSERT INTO t VALUES (?)", (stored,))
    sql = f"SELECT COUNT(*) FROM t WHERE {MATCH_SQL.format(col='series_name')}"
    expected = {"Élan saga": True, "Élan SAGA": True, "élan saga": False, "ÉLAN SAGA": True}
    for probe, want in expected.items():
        assert (key(stored) == key(probe)) is want
        got = conn.execute(sql, (probe.strip(" "),)).fetchone()[0]
        assert bool(got) is want, probe


def test_join_sql_agrees_with_key(conn):
    conn.execute("CREATE TABLE a (series_name TEXT)")
    conn.execute("CREATE TABLE b (series_name TEXT)")
    conn.execute("INSERT INTO a VALUES (' Élan Saga ')")
    for probe, want in {"Élan saga": True, "Élan SAGA": True, "élan saga": False, "ÉLAN SAGA": True}.items():
        conn.execute("DELETE FROM b")
        conn.execute("INSERT INTO b VALUES (?)", (probe,))
        sql = (
            "SELECT COUNT(*) FROM a, b WHERE "
            + JOIN_SQL.format(a="a.series_name", b="b.series_name")
        )
        assert (key(" Élan Saga ") == key(probe)) is want
        assert bool(conn.execute(sql).fetchone()[0]) is want, probe


def test_module_exports():
    assert series_names.key is key
