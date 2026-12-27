"""Which library item each record of an archive is, answered before any is
judged or written.

The archive side of `import_pairs`. `archive_plan` builds it for the preview and
again for the apply, from the same function, so the two cannot disagree. Nothing
here writes.
"""

from collections import Counter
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
    #: The live items that hold a valid ISBN in another form than the ISBN-13.
    old_isbns: dict[tuple[str, str], int] = field(init=False)

    def __post_init__(self) -> None:
        self.old_isbns = archive_match.old_isbn_forms(self.library)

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
    claimed: set = set()  # ids of items found, barcodes, and ISBNs that will be written

    asked: dict[tuple[int, int], dict | None] = {}

    def written(item: dict, item_id: int) -> dict | None:
        """What an update of the item would write, or None when it is refused.
        Asked once for each record: nothing is written meanwhile."""
        key = (id(item), item_id)
        if key not in asked:
            asked[key] = None
            try:
                updates = preflight(db, "update", item, item_id,
                                    same_title=out.same_title(item))["updates"]
                asked[key] = None if platform(item)[0] == "refused" else updates
            except Exception:
                pass
        return asked[key]

    def creates(item: dict) -> bool:
        """Whether the record could be written as a new item."""
        try:
            preflight(db, "create", item)
        except Exception:
            return False
        return platform(item)[0] != "refused"

    taken = []
    for pos, read in records:
        try:
            taken.append((pos, *read()))
        except Exception as e:
            out.malformed[pos] = e

    def brings(item: dict) -> bool:
        """Whether a live record could be a new item, or write its ISBN on the
        item its barcode finds."""
        if creates(item):
            return True
        if mode != "update" or item.get("upc") is None:
            return False
        try:
            live, basis = archive_match._dedupe_lookup(
                db, isbn_val=item["isbn"], upc=item["upc"], media=item["media_type"],
                max_id=max_id, paired=out)
        except Exception:
            return False  # `_place` meets it too, and reports it
        return basis == "upc" and _writes_isbn(item, written(item, live["id"]))

    # Only an ISBN that several records hold needs a rule. `alive` has those with a
    # live record, and says whether one of these brings the book.
    count = Counter(_slot(item) for _, item, _ in taken if item["isbn"])
    shared = {slot for slot, n in count.items() if n > 1}
    alive: dict[tuple, bool] = {}
    for _, item, _ in taken:
        slot = _slot(item)
        if slot in shared and item.get("deleted_at") is None:
            alive[slot] = alive.get(slot) or brings(item)

    for pos, item, updates in taken:
        try:
            _place(db, out, pos, item, updates, mode=mode, max_id=max_id, rows=rows,
                   settled=settled, claimed=claimed, written=written,
                   creates=creates, shared=shared, alive=alive)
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


def _slot(item: dict) -> tuple:
    return ("isbn", item["isbn"], item["media_type"])


def _writes_isbn(item: dict, updates: dict | None) -> bool:
    return updates is not None and updates.get("isbn") == item["isbn"]


def _place(db, out: Paired, pos: int, item: dict, updates: dict, *, mode: str, max_id: int,
           rows: list, settled: list, claimed: set, written: Callable[[dict, int], dict | None],
           creates: Callable[[dict], bool], shared: set, alive: dict) -> None:
    """Hand one record to the pairing, or settle it by what identifies it."""
    media, isbn, upc = item["media_type"], item["isbn"], item.get("upc")
    deleted = item.get("deleted_at") is not None
    live, basis = archive_match._dedupe_lookup(
        db, isbn_val=isbn, upc=upc, media=media, max_id=max_id, paired=out)
    gone = None if live is not None else archive_match._trashed_twin_lookup(
        db, isbn_val=isbn, upc=upc, media=media, max_id=max_id, library=out.library)[0]
    found = live if live is not None else gone
    claims = {found["id"]} if found is not None else set()
    if upc is not None and basis != "isbn" and not isbn:
        claims.add((upc, media))
    slot = _slot(item)
    # A record from its source's Trash is out of date: a live record of the same
    # ISBN is the book, wherever it stands. If that one cannot be added, the
    # deleted one may be, but it is never written over a book that is live here.
    gives_way = deleted and slot in alive and (live is not None or alive[slot])
    if claims & claimed or slot in claimed or gives_way:
        # One item is one record's, and so is a barcode, or the ISBN of a new
        # book: the second is not written over the first one's.
        out.answers[pos] = Answer(title_pairs.REPEAT)
        return
    # Nor does it claim a book that is not live here: the live record has to
    # bring it back, or report why it cannot.
    if not (deleted and isbn and live is None):
        claimed |= claims
        # A record that cannot be added must not cost the next one its place.
        if slot in shared and (
                creates(item) if found is None else basis == "upc" and mode == "update"
                and _writes_isbn(item, written(item, live["id"]))):
            claimed.add(slot)
    held = out.library.items.get(found["id"]) if found is not None else None
    if live is not None or (held is not None and (isbn or deleted)):
        if held is None or held.isbn is not None:
            return  # no title match reaches an item with a valid ISBN
        key = out.library.keys[held.id]
        if live is not None and mode == "update":
            becomes = None if isbn else title_pairs.title_key(
                item["title"], item.get("authors") or None, media)
            # An update that is refused leaves the item under its old title.
            if becomes != key and written(item, held.id) is not None:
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
