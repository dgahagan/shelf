"""Test names stay short, however large a parameter is.

`make badges`, its check and its tests all read the list of names that pytest
prints, and one test with a 10 MB parameter once made that list 44 MB long.
"""
import pytest

from tests.conftest import pytest_make_parametrize_id


@pytest.mark.parametrize("value", ["x" * 201, b"x" * 201], ids=["str", "bytes"])
def test_a_long_value_is_named_by_its_argument_and_length(value):
    assert pytest_make_parametrize_id(None, value, "body") == "body-201"


@pytest.mark.parametrize("value", ["x" * 200, b"x" * 200, 10 ** 300],
                         ids=["str", "bytes", "int"])
def test_any_other_value_keeps_the_name_pytest_gives_it(value):
    assert pytest_make_parametrize_id(None, value, "body") is None


def test_no_collected_test_has_a_name_over_500_characters(request):
    too_long = [
        f"{item.nodeid[:120]}... ({len(item.nodeid)} characters)"
        for item in request.session.items if len(item.nodeid) > 500
    ]
    assert too_long == []
