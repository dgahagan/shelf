"""`app/services/publish_year.py`: one year out of whatever a value holds."""
import pytest

from app.services import publish_year

#: (text, expected) pairs for the text rule. Module level, so the test of the
#: migration that converts stored dates can run the same values through its SQL.
LEADING_YEAR_SAMPLES = [
    ("2016-12-13", 2016),
    ("2016-12", 2016),
    ("2016-12-13T00:00:00.000Z", 2016),
    ("2016-12-13 08:30:00", 2016),
    ("2016", 2016),
    ("2016/12", 2016),
    ("2016 reprint", 2016),
    ("0800-01-01", 800),
    ("0001-01-01", 1),
    ("9999-12-31", 9999),
    (" 2016-12-13 ", 2016),
    ("\t2016-12-13", 2016),
    ("\r\n2016-12-13\n", 2016),
    ("\u00a02016-12-13", 2016),
    ("\u20032016-12-13\u3000", 2016),
    ("\x1f2016-12-13", 2016),
    ("0000", None),
    ("0000-01-01", None),
    ("20161213", None),
    ("20161", None),
    ("800", None),
    ("-2016", None),
    ("c. 2023", None),
    ("c2023", None),
    ("\u200b2016-12-13", None),  # a zero-width space is not whitespace
    ("\u0662\u0660\u0661\u0666-12-13", None),  # Arabic-Indic digits
    ("\uff12\uff10\uff11\uff16", None),  # fullwidth digits
    ("", None),
    ("  ", None),
]


@pytest.mark.parametrize("text,expected", LEADING_YEAR_SAMPLES)
def test_leading_year(text, expected):
    assert publish_year.leading_year(text) == expected


def test_leading_year_skips_every_whitespace_character():
    """All 29 that `str.isspace()` accepts, which is what the migration trims."""
    spaces = [chr(c) for c in range(0x110000) if chr(c).isspace()]
    assert len(spaces) == 29
    assert [s for s in spaces if publish_year.leading_year(s + "2016-12") != 2016] == []


@pytest.mark.parametrize("value,expected", [
    (2016, 2016),
    (1, 1),
    (800, 800),
    (9999, 9999),
    (2016.0, 2016),
    ("2016", 2016),
    (" 2016 ", 2016),
    ("\x1f2016", 2016),  # int() alone refuses this one
    ("800", 800),
    ("1", 1),
    ("2016-12-13", 2016),
    ("2016-12", 2016),
    ("2016-12-13T00:00:00.000Z", 2016),
    ("\u00a02016-12-13", 2016),
    (None, None),
    ("", None),
    ("  ", None),
    (True, None),
    (False, None),
    (0, None),
    (-5, None),
    (10000, None),
    (20161213, None),
    (10**30, None),
    (2016.7, None),
    (1e300, None),
    (float("inf"), None),
    (float("-inf"), None),
    (float("nan"), None),
    ("0", None),
    ("0000", None),
    ("-5", None),
    ("20161213", None),
    ("c. 2023", None),
    ("9" * 5000, None),
    ("\u0662\u0660\u0661\u0666", None),
    ([], None),
    ([2016], None),
    ({}, None),
])
def test_parse(value, expected):
    year = publish_year.parse(value)
    assert year == expected
    assert year is None or type(year) is int
