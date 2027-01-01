"""Size guards for the modules split in Lever 5.

`app/routers/items.py` reached 2,481 lines and 30 routes — 38% of all router
code. It was flagged for splitting in `CODE_REVIEW_2026-03-28.md` and again in
`MULTI_USER_HOUSEHOLDS.md`, and it *grew* +135 lines between the two reviews.
`app/templates/settings.html` reached 1,517 lines with 15 `x-data` blocks,
5.3× the next-largest template, and was repeatedly described in plan docs as
"the largest template with the thinnest E2E coverage."

Nothing stopped either from growing, so these caps do. They are deliberately
loose — headroom for ordinary work, tight enough that a module drifting back
toward god-object size fails here and prompts a split instead of a review
comment nobody acts on.
"""

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

# path -> (cap, what to do when it trips)
LIMITS = {
    "app/routers/items.py": (1600, "split by feature area, as items_covers/csv/catalog were"),
    "app/routers/item_copies.py": (400, "split the edit panel's routes out"),
    "app/routers/copy_departures.py": (300, "the rules belong in app/services/copy_departures.py"),
    "app/routers/items_scan_modes.py": (400, "one module per mode, if it comes to that"),
    "app/routers/scan_inventory.py": (300, "one arm per module — plan 2 rewrites this one"),
    "app/routers/items_common.py": (900, "move domain logic to app/services/"),
    "app/routers/items_book_scan.py": (200, "it files one book; a lookup belongs in items.py"),
    "app/routers/items_game_scan.py": (200, "it files one game; the IGDB lookup belongs in items_common.py"),
    "app/routers/items_covers.py": (600, "split the cover search and selection out"),
    "app/routers/cover_review.py": (400, "split the queue's actions from its page"),
    "app/routers/cover_review_actions.py": (300, "one verb per module if it grows again"),
    "app/routers/items_csv.py": (400, "move the row-mapping logic to app/services/csv_import.py"),
    "app/services/csv_import.py": (750, "split the row function from its lookups"),
    "app/services/csv_pairs.py": (300, "the rule belongs in title_pairs, the check in import_pairs"),
    "app/services/archive_pairs.py": (250, "the rule belongs in title_pairs, the check in import_pairs"),
    "app/routers/items_catalog.py": (900, "split per provider (games / books / dvds)"),
    "app/services/title_pairs.py": (450, "the rule only — reading the library and the second-run check belong in import_pairs"),
    "app/services/import_pairs.py": (350, "one title is title_pairs; what a row writes belongs to its importer"),
    "app/services/archive.py": (100, "a facade only — re-exports; code belongs in an archive_* module"),
    "app/services/archive_format.py": (150, "format constants only — validation belongs in archive_reader"),
    "app/services/archive_reader.py": (700, "split the structural validators (_validated_*) from the zip container (ArchiveReader); keep both free of the database"),
    "app/services/archive_export.py": (400, "split the _fetch_* table readers out of build_archive's module"),
    "app/services/archive_match.py": (300, "matching only — field rules belong to the value's own module"),
    "app/services/archive_plan.py": (900, "split the name and location notes out of plan_archive"),
    "app/services/archive_apply.py": (1250, "split the per-verdict functions (_apply_restore/_apply_update/_apply_create) or the post-loop merges into their own module"),
    "app/services/archive_history.py": (150, "split the valuation pass from the per-item history merges"),
    "app/templates/settings.html": (100, "it is a tab shell — new markup belongs in a fragment"),
    "app/templates/fragments/settings/integrations.html": (1000, "split per integration"),
    "app/templates/fragments/settings/data.html": (700, "split per panel"),
    "app/templates/fragments/settings/library.html": (500, "split per panel"),
    "app/templates/fragments/settings/users.html": (400, "split per panel"),
}


@pytest.mark.parametrize("rel_path,cap,advice", [(p, c, a) for p, (c, a) in LIMITS.items()])
def test_module_stays_under_its_cap(rel_path, cap, advice):
    path = REPO_ROOT / rel_path
    assert path.exists(), f"{rel_path} is missing — update LIMITS if it moved."
    lines = len(path.read_text().splitlines())
    assert lines <= cap, (
        f"{rel_path} is {lines} lines, over its {cap}-line cap. "
        f"This is the god-object guard: {advice}. Raise the cap only with a "
        "reason — it was set after a split that took items.py from 2,481 "
        "lines to 1,237 and settings.html from 1,517 to 31."
    )


# One route from each split module. If its module is not included, the path
# is simply absent from the app and every route beside it 404s too.
_ROUTE_PER_MODULE = {
    "items": "/api/search",
    "items_browse": "/api/browse/random",
    "items_covers": "/api/items/{item_id}/cover-status",
    "items_csv": "/api/export/csv",
    "items_catalog": "/api/games/search",
    "item_copies": "/api/items/{item_id}/copies",
    "copy_departures": "/api/items/{item_id}/departure",
    "scan_copy": "/api/items/{item_id}/scan-copy",
    "items_music_scan": "/api/music/scan-add",
}


def test_every_item_router_is_registered():
    """A split module nobody includes serves no routes, and a green suite
    would not notice — every route in it simply 404s.

    Asserted against the *built app*, not against main.py's source text. The
    earlier version grepped for `app.include_router(items_covers.router)`,
    which a commented-out line still contains — so the check passed while all
    six cover routes were gone. Verified by mutation.
    """
    from app.main import app

    registered = {route.path for route in app.routes}
    missing = {
        module: path
        for module, path in _ROUTE_PER_MODULE.items()
        if path not in registered
    }
    assert not missing, (
        "These item routers are not registered in app/main.py, so every route "
        f"they define returns 404: {missing}"
    )


def test_settings_shell_only_includes_tabs():
    """settings.html is a tab bar plus includes; panel markup goes in the
    fragment for its tab."""
    src = (REPO_ROOT / "app" / "templates" / "settings.html").read_text()
    for tab in ("library", "integrations", "data", "users", "features"):
        assert f'fragments/settings/{tab}.html' in src, f"{tab} tab is not included"
