"""One definition of when two series names are the same series.

The equivalence is SQLite's: ``TRIM(x) = TRIM(y) COLLATE NOCASE``. It trims
spaces only (not tabs or newlines) and folds ASCII ``A-Z`` only, so ``Élan``
and ``élan`` are different series, and so are ``Straße`` and ``STRASSE``.
Python adopts that equivalence through ``key()``. It never uses ``str.lower()``
or ``casefold()``, which fold ``É`` and ``ß`` and would disagree with SQL
(GOTCHAS G194).

Why not a custom collation: a collation would have to be registered on every
connection and would not exist in the stored schema, so a plain ``sqlite3``
shell or a migration could not use it. The two SQL fragments below keep the
rule in the query text instead.

The ``q`` search filter in the series list deliberately keeps ``casefold``
substring matching. It is a search, not an identity test.
"""
import string

_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)

# Compare a column to one bound parameter. The parameter is NOT trimmed in SQL:
# pass ``key(name)``-style input, i.e. strip outer spaces in Python first.
# Usage: MATCH_SQL.format(col="series_name")
MATCH_SQL = "TRIM({col}) = ? COLLATE NOCASE"

# Compare two columns. Usage: JOIN_SQL.format(a="i.series_name", b="j.series_name")
JOIN_SQL = "TRIM({a}) = TRIM({b}) COLLATE NOCASE"


def key(name: str) -> str:
    """Return the identity key of a series name, equal for SQLite-equal names."""
    return name.strip(" ").translate(_ASCII_LOWER)
