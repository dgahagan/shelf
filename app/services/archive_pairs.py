"""Which library item each record of an archive is, answered before any is
judged or written.

The archive side of `import_pairs`. `archive_plan` builds it for the preview and
again for the apply, from the same function, so the two cannot disagree. Nothing
here writes.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from app.services import archive_match, digitization, import_pairs, item_write, title_pairs
from app.services.import_pairs import FilePairs, FileRow, Library, Settled
from app.services.title_pairs import Answer, Item, Row


@dataclass
class Paired:
    """The answers for one archive, by a record's position in it."""

    library: Library
    #: Records whose title or author decided, or set them aside.
    answers: dict[int, Answer] = field(default_factory=dict)
    #: Why a malformed record took no part. `_classify` raises it, where the
    #: caller reports one record's error.
    malformed: dict[int, Exception] = field(default_factory=dict)

    def same_title(self, item_norm: dict) -> int:
        """How many items, Trash included, a record's title and authors match."""
        return self.library.same_title(item_norm["title"], item_norm.get("authors"),
                                       item_norm["media_type"], item_norm["refused_isbn"])


def pair_records(db, records: Iterable[tuple[int, Callable[[], tuple[dict, dict]]]], *,
                 mode: str, max_id: int, platform: Callable, preflight: Callable) -> Paired:
    """Pair an archive's records with the household's items.

    `records` are `(position, read)`. `read()` returns the record as the write
    funnels will see it, and the columns an update would write; what it raises
    leaves the record out. Every record is an item of its own. `platform` and
    `preflight` are the checks an update has to pass (`archive_plan`).

    Only items with `id <= max_id` take part: the ones that were here before the
    import. An archive is a faithful copy and not a de-duplicator, so two
    records that are alike stay two items, and the second must not match the
    row the first one made.
    """
    out = Paired(import_pairs.read_library(db, max_id))
    rows: list[FileRow] = []
    settled: list[Settled] = []
    claimed: set = set()  # ids of items found, and barcodes

    def lands(item: dict, item_id: int) -> bool:
        """Whether an update of the item would get past its refusals."""
        try:
            preflight(db, "update", item, item_id, same_title=out.same_title(item))
        except Exception:
            return False
        return platform(item)[0] != "refused"

    for pos, read in records:
        try:
            item, updates = read()
            _place(db, out, pos, item, updates, mode=mode, max_id=max_id,
                   rows=rows, settled=settled, claimed=claimed, lands=lands)
        except Exception as e:
            out.malformed[pos] = e

    def project(r: FileRow, answer: Answer, item: Item | None, same_title: int) -> Item | None:
        try:
            return _written(r, answer, item, same_title, skip=mode == "skip")
        except Exception:
            return None  # a value the write refuses; the record reports it

    out.answers.update(FilePairs(out.library, rows, settled, each=True,
                                 project=project, skip=mode == "skip").answers)
    return out


def _place(db, out: Paired, pos: int, item: dict, updates: dict, *, mode: str, max_id: int,
           rows: list, settled: list, claimed: set, lands: Callable[[dict, int], bool]) -> None:
    """Hand one record to the pairing, or settle it by what identifies it."""
    media, isbn, upc = item["media_type"], item["isbn"], item.get("upc")
    deleted = item.get("deleted_at") is not None
    live, basis = archive_match._dedupe_lookup(
        db, isbn_val=isbn, upc=upc, media=media, max_id=max_id, library=out.library)
    gone = None if live is not None else archive_match._trashed_twin_lookup(
        db, isbn_val=isbn, upc=upc, media=media, max_id=max_id, library=out.library)[0]
    found = live if live is not None else gone
    claims = {found["id"]} if found is not None else set()
    if upc is not None and basis != "isbn" and not isbn:
        claims.add((upc, media))
    if claims & claimed:
        # One item is one record's, and so is a barcode: the second is not
        # written over the first one's.
        out.answers[pos] = Answer(title_pairs.REPEAT)
        return
    claimed |= claims
    held = out.library.items.get(found["id"]) if found is not None else None
    if live is not None or (held is not None and (isbn or deleted)):
        if held is None or held.isbn is not None:
            return  # no title match reaches an item with a valid ISBN
        key = out.library.keys[held.id]
        if live is not None and mode == "update":
            becomes = None if isbn else title_pairs.title_key(
                item["title"], item.get("authors") or None, media)
            # An update that is refused leaves the item under its old title.
            if becomes != key and lands(item, held.id):
                key = becomes
        settled.append(Settled(pos, key, held, live=not (held.trashed and deleted)))
        return
    if isbn:
        return
    rows.append(FileRow(
        pos, title_pairs.title_key(item["title"], item.get("authors"), media),
        Row(title_pairs.says(item), refused=item["refused_isbn"], deleted=deleted),
        barcode=str(upc) if upc is not None else None, in_trash=held,
        values=(item, updates)))


def _written(r: FileRow, answer: Answer, item: Item | None, same_title: int, *,
             skip: bool) -> Item:
    """The item as the apply would leave it, by the same rules: `_update_fields`,
    `withheld_columns` and `restore_intent`."""
    record, updates = r.values
    if item is None:
        # A refused ISBN is never stored.
        return Item(0, title_pairs.says({"series_label": None, **record}),
                    trashed=r.row.deleted, barcode=r.barcode)
    if r.row.deleted:
        return item
    if item.trashed:
        return replace(item, says=_restored(record, item.says), trashed=False)
    if skip:
        return item
    refused = archive_match.withheld_columns(_stored(item), record, updates, same_title)
    writes = {k: v for k, v in updates.items() if k not in refused}
    held = dict(item.says)
    # A label the record does not write stays, and is shown while it fits.
    says = title_pairs.says({**{c: held.get(c) for c in ("series_position", "series_label")},
                             **writes})
    if any(c in writes for c in digitization.COLUMNS):
        for column in digitization.COLUMNS:  # written whole, a missing half as NULL
            held.pop(column, None)
    says = {**held, **says}
    location = r.row.says.get("location")
    if location is not None:
        says.setdefault("location", location)
    upc = writes.get("upc")
    return replace(item, says=says, barcode=item.barcode if upc is None else str(upc))


def _stored(item: Item) -> dict[str, Any]:
    """A projected item as the row `withheld_columns` reads."""
    return {"isbn": item.isbn or item.refused, "upc": item.barcode,
            **{c: item.says.get(c)
               for c in ("source", "disc_format", "digitization", "digitization_note")}}


def _restored(record: dict, held: dict) -> dict:
    """A restore keeps the item's own details. Ownership only moves toward
    owned, which ends a wish, and a wish is added only to an unowned item."""
    intent, wishlisted = item_write.restore_intent(
        {"owned": record["owned"], "wishlisted": record["wishlisted"]})
    says = dict(held)
    if intent["owned"]:
        says.update(owned=True, wishlisted=False)
    elif wishlisted and not says.get("owned"):
        says["wishlisted"] = True
    return says
