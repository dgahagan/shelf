"""Which library item each row of a CSV file is, answered before any is written.

The CSV side of `import_pairs`: it reads every row as `csv_import.import_row`
will, lets an ISBN, a barcode or an ASIN decide first, and hands over the rows
that only a title can place. Nothing here writes.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace

from app.services import csv_import, digitization, import_pairs, reading_imports, title_pairs
from app.services import isbn as isbn_svc
from app.services.import_pairs import FilePairs, FileRow, Settled
from app.services.title_pairs import MATCH, Answer, Item, Row

AUDIBLE = (reading_imports.AUDIBLE_CLI, reading_imports.LIBATION)

#: The columns that mark a CSV as Shelf's own. It writes `source` and no import
#: reads it.
_OWN_COLUMNS = {"source", "title", "media_type"}

# What an update replaces with a value the row holds, as `update_from_row`
# does: in any format, and in the generic format only.
_REPLACED = ("publisher", "publish_year", "page_count", "series_name", "owned", "wishlisted")
# A label is in what a row says whenever its position is, so the two go together.
_REPLACED_GENERIC = ("language", "manual_value", "platform", "location",
                     "series_position", "series_label")
_NOT_ON_A_TWIN = ("disc_format", "piece_count", *digitization.COLUMNS)


def rows_are_items(fmt: str, fieldnames: Iterable[str] | None) -> bool:
    """Whether every row of the file is an item of its own. An Audible export
    and Shelf's own CSV list each item once. Any other file can list one book
    twice, as Goodreads does."""
    return fmt in AUDIBLE or (
        fmt == reading_imports.GENERIC and _OWN_COLUMNS <= set(fieldnames or ()))


def pair_file(db, rows: Sequence[tuple[int, dict]], *, fmt: str,
              fieldnames: Iterable[str] | None, normalize: Callable[[dict], dict],
              mode: str, to_read_wishlist: bool, source: str,
              locs: csv_import.RowLocations) -> FilePairs:
    """Pair the file's rows, given in the order they will run. `answers` is
    keyed by a row's place in `rows`.

    A row that `import_row` will refuse takes no part, so no other row loses
    its item to it."""
    generic = fmt == reading_imports.GENERIC
    library = import_pairs.read_library(db)
    # By the canonical ISBN: an old item can store it as ISBN-10, or with
    # hyphens or spaces. Built once, so a row costs no read of its own.
    by_number: dict[tuple, list[Item]] = {}
    for item in library.items.values():
        if item.isbn:
            number = isbn_svc.canonical_isbn_pair(item.isbn)
            by_number.setdefault((number, library.keys[item.id][2]), []).append(item)
    paired: list[FileRow] = []
    settled: list[Settled] = []
    first: dict[tuple, int] = {}
    by_isbn: dict[int, Answer] = {}
    for place, (_number, raw) in enumerate(rows):
        try:
            row, norm, isbn_pair, refused = csv_import.check_row(
                db, raw, normalize=normalize, generic=generic)
            media, asin, upc = norm["media_type"], norm.get("asin"), norm.get("upc")
            key = title_pairs.title_key(norm["title"], norm["authors"], media)
        except Exception:
            continue  # import_row raises it again, and the route reports it
        if isbn_pair:
            # No title match reaches an item with a valid ISBN. `import_row`
            # finds it, and needs this where the stored text has other signs in it.
            held = by_number.get((isbn_pair, media))
            if held:
                by_isbn[place] = Answer(MATCH, min(held, key=lambda i: (i.trashed, i.id)))
            continue
        deleted = bool(norm.get("deleted"))
        doomed = _refuses_location(locs, norm.get("location"))
        found = (library.holding("asin", asin, media) if asin
                 else library.holding("upc", upc, media) if upc else None)
        if found is not None:
            settled.append(Settled(place, library.keys[found.id], found))
            continue
        if upc and not asin:
            # A barcode nothing holds is a new item, never a title match. A
            # repeat finds that item, unless the rows before it fail.
            if not doomed:
                settled.append(Settled(place, key, None, live=not deleted,
                                       follows=first.get((upc, media))))
                first[(upc, media)] = place
            continue
        owned, wishlisted, owned_given, wishlisted_given = csv_import.resolve_state(
            norm, to_read_wishlist, tracker=not generic)
        says = title_pairs.says({
            **norm, "owned": owned if owned_given else None,
            "wishlisted": wishlisted if wishlisted_given else None,
            "source": row.get("source") if generic else None})
        follows = None
        if asin and not doomed:
            follows = first.get((asin, media))
            first[(asin, media)] = place
        paired.append(FileRow(
            place, key, Row(says, refused=refused, deleted=deleted, stamps=bool(asin)),
            follows=follows, doomed=doomed,
            values=title_pairs.says({
                "owned": owned, "wishlisted": wishlisted, "source": source,
                "series_position": norm.get("series_position"),
                "series_label": norm.get("series_label")})))

    def project(r: FileRow, answer: Answer, item: Item | None, _same_title: int) -> Item:
        return _written(r, answer, item, skip=mode == "skip", generic=generic,
                        audible=fmt in AUDIBLE)

    # An insert stores its own source, so another source in the file says
    # nothing against an item.
    pairs = FilePairs(library, paired, settled, each=rows_are_items(fmt, fieldnames),
                      project=project, skip=mode == "skip", soft=frozenset({"source"}))
    pairs.answers.update(by_isbn)
    return pairs


def _refuses_location(locs: csv_import.RowLocations, name: str | None) -> bool:
    try:
        if name:
            locs.check(name)
    except ValueError:
        return True
    return False


def _written(r: FileRow, answer: Answer, item: Item | None, *, skip: bool,
             generic: bool, audible: bool) -> Item:
    """The item as `import_row` would leave it. A writer that changes without
    this makes the second-run check lie (`tests/test_same_title_random.py`)."""
    says = r.row.says
    if item is None:
        # A refused ISBN is never stored.
        return Item(0, {**says, **r.values}, trashed=r.row.deleted)
    if r.row.deleted:
        return item
    held = dict(item.says)
    if r.row.stamps:
        held["asin"] = says["asin"]
    if not skip:
        names = _REPLACED + (_REPLACED_GENERIC if generic else ())
        if generic and not answer.twins:
            names += _NOT_ON_A_TWIN
        for name in names:
            if name in says and not (name == "publish_year" and name in held
                                     and answer.keep_year and not audible):
                held[name] = says[name]
        for name in csv_import.FILL_EMPTY:
            if name in says:
                held.setdefault(name, says[name])
    return replace(item, says=held, trashed=False)
