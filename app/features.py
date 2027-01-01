"""Feature registry and per-feature on/off flags.

A feature is an optional part of Shelf an admin can turn off: its nav tab, its
routes, its scan modes and its background job. Core surfaces (scan, Browse,
items, locations, tags, Trash, settings, auth, backup, logs) are never
registered and cannot be turned off.

**Flags gate surfaces and schedulers, never schema and never data.** Every
table exists whatever the flags say; disabling hides and refuses, enabling
re-reveals everything, including rows written while the feature was off.

Each flag is one `settings` row, `feature.<key>`. Only the exact value "0"
disables a feature: an absent row (every upgraded install) or any other value
means enabled, so an upgrade changes nothing until an admin turns something
off. Flags are rows only; no env var overrides them. A new install writes
one row per registered feature explicitly, from the profile chosen at setup;
an upgraded install has none, and reads as Everything.

`nav.py` imports this module, never the reverse at module level.
"""

import logging

from app import i18n
from app.i18n import N_
from dataclasses import dataclass, field
from typing import Callable

logger = logging.getLogger(__name__)


# A route is (METHOD, path) exactly as `app.routes` spells the path.
Route = tuple[str, str]


@dataclass(frozen=True)
class Feature:
    label: str
    description: str
    # The smallest profile that turns this feature on: "standard" or
    # "everything". Minimal turns nothing on, so no feature names it.
    profile: str
    # NAV_TABS keys this feature owns; a disabled feature hides them.
    nav_tabs: tuple[str, ...] = ()
    # Scan modes (dispatched inside core /api/scan) that refuse while off.
    scan_modes: tuple[str, ...] = ()
    # The background job that skips its pass while off.
    job: str | None = None
    # Impact probes run before turning the feature off: each returns
    # (count, phrase) and a nonzero count asks the admin to confirm.
    probes: tuple[Callable, ...] = ()
    # One marked sentence that opens the warning whatever the probes count.
    always_warn: str = ""
    # Where the disabled page's Enable button lands. From the registry, never
    # from the request (an open redirect on an admin POST otherwise).
    entry_path: str = "/settings"
    # Dotted router modules the feature owns. Every route in them is gated by
    # this feature unless listed in `ungated` or `inline` (the registry lint
    # in tests/test_features.py holds this). Dotted, never basenames (G88).
    modules: tuple[str, ...] = ()
    # Script filenames and Alpine.data names only this feature uses on pages
    # that stay on. The rendered HTML never contains the URLs its JS fetches,
    # so the render census (tests/test_feature_sweep.py) reads this instead.
    client: tuple[str, ...] = ()
    # Gated routes that live in core modules (pages.py) or in another
    # feature's module (the /api/v1 routes).
    routes: tuple[Route, ...] = ()
    # Routes in `modules` that stay reachable while off, and why.
    ungated: dict[Route, str] = field(default_factory=dict)
    # Routes in `modules` gated in their body rather than by a dependency.
    inline: dict[Route, str] = field(default_factory=dict)
    # Whether an integration feature has what it needs to do anything.
    # None for features that need no setup.
    configured: Callable[[], bool] | None = None
    # What it takes before the feature does anything: "" (nothing: it works
    # now), "free", "server" (a server the household already runs) or "paid".
    needs: str = ""
    # One marked sentence saying what is needed. Set with `needs`.
    needs_text: str = ""
    # (Settings tab, element id) of the field that sets it up; the Features
    # card's "Set it up" button opens it. Set with `needs`.
    setup_field: tuple[str, str] | None = None


_CONFIG = "configuration: an admin can set an integration up before turning it on"
_AUDIT_STRIP = "the Scan-page audit strip works with Collector tools off — Inventory mode is core"


# --- Impact probes: what stops happening, for people other than the admin ---
#
# Each opens its own connection, so call them outside any open write
# transaction (G112). They read the live views only (G105).


def _probe_share_links() -> tuple[int, str]:
    from app.database import get_db
    with get_db() as db:
        # An expired link is already dead, so it is not counted: only links
        # that would still serve stop working when Sharing is turned off.
        n = db.execute(
            "SELECT COUNT(*) FROM share_links "
            "WHERE expires_at IS NULL OR expires_at > datetime('now')"
        ).fetchone()[0]
    return n, i18n.ngettext(
        "%(count)s active share link stops working for the people you sent them to.",
        "%(count)s active share links stop working for the people you sent them to.", n) % {"count": n}


def _probe_open_loans() -> tuple[int, str]:
    from app.database import get_db
    with get_db() as db:
        loans, borrowers = db.execute(
            "SELECT COUNT(*), COUNT(DISTINCT c.borrower_id) FROM checkouts_live c "
            "JOIN items_live i ON c.item_id = i.id WHERE c.checked_in IS NULL"
        ).fetchone()
    return loans, i18n.ngettext(
        "%(loans)s to %(borrowers)s stays recorded.",
        "%(loans)s to %(borrowers)s stay recorded.", loans) % {
        "loans": i18n.ngettext("%(count)s open loan", "%(count)s open loans", loans) % {"count": loans},
        "borrowers": i18n.ngettext("%(count)s borrower", "%(count)s borrowers", borrowers) % {"count": borrowers}}


# --- Whether an integration feature has what it needs ------------------------
#
# Read through get_setting (env overrides count, secrets decrypted — G15).


def _settings_present(*keys: str) -> bool:
    from app.database import get_db, get_setting
    with get_db() as db:
        return all((get_setting(db, k) or "").strip() for k in keys)


def _hardcover_configured() -> bool:
    return _settings_present("hardcover_token")


def _price_alerts_configured() -> bool:
    return _settings_present("isbndb_api_key")


def _buy_links_configured() -> bool:
    # Either affiliate id or the Open Library box counts, so this is `any`, not
    # `_settings_present`'s `all`. The box counts only at "1", as `configured()` reads it.
    from app.database import get_db, get_setting
    with get_db() as db:
        if (get_setting(db, "buy_links_open_library") or "").strip() == "1":
            return True
        return any((get_setting(db, k) or "").strip()
                   for k in ("buy_links_bookshop_id", "buy_links_amazon_tag"))


def _abs_configured() -> bool:
    return _settings_present("abs_url", "abs_token")


def _komga_configured() -> bool:
    from app.services import komga_sync
    config = komga_sync.configuration()
    return bool(config["url"]) and config["api_key_saved"]


def _kavita_configured() -> bool:
    return _settings_present("kavita_url", "kavita_api_key")


def _romm_configured() -> bool:
    from app.services import romm_sync
    config = romm_sync.configuration()
    return bool(config["url"]) and config["token_saved"]


def _intake_configured() -> bool:
    from app import nav
    return nav._is_configured("vision", nav._nav_settings())


FEATURES: dict[str, Feature] = {
    "lending": Feature(
        label=N_("Lending"),
        description=N_("Lend items to borrowers, note what you borrowed, and get reminders."),
        profile="standard",
        scan_modes=("lend", "return"),
        job="loan_reminders",
        probes=(_probe_open_loans,),
        # The probe counts this library's loans, but the reminders stop in every
        # library. The other libraries' numbers are not for this page.
        always_warn=N_("Turning off Lending pauses overdue reminders in every library."),
        modules=("app.routers.checkouts", "app.routers.borrow_requests", "app.routers.borrowings"),
        routes=(("GET", "/api/v1/loans"), ("GET", "/api/v1/borrowers"),
                ("POST", "/api/v1/items/{item_id}/lend"), ("POST", "/api/v1/items/{item_id}/return")),
        nav_tabs=("borrow_requests",),
    ),
    "series": Feature(
        label=N_("Series"),
        description=N_("Track series, find gaps and mark series complete."),
        profile="standard",
        nav_tabs=("series",),
        entry_path="/series",
        modules=("app.routers.series", "app.routers.series_tags"),
        routes=(("GET", "/api/v1/series"),),
    ),
    "stats": Feature(
        label=N_("Statistics"),
        description=N_("Charts and counts about your collection."),
        profile="standard",
        nav_tabs=("stats",),
        entry_path="/stats",
        modules=("app.routers.reading_goals",),
        routes=(("GET", "/stats"), ("GET", "/stats/wrapup")),
    ),
    # Starts off where Statistics is off (migration 122, G135).
    "journal": Feature(
        label=N_("Reading journal"),
        description=N_("Dated progress, notes and quotes for what you are reading, private to you."),
        profile="standard",
        nav_tabs=("journal",),
        entry_path="/journal",
        modules=("app.routers.journal",),
        client=("journalUpdate",),
    ),
    "store": Feature(
        label=N_("Store Mode"),
        description=N_("An offline page for checking what you own while out shopping."),
        profile="standard",
        nav_tabs=("store",),
        entry_path="/store",
        modules=("app.routers.store",),
        ungated={
            ("GET", "/sw.js"): "an installed worker must fetch its own script",
        },
    ),
    "share": Feature(
        label=N_("Sharing"),
        description=N_("Public read-only links to your collection."),
        profile="everything",
        probes=(_probe_share_links,),
        modules=("app.routers.share",),
        inline={
            ("GET", "/share/{token}"): "anonymous: answers exactly like an unknown token",
            ("GET", "/share/{token}/cover/{item_id}"): "anonymous: answers exactly like an unknown token",
        },
    ),
    # On for every upgraded install (no row reads on, G135) and inert until
    # an owner ticks a viewer's box, so no data migration starts it off.
    "gifts": Feature(
        label=N_("Gift ideas"),
        description=N_("Let chosen viewers see your wishlist as gift ideas and claim items, without you ever seeing who claimed what."),
        profile="standard",
        nav_tabs=("gifts",),
        modules=("app.routers.gifts",),
        routes=(("POST", "/api/library/members/{user_id}/wishlist"),),
    ),
    "valuation": Feature(
        label=N_("Valuation"),
        description=N_("Price lookups and the insurance valuation report."),
        profile="everything",
        modules=("app.routers.valuation",),
        ungated={
            ("POST", "/api/valuate/test-key"): _CONFIG,
            ("POST", "/api/tmdb/test-key"): "TMDb is core DVD scanning",
        },
        needs="paid",
        needs_text=N_("Needs an ISBNdb key, which is a paid service."),
        setup_field=("integrations", "isbndb_api_key"),
    ),
    "price_alerts": Feature(
        label=N_("Price alerts"),
        description=N_("Watch wishlist list prices nightly and send a drop digest."),
        profile="everything",
        job="price_alerts",
        entry_path="/settings",
        configured=_price_alerts_configured,
        needs="paid",
        needs_text=N_("Needs an ISBNdb key, which is a paid service."),
        setup_field=("integrations", "isbndb_api_key"),
    ),
    "buy_links": Feature(
        label=N_("Buy links"),
        description=N_("Open Library, Bookshop.org and Amazon links on wishlisted books and missing series volumes. Bookshop.org and Amazon carry your own affiliate tags; Open Library supports the Internet Archive."),
        profile="everything",
        entry_path="/settings",
        configured=_buy_links_configured,
        needs="free",
        needs_text=N_("Choose which shops to link to. There is nothing to pay."),
        setup_field=("library", "buy_links_bookshop_id"),
    ),
    "music": Feature(
        label=N_("Music"),
        description=N_("Music releases with Discogs details."),
        profile="standard",
        nav_tabs=("music",),
        entry_path="/music",
        modules=("app.routers.music",),
        routes=(("GET", "/api/items/{item_id}/cover-thumbnail"),),
    ),
    "periodicals": Feature(
        label=N_("Periodicals"),
        description=N_("Magazines and other periodicals, grouped by publication."),
        profile="standard",
        nav_tabs=("periodicals",),
        entry_path="/periodicals",
        modules=("app.routers.periodicals",),
        ungated={
            ("GET", "/api/periodicals/assist/search"): "core Scan's 977 flow",
            ("GET", "/api/periodicals/assist/select"): "core Scan's 977 flow",
            ("POST", "/api/periodicals/confirm"): "core Scan's 977 flow",
        },
    ),
    "shelf_fill": Feature(
        label=N_("Shelf Fill"),
        description=N_("Place items on shelves and see how full each location is."),
        profile="standard",
        nav_tabs=("shelf-fill",),
        entry_path="/shelf-fill",
        modules=("app.routers.shelf_fill", "app.routers.fill_sessions"),
    ),
    "intake": Feature(
        label=N_("Photo Intake"),
        description=N_("Add many books at once from a photo of a shelf."),
        profile="everything",
        nav_tabs=("intake",),
        entry_path="/intake",
        modules=("app.routers.intake",),
        routes=(("GET", "/intake"),),
        configured=_intake_configured,
        needs="paid",
        needs_text=N_("Needs a vision service. Most charge for use; Ollama is free on your own machine."),
        setup_field=("integrations", "vision_provider"),
    ),
    "hardcover": Feature(
        label=N_("Hardcover"),
        description=N_("Discover, reading-status sync and transfers with Hardcover."),
        profile="everything",
        nav_tabs=("discover",),
        job="hardcover_sync",
        entry_path="/discover",
        modules=("app.routers.hardcover",),
        routes=(
            ("GET", "/discover"),
            # The release radar spends the token, so its routes need Hardcover on too.
            ("POST", "/api/series/{name:path}/watch"),
            ("POST", "/api/series/watch-all"),
            ("GET", "/upcoming"),
            ("GET", "/api/v1/upcoming"),
            ("POST", "/api/upcoming/{release_id}/dismiss"),
            # The Account page's Test calls Hardcover; saving a token stays open.
            ("POST", "/api/account/hardcover-test"),
        ),
        configured=_hardcover_configured,
        client=("hardcoverPush", "seriesBackfillPanel"),
        ungated={
            ("POST", "/api/hardcover/test"): _CONFIG,
            ("POST", "/api/hardcover/schedule"): _CONFIG,
        },
        needs="free",
        needs_text=N_("Needs a free Hardcover token."),
        setup_field=("integrations", "hardcover_token"),
    ),
    "abs_sync": Feature(
        label=N_("Audiobookshelf sync"),
        description=N_("Import and link items from Audiobookshelf libraries."),
        profile="everything",
        job="abs_sync",
        modules=("app.routers.sync", "app.routers.account_abs"),
        # The Account page's Test calls Audiobookshelf; saving a key stays open.
        routes=(("POST", "/api/account/audiobookshelf-test"),),
        configured=_abs_configured,
        ungated={
            ("POST", "/api/sync/audiobookshelf/test"): _CONFIG,
            ("GET", "/api/sync/audiobookshelf/libraries"): _CONFIG,
            ("POST", "/api/sync/audiobookshelf/libraries"): _CONFIG,
            ("POST", "/api/sync/audiobookshelf/schedule"): _CONFIG,
        },
        needs="server",
        needs_text=N_("Needs your own Audiobookshelf server and its API key."),
        setup_field=("integrations", "abs_url"),
    ),
    "komga": Feature(
        label=N_("Komga"),
        description=N_("Link comics and manga to a Komga server."),
        profile="everything",
        modules=("app.routers.komga",),
        configured=_komga_configured,
        client=("komga-item.js",),
        ungated={
            ("GET", "/api/komga/status"): _CONFIG,
            ("POST", "/api/komga/settings"): _CONFIG,
            ("POST", "/api/komga/test"): _CONFIG,
            ("GET", "/api/komga/libraries"): _CONFIG,
            ("POST", "/api/komga/libraries"): _CONFIG,
        },
        needs="server",
        needs_text=N_("Needs your own Komga server and its API key."),
        setup_field=("integrations", "komga-url"),
    ),
    "kavita": Feature(
        label=N_("Kavita"),
        description=N_("Add the ebooks of a Kavita server, and open them there."),
        profile="everything",
        job="kavita_sync",
        modules=("app.routers.kavita",),
        configured=_kavita_configured,
        ungated={
            ("GET", "/api/kavita/status"): _CONFIG,
            ("POST", "/api/kavita/settings"): _CONFIG,
            ("POST", "/api/kavita/test"): _CONFIG,
            ("GET", "/api/kavita/libraries"): _CONFIG,
            ("POST", "/api/kavita/libraries"): _CONFIG,
            ("POST", "/api/kavita/schedule"): _CONFIG,
        },
        needs="server",
        needs_text=N_("Needs your own Kavita server and an auth key."),
        setup_field=("integrations", "kavita-url"),
    ),
    "romm": Feature(
        label=N_("RomM"),
        description=N_("Link video games to a RomM server."),
        profile="everything",
        modules=("app.routers.romm",),
        configured=_romm_configured,
        client=("romm-item.js",),
        ungated={
            ("GET", "/api/romm/status"): _CONFIG,
            ("POST", "/api/romm/settings"): _CONFIG,
            ("POST", "/api/romm/test"): _CONFIG,
            ("GET", "/api/romm/platforms"): _CONFIG,
            ("POST", "/api/romm/platforms"): _CONFIG,
        },
        needs="server",
        needs_text=N_("Needs your own RomM server and its API token."),
        setup_field=("integrations", "romm-url"),
    ),
    # Starts off on every upgrade, by a migration of its own (G135).
    "trip": Feature(
        label=N_("Trip list"),
        description=N_("Suggests unread books for a trip and keeps one packing list for the library."),
        profile="everything",
        nav_tabs=("trip",),
        entry_path="/trip",
        modules=("app.routers.trip",),
    ),
    # Starts off where Valuation is off (migration 135, G135).
    "digitization": Feature(
        label=N_("Digitization"),
        description=N_("Record which discs and tapes you have copied to a server, and list what is left."),
        profile="everything",
        modules=("app.routers.digitization",),
        client=("bulkDigitization",),
    ),
    "collector": Feature(
        label=N_("Collector tools"),
        description=N_("Copy barcode labels, shelf audits and the duplicate finder."),
        profile="everything",
        nav_tabs=("labels", "audits", "duplicates"),
        entry_path="/labels",
        modules=("app.routers.labels", "app.routers.audits", "app.routers.duplicates"),
        ungated={
            ("POST", "/api/audits"): _AUDIT_STRIP,
            ("GET", "/api/audits/summary"): _AUDIT_STRIP,
            ("POST", "/api/audits/{audit_id}/finish"): _AUDIT_STRIP,
        },
    ),
    "release_radar": Feature(
        label=N_("Release radar"),
        description=N_("Watch series for newly announced volumes and send a daily digest."),
        profile="everything",
        job="release_radar",
        entry_path="/upcoming",
        modules=("app.routers.upcoming",),
        routes=(
            ("POST", "/api/series/{name:path}/watch"),
            ("POST", "/api/series/watch-all"),
            ("GET", "/api/v1/upcoming"),
        ),
        configured=_hardcover_configured,
        needs="free",
        needs_text=N_("Needs a free Hardcover token."),
        setup_field=("integrations", "hardcover_token"),
    ),
    "api": Feature(
        label=N_("API tokens"),
        description=N_("API tokens for apps, dashboards and scripts, and the /api/v1 endpoints they use."),
        profile="everything",
        modules=("app.routers.api_v1", "app.routers.api_v1_write", "app.routers.api_tokens"),
        client=("apiTokensPanel", "adminTokensPanel"),
    ),
}

# Presets over the registry's `profile` field, smallest first. name -> (label,
# one-line description). Custom is not a member: it is what "no profile's set
# matches the enabled set" means (see current_profile).
PROFILES: dict[str, tuple[str, str]] = {
    "minimal": (N_("Minimal"), N_("Scan, catalogue and browse. Nothing optional.")),
    "standard": (N_("Standard"), N_("The everyday extras for a home library.")),
    "everything": (
        N_("Everything"),
        N_("Every feature, including sharing, valuation, photo intake and the integrations."),
    ),
}

# NAV_TABS keys that belong to no feature and are always available.
CORE_NAV_TABS = frozenset({"browse", "scan", "trash", "settings", "logs"})


def setting_key(key: str) -> str:
    return f"feature.{key}"


_cached_flags: dict[str, bool] | None = None

#: Bumped by every invalidation. A refill stores its snapshot only if no
#: invalidation happened while it was reading (the trash.py pattern).
_generation = 0


def invalidate_cache() -> None:
    """Drop the cached flags so the next read re-reads them."""
    global _cached_flags, _generation
    _cached_flags = None
    _generation += 1


def _flags() -> dict[str, bool]:
    global _cached_flags
    if _cached_flags is not None:
        return _cached_flags
    from app.database import get_db, get_setting
    generation = _generation
    try:
        with get_db() as db:
            flags = {k: get_setting(db, setting_key(k)) != "0" for k in FEATURES}
    except Exception:
        # Mirrors nav._nav_settings: an unreadable DB must not take the page
        # down. Everything reads as enabled for this call, and nothing is
        # cached, so the next call tries again.
        logger.warning("Could not read feature flags; treating all as enabled", exc_info=True)
        return {k: True for k in FEATURES}
    if generation == _generation:
        _cached_flags = flags
    return flags


def feature_enabled(key: str) -> bool:
    """Whether a registered feature is on. An unknown key raises KeyError."""
    if key not in FEATURES:
        raise KeyError(key)
    return _flags()[key]


def disabled_scan_modes() -> str:
    """The scan_modes of every disabled feature, in registry order,
    space-joined. Reads through _flags() rather than a cache of its own
    (G13: the existing cache is already reset by tests/conftest.py)."""
    flags = _flags()
    modes = [mode for key, f in FEATURES.items() if not flags[key] for mode in f.scan_modes]
    return " ".join(modes)


def _invalidate_all() -> None:
    from app import nav
    invalidate_cache()
    nav.invalidate_cache()


def set_feature_enabled(db, key: str, enabled: bool) -> None:
    """Turn a feature on or off. The one write path for flags.

    Drops the flag and nav caches now, and again once `db`'s transaction
    commits: another connection may refill them from the pre-commit state in
    between (the race `database._Connection` documents).
    """
    from app.database import after_commit, set_setting
    if key not in FEATURES:
        raise KeyError(key)
    set_setting(db, setting_key(key), "1" if enabled else "0")
    _invalidate_all()
    after_commit(db, _invalidate_all)


def profile_keys(name: str) -> frozenset[str]:
    """Keys whose `profile` ranks at or below `name` in PROFILES order.

    KeyError on an unknown name. `profile_keys("minimal")` is empty by
    construction: no feature names "minimal" as its profile.
    """
    order = list(PROFILES)
    if name not in PROFILES:
        raise KeyError(name)
    rank = order.index(name)
    return frozenset(key for key, f in FEATURES.items() if order.index(f.profile) <= rank)


def apply_profile(db, name: str) -> None:
    """Set every registered feature's flag to match profile `name`.

    Validates `name` first, so an unknown name writes nothing. Runs on the
    caller's connection — no `get_db()` of its own (G112) — and writes
    through `set_feature_enabled`, which already handles cache invalidation
    before and after commit (G124); this adds none of its own. No log line:
    it runs inside the caller's transaction (G3).
    """
    if name not in PROFILES:
        raise KeyError(name)
    keys = profile_keys(name)
    for key in FEATURES:
        set_feature_enabled(db, key, key in keys)


def current_profile() -> str | None:
    """The profile whose set of enabled features equals the actual enabled
    set, else None ("Custom"). On a fresh DB with no feature.* rows, every
    flag reads enabled, so this returns "everything"."""
    enabled = {k for k, on in _flags().items() if on}
    for name in PROFILES:
        if enabled == profile_keys(name):
            return name
    return None


def profile_choices() -> list[dict]:
    """One dict per profile, smallest first, for both doors to render from.

    Pure registry — no DB. `adds` is the labels (not keys) of the features
    this profile turns on that the previous one does not, in registry order.
    """
    choices = []
    previous: frozenset[str] = frozenset()
    for name, (label, description) in PROFILES.items():
        keys = profile_keys(name)
        added = keys - previous
        adds = [i18n.gettext(f.label) for key, f in FEATURES.items() if key in added]
        choices.append({"name": name, "label": i18n.gettext(label), "description": i18n.gettext(description), "adds": adds})
        previous = keys
    return choices


def confirm_message(key: str) -> str:
    """The warning shown before turning `key` off, or "" when nothing is lost
    for anyone but the admin (no `always_warn`, and every probe reads zero)."""
    return _confirm_text(_probe_phrases(key), i18n.gettext("Turn it off anyway?"))


def _probe_phrases(key: str) -> list[str]:
    """`key`'s `always_warn` sentence, then the phrases of its probes that count
    something, in probe order. Each probe opens its own connection (G112)."""
    f = FEATURES[key]
    always = [i18n.gettext(f.always_warn)] if f.always_warn else []
    return always + [phrase for count, phrase in (probe() for probe in f.probes) if count]


def _confirm_text(phrases: list[str], question: str) -> str:
    return " ".join(phrases + [question]) if phrases else ""


def feature_rows() -> list[dict]:
    """One row per feature for Settings → Features. Runs every probe, so
    call it outside any open write transaction (G112).

    `phrases` carries the probe results for an enabled row, so
    `profile_rows` can build its warnings from this one probe pass."""
    flags = _flags()
    rows = []
    for key, f in FEATURES.items():
        phrases = _probe_phrases(key) if flags[key] else []
        rows.append({
            "key": key,
            "label": f.label,
            "description": f.description,
            "enabled": flags[key],
            "configured": f.configured() if f.configured else None,
            "needs": f.needs,
            "needs_text": f.needs_text,
            "setup_field": f.setup_field,
            "confirm": _confirm_text(phrases, i18n.gettext("Turn it off anyway?")),
            "phrases": phrases,
        })
    return rows


def profile_rows(rows: list[dict]) -> list[dict]:
    """The Profiles row's buttons, built from `feature_rows()`'s output.

    Pure: no probe and no DB read, so the marker, the warnings and the
    per-feature list below them all come from one render's snapshot.
    `confirm` names what every feature this profile would turn off stops
    for other people; turning features on never asks. `turns_on` and
    `turns_off` are the labels applying it would change from the current
    flags — `adds` is relative to the next-smaller profile, which reads
    wrong on an install that already has more on.
    """
    enabled = {r["key"] for r in rows if r["enabled"]}
    out = []
    for choice in profile_choices():
        keys = profile_keys(choice["name"])
        phrases = [p for r in rows if r["enabled"] and r["key"] not in keys for p in r["phrases"]]
        out.append({
            **choice,
            "current": enabled == keys,
            "turns_on": [i18n.gettext(label) for label in (r["label"] for r in rows if not r["enabled"] and r["key"] in keys)],
            "turns_off": [i18n.gettext(label) for label in (r["label"] for r in rows if r["enabled"] and r["key"] not in keys)],
            "confirm": _confirm_text(phrases, i18n.gettext("Apply %(profile)s anyway?") % {"profile": choice["label"]}),
        })
    return out


def disabled_message(key: str) -> str:
    return i18n.gettext("%(feature)s is turned off on this Shelf.") % {"feature": i18n.gettext(FEATURES[key].label)}


def disabled_page(request, key: str):
    """The full page a disabled feature's HTML route answers with (200)."""
    f = FEATURES[key]
    user = getattr(request.state, "user", None) or {}
    return request.app.state.templates.TemplateResponse(request, "feature_disabled.html", {
        "feature": {"key": key, "label": f.label, "description": f.description},
        # Its button posts to an instance route (Households 2a).
        "is_admin": bool(user.get("is_server_admin")),
    })


def _refusal(request, key: str):
    """The response for a request that reached a disabled feature's route.

    Branch order matters. An EventSource hides a 403's body from the page, so
    a stream gets its refusal as an SSE error frame, which every stream
    consumer already renders. A native form post or link lands on the
    disabled page rather than on raw JSON. htmx and fetch() send
    Sec-Fetch-Mode `cors`, so they fall through to the toast or the JSON.
    """
    from fastapi.responses import JSONResponse, Response
    from app.routers import items_common

    message = disabled_message(key)
    headers = request.headers
    if "text/event-stream" in headers.get("accept", ""):
        import json
        frame = f"data: {json.dumps({'type': 'error', 'message': message})}\n\n"
        return Response(frame, status_code=200, media_type="text/event-stream")
    if headers.get("sec-fetch-mode") == "navigate":
        return disabled_page(request, key)
    if headers.get("HX-Request"):
        resp = Response(status_code=403)
        # HX-Trigger, not -After-Swap: htmx fires it before its no-swap-on-4xx rule.
        resp.headers["HX-Trigger"] = items_common._toast_header(message, "error")
        return resp
    if request.url.path.startswith("/api/"):
        return JSONResponse(
            {"error": "feature_disabled", "feature": key, "ok": False, "message": message},
            status_code=403,
        )
    return disabled_page(request, key)


def require_feature(key: str):
    """A route dependency refusing the request while `key` is turned off.

    Declare it after the route's `require_role`: the role answer comes first,
    so the disabled page never tells a user what a route they may not use is
    for. The registry lint checks the order and finds gates by `feature_key`.
    """
    if key not in FEATURES:
        raise KeyError(key)
    from fastapi import Request

    async def _dependency(request: Request):
        if feature_enabled(key):
            return
        from app.auth import _ResponseException
        raise _ResponseException(_refusal(request, key))

    _dependency.feature_key = key
    return _dependency
