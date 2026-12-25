"""`app/numbers.py`: what counts as a whole number and as an amount."""

import pytest

from app import numbers
from app.row_ids import SQLITE_INT_MAX, SQLITE_INT_MIN

_JUNK = ["", " ", "²", "１２", "+5", "1_000", "5.0", "--5", "-", "5-", "abc", "0x10",
         "9" * 21, "9" * 30, "9" * 5000, "-" + "9" * 5000, "inf", "nan", "1e400", "1e3", "12\n3"]


@pytest.mark.parametrize("raw", _JUNK, ids=lambda r: ascii(r)[:12])
def test_whole_refuses_what_is_not_a_whole_number(raw):
    assert numbers.whole(raw) is None


@pytest.mark.parametrize("raw,value", [
    ("0", 0), ("-0", 0), ("007", 7), (" 42 ", 42), ("-500", -500),
    (str(SQLITE_INT_MAX), SQLITE_INT_MAX), (str(SQLITE_INT_MIN), SQLITE_INT_MIN),
    ("0" * 19 + "5", 5),
])
def test_whole_reads_a_whole_number(raw, value):
    assert numbers.whole(raw) == value


@pytest.mark.parametrize("raw", [
    str(SQLITE_INT_MAX + 1), str(SQLITE_INT_MIN - 1), "9" * 20, "0" * 20 + "5"])
def test_whole_never_passes_what_sqlite_cannot_store(raw):
    assert numbers.whole(raw) is None


def test_whole_applies_the_callers_limits():
    assert numbers.whole("0", 1) is None
    assert numbers.whole("1", 1, 5) == 1
    assert numbers.whole("5", 1, 5) == 5
    assert numbers.whole("6", 1, 5) is None
    assert numbers.whole("-1", 0) is None


@pytest.mark.parametrize("raw", ["", " ", "²", "１２", "1_000", "abc", "inf", "-inf", "Infinity",
                                 "nan", "1e400", "-500", "-0.01", "-1e-500", "-0", "9" * 5000],
                         ids=lambda r: ascii(r)[:12])
def test_amount_refuses_what_is_not_a_finite_amount(raw):
    assert numbers.amount(raw) is None


@pytest.mark.parametrize("raw,value", [
    ("0", 0.0), ("12.50", 12.5), (" 3 ", 3.0), (".5", 0.5), ("+5", 5.0), ("9" * 20, 1e20),
    ("1e-500", 0.0)])
def test_amount_reads_a_finite_amount(raw, value):
    assert numbers.amount(raw) == value
