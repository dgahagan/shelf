"""What "finished" means: a finished read with an end date.

`_FINISHED` is the only place in the app that spells that test. Stats and the
wrap-up both count through this module, so they cannot disagree.

A shared read is left out unless its reader counts shared reads. The rule is
`shared_reads.counts_sql`; `_FINISHED` holds it, and so does the earlier read
that `again` looks for.

It also answers the wrap-up's closer look for a period: finishes read again,
reads stopped, the best-rated finishes, and the longest and shortest book.
`stopped` and `stopped_periods` are the two that are not about a finish:
they read the reads that ended, with a date, as "did not finish".

- Counts count reads: a book finished twice in a year counts twice. So do
  `again` and `stopped`.
- `item_count`, `authors`, `items`, `rated` and `page_extremes` hold each
  item once.

The reads are the signed-in reader's own, on live items of the active library:
that is `user_reads_live`. With no reader in scope every function answers empty.

Every function takes the caller's open connection and opens none of its own.
Nothing is cached.
"""
from __future__ import annotations

from app.config import BOOK_MEDIA_TYPES
from app.services.shared_reads import counts_sql

_FINISHED = (
    "FROM user_reads_live r JOIN items_live i ON i.id = r.item_id "
    "WHERE r.outcome = 'finished' AND r.ended_at IS NOT NULL "
    f"AND {counts_sql('r')} "
)

_BOOKS = "AND i.media_type IN (" + ", ".join("?" for _ in BOOK_MEDIA_TYPES) + ") "

# The media types whose page count means pages. Comics and manga are short by
# nature, and an audiobook has minutes.
_PAGE_MEDIA = ("book", "ebook")

# A period key is `YYYY` or `YYYY-MM`; it matches on its own length.
_IN_PERIOD = "AND substr(r.ended_at, 1, length(?)) = ? "


def names_month(column: str) -> str:
    """SQL: `column` starts with a real `YYYY-MM`. A bare year does not, and nor
    does a month like `2026-00`, which an imported archive can hold."""
    return (f"(substr({column}, 1, 7) GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]' "
            f"AND substr({column}, 6, 2) BETWEEN '01' AND '12')")


def names_year(column: str) -> str:
    """SQL: `column` starts with four digits. An imported archive can hold an
    end date that does not, and as text it could sort before every real year."""
    return f"{column} GLOB '[0-9][0-9][0-9][0-9]*'"


def by_year(db) -> list:
    """Rows `(y, media_type, c)`: reads finished per year and media type."""
    return db.execute(
        "SELECT substr(r.ended_at, 1, 4) AS y, i.media_type AS media_type, COUNT(*) AS c "
        f"{_FINISHED}GROUP BY y, i.media_type ORDER BY y"
    ).fetchall()


def books_by_month(db, first: str, last: str) -> dict[str, int]:
    """`{YYYY-MM: books finished}` from month `first` to month `last`.

    A month with none is absent. A bare-year end date can appear under its
    year, so the caller looks up the months it wants.
    """
    rows = db.execute(
        f"SELECT substr(r.ended_at, 1, 7) AS m, COUNT(*) AS c {_FINISHED}{_BOOKS}"
        "AND substr(r.ended_at, 1, 7) BETWEEN ? AND ? GROUP BY m",
        (*BOOK_MEDIA_TYPES, first, last),
    ).fetchall()
    return {row["m"]: row["c"] for row in rows}


def books_in_year(db, year: int) -> int:
    """Books finished in `year`, re-reads included."""
    key = f"{year:04d}"
    return db.execute(
        f"SELECT COUNT(*) AS c {_FINISHED}{_BOOKS}{_IN_PERIOD}",
        (*BOOK_MEDIA_TYPES, key, key),
    ).fetchone()["c"]


def by_type(db, key: str) -> dict[str, int]:
    """`{media_type: reads finished}` in the period `key`."""
    rows = db.execute(
        f"SELECT i.media_type AS media_type, COUNT(*) AS c {_FINISHED}{_IN_PERIOD}"
        "GROUP BY i.media_type",
        (key, key),
    ).fetchall()
    return {row["media_type"]: row["c"] for row in rows}


def item_count(db, key: str) -> int:
    """How many different items were finished in the period `key`."""
    return db.execute(
        f"SELECT COUNT(DISTINCT i.id) AS c {_FINISHED}{_IN_PERIOD}", (key, key)
    ).fetchone()["c"]


def authors(db, key: str) -> list:
    """Rows `(authors, c)`: different items finished in `key`, per authors text."""
    return db.execute(
        f"SELECT i.authors AS authors, COUNT(DISTINCT i.id) AS c {_FINISHED}{_IN_PERIOD}"
        "AND i.authors IS NOT NULL AND TRIM(i.authors) != '' GROUP BY i.authors",
        (key, key),
    ).fetchall()


def items(db, key: str, cap: int) -> list:
    """Up to `cap` items finished in `key`, each once, latest finish first."""
    return db.execute(
        "SELECT i.id AS id, i.title AS title, i.cover_path AS cover_path, "
        f"i.media_type AS media_type {_FINISHED}{_IN_PERIOD}"
        "GROUP BY i.id ORDER BY MAX(r.ended_at) DESC, i.id DESC LIMIT ?",
        (key, key, cap),
    ).fetchall()


def latest_month(db, up_to: str) -> str | None:
    """The newest `YYYY-MM` with a finish, no later than `up_to`.

    An end date that names no real month is skipped (`names_month`).
    """
    return db.execute(
        f"SELECT MAX(substr(r.ended_at, 1, 7)) AS m {_FINISHED}"
        f"AND {names_month('r.ended_at')} AND substr(r.ended_at, 1, 7) <= ?",
        (up_to,),
    ).fetchone()["m"]


def periods(db) -> set[str]:
    """The distinct `YYYY-MM` prefixes of finish dates, as stored (up to seven
    characters). A date that names no year is skipped."""
    return {row["p"] for row in db.execute(
        f"SELECT DISTINCT substr(r.ended_at, 1, 7) AS p {_FINISHED}"
        f"AND {names_year('r.ended_at')}"
    )}


def stopped_periods(db) -> set[str]:
    """The same prefixes for reads that ended as "did not finish"."""
    return {row["p"] for row in db.execute(
        "SELECT DISTINCT substr(r.ended_at, 1, 7) AS p "
        "FROM user_reads_live r JOIN items_live i ON i.id = r.item_id "
        f"WHERE r.outcome = 'dnf' AND {names_year('r.ended_at')}"
    )}


def again(db, key: str) -> int:
    """Reads finished in the period `key` whose item the reader had finished
    before. A read is earlier if it ended on an earlier day, ended the same day
    with a lower id, or has no end date. A shared read the reader does not count
    is never the earlier one. Never more than the finished count.

    A date with no day or month sorts after the full dates of its year or month:
    `~` sorts after `-` and every digit. So a finish dated `2025` never makes one
    dated `2025-01-10` a repeat, and the year still counts one of the two."""
    return db.execute(
        f"SELECT COUNT(*) AS c {_FINISHED}{_IN_PERIOD}"
        "AND EXISTS (SELECT 1 FROM user_reads_live p "
        "WHERE p.item_id = r.item_id AND p.outcome = 'finished' AND p.id != r.id "
        f"AND {counts_sql('p')} "
        "AND (p.ended_at IS NULL "
        "OR substr(p.ended_at || '~', 1, 10) < substr(r.ended_at || '~', 1, 10) "
        "OR (substr(p.ended_at || '~', 1, 10) = substr(r.ended_at || '~', 1, 10) "
        "AND p.id < r.id)))",
        (key, key),
    ).fetchone()["c"]


def stopped(db, key: str) -> int:
    """Reads that ended as "did not finish" in the period `key`."""
    return db.execute(
        "SELECT COUNT(*) AS c "
        "FROM user_reads_live r JOIN items_live i ON i.id = r.item_id "
        "WHERE r.outcome = 'dnf' AND r.ended_at IS NOT NULL "
        "AND substr(r.ended_at, 1, length(?)) = ?",
        (key, key),
    ).fetchone()["c"]


def rated(db, key: str, floor: int, cap: int) -> list:
    """Up to `cap` rows `(id, title, rating)`: items finished in `key` that the
    reader rates `floor` or higher, each once. Best rating first, then latest
    finish."""
    return db.execute(
        f"SELECT i.id AS id, i.title AS title, i.rating AS rating {_FINISHED}{_IN_PERIOD}"
        "AND i.rating >= ? GROUP BY i.id "
        "ORDER BY i.rating DESC, MAX(r.ended_at) DESC, i.id DESC LIMIT ?",
        (key, key, floor, cap),
    ).fetchall()


def page_extremes(db, key: str) -> tuple | None:
    """`(longest, shortest)`, each a row `(id, title, page_count)`, among the
    books and ebooks finished in `key` that have a page count. None unless two
    of them differ in length. On equal counts the latest finish wins."""
    marks = ", ".join("?" for _ in _PAGE_MEDIA)
    base = (
        "SELECT i.id AS id, i.title AS title, i.page_count AS page_count "
        f"{_FINISHED}{_IN_PERIOD}AND i.media_type IN ({marks}) AND i.page_count > 0 "
        "GROUP BY i.id ORDER BY i.page_count "
    )
    tail = ", MAX(r.ended_at) DESC, i.id DESC LIMIT 1"
    args = (key, key, *_PAGE_MEDIA)
    longest = db.execute(base + "DESC" + tail, args).fetchone()
    shortest = db.execute(base + "ASC" + tail, args).fetchone()
    if longest is None or longest["page_count"] == shortest["page_count"]:
        return None
    return longest, shortest
