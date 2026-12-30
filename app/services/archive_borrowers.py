"""Portable library archive — which borrower an imported name lands on. Reads
only: `archive_plan` (the preview) and `archive_apply` (the import) both ask
here, so they agree on every name.
"""
from app.services import archive_reader


def borrower_names(name: str):
    """The names an imported borrower may resolve to, in order: `name`, then
    `name (2)`, `name (3)`, … (borrow requests, decision 6's suffix rule)."""
    yield name
    n = 2
    while True:
        yield f"{name} ({n})"
        n += 1


def borrower_key(name: str) -> str:
    """An imported borrower name as one archive name: stripped, ASCII letters
    folded, everything else as written — SQLite `NOCASE`, never `casefold()`
    (codex-B1, gemini-F3)."""
    return name.strip().translate(archive_reader._ASCII_FOLD)


def borrower_rows(db) -> list[dict]:
    """This household's borrowers as `resolve_borrower` reads them: id, name
    and account link, in id order."""
    return [dict(r) for r in db.execute(
        "SELECT id, name, user_id FROM borrowers_live ORDER BY id"
    )]


def resolve_borrower(name: str, rows: list[dict], taken) -> tuple[int | None, str | None]:
    """Where an imported borrower name lands: `(row id, None)` for an existing
    row, or `(None, candidate)` for a new row named `candidate`.

    **The one resolver** apply (`archive_apply._get_or_create_borrower`) and
    the preview (`plan_archive`'s borrower branch) both call, so they agree on
    every name (codex-B1). `name` is stripped. `rows` are the household's
    borrowers (`borrower_rows`, plus any row this run has made or, in the
    preview, would make), and `taken` the row ids other archive names already
    resolved to. Each candidate of `borrower_names` is compared as SQLite
    `NOCASE` compares it (ASCII letters folded only), and:

    - a row linked to no account, not taken, is matched (lowest id first);
    - a candidate any other row holds is skipped: an account-linked row (an
      import never lands a loan on a linked borrower, codex-R1), or a row
      another archive name took;
    - a candidate no row holds is created.
    """
    for candidate in borrower_names(name):
        folded = candidate.translate(archive_reader._ASCII_FOLD)
        held = [r for r in rows
                if (r["name"] or "").translate(archive_reader._ASCII_FOLD) == folded]
        free = [r["id"] for r in held if r["user_id"] is None and r["id"] not in taken]
        if free:
            return free[0], None
        if not held:
            return None, candidate
    raise AssertionError("unreachable")  # borrower_names never ends
