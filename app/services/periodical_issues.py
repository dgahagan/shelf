"""Filing and editing one issue of a magazine or a journal.

A confirmed 977 scan (`file_issue` with a barcode) and an issue typed by hand
(without one) take the same path, so a duplicate, a wish and an issue in Trash
get the same answer. `periodical_records` holds the rows and decides which two
issues are one; this module adds the Shelf item around them.

An issue has two dates and no third: `issue_date`, a full day, and
`cover_date_label`, the words on the cover ("May 2024", "2024", "Spring 2024").
The title of a themed issue is the item's subtitle, so search, the archive and
the edit form have it already.

**The caller holds `BEGIN IMMEDIATE`** (G18). Nothing here opens a connection
or logs (G3).
"""

from dataclasses import asdict, dataclass, fields, replace
from datetime import date
from typing import NamedTuple

from app import i18n
from app.services import item_add, periodical_records, series_defaults, upc, word_search
from app.services.item_write import insert_item, update_item_fields

#: The years an issue date can have. The first journals are of 1665, and an issue is
#: often dated some months ahead.
OLDEST_YEAR, YEARS_AHEAD = 1600, 2


@dataclass(frozen=True)
class Issue:
    """What tells one issue from the next, as a person typed it."""

    volume: str = ""
    issue_number: str = ""
    issue_date: str = ""
    cover_date_label: str = ""
    theme: str = ""

    def __post_init__(self):
        for f in fields(self):
            object.__setattr__(self, f.name, periodical_records.without_word(f.name, getattr(self, f.name)))

    @property
    def is_named(self) -> bool:
        return bool(self.volume or self.issue_number or self.issue_date or self.cover_date_label)

    @property
    def year(self) -> int | None:
        """The year of the date, else the last one on the cover ("2023/2024")."""
        named = (periodical_records.years(self.issue_date, None)
                 or periodical_records.years(None, self.cover_date_label))
        return int(max(named)) if named else None

    def as_row(self) -> dict:
        """The columns of `periodical_issues`."""
        return {k: v for k, v in asdict(self).items() if k != "theme"}


class Filed(NamedTuple):
    item_id: int
    #: What happened to an issue that was here already; None for a new one.
    answer: item_add.Answer | None
    #: The scanned barcode went to an issue that had none.
    joined: bool = False


def name_of(issue: Issue) -> str:
    """What tells an issue from the others: "Vol. 2 No. 1", else the date, else nothing."""
    if issue.issue_number:
        name = f"No. {issue.issue_number}"
        if issue.volume:
            name = f"Vol. {issue.volume} {name}"
    else:
        name = ", ".join(filter(None, (
            f"Vol. {issue.volume}" if issue.volume else "",
            issue.cover_date_label or issue.issue_date)))
    return name


def title_of(publication: str, issue: Issue) -> str:
    """The item title: "Journal — Vol. 2 No. 1", else the date, else the publication."""
    name = name_of(issue)
    return f"{publication.strip()} — {name}" if name else publication.strip()


def check_typed(issue: Issue, stored: Issue | None = None) -> None:
    """Refuse (`ValueError`) an issue typed by hand that names nothing or has a wrong part."""
    if not issue.is_named:
        raise ValueError(i18n.gettext("Enter a volume, an issue number or a date."))
    check_parts(issue, stored)


def check_parts(issue: Issue, stored: Issue | None = None) -> None:
    """Refuse (`ValueError`) a wrong date, and a barcode in a part of the issue: a scanner
    types into the field that has the cursor. What is `stored` already may stay."""
    for part in ("volume", "issue_number", "issue_date", "cover_date_label"):
        value = getattr(issue, part)
        code = upc.code_at_the_end(value)
        if code and not (stored and getattr(stored, part) == value):
            raise ValueError(i18n.gettext(
                "%(code)s is a barcode or an ISBN, not a part of this issue. Remove it, and scan it in the barcode field. "
                "If it is the real number of this issue, put a hyphen in it.")
                % {"code": code})
    if not issue.issue_date or (stored and stored.issue_date == issue.issue_date):
        return
    try:
        day = date.fromisoformat(issue.issue_date)
        if day.isoformat() != issue.issue_date:
            raise ValueError
    except ValueError:
        raise ValueError(i18n.gettext("The issue date is not a valid date.")) from None
    if not OLDEST_YEAR <= day.year <= date.today().year + YEARS_AHEAD:
        raise ValueError(i18n.gettext("The year of the issue date cannot be right: %(year)s.") % {"year": day.year})


def choice_of(row: dict) -> str:
    """One of `issues_to_ask_about` in the card's list. What tells the issues apart
    comes first: a closed list on a phone cuts the end off."""
    name = name_of(_stored(row))
    day = row["cover_date_label"] or row["issue_date"]
    title = row["title"].removesuffix(f" — {name}")
    return " · ".join(filter(None, (
        name, None if day and day in name else day,
        i18n.gettext("in Trash") if row["trashed"] else None,
        i18n.gettext("On your wishlist") if row["wished"] else None,
        row["location_name"], f"{title}: {row['theme']}" if row["theme"] else title)))


def title_with_issn(db, issn: str | None) -> str | None:
    """The title of the publication here that has this ISSN."""
    row = issn and db.execute(
        "SELECT title FROM periodical_publications_live WHERE issn = ? COLLATE NOCASE", (issn,)).fetchone()
    return row["title"] if row else None


def is_other_title(known: str | None, title: str) -> bool:
    """Whether `title` is not that of the publication here with the typed ISSN (`title_with_issn`)."""
    return bool(known) and word_search.fold(known) != word_search.fold(title)


def refuse_other_title(db, *, title: str, issn: str | None) -> None:
    """Refuse (`ValueError`) the ISSN of a publication here with a title that is not its own."""
    known = title_with_issn(db, issn)
    if is_other_title(known, title):
        raise ValueError(i18n.gettext(
            "The ISSN %(issn)s belongs to “%(title)s”. Correct the ISSN or the title.")
            % {"issn": issn, "title": known})


def publication_for(db, *, title: str, issn: str | None, publisher: str | None = None,
                    language: str | None = None) -> int:
    """The publication a person typed: an existing one, with what it lacked filled in, or a new one.

    Refuses (`ValueError`) a title that several publications with an ISSN have,
    when no ISSN says which: *Wired* is two magazines. Refuses too when the ISSN
    is that of a publication with another title: neither of the two is dropped.
    """
    refuse_other_title(db, title=title, issn=issn)
    if not issn:
        same = db.execute(
            "SELECT issn FROM periodical_publications_live WHERE title = ? COLLATE NOCASE", (title,)
        ).fetchall()
        if len(same) > 1 and all(row["issn"] for row in same):
            raise ValueError(i18n.gettext(
                "Several publications have this title. Enter the ISSN of the one you mean."))
    return periodical_records.upsert_publication(
        db, title=title, issn=issn, publisher=publisher, language=language, fill_only=True)


def _publication_title(db, publication_id: int) -> str:
    return db.execute("SELECT title FROM periodical_publications_live WHERE id = ?",
                      (publication_id,)).fetchone()["title"]


def file_issue(
    db,
    issue: Issue,
    *,
    title: str,
    issn: str | None,
    publisher: str | None,
    language: str | None,
    owned: bool,
    location_id: int | None,
    source: str,
    barcode_ean: str | None = None,
    barcode_supplement: str | None = None,
    join: int | None = None,
    another: bool = False,
) -> Filed:
    """File one issue, or answer the one that is here already.

    `join` is an issue that the person picked as the scanned one; the caller has
    checked that it can be. It gets the parts and the barcode or add-on it lacks.
    `another` is the answer that it is none of them: then only an issue with
    this very barcode is the same one.
    """
    publisher, language = (publisher or "").strip() or None, (language or "").strip() or None
    if not barcode_ean:
        publication_id = publication_for(
            db, title=title, issn=issn, publisher=publisher, language=language)
    else:
        # Look up before writing: a re-confirmed issue answers without touching
        # any publication, so an overridden ISSN cannot leave an empty
        # publication behind.
        publication_id = periodical_records.find_publication(db, title=title, issn=issn)
    item_id = join or periodical_records.find_duplicate_issue(
        db, publication_id, **({} if another else asdict(issue)), to_own=owned,
        barcode_ean=barcode_ean, barcode_supplement=barcode_supplement)
    if item_id:
        # The only periodical restore path: `find_duplicate_issue` sees a trashed
        # issue, whose item page would not open until it is restored.
        answer = item_add.answer_holder(db, item_id, owned=owned, location_id=location_id)
        joined = bool(barcode_ean) and periodical_records.attach_barcode(
            db, item_id, issn=issn, barcode_ean=barcode_ean, barcode_supplement=barcode_supplement)
        if joined or join:
            add_parts(db, item_id, issue.as_row())
        return Filed(item_id, answer, joined)

    if barcode_ean:
        # A scan never renames a publication: only the edit form does.
        publication_id = periodical_records.upsert_publication(
            db, title=title, issn=issn, publisher=publisher, language=language, fill_only=True)
    else:
        publisher = publisher or db.execute(
            "SELECT publisher FROM periodical_publications_live WHERE id = ?", (publication_id,)
        ).fetchone()["publisher"]
    item_id = insert_item(
        db,
        title=title_of(_publication_title(db, publication_id), issue),
        subtitle=issue.theme or None,
        media_type="magazine",
        publisher=publisher,
        publish_year=issue.year,
        location_id=location_id,
        owned=int(owned),
        wishlisted=not owned,
        source=source,
    )
    periodical_records.link_issue(
        db, item_id=item_id, publication_id=publication_id, **issue.as_row(),
        barcode_ean=barcode_ean, barcode_supplement=barcode_supplement)
    return Filed(item_id, None)


class SameIssue(ValueError):
    """Another live item is the issue that an edit describes."""

    def __init__(self, item_id: int, title: str):
        super().__init__(i18n.gettext("Another item is already this issue."))
        self.item_id = item_id
        self.title = title


def _stored(row: dict) -> Issue:
    return Issue(**{f.name: row[f.name] or "" for f in fields(Issue)})


def _titles_made(publication: str, row: dict) -> set[str]:
    """The item titles that Shelf gives a stored issue, or gave it before 0.183.0,
    when the title left the volume out."""
    issue = _stored(row)
    made = {title_of(publication, issue), title_of(publication, replace(issue, volume=""))}
    if row["issue_number"]:
        made.add(f"{publication} — No. {row['issue_number']}")
    return made


def _follow(item, was: Issue, made: set[str], publication: str, issue: Issue) -> dict:
    """The title and year of `item` after its issue changed from `was`: each only
    while it is the one Shelf made (`made`) or missing. What somebody typed stays."""
    changes: dict = {}
    wanted = title_of(publication, issue)
    if item["title"] in made and item["title"] != wanted:
        changes["title"] = wanted
    year = item["publish_year"] or None
    if year in (None, was.year) and year != issue.year:
        changes["publish_year"] = issue.year
    return changes


def add_parts(db, item_id: int, parts: dict) -> None:
    """Give a live issue the volume, number and dates it lacks; its title and year follow."""
    before = periodical_records.issue_of(db, item_id)
    periodical_records.fill_blanks(db, item_id, parts)
    _catch_up(db, item_id, before)


def move_to(db, item_id: int, publication_id: int) -> None:
    """Put a live issue into another publication; its title follows."""
    before = periodical_records.issue_of(db, item_id)
    db.execute("UPDATE periodical_issues SET publication_id = ?, updated_at = datetime('now') "
               "WHERE item_id = ?", (publication_id, item_id))
    _catch_up(db, item_id, before)


def _catch_up(db, item_id: int, before: dict) -> None:
    """Let the title and year of an item follow its issue, which was `before`."""
    item = db.execute("SELECT title, publish_year FROM items_live WHERE id = ?", (item_id,)).fetchone()
    after = periodical_records.issue_of(db, item_id)
    changes = _follow(item, _stored(before), _titles_made(before["publication_title"], before),
                      after["publication_title"], _stored(after))
    if changes:
        update_item_fields(db, item_id, changes, joins=series_defaults.NOT_A_JOIN)


def _publication_after_edit(db, before: dict | None, *, title: str, issn: str | None,
                            publisher: str | None, language: str | None) -> int:
    """Where an edited issue belongs: its own publication, corrected, or another one.

    With the same ISSN, or while the publication has none, a new title is a
    correction of the publication and so changes it for all its issues, unless
    another publication has that title: then the issue goes there. An emptied
    ISSN is a correction too, if the title stays. Everything else names a
    publication as an add does.
    """
    def named() -> int:
        return publication_for(db, title=title, issn=issn, publisher=publisher, language=language)

    if not before:
        return named()
    here, now, own = before["publication_id"], before["publication_title"], before["issn"]
    same_title = title.casefold() == now.casefold()
    if own and issn != own and (issn or not same_title):
        return named()
    if issn and db.execute("SELECT 1 FROM periodical_publications_live WHERE issn = ? COLLATE NOCASE "
                           "AND id != ?", (issn, here)).fetchone():
        return named()
    if not same_title:
        others = [row["id"] for row in db.execute(
            "SELECT id, issn FROM periodical_publications_live WHERE title = ? COLLATE NOCASE AND id != ?",
            (title, here)) if issn == own or not row["issn"]]
        if len(others) > 1:
            raise ValueError(i18n.gettext(
                "Several publications have this title. Enter the ISSN of the one you mean."))
        if others:
            return others[0] if issn == own else named()
    db.execute(
        "UPDATE periodical_publications SET title = ?, issn = ?, "
        "publisher = COALESCE(NULLIF(publisher, ''), ?), language = COALESCE(NULLIF(language, ''), ?), "
        "updated_at = datetime('now') WHERE id = ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (title, issn, publisher, language or None, here))
    if title != now:
        # Those in Trash too, or a restored one would keep the old title for good.
        for row in db.execute(
                "SELECT pi.*, i.title, i.subtitle AS theme FROM periodical_issues pi "
                "JOIN items i ON i.id = pi.item_id AND i.household_id = (SELECT household_id FROM temp._scope) "
                "WHERE pi.publication_id = ? AND pi.item_id != ?",
                (here, before["item_id"])).fetchall():
            row, issue = dict(row), _stored(dict(row))
            if row["title"] in _titles_made(now, row):
                update_item_fields(db, row["item_id"], {"title": title_of(title, issue)},
                                   joins=series_defaults.NOT_A_JOIN)
    return here


def edit_issue(db, item, issue: Issue, *, title: str, issn: str | None, publisher: str | None,
               language: str | None = None, drawn_title: str | None = None,
               drawn_issn: str | None = None) -> None:
    """Save the publication and issue of `item`, a live magazine row.

    `drawn_title` and `drawn_issn` are what the form showed when it was opened.
    One that the person left alone is not saved: somebody else may have corrected
    it since.

    A plain magazine gets its publication this way. The barcode stays. The item
    title and the year follow the issue only while Shelf made them (`_follow`).
    """
    before = periodical_records.issue_of(db, item["id"])
    old = _stored(before) if before else Issue()
    check_typed(issue, old)
    if before and drawn_title:
        if title == drawn_title:
            title = before["publication_title"]
        if (issn or "") == (drawn_issn or ""):
            issn = before["issn"]
    publication_id = _publication_after_edit(
        db, before, title=title, issn=issn, publisher=(publisher or "").strip() or None, language=language)

    if not before or before["publication_id"] != publication_id or old != issue:
        twin = periodical_records.find_duplicate_issue(
            db, publication_id, **asdict(issue), other_than=item["id"],
            barcode_ean=before and before["barcode_ean"],
            barcode_supplement=before and before["barcode_supplement"])
        if twin:
            raise SameIssue(twin, db.execute(
                "SELECT title FROM items_live WHERE id = ?", (twin,)).fetchone()["title"])

    made = _titles_made(before["publication_title"], before) if before else {title}
    changes = _follow(item, old, made, _publication_title(db, publication_id), issue)
    if issue.theme != (item["subtitle"] or ""):
        changes["subtitle"] = issue.theme or None
    if changes:
        update_item_fields(db, item["id"], changes, joins=series_defaults.NOT_A_JOIN)
    periodical_records.link_issue(
        db, item_id=item["id"], publication_id=publication_id, **issue.as_row(),
        barcode_ean=before and before["barcode_ean"],
        barcode_supplement=before and before["barcode_supplement"])
    if before and before["publication_id"] != publication_id:
        periodical_records.drop_publication_if_empty(db, before["publication_id"])
