"""Structural pins for the archive modules (app/services/archive_*.py)."""
import ast
from pathlib import Path

READER = Path(__file__).resolve().parent.parent / "app" / "services" / "archive_reader.py"

# The reader is the trust boundary for an untrusted file, and the checks added
# there later must be testable with no DB fixture. It must not reach a database
# or any module that writes to one. An allowlist, not a blocklist: a new app
# import (a sibling archive module, a relative import) fails until it is
# judged and added here.
_ALLOWED_APP_IMPORTS = {
    "app",  # `from app import i18n` records the package itself
    "app.i18n",
    "app.services",  # `from app.services import archive_format`
    "app.services.archive_format",
    # Which values can be stored, and their refusals. Pinned below.
    "app.services.archive_values",
    # The reasons and the parsers of a copy's departure. Imports only app.i18n;
    # `app.services.copy_departures`, which writes, stays off this list.
    "app.services.copy_departure_values",
    "app.services.copy_departure_values.DepartureRefused",
    "app.services.copy_departure_values.NOTE_MAX",
    "app.services.copy_departure_values.parse_date",
    "app.services.copy_departure_values.parse_note",
    "app.services.copy_departure_values.parse_reason",
    "app.services.covers",  # size limits and the image sniff only
    "app.services.covers.MAX_COVER_SIZE",
    "app.services.covers.MIN_COVER_SIZE",
    "app.services.covers._looks_like_image",
    "app.row_ids",  # the SQLite INTEGER bound only; imports typing and fastapi.Path
    "app.row_ids.fits_sqlite_int",
}
_FORBIDDEN_STDLIB = {"sqlite3"}


def _tree():
    return ast.parse(READER.read_text())


def _imported_modules(tree) -> set[str]:
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                # A relative import is resolved against app/services/, so it
                # cannot slip past the allowlist under a dotted name.
                pkg = ["app", "services"][: max(0, 3 - node.level)]
                base = ".".join(pkg + ([base] if base else []))
            found.add(base)
            # `from app import database` names the module through the alias.
            found.update(f"{base}.{alias.name}" for alias in node.names)
    return found


def test_the_reader_imports_nothing_that_reaches_a_database():
    found = _imported_modules(_tree())
    hit = {m for m in found if m.split(".")[0] == "app" and m not in _ALLOWED_APP_IMPORTS}
    hit |= {m for m in found if m.split(".")[0] in _FORBIDDEN_STDLIB}
    assert not hit, (
        f"archive_reader.py imports {sorted(hit)}. The reader is the trust "
        "boundary for an untrusted file, and part 2 adds checks there with no "
        "DB fixture, so it must not be able to reach a database."
    )


def test_the_departure_values_import_nothing_from_the_app_but_i18n():
    """The reader's own list stops at the module it names; this one is
    trusted because it reaches nothing further."""
    path = READER.with_name("copy_departure_values.py")
    found = _imported_modules(ast.parse(path.read_text()))
    assert {m for m in found if m.split(".")[0] in {"app", *_FORBIDDEN_STDLIB}} == {
        "app", "app.i18n", "app.i18n.N_"}


def test_the_value_check_imports_only_what_the_reader_may():
    found = _imported_modules(ast.parse(READER.with_name("archive_values.py").read_text()))
    assert {m for m in found if m.split(".")[0] in {"app", *_FORBIDDEN_STDLIB}} == {
        "app", "app.i18n", "app.row_ids", "app.row_ids.fits_sqlite_int",
        "app.services", "app.services.archive_format", "app.services.series_number"}
    found = _imported_modules(ast.parse(READER.with_name("series_number.py").read_text()))
    assert not {m for m in found if m.split(".")[0] in {"app", *_FORBIDDEN_STDLIB}}


def test_no_reader_function_takes_a_db():
    bad = []
    for node in ast.walk(_tree()):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = node.args
            names = [a.arg for a in args.posonlyargs + args.args + args.kwonlyargs]
            names += [a.arg for a in (args.vararg, args.kwarg) if a]
            if "db" in names:
                bad.append(node.name)
    assert not bad, (
        f"archive_reader.py functions take a `db`: {bad}. The reader is the "
        "trust boundary for an untrusted file, and part 2 adds checks there "
        "with no DB fixture, so no reader function may take a database."
    )
