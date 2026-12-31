"""The per-type status words: one verb map in app/config.py, read as a Jinja global."""
import pytest

from app.config import (
    BOOK_MEDIA_TYPES,
    MEDIA_TYPES,
    NEUTRAL_LABELS,
    PLAY_LABELS,
    READ_LABELS,
    READING_STATUSES,
    STATUS_MEDIA_TYPES,
    STATUS_VERBS,
    WATCH_LABELS,
    StatusLabels,
    status_labels,
)


@pytest.mark.parametrize("media_type", sorted(MEDIA_TYPES))
def test_every_media_type_resolves_to_a_verb_set(media_type):
    assert isinstance(status_labels(media_type), StatusLabels)


def test_discs_are_watched_and_games_are_played():
    assert status_labels("dvd").key == "watch"
    assert status_labels("video_game").key == "play"


@pytest.mark.parametrize("media_type", sorted(BOOK_MEDIA_TYPES | {"cd", "magazine"}))
def test_the_book_family_and_other_types_read_by_default(media_type):
    assert status_labels(media_type).key == "read"


@pytest.mark.parametrize("media_type", [None, ""])
def test_no_type_gives_the_neutral_set(media_type):
    assert status_labels(media_type).key == "neutral"


def test_an_unknown_type_reads():
    assert status_labels("not_a_media_type").key == "read"


def test_label_maps_each_stored_value():
    assert WATCH_LABELS.label("want_to_read") == "Want to Watch"
    assert WATCH_LABELS.label("reading") == "Watching"
    assert WATCH_LABELS.label("read") == "Watched"
    assert WATCH_LABELS.label(None) == ""
    assert WATCH_LABELS.label("bogus") == ""


_ALL_SETS = [READ_LABELS, WATCH_LABELS, PLAY_LABELS, NEUTRAL_LABELS]


def test_the_domain_is_five_values_in_lifecycle_order():
    assert READING_STATUSES == ("want_to_read", "reading", "paused", "dnf", "read")


def test_item_write_re_exports_the_same_domain():
    from app.services import item_write

    assert item_write.READING_STATUSES is READING_STATUSES


@pytest.mark.parametrize("labels", _ALL_SETS, ids=lambda s: s.key)
def test_options_yield_every_status_in_domain_order(labels):
    # Spelled out rather than read from READING_STATUSES, so a value dropped
    # from the tuple reds here instead of shrinking both sides alike (G108).
    assert [value for value, _word in labels.options()] == [
        "want_to_read", "reading", "paused", "dnf", "read",
    ]


@pytest.mark.parametrize("labels", _ALL_SETS, ids=lambda s: s.key)
def test_options_pair_each_value_with_its_word(labels):
    assert labels.options() == [
        ("want_to_read", labels.want), ("reading", labels.doing),
        ("paused", labels.paused), ("dnf", labels.dnf), ("read", labels.done),
    ]


@pytest.mark.parametrize("labels,paused,dnf", [
    (READ_LABELS, "Paused", "Did not finish"),
    (WATCH_LABELS, "Paused", "Stopped watching"),
    (PLAY_LABELS, "Paused", "Dropped"),
    (NEUTRAL_LABELS, "Paused", "Did not finish"),
], ids=["read", "watch", "play", "neutral"])
def test_label_words_for_paused_and_dnf(labels, paused, dnf):
    assert labels.label("paused") == paused
    assert labels.label("dnf") == dnf
    assert labels.label("bogus") == ""
    assert labels.label(None) == ""


def test_the_words_are_pinned():
    assert WATCH_LABELS.want == "Want to Watch"
    assert PLAY_LABELS.done_lower == "played"
    assert NEUTRAL_LABELS.doing == "In progress"
    assert READ_LABELS.done == "Read"
    assert NEUTRAL_LABELS.done_lower == "finished"


def test_status_media_types_is_the_book_family_plus_disc_and_games():
    assert STATUS_MEDIA_TYPES == BOOK_MEDIA_TYPES | {"dvd", "video_game", "board_game", "puzzle"}


def test_status_verbs_holds_overrides_only():
    assert all(labels != READ_LABELS for labels in STATUS_VERBS.values())


def test_registered_as_a_jinja_global():
    from app.main import templates  # G14: import inside the test

    assert templates.env.globals["status_labels"] is status_labels


@pytest.mark.parametrize("labels,again", [
    (READ_LABELS, "Read again"),
    (WATCH_LABELS, "Watch again"),
    (PLAY_LABELS, "Play again"),
    (NEUTRAL_LABELS, "Start again"),
], ids=["read", "watch", "play", "neutral"])
def test_each_set_has_its_again_word(labels, again):
    assert labels.again == again


def test_again_names_no_stored_value():
    """`again` labels a button; options() and label() still cover exactly
    the five stored values."""
    words = [word for _value, word in READ_LABELS.options()]
    assert words == ["Want to Read", "Reading", "Paused", "Did not finish", "Read"]
    assert READ_LABELS.label("again") == ""
