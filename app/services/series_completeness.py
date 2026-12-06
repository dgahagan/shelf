"""Series completeness: match Hardcover's listing of a series to the library.

This module is pure — no database and no network. The caller reads the local
rows and fetches (or loads) Hardcover's list; this module only compares them.
The check route (`/api/series/check`) and the series page both classify
through it, so they cannot disagree about which volume is owned, wishlisted or
missing.
"""
from dataclasses import asdict

from app.services import buy_links

_TYPOGRAPHIC = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def title_key(title: str) -> str:
    """A title as the completeness check compares it: case-folded, trimmed,
    and with typographic quotes folded to straight ones, so `Ender’s Game`
    from one provider meets `Ender's Game` from Hardcover."""
    return (title or "").translate(_TYPOGRAPHIC).casefold().strip()


def position(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def classify(books, local) -> list[str]:
    """One status per Hardcover book: `owned`, `wishlist` or `missing`.

    `books` is Hardcover's list (each with `hardcover_book_id`, `title` and
    `series_position`). `local` is any sequence of mappings with `id`,
    `title`, `owned`, `wishlisted`, `hardcover_book_id` and `series_position`.
    Neither is modified.
    """
    by_hc_id = {r["hardcover_book_id"]: r for r in local if r["hardcover_book_id"]}
    by_title = {title_key(r["title"]): r for r in local}
    # Position fallback: a volume catalogued from another provider (ISBN scan,
    # CSV import, a different-language edition) has no hardcover_book_id and a
    # title that may differ from Hardcover's, so neither key above finds it and
    # an owned volume reads as missing (#166). The position it was shelved at
    # is still a series fact.
    by_pos: dict[float, list] = {}
    for r in local:
        pos = position(r["series_position"])
        if pos is not None:
            by_pos.setdefault(pos, []).append(r)

    # Pass 1: id and title matches. They run over every book before any
    # position fallback, so a row a later book matches by id or title is
    # already claimed when the fallback looks for a candidate — one local
    # book cannot fill two positions, whatever order Hardcover lists them in.
    matches = [by_hc_id.get(b["hardcover_book_id"]) or by_title.get(title_key(b["title"])) for b in books]
    claimed = {m["id"] for m in matches if m}

    # Pass 2: the position fallback. An owned row wins a shared position over
    # an unowned one, and that rule holds for a position an id/title match
    # filled with a row you do not own, wishlisted or not: an owned omnibus
    # shelved at #1 still answers "owned" for book 1 beside a single edition
    # you only wishlisted.
    for i, b in enumerate(books):
        if matches[i] is not None and matches[i]["owned"]:
            continue
        pos = position(b["series_position"])
        free = [r for r in by_pos.get(pos, ()) if r["id"] not in claimed] if pos is not None else []
        candidate = next((r for r in free if r["owned"]), None)
        if candidate is None and matches[i] is None:
            candidate = free[0] if free else None
        if candidate is not None:
            matches[i] = candidate
            claimed.add(candidate["id"])

    statuses = []
    for match in matches:
        if match:
            status = "owned" if match["owned"] else "wishlist" if match["wishlisted"] else "missing"
        else:
            status = "missing"
        statuses.append(status)
    return statuses


def build_result(name, books, local, cfg) -> dict:
    """The `/api/series/check` response for `books` against `local`.

    Every row is a new dict (`{**b, ...}`), so `books` is left exactly as the
    caller passed it — the check route stores that raw list after calling this.
    `cfg` is the buy-links configuration, or None when buy links are off.
    """
    out = []
    for b, status in zip(books, classify(books, local)):
        row = {**b, "status": status, "series_name": name}
        if status == "missing":
            row["buy_links"] = [
                asdict(l) for l in buy_links.for_book(
                    cfg, title=b["title"], authors=b.get("authors") or "", isbn13=None)
            ] if cfg else []
        out.append(row)

    missing = sum(1 for b in out if b["status"] == "missing")
    wishlisted = sum(1 for b in out if b["status"] == "wishlist")

    # The CSP build refuses arrow functions, so the template cannot ask
    # "does any row carry a Bookshop link"; the server answers it here.
    links = [l for b in out for l in b.get("buy_links", ())]
    disclosure = {"bookshop": any(l["store"] == "bookshop" for l in links)} if links else None

    return {"ok": True, "series": name, "total": len(out), "missing": missing,
            "wishlisted": wishlisted,
            "books": out, "buy_links_disclosure": disclosure}
