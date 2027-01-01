"""Magazine issues that are in the library twice, for the Duplicates page.

`periodical_records` decides which two issues are one; this module looks for the
pairs in the whole library and says what a merge of them takes, which
`periodical_records.reparent` then does.
"""

from itertools import product

from app.i18n import N_
from app.services import periodical_records

#: What a card shows of an issue, in this order.
FIELD_LABELS = {
    "publication": N_("Publication"),
    "issn": N_("ISSN"),
    "volume": N_("Volume"),
    "issue_number": N_("Issue number"),
    "issue_date": N_("Issue date"),
    "cover_date_label": N_("Cover date / label"),
    "issue_barcode": N_("Barcode"),
}
_PARTS = ("volume", "issue_number", "issue_date", "cover_date_label")


def find(db, dismissed: set[tuple[int, int]]) -> list[list[dict]]:
    """Groups of live issues that are probably one, each in ascending item id.

    In a group every two issues match (`twin_rank`), for a merge makes one of
    them all: No. 5 without a year fits No. 5 of 2023 and of 2024, which are two
    issues. An issue is in one group only, the surest. `dismissed` pairs, as
    `(lower id, higher id)`, do not match.
    """
    ranks: dict[tuple[int, int], int] = {}
    issues: dict[int, dict] = {}
    for a, b in _meeting(_live_issues(db)):
        pair = (a["item_id"], b["item_id"])
        if pair in dismissed or not periodical_records.same_publication(a, b):
            continue
        rank = periodical_records.twin_rank(a, b)
        if rank is not None:
            ranks[pair] = rank
            issues.update({a["item_id"]: a, b["item_id"]: b})

    group_of = {item_id: [item_id] for item_id in issues}
    for a, b in sorted(ranks, key=lambda pair: (ranks[pair], pair)):
        ours, theirs = group_of[a], group_of[b]
        if ours is not theirs and all(
                (min(pair), max(pair)) in ranks for pair in product(ours, theirs)):
            ours.extend(theirs)
            group_of.update(dict.fromkeys(theirs, ours))
    groups = {id(group): sorted(group) for group in group_of.values() if len(group) > 1}
    return sorted(([issues[i] for i in group] for group in groups.values()),
                  key=lambda g: (g[0]["publication_title"].casefold(), g[0]["item_id"]))


def _live_issues(db) -> list[dict]:
    return [dict(row) for row in db.execute(
        "SELECT pi.*, p.title AS publication_title, p.issn, i.source, i.subtitle AS theme "
        "FROM periodical_issues pi JOIN items_live i ON i.id = pi.item_id "
        "JOIN periodical_publications_live p ON p.id = pi.publication_id ORDER BY pi.item_id")]


def _meeting(issues: list[dict]):
    """The pairs that can match, each once and the lower id first (`twin_keys`).
    Comparing each with each took 11 seconds for 4,000 issues of one magazine."""
    title_of: dict[int, str | int] = {}
    filed: dict[tuple, list[dict]] = {}
    for issue in issues:
        publication = issue["publication_id"]
        if publication not in title_of:
            title_of[publication] = periodical_records.publication_key(publication, issue["publication_title"])
        title = title_of[publication]
        filing, looking = periodical_records.twin_keys(issue)
        met = {other["item_id"]: other for key in looking for other in filed.get((title, *key), ())}
        for other in met.values():
            yield other, issue
        for key in filing:
            filed.setdefault((title, *key), []).append(issue)


def shown_values(issue: dict) -> tuple[tuple[str, object], ...]:
    """What a card shows of an issue, as `duplicates.Member.values` lists it."""
    barcode = " ".join(filter(None, (issue["barcode_ean"], issue["barcode_supplement"])))
    values = {**issue, "publication": issue["publication_title"], "issue_barcode": barcode}
    return tuple((field, values[field]) for field in FIELD_LABELS if values[field])


def taken(keep: dict, others: list[dict]) -> list[tuple[int, list[str]]]:
    """What a merge into `keep` takes from each of the `others`, in merge order:
    `(item id, fields of FIELD_LABELS)`, by the rules of `periodical_records.reparent`."""
    kept, steps = dict(keep), []
    for other in others:
        fields = []
        if other["barcode_ean"] and (not kept["barcode_ean"] or (
                kept["barcode_ean"] == other["barcode_ean"]
                and other["barcode_supplement"] and not kept["barcode_supplement"])):
            fields.append("issue_barcode")
            kept.update({f: other[f] for f in ("barcode_ean", "barcode_supplement")})
        if not periodical_records.contradicts(kept, other):
            parts = [f for f in _PARTS if other[f] and not kept[f]]
            fields += parts
            kept.update({f: other[f] for f in parts})
        if other["issn"] and not kept["issn"] and periodical_records.same_publication(kept, other):
            fields.append("issn")
            if kept["publication_title"] != other["publication_title"]:
                fields.append("publication")
            kept.update({f: other[f] for f in ("publication_id", "publication_title", "issn")})
        if fields:
            steps.append((other["item_id"], fields))
    return steps
