"""Series completeness: match Hardcover's listing of a series to the library.

This module is pure — no database and no network. The caller reads the local
rows and fetches (or loads) Hardcover's list; this module only compares them.
The check route (`/api/series/check`) and the series page both classify
through it, so they cannot disagree about which volume is owned, wishlisted or
missing. `parse_stored_books` is the one definition of a well-formed stored
list: the series page, the /series cards, Watch all and the item page read
through it (#273).
"""
import json
import math
from dataclasses import asdict

from app.services import buy_links, series_number, title_fractions

_TYPOGRAPHIC = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def title_key(title: str) -> str:
    """A title as the completeness check compares it: case-folded, trimmed,
    with typographic quotes folded to straight ones and each fraction written
    one way, so `Ender’s Game` from one provider meets `Ender's Game` from
    Hardcover, and `Ranma ½` meets `Ranma 1/2`."""
    return title_fractions.one_way(title or "").translate(_TYPOGRAPHIC).casefold().strip()


def position(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def classify(books, local) -> list[str]:
    """One status per Hardcover book: `owned`, `wishlist` or `missing`.

    `books` is Hardcover's list (each with `hardcover_book_id`, `title` and
    `series_position`). `local` is any sequence of mappings with `id`,
    `title`, `owned`, `wishlisted`, `hardcover_book_id`, `series_position` and
    `series_label`, which lists the volumes of an omnibus.
    Neither is modified. Callers pass book rows only: Hardcover lists books,
    so a game row is never a correct match (#271).
    """
    by_hc_id = {r["hardcover_book_id"]: r for r in local if r["hardcover_book_id"]}
    by_title = {title_key(r["title"]): r for r in local}
    # Position fallback: a volume catalogued from another provider (ISBN scan,
    # CSV import, a different-language edition) has no hardcover_book_id and a
    # title that may differ from Hardcover's, so neither key above finds it and
    # an owned volume reads as missing (#166). The position it was shelved at
    # is still a series fact.
    by_pos: dict[float, list] = {}
    held = {r["id"]: series_number.volumes(r["series_position"], r["series_label"]) for r in local}
    for r in local:
        for pos in held[r["id"]]:
            by_pos.setdefault(pos, []).append(r)

    # Pass 1: id and title matches. They run over every book before any
    # position fallback, so a row a later book matches by id or title is
    # already claimed when the fallback looks for a candidate — one local
    # book cannot fill two positions, whatever order Hardcover lists them in.
    # An omnibus fills each of its volumes once, so claims are (row, volume): a
    # match takes the volume it stands at, or the only one the row has.
    matches = [by_hc_id.get(b["hardcover_book_id"]) or by_title.get(title_key(b["title"])) for b in books]
    claimed = {
        (m["id"], pos)
        for b, m in zip(books, matches) if m
        for pos in held[m["id"]]
        if len(held[m["id"]]) == 1 or pos == position(b["series_position"])
    }

    # Pass 2: the position fallback. An owned row wins a shared position over
    # an unowned one, and that rule holds for a position an id/title match
    # filled with a row you do not own, wishlisted or not: an owned omnibus
    # shelved at #1 still answers "owned" for book 1 beside a single edition
    # you only wishlisted.
    for i, b in enumerate(books):
        if matches[i] is not None and matches[i]["owned"]:
            continue
        pos = position(b["series_position"])
        free = [r for r in by_pos.get(pos, ()) if (r["id"], pos) not in claimed] if pos is not None else []
        candidate = next((r for r in free if r["owned"]), None)
        if candidate is None and matches[i] is None:
            candidate = free[0] if free else None
        if candidate is not None:
            matches[i] = candidate
            claimed.add((candidate["id"], pos))

    statuses = []
    for match in matches:
        if match:
            status = "owned" if match["owned"] else "wishlist" if match["wishlisted"] else "missing"
        else:
            status = "missing"
        statuses.append(status)
    return statuses


def is_cut(books) -> bool:
    """Whether Hardcover may list more than this list holds: the check asks for
    a limited number of entries, and then nobody can say that you have them all."""
    return any(b.get("list_cut") is True for b in books or ())


def build_result(name, books, local, cfg, held=None) -> dict:
    """The `/api/series/check` response for `books` against `local`.

    Every row is a new dict (`{**b, ...}`), so `books` is left exactly as the
    caller passed it — the check route stores that raw list after calling this.
    `cfg` is the buy-links configuration, or None when buy links are off.
    `held` maps a Hardcover id to the item that holds it under any series name.
    A missing row with one carries it as `held_item_id`: adding it would add
    nothing, so the page links to the item. It still counts as missing here.
    `cut` says that Hardcover may list more than the check asks for.
    """
    out = []
    for b, status in zip(books, classify(books, local)):
        row = {**b, "status": status, "series_name": name}
        if status == "missing":
            row["buy_links"] = [
                asdict(l) for l in buy_links.for_book(
                    cfg, title=b["title"], authors=b.get("authors") or "", isbn13=None)
            ] if cfg else []
            if held and b["hardcover_book_id"] in held:
                row["held_item_id"] = held[b["hardcover_book_id"]]
        out.append(row)

    missing = sum(1 for b in out if b["status"] == "missing")
    wishlisted = sum(1 for b in out if b["status"] == "wishlist")

    # The CSP build refuses arrow functions, so the template cannot ask
    # "does any row carry a Bookshop link"; the server answers it here. `tagged`
    # is any link built from the owner's own tag; `openlibrary` carries none.
    links = [l for b in out for l in b.get("buy_links", ())]
    disclosure = {
        "bookshop": any(l["store"] == "bookshop" for l in links),
        "tagged": any(l["store"] in ("bookshop", "amazon") for l in links),
        "openlibrary": any(l["store"] == "openlibrary" for l in links),
    } if links else None

    return {"ok": True, "series": name, "total": len(out), "missing": missing,
            "wishlisted": wishlisted, "cut": is_cut(books),
            "books": out, "buy_links_disclosure": disclosure}


def parse_stored_books(raw) -> list | None:
    """The stored Hardcover list, or None when it is not the shape a check
    writes (a hand-edited database or an older build): the page then reads as
    never checked, and the next check overwrites the value instead of a 500."""
    try:
        books = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
        return None
    if not isinstance(books, list):
        return None
    for b in books:
        if not isinstance(b, dict) or "hardcover_book_id" not in b:
            return None
        try:
            hash(b["hardcover_book_id"])
        except TypeError:
            return None
        if not isinstance(b.get("title"), str) or "series_position" not in b:
            return None
        # build_result reads `b.get("authors") or ""`, and Hardcover sends
        # None for a book with no credited author, so None is a valid value.
        if b.get("authors") is not None and not isinstance(b["authors"], str):
            return None
        # classify reads `float(series_position)`; an oversized int raises
        # OverflowError and a NaN/inf would sort wrongly, so only None or a
        # finite, float-safe number passes.
        if b["series_position"] is not None:
            try:
                if not math.isfinite(float(b["series_position"])):
                    return None
            except (TypeError, ValueError, OverflowError):
                return None
        # The check never stores `buy_links` (build_result adds them at read
        # time), so a stored key is foreign. The card iterates it as a list of
        # {store, ...} dicts; anything else is rejected, not stripped, like
        # every other wrong shape here.
        if "buy_links" in b and not (
                isinstance(b["buy_links"], list)
                and all(isinstance(l, dict) and isinstance(l.get("store"), str)
                        for l in b["buy_links"])):
            return None
    return books
