"""A whole file's rows against the library: the read, and the second-run check.

`title_pairs.pair` answers one title. This module reads the library's items for
it and asks whether the same file, imported again, would get the same answers.
Where it would not, the title's rows are set aside instead of written. The CSV
and the archive import each hand it their rows and a function that says what
writing one would leave.

Nothing here writes. It reads on the caller's connection, inside the caller's
transaction.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from typing import Any

from app.services import isbn as isbn_svc
from app.services import lists, title_pairs
from app.services.title_pairs import MATCH, NEW, UNSURE, Answer, Item, Row

#: The id of the first item a pass in memory adds. Far above any stored one.
_FIRST_NEW = 1 << 60


def refused_text(raw: Any) -> str | None:
    """Stored ISBN text that is not a valid ISBN; None when it is, or is blank."""
    text = str(raw).strip() if raw is not None else ""
    return text if text and isbn_svc.canonical_isbn_pair(text) is None else None


class Library:
    """The household's items, Trash included, by title and by identifier."""

    def __init__(self, entries: Iterable[tuple[tuple, Item, Mapping[str, Any]]]):
        """`entries` are `(title key, item, identifiers)` in id order, the
        identifiers as they are stored, an ISBN without its outer white space."""
        self.by_title: dict[tuple, list[Item]] = {}
        self.keys: dict[int, tuple] = {}
        self.items: dict[int, Item] = {}
        self._held: dict[tuple, list[Item]] = {}
        for key, item, identifiers in entries:
            self.by_title.setdefault(key, []).append(item)
            self.keys[item.id] = key
            self.items[item.id] = item
            for kind, value in identifiers.items():
                if value is not None:
                    self._held.setdefault((kind, value, key[2]), []).append(item)

    def holding(self, kind: str, value: Any, media: str) -> Item | None:
        """The item that holds an identifier, a live one first. Compared exactly,
        as the importers' own lookups do. Only an ISBN is found by its stripped
        text too, for an item those lookups miss: SQL cannot strip as Python does."""
        found = self._held.get((kind, value, media), ())
        return min(found, key=lambda i: (i.trashed, i.id), default=None)

    def same_title(self, title: str, authors: Any, media: str, refused: str | None) -> int:
        """How many items, Trash included, share the title, author and type and
        hold no ISBN or the same refused text."""
        return _count(self.by_title.get(title_pairs.title_key(title, authors, media), ()), refused)


def _count(items: Iterable[Item], refused: str | None) -> int:
    return sum(i.isbn is None and i.refused in (None, refused) for i in items)


def read_library(db, max_id: int | None = None) -> Library:
    """Read the items a row can be. The physical table on purpose: an item in
    Trash can be the one a row means, and the view hides it. `max_id` leaves
    out newer items."""
    entries = []
    for r in db.execute(
        f"SELECT i.*, l.name AS location, {lists.WISHLISTED_SQL} AS wishlisted "
        "FROM items i LEFT JOIN locations_live l ON l.id = i.location_id "
        "WHERE i.household_id = (SELECT household_id FROM temp._scope) "
        "AND i.id <= COALESCE(?, i.id) ORDER BY i.id",
        (max_id,),
    ):
        refused = refused_text(r["isbn"])
        valid = r["isbn"] if refused is None and (r["isbn"] or "").strip() else None
        entries.append((
            title_pairs.title_key(r["title"], r["authors"], r["media_type"]),
            Item(r["id"], title_pairs.says(dict(r)), refused=refused,
                 trashed=r["deleted_at"] is not None, isbn=valid, barcode=r["upc"]),
            {"isbn": (r["isbn"] or "").strip() or None, "upc": r["upc"], "asin": r["asin"]}))
    return Library(entries)


@dataclass(slots=True)
class FileRow:
    """A row that takes part in the pairing. `pos` is its place in the order
    the caller runs the file's rows in."""

    pos: int
    key: tuple
    row: Row
    #: The barcode the next import would find the row's item by.
    barcode: str | None = None
    #: The item in Trash that holds that barcode. The row restores it, unless
    #: it is paired with a live item.
    in_trash: Item | None = None
    #: The place of an earlier row with the same new ASIN. This row takes part
    #: only if that one fails.
    follows: int | None = None
    #: The row will be refused whatever its answer, so no other row may lose
    #: its item to it.
    doomed: bool = False
    #: Whatever the caller's `project` needs.
    values: Any = None

    def finds(self, item: Item) -> bool:
        """Whether an identifier of this row leads to the item."""
        if self.row.stamps:
            return item.says.get("asin") == self.row.says["asin"]
        return self.barcode is not None and item.barcode == self.barcode


@dataclass(slots=True)
class Settled:
    """A row that an identifier decided: the item it found, or None for the new
    item it makes. The item leaves the pairing. It still counts for `key`, the
    title it will have; None when a title match could not reach it."""

    pos: int
    key: tuple | None
    item: Item | None
    #: Whether the item is live once the row has run.
    live: bool = True
    #: The place of the row before it with the same new barcode. This row makes
    #: the item, and counts, only if every earlier one fails.
    follows: int | None = None


#: `project(row, answer, item, same_title)`: the item as writing the row would
#: leave it, `item` being None for a new row. None when the row would be
#: refused. `same_title` is `Library.same_title` for the row.
Project = Callable[[FileRow, Answer, Item | None, int], Item | None]


@dataclass
class _Title:
    rows: list[FileRow] = field(default_factory=list)
    settled: list[Settled] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)       # without the settled ones
    everything: Sequence[Item] = ()


class FilePairs:
    """The answer for every row of one file. `answers` maps a row's `pos`."""

    def __init__(self, library: Library, rows: Sequence[FileRow],
                 settled: Sequence[Settled], *, each: bool, project: Project,
                 skip: bool = False, soft: Set[str] = frozenset()):
        """`skip` is an import that writes nothing to a live item it matches."""
        self.answers: dict[int, Answer] = {}
        self._each, self._soft, self._project = each, soft, project
        self._skip = skip
        self._failed: set[int] = set()
        self._titles: dict[tuple, _Title] = {}
        self._keys: dict[int, set[tuple]] = {}
        self._deleted = {r.pos: r.row.deleted for r in rows}
        settled = [*settled, *(Settled(r.pos, library.keys[r.in_trash.id], r.in_trash)
                               for r in rows if r.in_trash is not None)]
        self._follows = {r.pos: r.follows for r in (*rows, *settled)}
        for r in rows:
            self._title(r.key, r.pos).rows.append(r)
            if r.follows is not None:
                self._title(r.key, r.follows)  # a row it waits for can have another title
        for s in settled:
            if s.key is not None:
                self._title(s.key, s.pos).settled.append(s)
                if s.follows is not None:
                    self._title(s.key, s.follows)  # as above
        found = {s.item.id for s in settled if s.item is not None}
        for key, title in self._titles.items():
            title.everything = library.by_title.get(key, ())
            title.items = [i for i in title.everything if i.id not in found]
            if title.rows:
                self._solve(title)

    def _title(self, key: tuple, pos: int) -> _Title:
        self._keys.setdefault(pos, set()).add(key)
        return self._titles.setdefault(key, _Title())

    def failed(self, pos: int) -> None:
        """A row was rolled back. Its item is free again, and so is its place as
        the title's one book, so the title's rows that have not run are paired
        again. Rows that have run keep their answers."""
        self._failed.add(pos)
        for key in self._keys.get(pos, ()):
            title = self._titles[key]
            held = {s.item.id for s in title.settled
                    if s.item is not None and s.pos not in self._failed}
            back = {s.item.id for s in title.settled if s.item is not None and s.pos == pos} - held
            back |= {i.id for i in title.items}
            title.items = [i for i in title.everything if i.id in back]
            if title.rows:
                self._solve(title, before=pos)

    def _solve(self, title: _Title, before: int = -1) -> None:
        active = [r for r in title.rows if not r.doomed and r.pos not in self._failed
                  and self._first_left(r.follows)]
        ran = {r.pos: self.answers[r.pos] for r in active
               if r.pos < before and r.pos in self.answers}
        answers = self._pass(title, active, title.items, ran)
        if not self._holds(title, active, answers):
            answers = {r.pos: ran.get(r.pos) or Answer(UNSURE) for r in active}
        self.answers.update(answers)
        # A doomed row that is only a repeat is still named as one. Any other
        # goes on to its own refusal.
        if any(r.doomed for r in title.rows):
            everyone = [r for r in title.rows if r.doomed or r in active]
            answers = self._pass(title, everyone, title.items, {})
            for r in everyone:
                if r.doomed:
                    self.answers[r.pos] = (
                        answers[r.pos] if answers[r.pos].aside else Answer(NEW))

    def _counts(self, s: Settled) -> bool:
        """Whether the row's item is one it found or made. A failed row's item,
        if it found one, is in the pairing again."""
        return s.pos not in self._failed and self._first_left(s.follows)

    def _first_left(self, before: int | None) -> bool:
        """Whether `before`, the earlier row with the same new identifier, and
        every one before it have failed. True where there is none."""
        while before in self._failed:
            before = self._follows[before]
        return before is None

    def _known(self, title: _Title) -> tuple[int, bool]:
        """How many live items of the title an identifier settled, and whether
        it settled one that stays in Trash."""
        live: dict[Any, bool] = {}
        for s in title.settled:
            if not self._counts(s):
                continue
            name = s.item.id if s.item is not None else (s.pos,)
            live[name] = live.get(name, False) or s.live
        return sum(live.values()), not all(live.values())

    def _pass(self, title: _Title, rows: Sequence[FileRow], items: Sequence[Item],
              ran: dict[int, Answer], restored: Set[int] = frozenset()) -> dict[int, Answer]:
        """Answer the title's rows against `items`. `ran` holds answers that
        stand. `restored` names items an earlier pass took out of Trash."""
        known, in_trash = self._known(title)
        out: dict[int, Answer] = {}
        rest: list[FileRow] = []
        for r in rows:
            if r.pos not in ran and (r.barcode is not None or r.row.stamps):
                hits = [i for i in items if r.finds(i)]
                if r.in_trash is not None and r.in_trash.id in restored:
                    hits = [replace(r.in_trash, trashed=False)]
                elif not r.row.deleted:
                    hits = [i for i in hits if not i.trashed]
                if hits:
                    out[r.pos] = Answer(MATCH, hits[0])
                    continue
            rest.append(r)
        found = {a.item.id: a.item for a in out.values()}
        for item in found.values():
            if item.id not in restored:  # already counted among the settled
                known += not item.trashed
                in_trash = in_trash or item.trashed
        done = {n: ran[r.pos] for n, r in enumerate(rest) if r.pos in ran}
        paired = title_pairs.pair(
            [r.row for r in rest], [i for i in items if i.id not in found],
            each=self._each, known=known, soft=self._soft, done=done)
        for n, (r, answer) in enumerate(zip(rest, paired)):
            if n not in done:
                if r.in_trash is not None and (answer.item is None or answer.item.trashed):
                    answer = Answer(MATCH, r.in_trash)
                answer.twins = answer.twins or in_trash
            out[r.pos] = answer
        return out

    def _land(self, title: _Title, rows: Sequence[FileRow], answers: dict[int, Answer],
              items: Sequence[Item]) -> tuple[list[Item], dict[int, int], set[int]]:
        """The title's items as writing the answers would leave them, the id of
        each new one by row, and the settled items the rows restored."""
        after = {i.id: i for i in items}
        made: dict[int, int] = {}
        restored: set[int] = set()
        next_id = max(_FIRST_NEW, *after, 0) + 1
        for r in rows:
            answer = answers[r.pos]
            if answer.aside:
                continue
            if r.in_trash is not None:
                # Paired with a live item it is refused: the barcode is taken.
                if answer.item is r.in_trash:
                    restored.add(r.in_trash.id)
                continue
            same = (_count(title.everything, r.row.refused) + _count(items, r.row.refused)
                    - _count(title.items, r.row.refused))
            item = self._project(r, answer, answer.item, same)
            if item is None:
                continue
            if answer.verdict == NEW:
                item = replace(item, id=next_id)
                made[r.pos] = next_id
                next_id += 1
            after[item.id] = item
        return sorted(after.values(), key=lambda i: i.id), made, restored

    def _holds(self, title: _Title, rows: Sequence[FileRow],
               answers: dict[int, Answer]) -> bool:
        """Whether the same file, imported again, would get the same answers:
        each matched row its item, each new row the item it made, each row set
        aside set aside. Where a match writes nothing, any item will do for a
        row: two rows that say the same may change places.

        One row and at most one item always hold: the row's item, or the one it
        makes, is the title's only one next time."""
        if len(title.rows) == 1 and len(title.everything) < 2 and not title.settled:
            return True
        items: Sequence[Item] = title.items
        restored: set[int] = set()
        # A restored item can keep its own details until the import after, so
        # that import is looked at as well.
        for _ in range(2):
            items, made, back = self._land(title, rows, answers, items)
            restored |= back
            again = self._pass(title, rows, items, {}, restored)
            for pos, answer in answers.items():
                if answer.aside:
                    if not again[pos].aside:
                        return False
                elif self._skip and (answer.item is not None or pos in made):
                    if again[pos].item is None or (
                            again[pos].item.trashed and not self._deleted[pos]):
                        return False
                elif answer.item is not None or pos in made:
                    want = answer.item.id if answer.item is not None else made[pos]
                    if again[pos].item is None or again[pos].item.id != want:
                        return False
            if not any(a.item is not None and a.item.trashed for a in answers.values()):
                return True
            answers = again
        return True
