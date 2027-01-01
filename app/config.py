import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from app.i18n import N_, NC_

logger = logging.getLogger(__name__)

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
DATABASE_PATH = DATA_DIR / "shelf.db"
COVERS_DIR = DATA_DIR / "covers"

MEDIA_TYPES = {
    "book": N_("Book"),
    "audiobook": N_("Audiobook"),
    "ebook": N_("eBook"),
    "magazine": N_("Magazine"),
    "dvd": N_("DVD / Blu-ray"),
    "vinyl": N_("Vinyl"),
    "cassette": N_("Cassette"),
    "cd": N_("CD"),
    "digital_music": N_("Digital Music"),
    "comic": N_("Comic / Graphic Novel"),
    "manga": N_("Manga"),
    "video_game": N_("Video Game"),
    "board_game": N_("Board Game"),
    "puzzle": N_("Jigsaw Puzzle"),
}

# The book family: media types that are read, carry ISBNs, and belong to a
# series. Everything else is deliberately outside it and, where it needs one,
# names its own family below — periodicals are issue-based, music is
# release-based. `dvd` and `video_game` belong to no family; `cd` belongs to
# the music one. Declared here, beside the types themselves.
BOOK_MEDIA_TYPES = frozenset({"book", "audiobook", "ebook", "comic", "manga"})


# The reading-status domain: every value a stored reading_status may hold.
# The order is the display order, and StatusLabels.options() follows it.
# Declared here so StatusLabels can read it; app.services.item_write, which
# validates against it, re-exports it.
READING_STATUSES = ("want_to_read", "reading", "paused", "dnf", "read")

# The Status filter's one value that is not a stored status: nothing set, or
# Want to read. `services.reading.UNREAD_SQL` is its rule.
UNREAD = "unread"


# The words a stored reading_status value is shown as. The stored values in
# READING_STATUSES are the same for every type; only the words change. `again`
# is the one word that names no stored value: it labels the in-progress button
# on a finished item, so options() and label() leave it out. A Python
# map rather than a Jinja macro because plan-wrapups renders the same words in
# Python.
@dataclass(frozen=True)
class StatusLabels:
    key: str
    want: str
    doing: str
    done: str
    done_lower: str
    paused: str
    dnf: str
    # The in-progress button's label while the status is "read": pressing it
    # starts a new read of something already finished.
    again: str
    # The heading of the form that adds an earlier finish with its dates.
    add_past: str
    # The word for UNREAD. It names no stored value, so options() and label()
    # leave it out: no form may offer it.
    unread: str

    def options(self):
        """[(stored value, word)] for every reading status, in READING_STATUSES order."""
        words = {
            "want_to_read": self.want, "reading": self.doing, "paused": self.paused,
            "dnf": self.dnf, "read": self.done,
        }
        return [(value, words[value]) for value in READING_STATUSES]

    def filter_options(self):
        """options() with UNREAD first: what the Status filter offers."""
        return [(UNREAD, self.unread), *self.options()]

    def label(self, value):
        """The word for a stored reading_status value; "" for None or unknown."""
        return dict(self.options()).get(value, "")


READ_LABELS = StatusLabels(
    "read", N_("Want to Read"), N_("Reading"), N_("Read"), N_("read"),
    N_("Paused"), N_("Did not finish"), N_("Read again"),
    N_("Add a past read"), N_("Unread"),
)
WATCH_LABELS = StatusLabels(
    "watch", N_("Want to Watch"), N_("Watching"), N_("Watched"), N_("watched"),
    N_("Paused"), N_("Stopped watching"), N_("Watch again"),
    N_("Add a past viewing"), N_("Unwatched"),
)
PLAY_LABELS = StatusLabels(
    "play", N_("Want to Play"), N_("Playing"), N_("Played"), N_("played"),
    N_("Paused"), N_("Dropped"), N_("Play again"),
    N_("Add a past play"), N_("Unplayed"),
)
# A jigsaw puzzle is done, not played.
PUZZLE_LABELS = StatusLabels(
    "puzzle", N_("Want to Do"), N_("In progress"), N_("Completed"), N_("completed"),
    N_("Paused"), N_("Did not finish"), N_("Do again"),
    N_("Add a past completion"), N_("Not started"),
)
# For places that show several types at once.
NEUTRAL_LABELS = StatusLabels(
    "neutral", N_("Want to"), N_("In progress"), N_("Finished"), N_("finished"),
    N_("Paused"), N_("Did not finish"), N_("Start again"),
    N_("Add a past finish"), N_("Not started"),
)

# Overrides only, as CREATOR_LABELS does; every other type reads.
STATUS_VERBS = {"dvd": WATCH_LABELS, "video_game": PLAY_LABELS, "board_game": PLAY_LABELS,
                "puzzle": PUZZLE_LABELS}

# The sets a count of finished items is split by, in the order Stats and the
# wrap-ups show them.
FINISHED_LABELS = (READ_LABELS, WATCH_LABELS, PLAY_LABELS, PUZZLE_LABELS)

# A type with its own verb gets its own status control on the item page.
STATUS_MEDIA_TYPES = BOOK_MEDIA_TYPES | frozenset(STATUS_VERBS)


def status_labels(media_type):
    """The verb set for a media type: neutral for None or "", read by default."""
    if not media_type:
        return NEUTRAL_LABELS
    return STATUS_VERBS.get(media_type, READ_LABELS)

# Retired physical types, mapped to the canonical value that replaced them.
# `kids_book` was a user *category* wearing a format's clothes — it had no
# behaviour of its own anywhere, and every existing row became a `book`
# carrying a `Kids` tag at boot.
#
# The map is input-only: a key must never be a MEDIA_TYPES member, or the
# vocabulary would have two spellings of one type and every consumer would
# need to know both. Old CSVs, old archives and a client whose cached form
# still offers the retired value keep working because of this, and nothing
# at rest keeps the old spelling.
MEDIA_TYPE_ALIASES = {"kids_book": "book"}


def canonical_media_type(value):
    """Map a retired media type onto the one that replaced it.

    Anything else — including None, '' and an outright unknown value — is
    returned unchanged, so this never decides whether a value is *valid*.
    That stays with the caller's own membership test, which runs after.
    """
    return MEDIA_TYPE_ALIASES.get(value, value)

# Periodicals are modelled as publication + concrete issue records. The
# family is named separately even though the first supported format is
# magazine, leaving room for journals/newspapers later without redesigning
# every consumer.
PERIODICAL_MEDIA_TYPES = frozenset({"magazine"})

# Music is a first-class media family. Keep this declaration beside
# MEDIA_TYPES so routes/templates/services can share one membership test.
# `cd` is the existing upstream CD type; adding music does not create a
# second incompatible CD identity.
MUSIC_MEDIA_TYPES = frozenset({
    "vinyl",
    "cassette",
    "cd",
    "digital_music",
})

# What to call the person on the cover. `items.authors` is one column for
# every media type, but "Author(s)" is only right for the book family, so the
# label the add form puts on that field is declared here — once — rather than
# as a ternary in whichever template needs it. Two templates read it today and
# the Browse/Music cards (#119) are the third.
#
# Only the overrides live in the map; everything else takes the default. Read
# it through creator_label() rather than indexing it.
#
# `magazine` is deliberately absent, so it reads "Author(s)": a magazine's
# `authors` column holds contributors, and the publication itself already has
# its own `publisher` field. This is the intended answer, not an omission.
DEFAULT_CREATOR_LABEL = N_("Author(s)")

CREATOR_LABELS = {
    "video_game": N_("Developer"),
    "board_game": N_("Designer"),
    "dvd": N_("Director"),
    "puzzle": N_("Artist"),
    # Derived from MUSIC_MEDIA_TYPES rather than retyped, so a fifth music
    # format added above cannot silently fall back to "Author(s)".
    **{media_type: N_("Artist") for media_type in MUSIC_MEDIA_TYPES},
}


def creator_label(media_type):
    """The label for the creator field of `media_type`."""
    return CREATOR_LABELS.get(media_type, DEFAULT_CREATOR_LABEL)


# What to call `items.publisher`: the maker of a puzzle is its brand. Overrides
# only, as above; read it through publisher_label().
DEFAULT_PUBLISHER_LABEL = N_("Publisher")

PUBLISHER_LABELS = {"puzzle": N_("Brand")}


def publisher_label(media_type):
    """The label for the publisher field of `media_type`."""
    return PUBLISHER_LABELS.get(media_type, DEFAULT_PUBLISHER_LABEL)


# Media types whose artwork is square. Derived from MUSIC_MEDIA_TYPES, not
# retyped, so a fifth music format cannot silently fall back to portrait —
# the same rule CREATOR_LABELS applies above. Read it through cover_shape().
SQUARE_COVER_MEDIA_TYPES = frozenset(MUSIC_MEDIA_TYPES)


def cover_shape(media_type):
    """"square" or "portrait": the box a cover of `media_type` is shown in."""
    return "square" if media_type in SQUARE_COVER_MEDIA_TYPES else "portrait"


# Browse's creator column header and author sort option. They follow the Type
# filter, borrowing CREATOR_LABELS' overrides, but keep Browse's own default:
# with no single type picked the column mixes every type, and it has always
# read "Author", not the add form's per-item "Author(s)". One function, so the
# header and the sort option cannot disagree.
BROWSE_CREATOR_DEFAULT = N_("Author")


def browse_creator_label(media_type):
    """The creator column's label on Browse when filtered to `media_type`."""
    return CREATOR_LABELS.get(media_type, BROWSE_CREATOR_DEFAULT)

# Starter tag suggestions offered per media type by
# app.services.tags.suggestions_for(), shown only until the user scopes a
# tag of their own to that type. The three music formats share one list
# since a genre vocabulary does not vary by physical format.
MUSIC_GENRES = [NC_("tag", "Rock"), NC_("tag", "Pop"), NC_("tag", "Jazz"), NC_("tag", "Classical"), NC_("tag", "Hip-hop"), NC_("tag", "Country"),
                NC_("tag", "Electronic"), NC_("tag", "Folk"), NC_("tag", "Soundtrack"), NC_("tag", "Kids")]

TAG_SUGGESTIONS = {
    "book": [NC_("tag", "Fiction"), NC_("tag", "Non-fiction"), NC_("tag", "Kids"), NC_("tag", "Cookbook"), NC_("tag", "Reference"),
             NC_("tag", "Signed"), NC_("tag", "First edition"), NC_("tag", "Book club")],
    "dvd": [NC_("tag", "Movie"), NC_("tag", "TV series"), NC_("tag", "Kids"), NC_("tag", "Documentary"), NC_("tag", "Blu-ray"), NC_("tag", "4K")],
    "video_game": [NC_("tag", "Multiplayer"), NC_("tag", "Co-op"), NC_("tag", "Kids"), NC_("tag", "Collector's edition"), NC_("tag", "Sealed")],
    "board_game": [NC_("tag", "Family"), NC_("tag", "Strategy"), NC_("tag", "Party Game"), NC_("tag", "Puzzle"),
                   NC_("tag", "Cooperative"), NC_("tag", "Children's Game"),
                   NC_("tag", "Two-player"), NC_("tag", "Expansion")],
    # Missing pieces have no column of their own: the tag finds them, notes say which.
    "puzzle": [NC_("tag", "Kids"), NC_("tag", "3D"), NC_("tag", "Panorama"), NC_("tag", "Missing pieces")],
    "cd": MUSIC_GENRES,
    "vinyl": MUSIC_GENRES,
    "cassette": MUSIC_GENRES,
}

# Seed data — runtime platform list comes from game_platforms table
GAME_PLATFORMS = {
    "atari2600": "Atari 2600",
    "atari5200": "Atari 5200",
    "atari7800": "Atari 7800",
    "nes": "NES",
    "snes": "SNES",
    "n64": "Nintendo 64",
    "gamecube": "GameCube",
    "wii": "Wii",
    "wiiu": "Wii U",
    "switch": "Nintendo Switch",
    "gameboy": "Game Boy",
    "gba": "Game Boy Advance",
    "nds": "Nintendo DS",
    "3ds": "Nintendo 3DS",
    "genesis": "Sega Genesis",
    "saturn": "Sega Saturn",
    "dreamcast": "Dreamcast",
    "ps1": "PlayStation",
    "ps2": "PlayStation 2",
    "ps3": "PlayStation 3",
    "ps4": "PlayStation 4",
    "ps5": "PlayStation 5",
    "psp": "PSP",
    "vita": "PS Vita",
    "xbox": "Xbox",
    "xbox360": "Xbox 360",
    "xboxone": "Xbox One",
    "xboxsx": "Xbox Series X/S",
    "pc": "PC",
    "other": "Other",
}

# --- Photo-intake tiling / cost estimation -------------------------------
# Per-model ingest caps: the resolution the provider actually feeds the model.
# Anthropic high-res models (Opus 4.7+, Sonnet 5, Fable 5) accept up to 2576px
# on the long edge (~3.75MP); older models downscale to 1568px (~1.15MP).
# Matched by substring against the configured model id.
ANTHROPIC_HIGHRES_MODELS = ("opus-4-7", "opus-4-8", "sonnet-5", "fable-5")
ANTHROPIC_HIGHRES_CAP = {"long_edge": 2576, "max_pixels": 3_750_000}
ANTHROPIC_STANDARD_CAP = {"long_edge": 1568, "max_pixels": 1_150_000}
OLLAMA_DEFAULT_INGEST_LONG_EDGE = 1024  # gemma3 crops at 896px; qwen2.5vl is dynamic
# OpenAI-compatible endpoints downscale to ~2048px on the long edge for
# high-detail vision. Operator-tunable since compatible servers vary.
OPENAI_DEFAULT_INGEST_LONG_EDGE = 2048
# Limits for both stored image sizes. The floor is below what local vision
# models take in (336px and up), and the lowest round size at which a 50 MP
# photo stays under the form parser's 1,000 files. The ceiling is the largest
# photo side /plan accepts; a size above the photo's own means "never resize".
MIN_INGEST_LONG_EDGE = 256
MAX_INGEST_LONG_EDGE = 100_000

# Downscale factor at or above which the "what the model sees" preview and
# the tiling offer appear. Below it the single-image path runs unchanged.
TILING_THRESHOLD = 1.5

# Absolute source long-edge (pixels) below which a photo is flagged low-res,
# separate from the tiling decision. A 1080p video-track grab (1920) and a
# messaging-app-recompressed library photo fall below it; a native phone
# still (>=3000) sits above it. This is absolute source pixels, not a ratio
# to the provider cap -- a ratio would double-fire with the tiling card in
# the [1.5, 2) factor band and mis-fire on the Anthropic high-res 2576 cap
# and on operator-raised Ollama caps.
LOW_RES_LONG_EDGE = 2400

# Directional overlap: vertical cut lines bisect spines, so they get generous
# overlap; horizontal cuts run between shelf rows and need little.
TILE_OVERLAP_X = 0.12  # fraction of tile width
TILE_OVERLAP_Y = 0.05  # fraction of tile height

# Above this tile count, submit per-tile and dedup in code instead of one
# multi-image request (keeps request size and merge quality manageable).
MAX_TILES_PER_REQUEST = 16

# Image input tokens ~= (w * h) / 750, capped per image at the model max.
IMAGE_TOKEN_DIVISOR = 750
ANTHROPIC_HIGHRES_IMAGE_TOKEN_CAP = 4784
ANTHROPIC_STANDARD_IMAGE_TOKEN_CAP = 1600

# USD per million tokens (input, output), matched by substring on model id.
# Output dominates cost and scales with book count, not tile count.
VISION_PRICING = {
    "fable-5": (10.00, 50.00),
    "opus": (5.00, 25.00),
    "sonnet": (3.00, 15.00),
    "haiku": (1.00, 5.00),
}
VISION_PRICING_DEFAULT = (5.00, 25.00)
PROMPT_OVERHEAD_TOKENS = 500  # unified spine+cover prompt + JSON schema scaffolding
TOKENS_PER_BOOK = 60  # ~1 JSON row, e.g. {"title": "Dune", "authors": "Frank Herbert", "isbn": "9780441172719", "source": "read"}
EXPECTED_BOOKS_PER_MEGAPIXEL = 8  # rough spine density for output estimate
EXPECTED_BOOKS_MIN = 20
EXPECTED_BOOKS_MAX = 200

# Minimum seconds between requests to a given outbound host, enforced by
# app.services.outbound.acquire(). A host that is absent means "no pacing"
# (interval 0.0) — that is the correct entry for LAN/self-hosted targets and
# for hosts that publish no limit, not an oversight.
#
# Read this table as `app.config.HOST_RATE_LIMITS` at call time. A
# `from app.config import HOST_RATE_LIMITS` freezes the reference at import
# and breaks test overrides (the "Config import trap" in CLAUDE.md); tests
# override single hosts with monkeypatch.setitem.
HOST_RATE_LIMITS: dict[str, float] = {
    # Open Library grants 1 req/s by default and 3 req/s to requests that
    # identify themselves with an app name AND contact information
    # (https://openlibrary.org/developers/api). openlibrary.py sends a
    # contact URL in its User-Agent, so 3/s applies. If that header ever
    # loses its contact info, this must drop to 1.0.
    "openlibrary.org": 0.34,
    # Two services behind one host: CoverID/OLID-keyed URLs are unlimited,
    # every other key (ISBN, LCCN, OCLC) is capped at 100 requests per IP
    # per 5 minutes and returns 403 past it
    # (https://openlibrary.org/dev/docs/api/covers). 403 is not transient,
    # so exceeding this reads as "no cover found" and fails silently — a
    # per-host interval cannot tell the two key types apart, so pace for the
    # limited one. Do not lower below 3.0.
    "covers.openlibrary.org": 3.0,
    "services.dnb.de": 1.0,  # DNB SRU catalog — good citizenship
    "tagetes2.oszk.hu": 1.0,  # OSZK NEKTÁR Z39.50 catalog
    "portal.dnb.de": 1.0,  # DNB cover host, same citizenship
    "opac.sbn.it": 1.0,  # SBN publishes no rate limit; matches DNB, a comparable national library
    "data.bibliotheken.nl": 1.0,  # KB Dutch National Bibliography SPARQL endpoint
    "catalogue.bnf.fr": 1.0,  # BnF SRU catalogue; publishes no limit, matches the other national libraries
    "data.bn.org.pl": 1.0,  # BN Poland; no published numeric quota, conservative one-request/second interval
    "neodb.social": 1.0,  # NeoDB catalogue search (Chinese ISBNs) and its cover images; publishes no limit
    "urn.porbase.org": 1.0,  # PORBASE (Biblioteca Nacional de Portugal) URN resolver; publishes no limit
    "catalogo.bne.es": 1.0,  # BNE SRU; Shelf policy, not a published limit
    "rnod.bnportugal.gov.pt": 1.0,  # PORBASE cover scans, same library; publishes no limit
    "api.hardcover.app": 1.0,  # 60/min API limit
    # Audnexus (hosted API) answered with x-ratelimit-limit: 300 per 60 s;
    # its README states 100/min for a self-hosted instance. 1 req/s stays
    # under both.
    "api.audnex.us": 1.0,
    "api2.isbndb.com": 3.0,  # was isbndb's own 3s post-request sleep
    "www.librarything.com": 1.0,
    "www.googleapis.com": 0.25,  # Google Books quota is per-day; light pacing only
    "images-na.ssl-images-amazon.com": 0.5,  # image CDN; politeness only
    "m.media-amazon.com": 0.5,  # Audible cover CDN (audible-cli cover hints); politeness only
    "api.igdb.com": 0.25,  # IGDB publishes 4 req/s
    # BGG publishes no number; its XML API terms ask clients not to hammer it
    # and community clients settle on one request every few seconds.
    "boardgamegeek.com": 2.0,
    "api.gameupc.com": 1.0,  # community-run service; publishes no limit
    "cf.geekdo-images.com": 0.5,  # BGG image CDN (box art); politeness only
    "api.themoviedb.org": 0.1,  # no hard per-second cap
    # MusicBrainz asks ordinary clients to stay at or below one request per
    # second. Give the limiter a little margin instead of sitting exactly on
    # the boundary; musicbrainz.py also sends an identifying User-Agent.
    "musicbrainz.org": 1.05,
    # Cover Art Archive is separate from MusicBrainz. Artwork requests are
    # not latency critical, so pace them conservatively too.
    "coverartarchive.org": 1.0,
    "api.discogs.com": 1.0,  # 60/min for authenticated requests
    "api.crossref.org": 1.0,  # conservative Shelf pacing, not a provider quota
    # EXPLORER (the keyless trial tier this client uses) allows 6 lookups per
    # minute and 100 per day; faster than the burst rate is declined with 429
    # (https://www.upcitemdb.com/wp/docs/main/development/api-rate-limits/).
    # 1.0 permitted 60/min — ten times the ceiling — so a run of scans bought
    # 429s that read to the user as "not found". Do not lower below 10.0
    # without moving off the trial tier.
    "api.upcitemdb.com": 10.0,
}

# The keyless trial endpoint `services/upcitemdb.py` calls. Overridable so a
# test harness can point the app at a local stub; read at call time so the
# override is honoured by a process that set it before import and by a test
# that sets it after. Pacing is keyed on the URL's *host* (outbound.py), so an
# override to 127.0.0.1 is unpaced by design — never add the stub host to
# HOST_RATE_LIMITS above. Not a production setting: leave it unset.
UPC_LOOKUP_URL_DEFAULT = "https://api.upcitemdb.com/prod/trial/lookup"


def upc_lookup_url() -> str:
    """The UPC Item DB lookup endpoint: `SHELF_UPC_LOOKUP_URL`, else the trial URL."""
    return os.environ.get("SHELF_UPC_LOOKUP_URL") or UPC_LOOKUP_URL_DEFAULT


# The Hardcover GraphQL endpoint `services/hardcover.py` posts to. Overridable
# so a test harness can point the app at a local stub; read at call time, so a
# test can set it after import. Pacing is keyed on the URL's host, so an
# override to 127.0.0.1 is unpaced by design: never add the stub host to
# HOST_RATE_LIMITS. Not a production setting: leave it unset.
HARDCOVER_API_URL_DEFAULT = "https://api.hardcover.app/v1/graphql"


def hardcover_api_url() -> str:
    """The Hardcover GraphQL endpoint: `SHELF_HARDCOVER_URL`, else the real one."""
    return os.environ.get("SHELF_HARDCOVER_URL") or HARDCOVER_API_URL_DEFAULT


# MusicBrainz web service and Cover Art Archive roots `services/musicbrainz.py`
# calls. Overridable so a test harness can point the app at a local stub; read
# at call time (never cached at import) so a process that set the variable
# before import and a test that sets it after both see it. Pacing is keyed on
# the URL's host, so an override to 127.0.0.1 is unpaced by design: never add
# the stub host to HOST_RATE_LIMITS. Not a production setting: leave unset.
MUSICBRAINZ_URL_DEFAULT = "https://musicbrainz.org/ws/2"
COVERART_URL_DEFAULT = "https://coverartarchive.org"


def musicbrainz_url() -> str:
    """The MusicBrainz API root: `SHELF_MUSICBRAINZ_URL`, else the public one."""
    return os.environ.get("SHELF_MUSICBRAINZ_URL") or MUSICBRAINZ_URL_DEFAULT


TMDB_URL_DEFAULT = "https://api.themoviedb.org/3"


def tmdb_url() -> str:
    """The TMDb API root: `SHELF_TMDB_URL`, else the public one.

    For the test suite only (E2E points it at the local stub); leave it unset
    in production. Read at call time, so a test can set it after import.
    """
    return os.environ.get("SHELF_TMDB_URL") or TMDB_URL_DEFAULT


UPDATE_CHECK_URL_DEFAULT = "https://api.github.com/repos/dgahagan/shelf/releases?per_page=100"


def update_check_url() -> str:
    """Where the update check asks: `SHELF_UPDATE_CHECK_URL`, else GitHub.

    For the test suite only (E2E points it at the local stub); leave it unset
    in production. Read at call time, so a test can set it after import.
    """
    return os.environ.get("SHELF_UPDATE_CHECK_URL") or UPDATE_CHECK_URL_DEFAULT


def coverart_url() -> str:
    """The Cover Art Archive root: `SHELF_COVERART_URL`, else the public one."""
    return os.environ.get("SHELF_COVERART_URL") or COVERART_URL_DEFAULT


ISSN_PORTAL_URL_DEFAULT = "https://portal.issn.org/resource/ISSN/{issn}"


def issn_portal_url() -> str:
    """The ISSN Portal resource template (`{issn}` placeholder): `SHELF_ISSN_PORTAL_URL`, else the portal.

    For the test suite only: the E2E server points it at a local stub.
    """
    return os.environ.get("SHELF_ISSN_PORTAL_URL") or ISSN_PORTAL_URL_DEFAULT


CROSSREF_JOURNAL_URL_DEFAULT = "https://api.crossref.org/journals/{issn}"


def crossref_journal_url() -> str:
    """Fixed journal endpoint; override only for the isolated local test stub."""
    return os.environ.get("SHELF_CROSSREF_JOURNAL_URL") or CROSSREF_JOURNAL_URL_DEFAULT


AUDNEXUS_URL_DEFAULT = "https://api.audnex.us"


def audnexus_url() -> str:
    """The Audnexus API base URL: `SHELF_AUDNEXUS_URL`, else the hosted API.

    For the test suite only: the E2E server points it at a local stub.
    """
    return os.environ.get("SHELF_AUDNEXUS_URL") or AUDNEXUS_URL_DEFAULT


# HTTP client defaults
HTTP_TIMEOUT = 15  # seconds for external API calls
DEFAULT_PAGE_SIZE = 60
MAX_PAGE_SIZE = 200
MAX_PAGE = 1_000_000
# Trash's Restore selected: at most this many items per request — twice the
# largest real Cleanup batch seen (458 rows). Read as app.config.… at call time.
TRASH_BULK_RESTORE_MAX = 1000
# Browse's bulk Visibility: at most this many ids per request. Each id is one
# bound SQL variable, and SQLite refuses a statement past 32,766 (diff review DR1).
BULK_VISIBILITY_MAX = 10_000

# Auth
SECRET_KEY = os.environ.get("SECRET_KEY", "")  # auto-generated into DATA_DIR/signing.key if empty
JWT_ALGORITHM = "HS256"
SESSION_DAYS_DEFAULT = 7
SESSION_DAYS_MAX = 365


def session_days(raw: str | None) -> int:
    """Parse SHELF_SESSION_DAYS. Unset or empty (compose passes "") is the default, silently."""
    if raw is None or not raw.strip():
        return SESSION_DAYS_DEFAULT
    try:
        days = int(raw)
    except ValueError:
        days = 0
    if not 1 <= days <= SESSION_DAYS_MAX:
        logger.warning(
            "SHELF_SESSION_DAYS=%r is not an integer from 1 to %d; using %d",
            raw, SESSION_DAYS_MAX, SESSION_DAYS_DEFAULT,
        )
        return SESSION_DAYS_DEFAULT
    return days


JWT_EXPIRY_SECONDS = session_days(os.environ.get("SHELF_SESSION_DAYS")) * 24 * 3600

# URL sub-path (#165). Shelf behind a proxy that strips a prefix — Home
# Assistant ingress, a shared nginx host — still has to *emit* that prefix in
# every URL it renders. The value is configuration, never request data, and it
# is refused rather than repaired: it is interpolated into HTML attributes,
# Alpine expressions, JS strings and response headers, and this alphabet holds
# no character that can break out of any of them.
_BASE_PATH_ALLOWED = re.compile(r"[A-Za-z0-9._~/-]*")


def base_path(raw: str | None) -> str:
    """Normalise SHELF_BASE_PATH to "" or "/seg/seg"; raise ValueError on a bad value."""
    value = (raw or "").strip(" \t\r\n\f\v")
    if not _BASE_PATH_ALLOWED.fullmatch(value):
        raise ValueError(
            f"SHELF_BASE_PATH={raw!r} is not a URL path: use only letters, digits "
            "and . _ ~ - / (for example /shelf or /api/hassio_ingress/<token>)"
        )
    value = value.rstrip("/")
    if not value:
        return ""
    if not value.startswith("/"):
        value = "/" + value
    segments = value[1:].split("/")
    if any(seg in ("", ".", "..") for seg in segments):
        raise ValueError(
            f"SHELF_BASE_PATH={raw!r} has an empty, '.' or '..' segment"
        )
    return value


BASE_PATH = base_path(os.environ.get("SHELF_BASE_PATH"))

# API secret env var overrides (take priority over DB settings when set)
# Map: settings key -> env var name
SECRET_ENV_VARS = {
    "abs_url": "ABS_URL",
    "abs_public_url": "ABS_PUBLIC_URL",
    "abs_token": "ABS_TOKEN",
    "hardcover_token": "HARDCOVER_TOKEN",
    "google_books_api_key": "GOOGLE_BOOKS_API_KEY",
    "librarything_token": "LIBRARYTHING_TOKEN",
    "isbndb_api_key": "ISBNDB_API_KEY",
    "tmdb_api_key": "TMDB_API_KEY",
    "igdb_client_id": "IGDB_CLIENT_ID",
    "igdb_client_secret": "IGDB_CLIENT_SECRET",
    "bgg_api_token": "BGG_API_TOKEN",
    "gameupc_api_key": "GAMEUPC_API_KEY",
}


def get_client_ip(request) -> str:
    """Return the client IP for rate limiting and auth logs: the socket peer.

    No header is read here, because every header is client-controlled. Behind a
    trusted reverse proxy the peer is already the real client: the app's
    outermost stage (app/proxy_trust.py) runs uvicorn's ProxyHeadersMiddleware
    for peers listed in SHELF_TRUST_PROXY, walking X-Forwarded-For from the
    right and skipping trusted hops. The original socket peer is kept in
    scope["shelf.socket_peer"].
    """
    return request.client.host if request.client else "unknown"


def _env_value(key: str) -> str:
    """The setting's environment variable, "" when it has none or only white
    space. A file or a shell easily leaves a line break after a key, and no
    HTTP header can hold one (`services/sendable.py`)."""
    env_name = SECRET_ENV_VARS.get(key)
    return os.environ.get(env_name, "").strip() if env_name else ""


def get_setting_value(key: str, db_value: str | None = None) -> str:
    """Get a setting value with env var override. Env var takes priority."""
    return _env_value(key) or db_value or ""


def is_env_override(key: str) -> bool:
    """Check if a setting is being overridden by an env var."""
    return bool(_env_value(key))
