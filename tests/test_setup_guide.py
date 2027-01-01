"""The feature guide's tables and the recommendation they produce."""

import itertools

import pytest

from app.config import MEDIA_TYPES, MUSIC_MEDIA_TYPES
from app.crypto import SENSITIVE_KEYS
from app.features import FEATURES, PROFILES, profile_keys
from app.services.setup_guide import (
    BOUND,
    DETAILS,
    MEDIA_FEATURES,
    MEDIA_GROUPS,
    OPTIONAL_KEYS,
    TASKS,
    clean_detail,
    clean_own,
    clean_want,
    optional_keys,
    recommend,
    starting_answers,
)
from tests.test_settings_features import _panels_holding


def _on(rows):
    return {r.key for r in rows if r.on}


def _by_key(rows):
    return {r.key: r for r in rows}


def _task_naming(feature):
    return next(key for key, (_label, features) in TASKS.items() if feature in features)


#: Which media each feature is for, written out here rather than read from
#: `BOUND`: a row lost there must fail these tests, not shrink them.
MEDIA_BOUND = {
    "music": {"vinyl", "cassette", "cd", "digital_music"},
    "periodicals": {"magazine"},
    "digitization": {"dvd", "vinyl", "cassette", "cd"},
    "komga": {"comic", "manga"},
    "kavita": {"ebook"},
    "romm": {"video_game"},
    "trip": {"book", "comic", "manga"},
}


# --- The tables ---


def test_the_tables_name_every_feature_and_no_other():
    named = set(MEDIA_FEATURES) | {f for _label, features in TASKS.values() for f in features}
    assert set(FEATURES) - named == set(), (
        "The guide never suggests these features. If owning some media is the reason to "
        "want one, add it to MEDIA_FEATURES in app/services/setup_guide.py (question 1). "
        "Otherwise add it to a task in TASKS there, or write a new task (question 2)."
    )
    assert named - set(FEATURES) == set()
    assert set(BOUND) <= set(FEATURES)


def test_the_groups_hold_every_media_type_once():
    listed = [t for _label, types in MEDIA_GROUPS for t in types]
    assert sorted(listed) == sorted(MEDIA_TYPES)


def test_the_media_tables_name_real_types():
    tables = [*MEDIA_FEATURES.values(), *BOUND.values(), *(k.media for k in OPTIONAL_KEYS)]
    for types in tables:
        assert types and types <= set(MEDIA_TYPES)


def test_optional_keys_name_real_settings_and_features():
    for k in OPTIONAL_KEYS:
        assert set(k.settings) <= SENSITIVE_KEYS, k.name
        assert k.feature is None or k.feature in FEATURES, k.name


def test_each_optional_key_field_is_on_settings_once_inside_its_tab(admin_client):
    page = admin_client.get("/settings").text
    for k in OPTIONAL_KEYS:
        assert _panels_holding(page, *k.setup_field) == (1, 1), k.name


# --- Answers ---


def test_unknown_and_repeated_answers_are_dropped_in_page_order():
    assert clean_own(["cd", "nope", "book", "cd", "", "music"]) == ["book", "cd"]
    assert clean_want(["abs", "lend", "", "abs", "lending"]) == ["lend", "abs"]


@pytest.mark.parametrize("value", ["", "nope", "ALL", "everyday"])
def test_an_unknown_detail_is_the_middle_choice(value):
    assert clean_detail(value) == "everyday"


def test_known_details_are_kept():
    assert [clean_detail(d) for d in DETAILS] == ["simple", "everyday", "all"]


def test_starting_answers_tick_media_whose_feature_is_on():
    assert starting_answers([]) == (["book"], [], "simple")
    own, _want, _detail = starting_answers(["music"])
    assert set(own) == {"book"} | MUSIC_MEDIA_TYPES
    own, _want, _detail = starting_answers(["periodicals"])
    assert own == ["book", "magazine"]


def test_starting_answers_tick_a_task_only_when_all_of_it_is_on():
    assert starting_answers(["stats"])[1] == []
    assert starting_answers(["journal", "stats"])[1] == ["stats"]
    assert starting_answers(["hardcover", "series"])[1] == ["series", "hardcover"]


# --- Recommendations ---


def test_every_feature_gets_one_entry_in_registry_order():
    assert [r.key for r in recommend([], [], "simple")] == list(FEATURES)


def test_books_only_turns_every_feature_off():
    rows = recommend(["book"], [], "simple")
    assert _on(rows) == set()
    assert {r.reason for r in rows} == {"none"}
    assert optional_keys(["book"], _on(rows)) == []


def test_films_cds_and_audiobookshelf():
    own = ["dvd", "cd"]
    rows = recommend(own, ["abs"], "simple")
    assert _on(rows) == {"music", "abs_sync"}
    assert _by_key(rows)["music"].reason == "media"
    assert _by_key(rows)["abs_sync"].reason == "task"
    assert _by_key(rows)["abs_sync"].task == "Connect Audiobookshelf"
    assert [k.name for k in optional_keys(own, _on(rows))] == ["TMDb", "Discogs"]


def test_the_trip_list_comes_with_its_task_or_with_everything_for_books():
    assert _by_key(recommend(["dvd"], ["trip"], "simple"))["trip"].reason == "task"
    for owned in ("book", "comic", "manga"):
        assert _by_key(recommend([owned], [], "all"))["trip"].reason == "fits"
        assert not _by_key(recommend([owned], [], "everyday"))["trip"].on
    assert not _by_key(recommend(["dvd", "video_game"], [], "all"))["trip"].on


def test_discogs_is_offered_only_with_music_on():
    assert [k.name for k in optional_keys(["cd"], ["music"])] == ["Discogs"]
    assert optional_keys(["cd"], []) == []


def test_each_media_feature_is_bound_to_its_own_media():
    assert {key: set(types) for key, types in BOUND.items()} == MEDIA_BOUND


@pytest.mark.parametrize("detail", DETAILS)
@pytest.mark.parametrize("owned", list(MEDIA_TYPES))
def test_detail_never_adds_a_feature_for_media_not_owned(detail, owned):
    on = _on(recommend([owned], [], detail))
    unowned = {key for key, types in MEDIA_BOUND.items() if owned not in types}
    assert on & unowned == set()


@pytest.mark.parametrize("detail", DETAILS)
@pytest.mark.parametrize("feature", ["digitization", "komga", "kavita", "romm"])
def test_a_picked_task_always_wins(detail, feature):
    row = _by_key(recommend(["book"], [_task_naming(feature)], detail))[feature]
    assert (row.on, row.reason) == (True, "task")


def test_the_first_task_in_table_order_gives_the_label():
    rows = _by_key(recommend(["book"], ["volumes", "series"], "simple"))
    assert rows["series"].task == TASKS["series"][0]
    assert rows["release_radar"].task == TASKS["volumes"][0]


def test_reasons_in_order():
    rows = _by_key(recommend(["cd"], ["lend"], "all"))
    assert rows["lending"].reason == "task"
    assert rows["music"].reason == "media"
    assert rows["series"].reason == "everyday"
    assert rows["share"].reason == "fits"
    assert rows["digitization"].reason == "fits"
    assert rows["komga"].reason == "none"
    assert [key for key, r in rows.items() if bool(r.task) != (r.reason == "task")] == []


def test_detail_with_everything_owned_matches_the_profiles():
    assert _on(recommend(MEDIA_TYPES, [], "everyday")) == profile_keys("standard")
    assert _on(recommend(MEDIA_TYPES, [], "all")) == set(FEATURES)


@pytest.mark.parametrize("profile", list(PROFILES))
def test_a_profile_comes_back_unchanged(profile):
    enabled = profile_keys(profile)
    assert _on(recommend(*starting_answers(enabled))) == enabled


def test_starting_answers_drop_only_half_picked_tasks():
    """Custom switches: nothing is added, and only part of a task is lost."""
    partners = ["stats", "journal", "price_alerts", "buy_links", "series", "hardcover", "release_radar"]
    rest = set(FEATURES) - set(partners)
    for picks in itertools.product([False, True], repeat=len(partners)):
        enabled = rest | {key for key, pick in zip(partners, picks) if pick}
        lost = set()
        for pair in ({"stats", "journal"}, {"price_alerts", "buy_links"}):
            if not pair <= enabled:
                lost |= pair & enabled
        if not {"series", "hardcover"} <= enabled:
            lost |= {"release_radar"} & enabled
        assert _on(recommend(*starting_answers(enabled))) == enabled - lost
