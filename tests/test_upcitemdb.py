"""The UPC Item DB client and its retail-title ladder (issue #36 §3, §4).

The four raw titles below are verbatim from live lookups recorded in the design
plan's Observation 2 — they are why the ladder exists rather than a single
normalised query.
"""

from unittest.mock import AsyncMock, patch

import httpx
import pytest

import app.config
from app.services import upcitemdb


ALICE = "Alice Madness Returns (PC DVD)"
TOM = "Tom & Jerry: Lost Dragon / Giant Adventure [DVD]"
MARIO = "Super Mario: Odyssey - Nintendo Switch"
GOODFELLAS = (
    "Goodfellas [DVD]  Feature Thriller Drama  Action  Suspense  Drama  "
    "Crime  Drama Drama"
)
# A bracket nested inside a parenthesised tag — `_BRACKETED` stops at the inner
# closer, so the outer one has to be trimmed off the rung.
NESTED = "Movie (Director's Cut [Special])"


class StubResponse:
    def __init__(self, status_code=200, json_data=None):
        self.status_code = status_code
        self._json = {} if json_data is None else json_data

    def json(self):
        return self._json


@pytest.fixture
def fake_fetch():
    # G37: patch on the module that defines fetch.
    with patch("app.services.outbound.fetch", new=AsyncMock()) as m:
        yield m


def _no_retry_timeouts(call):
    return call.kwargs.get("retry_timeouts", False) is False


class TestCleanTitle:
    def test_a_parenthesised_format_tag_is_dropped(self):
        assert upcitemdb.clean_title(ALICE) == "Alice Madness Returns"

    def test_a_bracketed_format_tag_is_dropped_without_touching_the_title(self):
        assert upcitemdb.clean_title(TOM) == "Tom & Jerry: Lost Dragon / Giant Adventure"

    def test_a_trailing_platform_suffix_is_dropped(self):
        assert upcitemdb.clean_title(MARIO) == "Super Mario: Odyssey"

    def test_the_goodfellas_row_loses_its_tag_but_keeps_the_category_keywords(self):
        # Stripping alone cannot rescue this row — that is the ladder's job.
        assert upcitemdb.clean_title(GOODFELLAS) == (
            "Goodfellas Feature Thriller Drama Action Suspense Drama Crime Drama Drama"
        )

    def test_edition_noise_is_dropped_anywhere_in_the_title(self):
        assert upcitemdb.clean_title("Blade Runner Special Edition Blu-ray") == "Blade Runner"

    def test_matching_is_case_insensitive_but_survivors_keep_their_case(self):
        assert upcitemdb.clean_title("The Thing [dvd] WIDESCREEN") == "The Thing"

    def test_a_noise_word_inside_a_real_word_is_not_touched(self):
        assert upcitemdb.clean_title("DVDA Records Presents") == "DVDA Records Presents"

    def test_stacked_platform_suffixes_are_all_dropped(self):
        assert upcitemdb.clean_title("Zelda - Switch - DVD") == "Zelda"

    def test_a_clean_title_is_returned_unchanged(self):
        assert upcitemdb.clean_title("The Matrix") == "The Matrix"

    def test_a_format_only_title_becomes_empty(self):
        assert upcitemdb.clean_title("[DVD]") == ""

    def test_empty_input_is_empty(self):
        assert upcitemdb.clean_title("") == ""
        assert upcitemdb.clean_title("   ") == ""


class TestSearchQueries:
    def test_the_goodfellas_ladder_shortens_all_the_way_to_the_film(self):
        queries = upcitemdb.search_queries(GOODFELLAS)
        assert queries[-1] == "Goodfellas"
        assert queries[0].startswith("Goodfellas Feature")

    def test_the_mario_ladder_starts_whole_and_drops_the_subtitle(self):
        queries = upcitemdb.search_queries(MARIO)
        assert queries[0] == "Super Mario: Odyssey"
        assert "Super Mario" in queries

    def test_a_clean_title_yields_a_single_query(self):
        assert upcitemdb.search_queries("The Matrix") == ["The Matrix"]

    def test_a_leading_article_is_kept_on_the_shortest_rung(self):
        # "The" alone is a useless query; "The Matrix" is not.
        assert upcitemdb.search_queries("The Matrix Reloaded Special Edition")[-1] == "The Matrix"

    def test_every_query_differs_from_a_raw_title_that_carried_a_tag(self):
        for raw in (ALICE, TOM, MARIO, GOODFELLAS):
            assert raw not in upcitemdb.search_queries(raw)

    def test_the_ladder_never_exceeds_four_rungs(self):
        for raw in (ALICE, TOM, MARIO, GOODFELLAS, "A B C D E F G H"):
            assert len(upcitemdb.search_queries(raw)) <= 4

    def test_rungs_are_deduplicated_in_order(self):
        queries = upcitemdb.search_queries(TOM)
        assert queries == list(dict.fromkeys(queries))

    def test_no_rung_ends_on_dangling_punctuation(self):
        # Reads the module's own set rather than a copy of it: the stray-bracket
        # bug survived because this assertion pinned an outdated duplicate.
        for raw in (ALICE, TOM, MARIO, GOODFELLAS, NESTED):
            for query in upcitemdb.search_queries(raw):
                assert query == query.strip(upcitemdb._EDGE_PUNCT)

    def test_a_nested_format_tag_leaves_no_orphan_bracket(self):
        # `_BRACKETED` stops at the first closer, so the outer ")" survives the
        # substitution and has to be trimmed — it reached both the provider
        # query and, on a total miss, the filed title.
        assert upcitemdb.search_queries(NESTED) == ["Movie"]

    def test_a_short_first_word_is_not_offered_as_a_query(self):
        # A one-word search does not fail, it matches a different work: "Tom"
        # returns real films, none of them this disc. Below MIN_SOLO_WORD the
        # ladder stops and the item is filed title-only.
        assert "Tom" not in upcitemdb.search_queries(TOM)
        assert "Super" not in upcitemdb.search_queries(MARIO)
        assert "Alice" not in upcitemdb.search_queries(ALICE)

    def test_the_floor_does_not_eat_the_rung_the_ladder_exists_for(self):
        # The other half of the floor: "Goodfellas" is what recovers the
        # category-keyword shape, and it must survive.
        assert upcitemdb.search_queries(GOODFELLAS)[-1] == "Goodfellas"

    def test_a_whole_title_shorter_than_the_floor_is_still_queried(self):
        # The floor applies to a *shortening*, never to the title itself —
        # otherwise "It" and "M" would become unscannable.
        assert upcitemdb.search_queries("It [DVD]") == ["It"]
        assert upcitemdb.search_queries("M (Blu-ray)") == ["M"]

    def test_an_empty_or_format_only_title_yields_no_queries(self):
        # T6's not_found guard depends on this: an empty ladder must not be
        # indexed, and no provider call should be made for a title-less product.
        assert upcitemdb.search_queries("") == []
        assert upcitemdb.search_queries("   ") == []
        assert upcitemdb.search_queries("[DVD]") == []


class TestConditionText:
    def test_the_252_probe_title_reduces_to_the_work(self):
        assert upcitemdb.search_queries("Appleseed [import Allemand] Sealed") == ["Appleseed"]

    @pytest.mark.parametrize("phrase", [
        "Brand New", "Still Sealed", "Factory Sealed", "Sealed", "**BRAND NEW**",
        "brand new", "STILL SEALED", "factory sealed", "sealed", "**Brand New**",
        "**UNOPENED COPY**",  # absent from _NOISE_PHRASES: only _STARRED removes it
    ])
    def test_seller_condition_text_is_dropped(self, phrase):
        assert upcitemdb.clean_title(f"Appleseed {phrase}") == "Appleseed"
        assert upcitemdb.clean_title(f"{phrase} Appleseed") == "Appleseed"

    def test_a_title_with_inner_asterisks_keeps_them(self):
        assert upcitemdb.search_queries("M*A*S*H [DVD]")[0] == "M*A*S*H"

    def test_a_title_that_starts_with_new_keeps_it(self):
        assert upcitemdb.search_queries("New Moon")[0] == "New Moon"
        assert "New Moon" in upcitemdb.search_queries("The Twilight Saga: New Moon")[0]
        assert upcitemdb.search_queries("New Jack City")[0] == "New Jack City"

    def test_detection_reads_the_raw_title_and_is_unchanged(self):
        from app.services import detect
        # Expected values computed from the raw call before the phrases were added.
        cases = [
            ("Appleseed [import Allemand] Sealed", "DVD", "dvd", "none"),
            ("Alien Blu-ray Brand New", "Movies", "dvd", "detected"),
            ("Zelda - Switch **FACTORY SEALED**", "Video Games", "dvd", "none"),
        ]
        for raw, cat, media, signal in cases:
            d = detect.detect_media_type("upc", "auto", raw, cat)
            assert (d.media_type, d.signal) == (media, signal)


class TestGameQueries:
    COD = "Call of Duty: Black Ops III  Activision  PlayStation 4  047875874589"
    WII = "Nintendo Wii Fit Plus - Game Only (Wii)"
    # (raw title, brand, expected f1, expected stripped)
    CASES = [
        (COD, None, "Call of Duty: Black Ops III", "Call of Duty: Black Ops III"),
        ("New Super Mario Bros | Nintendo Wii", None,
         "New Super Mario Bros", "New Super Mario Bros"),
        ("PS2 GRAND THEFT AUTO VICE CITY", None,
         "PS2 GRAND THEFT AUTO VICE CITY", "GRAND THEFT AUTO VICE CITY"),
        (WII, None, "Nintendo Wii Fit Plus - Game Only", "Fit Plus"),
        ("Capcom Ultra Street Fighter 2: The Final Challenge", "Capcom",
         "Capcom Ultra Street Fighter 2: The Final Challenge",
         "Ultra Street Fighter 2: The Final Challenge"),
        ("Revita for Playstation 4", None, "Revita for Playstation 4", "Revita"),
    ]

    @pytest.mark.parametrize("raw,brand,f1,stripped", CASES)
    def test_fields_come_from_the_first_field_of_the_title(self, raw, brand, f1, stripped):
        assert upcitemdb.game_title_fields(raw, brand) == (f1, stripped)

    def test_f1_keeps_the_wii_in_wii_fit_plus(self):
        f1, stripped = upcitemdb.game_title_fields(self.WII, None)
        assert "Wii Fit Plus" in f1
        assert stripped == "Fit Plus"

    def test_a_title_that_strips_to_itself_yields_one_query(self):
        assert upcitemdb.game_queries(MARIO, None) == ["Super Mario: Odyssey"]

    @pytest.mark.parametrize("raw,brand,f1,stripped", CASES)
    def test_no_result_is_a_shortened_rung(self, raw, brand, f1, stripped):
        queries = upcitemdb.game_queries(raw, brand)
        assert set(queries) <= {f1, stripped}
        assert "Call of Duty" not in queries
        assert "Grand Theft Auto" not in queries

    @pytest.mark.parametrize("raw", [None, "", "   ", "[DVD]"])
    def test_an_empty_or_format_only_title_yields_no_queries(self, raw):
        assert upcitemdb.game_queries(raw, None) == []
        assert upcitemdb.game_title_fields(raw, None) == ("", "")

    @pytest.mark.parametrize("raw,brand,f1,stripped", CASES)
    def test_at_most_two_queries_and_the_first_is_f1(self, raw, brand, f1, stripped):
        queries = upcitemdb.game_queries(raw, brand)
        assert 1 <= len(queries) <= 2
        assert queries[0] == upcitemdb.game_title_fields(raw, brand)[0]

    def test_leading_whitespace_does_not_empty_the_first_field(self):
        assert upcitemdb.game_queries("  " + self.COD, None)[0] == "Call of Duty: Black Ops III"


class TestLookup:
    async def test_it_returns_the_whole_useful_product(self, fake_fetch):
        fake_fetch.return_value = StubResponse(200, json_data={"items": [{
            "title": GOODFELLAS,
            "category": "Electronics > Video > Televisions",
            "brand": "Warner",
            "images": ["https://i5.walmartimages.com/x.jpg"],
        }]})

        result = await upcitemdb.lookup("085391163121", object())

        assert result.found
        assert result.payload == {
            "title": GOODFELLAS,
            "category": "Electronics > Video > Televisions",
            "brand": "Warner",
            "images": ["https://i5.walmartimages.com/x.jpg"],
        }

    async def test_missing_fields_come_back_as_none_and_an_empty_list(self, fake_fetch):
        fake_fetch.return_value = StubResponse(200, json_data={"items": [{"title": "X"}]})
        result = await upcitemdb.lookup("1", object())
        assert result.payload == {"title": "X", "category": None, "brand": None, "images": []}

    async def test_it_routes_through_outbound_without_retry_timeouts(self, fake_fetch):
        """Request path: a retried read timeout must not triple HTTP_TIMEOUT."""
        fake_fetch.return_value = StubResponse(200, json_data={"items": [{"title": "X"}]})
        client = object()

        await upcitemdb.lookup("085391163121", client)

        call = fake_fetch.await_args
        assert call.args == (client, "GET", app.config.upc_lookup_url())
        assert call.kwargs.get("params") == {"upc": "085391163121"}
        assert call.kwargs.get("timeout") == 10
        assert _no_retry_timeouts(call)

    async def test_a_configured_url_override_is_used(self, fake_fetch, monkeypatch):
        monkeypatch.setenv("SHELF_UPC_LOOKUP_URL", "http://127.0.0.1:1/lookup")
        fake_fetch.return_value = StubResponse(200, json_data={"items": [{"title": "X"}]})
        client = object()

        await upcitemdb.lookup("085391163121", client)

        call = fake_fetch.await_args
        assert call.args == (client, "GET", "http://127.0.0.1:1/lookup")

    async def test_with_no_override_it_uses_the_trial_default(self, fake_fetch, monkeypatch):
        monkeypatch.delenv("SHELF_UPC_LOOKUP_URL", raising=False)
        fake_fetch.return_value = StubResponse(200, json_data={"items": [{"title": "X"}]})
        client = object()

        await upcitemdb.lookup("085391163121", client)

        call = fake_fetch.await_args
        assert call.args == (client, "GET", app.config.UPC_LOOKUP_URL_DEFAULT)
        assert app.config.UPC_LOOKUP_URL_DEFAULT == "https://api.upcitemdb.com/prod/trial/lookup"

    async def test_a_404_is_none(self, fake_fetch):
        fake_fetch.return_value = StubResponse(404)
        result = await upcitemdb.lookup("1", object())
        assert result.outcome == "no_match"
        assert result.payload is None

    async def test_an_empty_item_list_is_none(self, fake_fetch):
        fake_fetch.return_value = StubResponse(200, json_data={"items": []})
        result = await upcitemdb.lookup("1", object())
        assert result.outcome == "no_match"
        assert result.payload is None

    @pytest.mark.parametrize(
        "exc",
        [httpx.ConnectError("offline"), httpx.ReadTimeout("slow"),
         httpx.RemoteProtocolError("Server disconnected without sending a response.")],
        ids=["connect-error", "read-timeout", "closed-without-an-answer"],
    )
    async def test_a_transport_failure_propagates(self, exc, fake_fetch):
        """Offline is not "no such record" (GOTCHAS G47).

        This pinned the opposite until this branch: the bare `except
        Exception` swallowed a broken resolver into `None`, so a self-hoster
        with no DNS was told the disc was not found and the scan was logged
        `not_found`. `_scan_upc`'s connectivity handler was dead code that
        read as live. A connection that the server closes is a ProtocolError,
        which is neither a NetworkError nor a TimeoutException.
        """
        fake_fetch.side_effect = exc
        result = await upcitemdb.lookup("1", object())
        assert result.outcome == "transport_failed"

    async def test_a_429_is_rate_limited(self, fake_fetch):
        """T6: a rate-limited product lookup is not 'unknown barcode' either."""
        fake_fetch.return_value = StubResponse(429)
        result = await upcitemdb.lookup("1", object())
        assert result.outcome == "rate_limited"
        assert result.payload is None

    async def test_a_malformed_body_is_still_none(self, fake_fetch):
        """The contract the bare catch existed for — assert it explicitly,
        not by omission: these three are what keep an unresolvable barcode
        reaching the manual-add form."""
        class _Bad:
            status_code = 200

            def json(self):
                raise ValueError("not json")

        fake_fetch.return_value = _Bad()
        result = await upcitemdb.lookup("1", object())
        assert result.outcome == "no_match"
        assert result.payload is None


def test_the_module_does_not_import_the_provider_clients():
    """It sits below tmdb/igdb, not beside them — no import cycle either way."""
    import inspect

    source = inspect.getsource(upcitemdb)
    assert "import tmdb" not in source
    assert "import igdb" not in source


class TestFilmQueries:
    """Test drive #252, Observation 1: a film's ladder is its first field."""

    def test_genre_words_after_a_double_space_are_not_the_title(self):
        raw = "Goodfellas [DVD]  Feature Thriller Drama  Action  Suspense"
        assert upcitemdb.film_queries(raw) == ["Goodfellas"]

    def test_a_single_field_title_is_its_search_queries(self):
        raw = "Big Momma s House (DVD) (Box Art Edition) [2000]"
        assert upcitemdb.film_queries(raw) == upcitemdb.search_queries(raw)

    def test_an_empty_title_has_no_queries(self):
        assert upcitemdb.film_queries("") == []
        assert upcitemdb.film_queries(None) == []


class TestFilmTailRung:
    """#259: the title after a publisher prefix is a film-only last rung."""

    def test_publisher_prefix_adds_the_tail_rung(self):
        assert upcitemdb.film_queries("Mill Creek - Fight Club [BLU-RAY]") == [
            "Mill Creek - Fight Club",
            "Mill Creek",
            "Fight Club",
        ]

    def test_head_and_tail_split_at_the_first_spaced_dash(self):
        assert upcitemdb.film_head_and_tail("Mill Creek - Fight Club") == ("Mill Creek", "Fight Club")
        assert upcitemdb.film_head_and_tail("Mill Creek – Fight Club") == ("Mill Creek", "Fight Club")

    def test_no_dash_break_means_no_tail(self):
        assert upcitemdb.film_head_and_tail("Goodfellas")[1] is None
        assert upcitemdb.film_queries("Goodfellas [DVD]  Feature Thriller Drama") == ["Goodfellas"]
        # ':' and ' / ' are not publisher separators: no tail rung is added.
        raw = "Tom & Jerry: Lost Dragon / Giant Adventure"
        assert upcitemdb.film_queries(raw) == upcitemdb.search_queries(raw)

    def test_a_hyphen_inside_a_word_is_not_a_break(self):
        assert upcitemdb.film_head_and_tail("Spider-Man") == ("Spider-Man", None)
        assert upcitemdb.film_head_and_tail("X-Men - The Last Stand") == ("X-Men", "The Last Stand")

    def test_the_tail_is_not_duplicated_when_already_a_rung(self):
        ladder = upcitemdb.film_queries("Fight Club - Fight Club")
        assert ladder == ["Fight Club - Fight Club", "Fight Club"]

    def test_other_ladders_are_unchanged(self):
        # Literals computed on the code before #259.
        assert upcitemdb.search_queries("Mill Creek - Fight Club") == ["Mill Creek - Fight Club", "Mill Creek"]
        assert upcitemdb.search_queries("Kind of Blue - Miles Davis") == [
            "Kind of Blue - Miles Davis",
            "Kind of Blue",
        ]
        assert upcitemdb.search_queries(MARIO) == ["Super Mario: Odyssey", "Super Mario"]
        assert upcitemdb.game_title_fields(MARIO, None) == ("Super Mario: Odyssey", "Super Mario: Odyssey")
        assert upcitemdb.game_title_fields(MARIO, "Nintendo") == ("Super Mario: Odyssey", "Super Mario: Odyssey")


class TestSeasonMarker:
    """#276: an end-of-title season marker names the series and the season."""

    @pytest.mark.parametrize(
        ("cleaned", "expected"),
        [
            ("GitS: SAC - Season 1", ("GitS: SAC", 1, False)),
            ("Firefly: The Complete Series", ("Firefly", None, True)),
            ("Firefly Complete Series", ("Firefly", None, True)),
            ("X: Complete Second Season", ("X", 2, False)),
            ("X: The Complete First Season", ("X", 1, False)),
            ("X - Series 3", ("X", 3, False)),
            ("X Season Two", ("X", 2, False)),
            ("X - 3rd Season", ("X", 3, False)),
            ("X - season 12", ("X", 12, False)),
            ("X, Twentieth Season", ("X", 20, False)),
            ("Fight Club", None),
            ("Season 1", None),
            ("Complete Series", None),
            ("The Complete First Season", None),
            ("Season of the Witch", None),
            ("Season 1 of Something", None),
            # A non-empty prefix: only the `\s*$` anchor refuses these, since
            # the empty-head guard absorbs the index-0 cases above (G108).
            ("X: Season 1 of Something", None),
            ("X: Complete Series Guide", None),
            ("", None),
        ],
    )
    def test_marker_table(self, cleaned, expected):
        assert upcitemdb.season_marker(cleaned) == expected

    def test_reporters_title_through_film_queries(self):
        raw = "Ghost in the Shell: Stand Alone Complex - Season 1 [DVD]"
        assert upcitemdb.season_marker(upcitemdb.film_queries(raw)[0]) == (
            "Ghost in the Shell: Stand Alone Complex",
            1,
            False,
        )
