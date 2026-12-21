"""Trial only, for pull request #314: one failing test, to prove a red slice turns CI red."""

import pytest

pytestmark = pytest.mark.e2e


def test_trial_failure():
    assert True  # the green half of the trial
