"""Portable library archive — export/import between Shelf instances.

A facade: it re-exports the names importers read, and holds no logic. The code
lives in seven sibling modules, each depending only on the ones before it:

- `archive_format` — the format contract (manifest, library.json, covers).
- `archive_reader` — validates and opens an untrusted archive file.
- `archive_export` — builds an archive from this instance's database.
- `archive_match` — which local row an import record is (the dedupe and trash lookups).
- `archive_pairs` — which item each record is when only its title can say.
- `archive_plan` — classifies what an import would do, with no writes.
- `archive_apply` — writes a staged plan into this instance's database.
- `archive_history` — the history merges apply runs after its item loop.
- `archive_borrowed` — the same for what the library borrowed.

The dependency direction is format <- reader <- match <- plan <- history <- apply, and
format <- export. No module imports this facade. The reader takes no `db`:
it is the trust boundary for a hostile file, so its checks must run, and be
testable, with no database at all (`tests/test_archive_modules.py`).

Outside that chain, `archive_tmp` is a helper that imports only `app.config`:
it creates each request's own temp zip and sweeps stray ones. `archive_borrowers`
says which borrower an imported name lands on, for the preview and the import.
"""
from app.services.archive_apply import (
    SELECTION_DEFAULTS,
    apply_plan,
    import_tmp_path,
    merge_archive,
    normalize_selection,
)
from app.services.archive_export import archive_tmp_path, build_archive
from app.services.archive_format import (
    FORMAT_NAME,
    FORMAT_VERSION,
    ArchiveError,
    _ITEM_COLUMNS,
)
from app.services.archive_plan import plan_archive
from app.services.archive_reader import MAX_IMPORT_UPLOAD_SIZE, library_label, read_archive
from app.services.covers import MAX_COVER_SIZE

__all__ = [
    "ArchiveError",
    "FORMAT_NAME",
    "FORMAT_VERSION",
    "MAX_COVER_SIZE",
    "MAX_IMPORT_UPLOAD_SIZE",
    "SELECTION_DEFAULTS",
    "_ITEM_COLUMNS",
    "apply_plan",
    "archive_tmp_path",
    "build_archive",
    "library_label",
    "import_tmp_path",
    "merge_archive",
    "normalize_selection",
    "plan_archive",
    "read_archive",
]
