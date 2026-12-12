"""Page-count and year cells through /api/import/csv (design 2).

One rule for every format that reads a cell as-is (Shelf's own CSV and
Goodreads): ASCII digits within SQLite's integer range are the number; blank,
whitespace and 0 are "no opinion"; anything else is dropped from the row,
reported as `invalid_number` under the header that held it, and the row still
imports. LibraryThing and Libib extract digits first, then share the helper.
"""
import csv
import io

import pytest

ISBN = "9780441013593"
INT64_MAX = 2**63 - 1

VALID = {"215": 215, "9223372036854775807": INT64_MAX}
NO_OPINION = [None, "", "   ", "0", "00"]  # None = column absent
INVALID = ["unknown", "c. 2023", "²", "-5", "215.0", "9223372036854775808", "9" * 5000]
CELLS = NO_OPINION + list(VALID) + INVALID

# (format, header holding the cell, kind, fixed columns that pick the format)
FORMAT_COLUMNS = [
    ("generic", "page_count", "pages", {"title": "Book", "isbn": ISBN}),
    ("generic", "pages", "pages", {"title": "Book", "isbn": ISBN}),
    ("generic", "publish_year", "year", {"title": "Book", "isbn": ISBN}),
    ("generic", "year", "year", {"title": "Book", "isbn": ISBN}),
    ("goodreads", "Number of Pages", "pages",
     {"Title": "Book", "ISBN13": ISBN, "Exclusive Shelf": "read"}),
    ("goodreads", "Year Published", "year",
     {"Title": "Book", "ISBN13": ISBN, "Exclusive Shelf": "read"}),
]


def _file(fixed: dict, column: str | None = None, cell: str | None = None) -> str:
    cols = dict(fixed)
    if column is not None and cell is not None:
        cols[column] = cell
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(list(cols))
    writer.writerow(list(cols.values()))
    return out.getvalue()


def _post(client, content, mode="skip"):
    resp = client.post(
        "/api/import/csv",
        files={"file": ("export.csv", io.BytesIO(content.encode()), "text/csv")},
        data={"mode": mode},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _stored(db, isbn=ISBN):
    row = db.execute(
        "SELECT page_count, publish_year FROM items WHERE isbn = ?", (isbn,)
    ).fetchone()
    return tuple(row)


def _invalid(result):
    return [d for d in result["dropped"] if d["reason"] == "invalid_number"]


def _seed(client):
    _post(client, _file({"title": "Book", "isbn": ISBN, "page_count": "215",
                         "publish_year": "2023"}))


def _normalized(header: str) -> str:
    return header.strip().lower().replace(" ", "_")


@pytest.mark.parametrize("cell", CELLS, ids=lambda c: "absent" if c is None else repr(c)[:24])
@pytest.mark.parametrize("fmt,column,kind,fixed", FORMAT_COLUMNS,
                         ids=lambda v: v if isinstance(v, str) else "")
class TestNumericCellTable:
    def _slot(self, kind):
        return 0 if kind == "pages" else 1

    def test_insert(self, admin_client, db, fmt, column, kind, fixed, cell):
        result = _post(admin_client, _file(fixed, column, cell))
        assert result["error_count"] == 0
        assert result["imported"] == 1
        stored = _stored(db)[self._slot(kind)]
        assert stored == VALID.get(cell)
        if cell in INVALID:
            assert _invalid(result) == [
                {"column": _normalized(column), "reason": "invalid_number"}
            ]
        else:
            assert _invalid(result) == []

    def test_update(self, admin_client, db, fmt, column, kind, fixed, cell):
        _seed(admin_client)
        result = _post(admin_client, _file(fixed, column, cell), mode="update")
        assert result["error_count"] == 0
        assert result["imported"] == 1
        slot = self._slot(kind)
        stored = _stored(db)[slot]
        assert stored == VALID.get(cell, (215, 2023)[slot])
        if cell in INVALID:
            assert _invalid(result) == [
                {"column": _normalized(column), "reason": "invalid_number"}
            ]
        else:
            assert _invalid(result) == []


def test_whitespace_page_count_does_not_hide_pages(admin_client, db):
    result = _post(admin_client, _file(
        {"title": "Book", "isbn": ISBN, "page_count": "   ", "pages": "215"}))
    assert result["error_count"] == 0
    assert _stored(db)[0] == 215
    assert _invalid(result) == []


def test_whitespace_publish_year_does_not_hide_year(admin_client, db):
    _post(admin_client, _file(
        {"title": "Book", "isbn": ISBN, "publish_year": "   ", "year": "2023"}))
    assert _stored(db)[1] == 2023


def test_first_non_blank_alias_is_the_one_reported(admin_client, db):
    result = _post(admin_client, _file(
        {"title": "Book", "isbn": ISBN, "page_count": "", "pages": "many"}))
    assert result["error_count"] == 0
    assert _invalid(result) == [{"column": "pages", "reason": "invalid_number"}]


# ---------------------------------------------------------------------------
# LibraryThing and Libib extract digits first, then share the helper
# ---------------------------------------------------------------------------

LT = {"Book Id": "1", "Title": "Book", "ISBN": ISBN}
LIBIB = {"item_type": "book", "title": "Book", "ean_isbn13": ISBN}


@pytest.mark.parametrize("page_text,year_text,pages,year", [
    ("412 pages", "c. 2023", 412, 2023),
    ("４１２ pages", "c. ２０２３", 412, 2023),
])
@pytest.mark.parametrize("fmt,fixed,page_col,year_col", [
    ("librarything", LT, "Page Count", "Publication Date"),
    ("libib", LIBIB, "length", "publish_date"),
])
def test_extracted_digits_import_without_a_drop(
    admin_client, db, fmt, fixed, page_col, year_col, page_text, year_text, pages, year
):
    content = _file({**fixed, page_col: page_text, year_col: year_text})
    result = _post(admin_client, content)
    assert result["error_count"] == 0
    assert _stored(db) == (pages, year)
    assert _invalid(result) == []


@pytest.mark.parametrize("fmt,fixed,page_col", [
    ("librarything", LT, "Page Count"),
    ("libib", LIBIB, "length"),
])
def test_extracted_over_range_page_count_is_reported_not_a_row_error(
    admin_client, db, fmt, fixed, page_col
):
    result = _post(admin_client, _file({**fixed, page_col: "9" * 20}))
    assert result["error_count"] == 0
    assert result["imported"] == 1
    assert _stored(db)[0] is None
    assert _invalid(result) == [
        {"column": _normalized(page_col) if fmt == "librarything" else "length",
         "reason": "invalid_number"}
    ]


# ---------------------------------------------------------------------------
# Moved from the 2026-12-11 code review (regressions.py), contract unchanged
# ---------------------------------------------------------------------------


def test_csv_bad_numeric_text_keeps_existing_values(admin_client, db):
    _post(admin_client, "title,page_count,publish_year\nBook,215,2023\n")
    _post(admin_client, "title,page_count,publish_year\nBook,unknown,c. 2023\n", "update")
    row = db.execute("SELECT page_count, publish_year FROM items WHERE title='Book'").fetchone()
    assert tuple(row) == (215, 2023)
