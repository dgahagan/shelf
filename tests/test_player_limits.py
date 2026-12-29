"""The shared rule for the two player limits (app/services/player_limits.py).

The three writes that use it are tested with their own features: Update from BGG in
test_board_game_covers.py, the merge in test_item_merge.py and
test_duplicates_service.py, and Archive Update in test_archive.py."""

import pytest

from app.services.player_limits import LIMITS, drop_inverted, inverted


@pytest.mark.parametrize("low, high, expected", [
    (5, 4, True), (4.5, 4, True), (4, 4, False), (2, 4, False),
    (None, 4, False), (5, None, False), (None, None, False),
    ("5", 4, False), (5, "4", False), ("many", "few", False),
])
def test_inverted(low, high, expected):
    assert inverted(low, high) is expected


@pytest.mark.parametrize("stored, incoming, kept", [
    pytest.param((5, None), {"max_players": 4}, {}, id="maximum below the stored minimum"),
    pytest.param((None, 4), {"min_players": 5}, {}, id="minimum above the stored maximum"),
    pytest.param((5, None), {"max_players": 6}, {"max_players": 6}, id="fitting maximum"),
    pytest.param((4, None), {"max_players": 4}, {"max_players": 4}, id="equal"),
    pytest.param((2, 4), {"min_players": 5, "max_players": 6},
                 {"min_players": 5, "max_players": 6}, id="a whole pair in order"),
    pytest.param((None, None), {"min_players": 5, "max_players": 4}, {},
                 id="an inverted pair onto nothing"),
    pytest.param((2, 4), {"min_players": 5, "max_players": 4}, {},
                 id="an inverted pair onto a good one"),
    pytest.param((5, None), {"max_players": "4"}, {"max_players": "4"}, id="incoming text"),
    pytest.param(("many", None), {"max_players": 4}, {"max_players": 4}, id="stored text"),
    pytest.param((5, 4), {}, {}, id="no limit incoming"),
])
def test_drop_inverted(stored, incoming, kept):
    fields = {"publisher": "KOSMOS", **incoming}
    drop_inverted(dict(zip(LIMITS, stored)), fields)
    assert fields == {"publisher": "KOSMOS", **kept}
