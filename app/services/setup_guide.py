"""Which features suit a household, from three answers.

The guide asks what you own, what you want to do and how much you want to see.
The tables below turn the answers into an on or off for every registered
feature, each with one reason a reader can check.

Pure functions only: no I/O and no DB. The caller passes in which features are
on. Labels and sentences are stored in English, marked with `N_()`; translate
them where they are shown.
"""

from dataclasses import dataclass
from typing import Iterable

from app.config import MUSIC_MEDIA_TYPES, PERIODICAL_MEDIA_TYPES
from app.features import FEATURES
from app.i18n import N_
from app.services import digitization, trip

#: Question 1: every media type once, grouped as a person says them.
MEDIA_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (N_("Books"), ("book",)),
    (N_("Audiobooks and eBooks"), ("audiobook", "ebook")),
    (N_("Comics and manga"), ("comic", "manga")),
    (N_("Magazines"), ("magazine",)),
    (N_("DVDs and Blu-rays"), ("dvd",)),
    (N_("Music on disc or tape"), ("vinyl", "cassette", "cd")),
    (N_("Digital music"), ("digital_music",)),
    (N_("Video games"), ("video_game",)),
    (N_("Board games"), ("board_game",)),
    (N_("Jigsaw puzzles"), ("puzzle",)),
)

#: Question 2: task key -> (label, the features it turns on), in page order.
TASKS: dict[str, tuple[str, tuple[str, ...]]] = {
    "lend": (N_("Lend things to friends and family"), ("lending",)),
    "series": (N_("Follow series and find the gaps"), ("series",)),
    "stats": (N_("See statistics and keep a reading journal"), ("stats", "journal")),
    "shopping": (N_("Check what I own while I am shopping"), ("store",)),
    "gifts": (N_("Get gift ideas to family without spoiling the surprise"), ("gifts",)),
    "share": (N_("Show my collection to people without an account"), ("share",)),
    "shelves": (N_("Know which shelf each thing is on and how full it is"), ("shelf_fill",)),
    "photo": (N_("Add a whole shelf from a photo"), ("intake",)),
    "worth": (N_("Know what the collection is worth"), ("valuation",)),
    "prices": (N_("Hear when a wished-for book gets cheaper, and where to buy it"),
               ("price_alerts", "buy_links")),
    "volumes": (N_("Hear about new volumes in my series"), ("series", "hardcover", "release_radar")),
    # Shelf records the copying; it does not do it.
    "digitize": (N_("Keep track of which discs and tapes I have copied to a server"), ("digitization",)),
    "trip": (N_("Choose books for a trip and pack them"), ("trip",)),
    "collector": (N_("Print labels, check shelves, find duplicates"), ("collector",)),
    "hardcover": (N_("Connect Hardcover"), ("hardcover",)),
    "abs": (N_("Connect Audiobookshelf"), ("abs_sync",)),
    "komga": (N_("Connect Komga"), ("komga",)),
    "kavita": (N_("Connect Kavita"), ("kavita",)),
    "romm": (N_("Connect RomM"), ("romm",)),
    "dashboard": (N_("Show my library on a dashboard"), ("api",)),
}

#: Features that owning any of these types turns on.
MEDIA_FEATURES: dict[str, frozenset[str]] = {
    "music": MUSIC_MEDIA_TYPES,
    "periodicals": PERIODICAL_MEDIA_TYPES,
}

#: Features that are no use without one of these types, so question 3 never
#: adds one for media the household does not own. A picked task still does.
BOUND: dict[str, frozenset[str]] = {
    **MEDIA_FEATURES,
    "digitization": digitization.MEDIA_TYPES,
    "komga": frozenset({"comic", "manga"}),
    "kavita": frozenset({"ebook"}),
    "romm": frozenset({"video_game"}),
    "trip": frozenset(trip.MEDIA_TYPES),
}

#: Question 3's values, fewest features first.
DETAILS = ("simple", "everyday", "all")


@dataclass(frozen=True)
class OptionalKey:
    """A service that improves the details of a media type and has no switch."""

    name: str
    media: frozenset[str]
    # One marked sentence: what the key adds, and what a scan does without it.
    text: str
    # (Settings tab, element id) of its field, as `Feature.setup_field`.
    setup_field: tuple[str, str]
    # The settings that must all be present for the key to count as saved.
    settings: tuple[str, ...]
    # The feature whose pages use the key, or None when a scan does.
    feature: str | None = None


OPTIONAL_KEYS: tuple[OptionalKey, ...] = (
    OptionalKey(
        name="TMDb",
        media=frozenset({"dvd"}),
        text=N_("A free key adds the poster, the director and a description. Without it, a scan still saves the title."),
        setup_field=("integrations", "tmdb_api_key"),
        settings=("tmdb_api_key",),
    ),
    OptionalKey(
        name="IGDB",
        media=frozenset({"video_game"}),
        text=N_("Free Twitch credentials add the cover, the publisher and a description. Without them, a scan still saves the title."),
        setup_field=("integrations", "igdb_client_id"),
        settings=("igdb_client_id", "igdb_client_secret"),
    ),
    OptionalKey(
        name="BoardGameGeek",
        media=frozenset({"board_game"}),
        text=N_("A free token adds player counts, play times and a description. You can scan without it: set the type to Board Game first."),
        setup_field=("integrations", "bgg_api_token"),
        settings=("bgg_api_token",),
    ),
    # Shelf keeps only which pressing was picked; the details are fetched when
    # somebody opens them, on a page that Music owns.
    OptionalKey(
        name="Discogs",
        media=MUSIC_MEDIA_TYPES,
        text=N_("With Music on, a free token lets you pick the exact pressing you own. MusicBrainz fills in the release without it."),
        setup_field=("integrations", "discogs_token"),
        settings=("discogs_token",),
        feature="music",
    ),
)


@dataclass(frozen=True)
class Recommendation:
    """One feature's suggested switch, and why."""

    key: str
    on: bool
    # "task", "media", "everyday", "fits" or "none".
    reason: str
    # The picked task's label in English, when `reason` is "task"; else "".
    task: str = ""


def clean_own(values: Iterable[str]) -> list[str]:
    """The known media types in `values`, once each, in page order."""
    picked = set(values)
    return [t for _label, types in MEDIA_GROUPS for t in types if t in picked]


def clean_want(values: Iterable[str]) -> list[str]:
    """The known task keys in `values`, once each, in page order."""
    picked = set(values)
    return [key for key in TASKS if key in picked]


def clean_detail(value: str) -> str:
    """`value` if question 3 offers it, else the middle choice."""
    return value if value in DETAILS else "everyday"


def starting_answers(enabled: Iterable[str]) -> tuple[list[str], list[str], str]:
    """(own, want, detail) that describe the features in `enabled`.

    A task counts only when every feature it names is on, so a set with half
    of a task on loses that half when recommended back. Nothing is ever added.
    """
    on = set(enabled)
    own = {"book"}
    for feature, types in MEDIA_FEATURES.items():
        if feature in on:
            own |= types
    want = [key for key, (_label, features) in TASKS.items() if on.issuperset(features)]
    return clean_own(own), want, "simple"


def recommend(own: Iterable[str], want: Iterable[str], detail: str) -> list[Recommendation]:
    """One entry per registered feature, in registry order.

    The first reason that applies wins: a picked task, media you own, an
    everyday extra (the Standard profile), then anything that fits what you
    own. Takes answers that the `clean_*` functions have been through.
    """
    owned = set(own)
    wanted = set(want)
    out = []
    for key, feature in FEATURES.items():
        task = next((label for name, (label, features) in TASKS.items()
                     if name in wanted and key in features), "")
        fits = key not in BOUND or not owned.isdisjoint(BOUND[key])
        if task:
            reason = "task"
        elif not fits:
            reason = "none"
        elif key in MEDIA_FEATURES:
            reason = "media"
        elif detail in ("everyday", "all") and feature.profile == "standard":
            reason = "everyday"
        elif detail == "all":
            reason = "fits"
        else:
            reason = "none"
        out.append(Recommendation(key, reason != "none", reason, task))
    return out


def optional_keys(own: Iterable[str], enabled: Iterable[str]) -> list[OptionalKey]:
    """The keys worth having for the media in `own`.

    A key that only a feature's pages use is left out unless that feature is
    in `enabled`: the recommended set for a preview, the saved one afterwards.
    """
    owned = set(own)
    on = set(enabled)
    return [k for k in OPTIONAL_KEYS
            if not owned.isdisjoint(k.media) and (k.feature is None or k.feature in on)]
