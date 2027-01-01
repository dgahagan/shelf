"""Persistence helpers for publication-level periodicals and concrete issues.

A publication is the continuing title (for example *Private Eye*). A Shelf
``items`` row is one concrete issue. Keeping those identities separate lets
Shelf browse a publication as a run without pretending the whole run is one
catalogue item.

This validation slice owns its schema locally so no upstream migration number
is consumed before the maintainer has agreed the final shape.
"""

from __future__ import annotations

import re
from functools import lru_cache

from app import household, i18n
from app.services import lists, word_search


def normalise_issn(value: str | None) -> str | None:
    raw = re.sub(r"[^0-9X]", "", (value or "").upper())
    if len(raw) != 8:
        return None
    return f"{raw[:4]}-{raw[4:]}"


def find_publication(db, *, title: str, issn: str | None = None) -> int | None:
    """Return the publication an upsert with these values would update, if any.

    ISSN is the publication's identity. A title match is used only when the
    incoming ISSN is blank, or to let an existing ISSN-less row adopt one; a
    stored ISSN is never replaced by a different one. A blank ISSN takes the
    row without one first, when two publications have the title.
    """
    title = (title or "").strip()
    issn = normalise_issn(issn)
    row = None
    if issn:
        row = db.execute(
            "SELECT id FROM periodical_publications_live WHERE issn = ? COLLATE NOCASE",
            (issn,),
        ).fetchone()
    if row is None:
        row = db.execute(
            "SELECT id FROM periodical_publications_live WHERE title = ? COLLATE NOCASE "
            "AND (? IS NULL OR issn IS NULL) ORDER BY issn IS NOT NULL, id LIMIT 1",
            (title, issn),
        ).fetchone()
    return row["id"] if row else None


def upsert_publication(
    db,
    *,
    title: str,
    issn: str | None = None,
    publisher: str | None = None,
    language: str | None = None,
    fill_only: bool = False,
) -> int:
    """Create or update one continuing publication identity (see `find_publication`).

    `fill_only` writes only what the stored publication lacks. It is for values
    a person typed: "nature" must not rename *Nature* for every issue of it.
    """
    title = (title or "").strip()
    if not title:
        raise ValueError(i18n.gettext("Periodical title is required"))
    issn = normalise_issn(issn)

    publication_id = find_publication(db, title=title, issn=issn)
    if publication_id is not None and fill_only:
        db.execute(
            "UPDATE periodical_publications SET issn = COALESCE(issn, ?), "
            "publisher = COALESCE(NULLIF(publisher, ''), ?), "
            "language = COALESCE(NULLIF(language, ''), ?), "
            "updated_at = datetime('now') WHERE id = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (issn, publisher or None, language or None, publication_id),
        )
        return publication_id
    if publication_id is not None:
        db.execute(
            "UPDATE periodical_publications SET "
            "title = ?, issn = COALESCE(?, issn), "
            "publisher = COALESCE(?, publisher), language = COALESCE(?, language), "
            "updated_at = datetime('now') WHERE id = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (title, issn, publisher or None, language or None, publication_id),
        )
        return publication_id

    return db.execute(
        "INSERT INTO periodical_publications (title, issn, publisher, language, household_id) "
        "VALUES (?, ?, ?, ?, ?)",
        (title, issn, publisher or None, language or None, household.scope_id(db)),
    ).lastrowid


def link_issue(
    db,
    *,
    item_id: int,
    publication_id: int,
    volume: str | None = None,
    issue_number: str | None = None,
    issue_date: str | None = None,
    barcode_ean: str | None = None,
    barcode_supplement: str | None = None,
    cover_date_label: str | None = None,
) -> None:
    """Attach concrete issue identity to an existing Shelf item."""
    if not db.execute("SELECT 1 FROM items_live WHERE id = ?", (item_id,)).fetchone():
        raise ValueError(i18n.gettext("Item not found"))
    if not db.execute(
        "SELECT 1 FROM periodical_publications_live WHERE id = ?", (publication_id,)
    ).fetchone():
        raise ValueError(i18n.gettext("Publication not found"))

    db.execute(
        "INSERT INTO periodical_issues "
        "(item_id, publication_id, volume, issue_number, issue_date, barcode_ean, "
        "barcode_supplement, cover_date_label, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now')) "
        "ON CONFLICT(item_id) DO UPDATE SET "
        "publication_id = excluded.publication_id, volume = excluded.volume, "
        "issue_number = excluded.issue_number, issue_date = excluded.issue_date, "
        "barcode_ean = excluded.barcode_ean, "
        "barcode_supplement = excluded.barcode_supplement, "
        "cover_date_label = excluded.cover_date_label, updated_at = datetime('now')",
        (
            item_id,
            publication_id,
            (volume or "").strip() or None,
            (issue_number or "").strip() or None,
            (issue_date or "").strip() or None,
            (barcode_ean or "").strip() or None,
            (barcode_supplement or "").strip() or None,
            (cover_date_label or "").strip() or None,
        ),
    )


_YEAR = re.compile(r"(?<!\d)(?:1[5-9]|20)\d\d(?!\d)")

_ONLY_YEARS = re.compile(r"\d{4}(?:\s*[/\u2013-]\s*\d{2,4})?")

_TWO_YEARS = re.compile(r"(?<!\d)((?:1[5-9]|20)\d\d)[/\u2013-](\d\d)(?!\d)")


def _key(value) -> str:
    """A volume, number or label as it is compared: no case, no leading zeros."""
    text = " ".join(str(value or "").split()).casefold()
    return text.lstrip("0") or "0" if text.isdigit() else text


_ROMAN = re.compile(r"(?=[ivxlcdm])m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})")

# The words that are printed before a volume or a number, in the languages of the
# app. Only before a figure: "Issue Zero" is a name.
_BEFORE_FIGURE = r"\s*[.:]?\s*(?=\d)|(?:\.\s*|\s+)(?=[IVXLCDM]+$)"
_PART_WORD = {
    "volume": re.compile(rf"^(?:volume|vol|band|bd|jahrgang|jg|jaargang|tome|tom)(?:{_BEFORE_FIGURE})", re.I),
    "issue_number": re.compile(
        rf"^(?:number|nummer|num[eé]ro|numer|no|nr|n[°º]|№|#|issue|heft)(?:{_BEFORE_FIGURE})", re.I),
}


def without_word(field: str, value) -> str:
    """A volume or number without the word for it: "Vol. 2" is 2, "No. 1" is 1."""
    text = " ".join(str(value or "").split())
    return _PART_WORD[field].sub("", text) if field in _PART_WORD else text


def _part(issue: dict, field: str) -> str:
    """One part of an issue as it is compared. A volume "III" is 3, but "C" is a letter."""
    return _compared(field, issue.get(field))


@lru_cache(maxsize=20_000)
def _compared(field: str, value) -> str:
    text = _key(without_word(field, value))
    if field != "volume" or text in ("c", "d", "m") or not _ROMAN.fullmatch(text):
        return text
    figures = [dict(i=1, v=5, x=10, l=50, c=100, d=500, m=1000)[c] for c in text]
    return str(sum(-n if n < max(figures[at:]) else n for at, n in enumerate(figures)))


def comparable_volume(issue: dict) -> str:
    return _part(issue, "volume")


@lru_cache(maxsize=20_000)
def years(issue_date: str | None, cover_date_label: str | None) -> frozenset[str]:
    """The years an issue's date and cover label name. "2023/24" names two."""
    text = f"{issue_date or ''} {cover_date_label or ''}"
    return frozenset(_YEAR.findall(text)) | {
        first[:2] + second for first, second in _TWO_YEARS.findall(cover_date_label or "")}


def contradicts(entry: dict, stored: dict) -> bool:
    """Whether two issues of one publication cannot be the same one: both give a
    volume, a number or a full date and it differs, or their years do. A part
    that only one of them gives says nothing."""
    if any(_part(entry, f) and _part(stored, f) and _part(entry, f) != _part(stored, f)
           for f in ("volume", "issue_number", "issue_date")):
        return True
    ours, theirs = (years(i.get("issue_date"), i.get("cover_date_label")) for i in (entry, stored))
    return bool(ours and theirs and not ours & theirs)


#: The `items.source` of an issue that a scan added.
SCANNED = "issn"

#: `_same_issue` for one entry made twice, with nothing precise in it.
_TWICE = 3


def _same_issue(entry: dict, stored: dict, *, scanned: bool = False) -> int | None:
    """How surely `stored` is the issue `entry` names: 0 is the best, None is no match."""
    def same(field):
        return bool(_part(entry, field)) and _part(entry, field) == _part(stored, field)

    if contradicts(entry, stored):
        return None
    if same("volume") and same("issue_number"):
        return 0
    if _part(entry, "theme") and _part(stored, "theme") and not same("theme"):
        return None
    if same("issue_date"):
        return 1
    if same("issue_number") and all(
            years(i.get("issue_date"), i.get("cover_date_label")) for i in (entry, stored)):
        return 2
    # Nothing precise agrees. Two entries that are alike in every part are one
    # entry made twice, but a label must name a year ("Summer Special" comes
    # every summer), and a scan asks before it takes an issue without a barcode.
    parts = [_part(entry, f) for f in ("volume", "issue_number", "issue_date", "cover_date_label")]
    if parts != [_part(stored, f) for f in ("volume", "issue_number", "issue_date", "cover_date_label")]:
        return None
    if not any(parts[:3]) and (scanned or not years(None, entry.get("cover_date_label"))):
        return None
    return None if scanned and not stored.get("barcode_ean") else _TWICE


def find_duplicate_issue(
    db,
    publication_id: int | None,
    *,
    volume: str | None = None,
    issue_number: str | None = None,
    issue_date: str | None = None,
    cover_date_label: str | None = None,
    theme: str | None = None,
    barcode_ean: str | None = None,
    barcode_supplement: str | None = None,
    other_than: int | None = None,
    to_own: bool = False,
) -> int | None:
    """Return an existing item id for a confidently matching concrete issue.

    Prefer a full carrier+supplement barcode when available. Otherwise, within
    the publication, nothing may speak against the match (`contradicts`) and
    something precise must agree, in this order: volume + issue number, issue
    date, issue number + year. A cover label, a volume or a number alone is not
    precise: it matches only the same entry made twice, and never gives an
    issue without a barcode one. The 977 serial variant is intentionally not
    treated as an issue number.

    **A year, a number or a volume that both give and that differs makes two
    issues** (`contradicts`): numbers restart every year, and the match may
    mark a wish as owned. `theme` is the title of a themed issue
    (`items.subtitle`); two themes that differ keep two issues with one date apart.

    **Two full barcodes that differ are two issues**, whatever else agrees.
    The weaker reads therefore skip an issue that has a full barcode when the
    scan has one too. An issue missing either part can still match.

    **Live wins.** `periodical_issues` has no unique index, so a trashed issue
    can shadow a live twin that matches equally well. Every read therefore runs
    **joined to `items_live` first**, across all strategies, and only when all
    miss does the unjoined pass run to find a trashed candidate the caller may
    restore. Without the ordering, a user who deletes one of two
    equally-matching issues and re-scans gets the deleted one back while the
    live one is left alone.

    `to_own` is for an add to the collection: a wish that only looks like the
    same entry is then no match, so that it is not marked as owned.

    `other_than` is an item being edited: it is not its own duplicate, and only
    a live issue counts, because an edit restores nothing.

    The fallback pass does read the physical items table, scoped to this
    household, because it exists to find the trashed row the view hides. It
    carries an entry in `scripts/check_items_live.py`.
    """
    ean = (barcode_ean or "").strip() or None
    supplement = (barcode_supplement or "").strip() or None
    entry = {"volume": volume, "issue_number": issue_number, "issue_date": issue_date,
             "cover_date_label": cover_date_label, "theme": theme}

    for live_only in (True, False):
        if other_than is not None and not live_only:
            break
        # The fallback joins the physical items, scoped: a trashed issue is a
        # candidate to restore only within this household (Households 1a).
        join = (" JOIN items_live i ON i.id = pi.item_id" if live_only else
                " JOIN items i ON i.id = pi.item_id AND i.household_id = (SELECT household_id FROM temp._scope)")
        if ean and supplement:
            row = db.execute(
                f"SELECT pi.item_id FROM periodical_issues pi{join} "
                "WHERE pi.barcode_ean = ? AND pi.barcode_supplement = ? AND pi.item_id IS NOT ? "
                "ORDER BY pi.item_id LIMIT 1",
                (ean, supplement, other_than),
            ).fetchone()
            if row:
                return row["item_id"]

        best = None
        for row in db.execute(
            f"SELECT pi.*, i.subtitle AS theme, i.owned FROM periodical_issues pi{join} "
            "WHERE pi.publication_id = ? AND pi.item_id IS NOT ? ORDER BY pi.item_id",
            (publication_id, other_than),
        ):
            if ean and supplement and row["barcode_ean"] and row["barcode_supplement"]:
                continue  # the barcode read missed, so the two barcodes differ
            rank = _same_issue(entry, dict(row), scanned=bool(ean) and other_than is None)
            if rank == _TWICE and to_own and not row["owned"]:
                continue
            if rank is not None and (best is None or rank < best[0]):
                best = (rank, row["item_id"])
        if best:
            return best[1]
    return None


def _title_words(title: str | None) -> str:
    words = word_search.fold(title).split()
    return " ".join(words[1:] if len(words) > 1 and words[0] in ("the", "a", "an") else words)


def issues_without_barcode(db, *, title: str | None, issn: str | None) -> list[dict]:
    """The live issues a scan of this publication could be of, entered without a barcode.

    They are the publication's own, and those of a publication without an ISSN
    whose title starts like this one ("Nature" and "Nature (London)"): a title
    typed by hand need not be the one the ISSN register has.
    """
    return [row for row in _issues_near(db, title=title, issn=issn) if not row["barcode_ean"]]


def issues_to_ask_about(db, *, title: str | None, issn: str | None, entry: dict,
                        supplement: str | None) -> list[dict]:
    """The issues that the card of a scan asks about, `entry` being what is typed on it.

    Those without a barcode, and scanned ones that `could_be_scanned_again`. Each
    has `asks`: whether it can be this issue, so that the confirm needs an answer.
    Newest first; last come those in Trash (`trashed`), by the narrow rule for both kinds.
    """
    asked = []
    for row in newest_first(_issues_near(db, title=title, issn=issn)):
        if row["barcode_ean"]:
            row["asks"] = could_be_scanned_again(entry, row, supplement)
            if not row["asks"]:
                continue
        else:
            row["asks"] = not contradicts(entry, row)
        asked.append(row)
    return asked + [
        {**row, "asks": True} for row in newest_first(_issues_near(db, title=title, issn=issn, trashed=True))
        if could_be_scanned_again(entry, row, supplement)]


def could_be_scanned_again(entry: dict, stored: dict, supplement: str | None) -> bool:
    """Whether a scan can be of an issue that was scanned before, though no sure match.

    Never when both scans had an add-on: those differ. Nothing may contradict, and
    the volume, the number or the cover label must agree, or every new issue of a
    magazine without a legible add-on would ask.
    """
    if supplement and stored.get("barcode_supplement") or contradicts(entry, stored):
        return False
    return any(_part(entry, f) and _part(entry, f) == _part(stored, f)
               for f in ("volume", "issue_number", "cover_date_label"))


def twin_rank(a: dict, b: dict) -> int | None:
    """How surely two stored issues of one publication are one, entered twice: 0
    is the best, None is no match. For the Duplicates page, where a person decides.

    One barcode with its add-on, what is precise at an add (`_same_issue`), the
    number if nothing contradicts it, or, weakest, a label with more than a year.
    A volume holds many issues, and so does a year, so those say nothing here.

    A weekly has several issues in "May 2023". So a label alone counts only if the
    later of the two was entered by hand, where Shelf does not ask: a scan asks,
    and there is a second issue only because a person said that it is another one.
    """
    def full(issue):
        return (issue["barcode_ean"], issue["barcode_supplement"]) if (
            issue["barcode_ean"] and issue["barcode_supplement"]) else None

    if contradicts(a, b):
        return None
    if full(a) and full(b):
        return 0 if full(a) == full(b) else None
    rank = _same_issue(a, b)
    if rank is not None and rank < _TWICE:
        return rank
    if len({_part(a, "theme"), _part(b, "theme")} - {""}) > 1:
        return None
    number, label = _part(a, "issue_number"), _part(a, "cover_date_label")
    if number and number == _part(b, "issue_number"):
        return _TWICE
    later = max(a, b, key=lambda issue: issue["item_id"])
    if _names_a_time(label) and label == _part(b, "cover_date_label") and later["source"] != SCANNED:
        return _TWICE + 1
    return None


def _names_a_time(label: str) -> bool:
    """Whether a cover label says a year and more: "May 2023", not "2023" or "Summer Special"."""
    return bool(years(None, label)) and not _ONLY_YEARS.fullmatch(label)


def twin_keys(issue: dict) -> tuple[list[tuple], list[tuple]]:
    """Under which keys an issue is filed, and under which it looks for others.

    Two issues with a `twin_rank` always meet under one, whichever is filed
    first. One number comes again every year, so it is filed by volume and year,
    each also under "any"; an issue that lacks one of them looks under "any".
    """
    same = []
    if date := _part(issue, "issue_date"):
        same.append(("date", date))
    if _names_a_time(label := _part(issue, "cover_date_label")):
        same.append(("label", label))
    if issue["barcode_ean"] and issue["barcode_supplement"]:
        same.append(("barcode", issue["barcode_ean"], issue["barcode_supplement"]))
    number, volume = _part(issue, "issue_number"), _part(issue, "volume")
    if not number:
        return same, same
    when = years(issue["issue_date"], issue["cover_date_label"])
    filed = [("number", number, v, y) for v in (volume, None) for y in (*(when or [""]), None)]
    wanted = [("number", number, v, y) for v in ((volume, "") if volume else (None,))
              for y in ((*when, "") if when else (None,))]
    return same + filed, same + wanted


def publication_key(publication_id: int, title: str | None) -> str | int:
    """What the title of one publication is compared by. The ISSN register adds a
    place that a person leaves out: "Nature (London)" is "Nature"."""
    return _title_words(re.sub(r"\s*\([^()]*\)\s*$", "", title or "")) or publication_id


def same_publication(a: dict, b: dict) -> bool:
    """Whether two issues, as `issue_of` gives them, are of one publication. Under
    one title they are, unless both have an ISSN: *Wired* is two magazines."""
    if a["publication_id"] == b["publication_id"]:
        return True
    return not (a["issn"] and b["issn"]) and (
        publication_key(a["publication_id"], a["publication_title"])
        == publication_key(b["publication_id"], b["publication_title"]))


def _issues_near(db, *, title: str | None, issn: str | None, trashed: bool = False) -> list[dict]:
    """Every live issue of the publications that `issues_without_barcode` names, or
    every one in Trash, which only a Yes of the person may restore."""
    known = find_publication(db, title=title or "", issn=issn)
    words = _title_words(title)

    def close(other: str) -> bool:
        other = _title_words(other)
        return bool(words and other) and (f"{words} ".startswith(f"{other} ") or f"{other} ".startswith(f"{words} "))

    wanted = [row["id"] for row in db.execute(
                  "SELECT id, title, issn FROM periodical_publications_live ORDER BY id")
              if row["id"] == known or (not row["issn"] and close(row["title"]))]
    join = ("JOIN items i ON i.id = pi.item_id AND i.household_id = (SELECT household_id FROM temp._scope) "
            "AND i.deleted_at IS NOT NULL" if trashed else "JOIN items_live i ON i.id = pi.item_id")
    return [{**row, "trashed": trashed} for publication_id in wanted for row in db.execute(
        f"SELECT pi.*, i.title, i.source, i.publish_year, i.subtitle AS theme, {lists.WISHLISTED_SQL} AS wished, "
        f"l.name AS location_name FROM periodical_issues pi {join} "
        "LEFT JOIN locations_live l ON l.id = i.location_id "
        "WHERE pi.publication_id = ? "
        "ORDER BY i.title COLLATE NOCASE, i.id",
        (publication_id,))]


def attach_barcode(db, item_id: int, *, issn: str | None, barcode_ean: str,
                   barcode_supplement: str | None) -> bool:
    """Give an issue the barcode it was scanned with; True when it had none or only a part.

    A stored barcode is never replaced. The publication gets the ISSN when it
    has none and no other publication here has it.
    """
    row = db.execute(
        "SELECT pi.publication_id, pi.barcode_ean, pi.barcode_supplement FROM periodical_issues pi "
        "JOIN items_live i ON i.id = pi.item_id WHERE pi.item_id = ?", (item_id,)).fetchone()
    if row is None:
        return False
    if not row["barcode_ean"] and (issn := normalise_issn(issn)) and not db.execute(
            "SELECT 1 FROM periodical_publications_live WHERE issn = ? COLLATE NOCASE", (issn,)).fetchone():
        db.execute(
            "UPDATE periodical_publications SET issn = ?, updated_at = datetime('now') "
            "WHERE id = ? AND issn IS NULL AND household_id = (SELECT household_id FROM temp._scope)",
            (issn, row["publication_id"]))
    if row["barcode_ean"] and (
            row["barcode_ean"] != barcode_ean or row["barcode_supplement"] or not barcode_supplement):
        return False
    db.execute(
        "UPDATE periodical_issues SET barcode_ean = ?, barcode_supplement = ?, "
        "updated_at = datetime('now') WHERE item_id = ?",
        (barcode_ean, barcode_supplement or None, item_id))
    return True


def fill_blanks(db, item_id: int, issue: dict) -> None:
    """Add what a scan's card says about an issue where the stored one says nothing."""
    db.execute(
        "UPDATE periodical_issues SET volume = COALESCE(volume, NULLIF(?, '')), "
        "issue_number = COALESCE(issue_number, NULLIF(?, '')), "
        "issue_date = COALESCE(issue_date, NULLIF(?, '')), "
        "cover_date_label = COALESCE(cover_date_label, NULLIF(?, '')) WHERE item_id = ?",
        (issue["volume"], issue["issue_number"], issue["issue_date"], issue["cover_date_label"], item_id))


def issue_of(db, item_id: int) -> dict | None:
    """The publication, issue and theme of a live item, or None when it has no publication."""
    row = db.execute(
        "SELECT pi.*, p.title AS publication_title, p.issn, p.publisher, p.language, i.source, i.subtitle AS theme "
        "FROM periodical_issues pi JOIN items_live i ON i.id = pi.item_id "
        "JOIN periodical_publications_live p ON p.id = pi.publication_id WHERE pi.item_id = ?",
        (item_id,)).fetchone()
    return dict(row) if row else None


def drop_publication_if_empty(db, publication_id: int) -> None:
    """Delete a publication that an edit left without any issue, trashed ones counted."""
    db.execute(
        "DELETE FROM periodical_publications WHERE id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope) "
        "AND NOT EXISTS (SELECT 1 FROM periodical_issues WHERE publication_id = ?)",
        (publication_id, publication_id))


def reparent(db, keep_id: int, other_id: int) -> None:
    """Carry the merged-away item's issue onto the kept one, before it is deleted.

    A kept item without a publication takes the whole issue: a person typed it,
    and nothing can fetch it again. One that has its own takes the parts it
    lacks, unless the two contradict each other, and a barcode it lacks in any
    case, so that the next scan still finds it. A kept item of another type
    takes nothing. Two publications that are one (`same_publication`) end as the
    one with the ISSN.
    """
    from app.services import periodical_issues  # it builds on this module

    if not db.execute("SELECT 1 FROM items_live WHERE id = ? AND media_type = 'magazine'",
                      (keep_id,)).fetchone():
        return
    kept, other = issue_of(db, keep_id), issue_of(db, other_id)
    if not other:
        return
    if not kept:
        db.execute(
            "UPDATE periodical_issues SET item_id = ? WHERE item_id = ?", (keep_id, other_id))
        return
    if other["barcode_ean"]:
        attach_barcode(db, keep_id, issn=None, barcode_ean=other["barcode_ean"],
                       barcode_supplement=other["barcode_supplement"])
    if not contradicts(kept, other):
        periodical_issues.add_parts(db, keep_id, {
            f: other[f] or "" for f in ("volume", "issue_number", "issue_date", "cover_date_label")})
    if kept["publication_id"] != other["publication_id"] and same_publication(kept, other):
        _join_publications(db, kept, other)


def _join_publications(db, kept: dict, other: dict) -> None:
    """Keep a merged issue in the publication that has the ISSN, or in its own when
    neither has. The publication left without an issue goes, and gives the other
    the publisher and language that it lacks."""
    from app.services import periodical_issues

    into, left = (other, kept) if other["issn"] and not kept["issn"] else (kept, other)
    if into is other:
        periodical_issues.move_to(db, kept["item_id"], other["publication_id"])
    # The merge deletes this row with its item a moment later; here it would count.
    db.execute("DELETE FROM periodical_issues WHERE item_id = ?", (other["item_id"],))
    drop_publication_if_empty(db, left["publication_id"])
    if not db.execute("SELECT 1 FROM periodical_publications_live WHERE id = ?",
                      (left["publication_id"],)).fetchone():
        db.execute(
            "UPDATE periodical_publications SET publisher = COALESCE(NULLIF(publisher, ''), ?), "
            "language = COALESCE(NULLIF(language, ''), ?), updated_at = datetime('now') WHERE id = ? "
            "AND household_id = (SELECT household_id FROM temp._scope)",
            (left["publisher"], left["language"], into["publication_id"]))


def set_times(issues: list[dict]) -> None:
    """Give each issue `in_time`, by which the issues of one publication sort.

    It is the full date if every issue of that publication in that year has one,
    else the year, so that volume and number decide between "2024-05-03" and
    "Spring 2024". The year is the date's, else the label's, else the item's.

    `in_volume` is the volume to sort by before the number. It is blank in a year
    where an issue has a number and no volume, if the numbers alone sort the
    others too: else No. 37 of volume 9 would stand apart from Nos. 28 to 36.
    """
    found, undated, years_of = {}, set(), {}
    for issue in issues:
        found[id(issue)] = year = (
            max(years(issue.get("issue_date"), None), default="")
            or max(years(None, issue.get("cover_date_label")), default="")
            or str(issue.get("publish_year") or ""))
        if len(issue.get("issue_date") or "") < 10:
            undated.add((issue["publication_id"], year))
        years_of.setdefault((issue["publication_id"], year), []).append(issue)
    for issue in issues:
        year = found[id(issue)]
        issue["in_time"] = year if (issue["publication_id"], year) in undated else issue["issue_date"]
    for together in years_of.values():
        by_number = _number_sorts_alone(together)
        for issue in together:
            issue["in_volume"] = "" if by_number else comparable_volume(issue)


def _number_sorts_alone(issues: list[dict]) -> bool:
    """Whether a volume is missing beside a number, and no number starts again in a later volume."""
    pairs, missing = [], False
    for issue in issues:
        volume, number = comparable_volume(issue), re.match(r"\d+", _part(issue, "issue_number"))
        if number and volume.isdecimal():
            pairs.append((int(volume), int(number[0])))
        missing = missing or bool(number and not volume)
    pairs.sort()
    return missing and all(a[1] < b[1] for a, b in zip(pairs, pairs[1:]) if a[0] != b[0])


def issues_for_publication(db, publication_id: int) -> list[dict]:
    """Return concrete issues newest first, with catalogue item metadata."""
    rows = db.execute(
        "SELECT pi.*, i.title, i.subtitle, i.cover_path, i.owned, i.publish_year "
        "FROM periodical_issues pi JOIN items_live i ON i.id = pi.item_id "
        "WHERE pi.publication_id = ? "
        "ORDER BY pi.item_id",
        (publication_id,),
    ).fetchall()
    return newest_first([dict(row) for row in rows])


def newest_first(issues: list[dict]) -> list[dict]:
    """The issues in the order of a publication's page: by time, then volume and number as numbers."""
    set_times(issues)

    def figure(text):
        return int(text) if text.isdecimal() else -1

    return sorted(issues, reverse=True, key=lambda issue: (
        issue["in_time"], figure(issue["in_volume"]), figure(_part(issue, "issue_number")),
        _part(issue, "issue_number"), issue["issue_date"] or "",
        figure(comparable_volume(issue)), issue["item_id"]))
