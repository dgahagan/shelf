"""CI runs both suites in slices. Every test must be in exactly one."""

import re
from pathlib import Path

import pytest

from tests.shard import in_shard, parse_shard

FILES = ["a"] * 5 + ["b"] + ["c"] * 30 + ["d"] * 2 + ["e"] * 9 + ["f"]
WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "test.yml"


@pytest.mark.parametrize("total", [1, 2, 3, 4, 7])
def test_every_test_is_in_exactly_one_slice(total):
    slices = [in_shard(FILES, i, total) for i in range(1, total + 1)]
    assert all(sum(picked) == 1 for picked in zip(*slices, strict=True))


def test_a_file_is_never_split_and_the_order_is_kept():
    order = []
    for i in (1, 2, 3):
        order += dict.fromkeys(f for f, keep in zip(FILES, in_shard(FILES, i, 3), strict=True) if keep)
    assert order == ["a", "b", "c", "d", "e", "f"]


def test_no_tests_is_no_error():
    assert in_shard([], 1, 3) == []


@pytest.mark.parametrize("value", ["", "2", "0/3", "4/3", "1/0", "a/3", "1/3/5", "-1/3"])
def test_a_bad_shard_is_refused(value):
    with pytest.raises(ValueError):
        parse_shard(value)


@pytest.mark.parametrize("job, variable", [("test", "TEST_SHARD"), ("e2e", "E2E_SHARD")])
def test_ci_runs_every_slice(job, variable):
    """`shard: [1, 2, 3]` with `E2E_SHARD=…/4` would skip a quarter of the suite."""
    # Without comments: a commented-out list must not stand in for the live one.
    text = re.sub(r"(^| +)#.*$", "", WORKFLOW.read_text(), flags=re.M)
    (body,) = re.findall(rf"^  {job}:\n((?:(?:    .*)?\n)+)", text, flags=re.M)
    (listed,) = re.findall(r"shard: \[([\d, ]+)\]", body)
    (total,) = re.findall(rf"{variable}=\$\{{\{{ matrix\.shard \}}\}}/(\d+)", body)
    assert [int(n) for n in listed.split(",")] == list(range(1, int(total) + 1))
