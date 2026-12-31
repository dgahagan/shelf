"""Which library item each row of an import is, when only the title can say.

Two items can share a title, an author and a type. So the rows of one title and
the library's items of that title are paired together, on what they say, before
an import writes anything. `pair` is that rule and nothing else: no database,
no write. The CSV and the archive import both use it.
"""

import math
import re
from collections.abc import Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field
from typing import Any

from app.services import disc_format, publish_year, series_names, series_number
from app.services import upc as upc_svc

#: Two different values are two different items.
HARD = ("upc", "asin", "platform", "disc_format", "piece_count")
#: What a row and an item agree on or contradict each other in.
DETAIL = ("publish_year", "publisher", "page_count", "narrator",
          "duration_mins", "subtitle")
#: What breaks a tie, the first one first.
STATE = ("owned", "wishlisted", "location", "source", "language", "series_name",
         "series_position", "series_label", "manual_value", "digitization", "digitization_note")

_NUMBERS = frozenset({"page_count", "piece_count", "duration_mins", "manual_value", "series_position"})
_FLAGS = frozenset({"owned", "wishlisted"})
_NUMBER = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")

MATCH, NEW = "match", "new"
#: Why a row was set aside.
REPEAT, UNSURE, DELETED = "repeat", "unsure", "deleted"


def fold(text: str) -> str:
    """Text as the importers compare it: outer white space off, inner white
    space collapsed, ASCII letters folded."""
    return series_names.key(" ".join(text.split()))


def title_key(title: str, authors: Any, media: str) -> tuple[str, str, str]:
    """The key that rows and items of one title share. White space is stripped
    by Python on both sides: SQL's TRIM strips spaces only.

    An archive can hold a number for an author, which is stored as its text.
    Raises `TypeError` for a list or an object, which nothing can store."""
    if isinstance(authors, (int, float)):
        authors = str(int(authors) if isinstance(authors, bool) else authors)
    if authors is not None and not isinstance(authors, str):
        raise TypeError(f"authors must be text, not {type(authors).__name__}")
    return series_names.key(title.strip()), series_names.key((authors or "").strip()), media


def _number(value: Any) -> float | None:
    """A number, or its text, as SQLite stores either. A whole number too long
    for a float, and an infinite one, are no value."""
    if isinstance(value, str) and not _NUMBER.fullmatch(value.strip()):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _comparable(name: str, value: Any) -> Any:
    """One value in the form it is compared in, or None when it says nothing:
    blank, unreadable, or of a type that cannot be compared. Never raises."""
    if name == "publish_year":
        return publish_year.parse(value)
    if name in _FLAGS:
        if isinstance(value, str):
            value = {"0": 0, "1": 1}.get(value.strip())
        return bool(value) if isinstance(value, int) else None
    if isinstance(value, bool) or name == "series_label":  # for the label, see `says`
        return None
    if name in _NUMBERS:
        return _number(value)
    if not isinstance(value, str) or not value.strip():
        return None
    if name == "upc":
        return upc_svc.normalize_upc(value) or fold(value)
    if name == "disc_format":
        try:
            return disc_format.parse(value)
        except ValueError:
            return None
    return fold(value)


def says(values: Mapping[str, Any]) -> dict[str, Any]:
    """What a row or an item holds, in the form `pair` compares."""
    out = {}
    for name in (*HARD, *DETAIL, *STATE):
        value = _comparable(name, values.get(name))
        if value is not None:
            out[name] = value
    # The series number as it is shown, `44` or `44a`: a label is written and
    # read with its position. No such key means the file has no labels.
    if "series_position" in out and "series_label" in values:
        label = values["series_label"]
        out["series_label"] = series_number.display(
            out["series_position"], label if isinstance(label, str) else None)
    return out


@dataclass(slots=True)
class Item:
    """A library item, or the item a new row would make."""

    id: int
    says: dict[str, Any]
    #: ISBN text the validator refuses; None when there is no text.
    refused: str | None = None
    trashed: bool = False
    #: The item's valid ISBN. Only an Audible row may match such an item.
    isbn: str | None = None
    #: The barcode as it is stored: a lookup by barcode compares it exactly.
    barcode: str | None = None


@dataclass(slots=True)
class Row:
    """A row of the file, or a record of the archive."""

    says: dict[str, Any]
    refused: str | None = None
    deleted: bool = False
    #: An Audible row with an ASIN: it may be any audiobook that has none,
    #: whatever that one's ISBN, and is no item that has one.
    stamps: bool = False


@dataclass(slots=True)
class Answer:
    """What one row is: `verdict` is MATCH (with `item`), NEW, or the reason
    it was set aside."""

    verdict: str
    item: Item | None = None
    #: Another item will hold the title once the file has landed.
    twins: bool = False
    #: The row matched as the title's only row and only live item, while
    #: another item with the title is in Trash.
    keep_year: bool = False

    @property
    def aside(self) -> str | None:
        return self.verdict if self.verdict not in (MATCH, NEW) else None


def may_match(row: Row, item: Item) -> bool:
    """Whether the item is one a title match may give this row at all."""
    if row.stamps:
        return "asin" not in item.says
    return item.isbn is None and item.refused in (None, row.refused)


@dataclass(slots=True)
class _Score:
    agrees: int            # details, hard ones included
    contradicts: int       # details, hard ones excluded
    hard: bool             # two values that are never one item
    state: tuple[int, ...]  # by STATE: 1 agrees, -1 contradicts, 0 says nothing

    @property
    def contradiction(self) -> bool:
        return bool(self.contradicts or self.hard or -1 in self.state)

    @property
    def fits(self) -> bool:
        return not self.hard and bool(self.agrees or not self.contradicts)


def _same(name: str, a: Any, b: Any) -> bool:
    if name == "duration_mins":
        return abs(a - b) <= 0.02 * max(abs(a), abs(b))
    return a == b


def score(row: Mapping[str, Any], item: Mapping[str, Any],
          soft: Set[str] = frozenset()) -> _Score:
    """How a row and an item agree. A name in `soft` can agree, but two
    different values of it say nothing."""
    agrees = contradicts = 0
    hard = False
    for name in (*HARD, *DETAIL):
        if name in row and name in item:
            if _same(name, row[name], item[name]):
                agrees += 1
            elif name in HARD:
                hard = True
            else:
                contradicts += 1
    state = tuple(
        0 if name not in row or name not in item
        else 1 if row[name] == item[name]
        else 0 if name in soft else -1
        for name in STATE)
    return _Score(agrees, contradicts, hard, state)


def _signature(values: Mapping[str, Any], *more: Any) -> tuple:
    """Equal for two rows, or two items, that nothing compared tells apart."""
    return tuple(values.get(name) for name in (*HARD, *DETAIL, *STATE)) + more


@dataclass
class _Pairing:
    """One title's rows and items while `pair` works through its steps."""

    rows: Sequence[Row]
    items: Sequence[Item]
    each: bool
    known: int
    soft: Set[str]
    out: list[Answer | None]
    left: dict[int, Item] = field(default_factory=dict)
    blocked: set[int] = field(default_factory=set)
    #: Rows whose book has an item already, in a file that lists a book twice:
    #: how many details each must beat to be a second item.
    bar: dict[int, float] = field(default_factory=dict)
    _scores: dict[tuple[int, int], _Score] = field(default_factory=dict)

    def score(self, n: int, item: Item) -> _Score:
        key = (n, item.id)
        if key not in self._scores:
            self._scores[key] = score(self.rows[n].says, item.says, self.soft)
        return self._scores[key]

    def take(self, n: int, item: Item, *, keep_year: bool = False) -> None:
        self.out[n] = Answer(MATCH, self.left.pop(item.id), keep_year=keep_year)
        self.raise_bar(n, item.says)

    def raise_bar(self, n: int, held: Mapping[str, Any]) -> None:
        """Row `n` landed on an item that says `held`. Another row of its book
        is a repeat, unless it agrees better with a second item than with this
        one. A row that says the same as `n` always is."""
        for m in () if self.each else self.open_rows():
            if self.book(m) == self.book(n):
                alike = _signature(self.rows[m].says) == _signature(self.rows[n].says)
                agrees = math.inf if alike else score(self.rows[m].says, held, self.soft).agrees
                self.bar[m] = max(agrees, self.bar.get(m, 0))

    def book(self, n: int) -> tuple:
        """Rows with one of these are one book, in a file that lists a book twice."""
        return self.rows[n].refused, self.rows[n].deleted

    def open_rows(self, *, deleted: bool | None = None) -> list[int]:
        return [n for n, answer in enumerate(self.out) if answer is None
                and deleted in (None, self.rows[n].deleted)]

    def same_refused_text(self) -> None:
        """Case 1. An item in Trash waits for case 2 when the row is the
        title's only live one: a live item comes first then."""
        only = sum(not r.deleted for r in self.rows) < 2
        by_text: dict[str, list[Item]] = {}
        for item in sorted(self.left.values(), key=lambda i: (i.trashed, i.id)):
            if item.refused is not None and not (only and item.trashed):
                by_text.setdefault(item.refused, []).append(item)
        for n in self.open_rows(deleted=False):
            for item in by_text.get(self.rows[n].refused or "", ()):
                if item.id in self.left and n not in self.bar and may_match(self.rows[n], item):
                    self.take(n, item)
                    break

    def one_of_each(self) -> None:
        """Case 2: one live row and one live item, whatever they say. With no
        live item, one in Trash. A deleted row counts only when it is alone."""
        if self.known or self.bar:
            return
        live = self.open_rows(deleted=False)
        if not live:
            if len(self.rows) == len(self.left) == 1 and self.out[0] is None:
                item = next(iter(self.left.values()))
                if may_match(self.rows[0], item):
                    self.take(0, item)
            return
        can = [i for i in self.left.values() if may_match(self.rows[live[0]], i)]
        if len(live) > 1 and (self.each or len(can) != 1
                              or len({self.book(n) for n in live}) > 1):
            return
        here = [i for i in can if not i.trashed]
        gone = [i for i in can if i.trashed]
        if len(here) > 1 or (not here and (
                len(gone) != 1 or any(r.deleted for r in self.rows))):
            return
        if self.rows[live[0]].stamps and any(
                not i.trashed and not may_match(self.rows[live[0]], i)
                for i in self.left.values()):
            return  # a live edition with its own ASIN: not the title's one item
        item = (here or gone)[0]

        def best(n: int) -> tuple:
            s = self.score(n, item)
            return (item.refused is not None and item.refused == self.rows[n].refused,
                    s.agrees, -s.contradicts, -n)

        n = max(live, key=best)
        held = self.score(n, item)
        if here and (held.contradicts or held.hard):
            better = [(s.agrees, -i.id, i) for i in gone
                      if (s := self.score(n, i)).agrees > held.agrees
                      and not s.contradicts and not s.hard]
            if better:
                item = max(better)[2]
        self.take(n, item, keep_year=len(can) > 1)

    def best_first(self) -> None:
        """Cases 3 and 4: the pairs that agree best go first, and a tie the
        row's own words contradict goes to nobody."""
        groups: dict[tuple, list[tuple[int, Item]]] = {}
        for n in self.open_rows():
            row = self.rows[n]
            could = [(i, s) for i in self.left.values()
                     if may_match(row, i) and (i.trashed or not row.deleted)
                     and (s := self.score(n, i)).fits]
            # A soft value that all of them share puts no row before another.
            idle = {name for name in self.soft
                    if len({i.says.get(name) for i, _ in could}) < 2}
            for item, s in could:
                state = tuple(0 if name in idle else v for name, v in zip(STATE, s.state))
                rank = (item.refused is not None and item.refused == row.refused,
                        s.agrees, -s.contradicts, row.deleted == item.trashed, state)
                groups.setdefault(rank, []).append((n, item))
        shut: set[int] = set()
        listed: dict[tuple, int] = {}
        for n in self.open_rows():
            listed[self.book(n)] = listed.get(self.book(n), 0) + 1
        for rank in sorted(groups, reverse=True):
            self._share_out(groups[rank], agrees=rank[1], shut=shut, listed=listed)

    def _share_out(self, pairs, *, agrees: int, shut: set[int],
                   listed: Mapping[tuple, int]) -> None:
        """Take from pairs that agree equally well, the row with the fewest
        choices first, then in file order and id order."""
        items: dict[int, dict[int, Item]] = {}
        rows: dict[int, set[int]] = {}
        for n, item in pairs:
            if (self.out[n] is None and n not in self.blocked
                    and item.id in self.left and item.id not in shut):
                items.setdefault(n, {})[item.id] = item
                rows.setdefault(item.id, set()).add(n)

        def drop_row(n: int) -> None:
            for i in items.pop(n, ()):
                rows[i].discard(n)

        def drop_item(i: int) -> None:
            for n in rows.pop(i, ()):
                items[n].pop(i)
                if not items[n]:
                    del items[n]

        while items:
            for n in [n for n in items if self.bar.get(n, -1) >= agrees]:
                drop_row(n)
            if not items:
                return
            n = min(items, key=lambda n: (
                n in self.bar,
                not self.each and listed.get(self.book(n), 0) > 1,
                len(items[n]), n))
            item = items[n][min(items[n])]
            if self.score(n, item).contradiction:
                mine = _signature(item.says, item.isbn)
                others = [i for i in items[n].values()
                          if _signature(i.says, i.isbn) != mine]
                this = _signature(self.rows[n].says)
                rivals = [m for m in rows[item.id]
                          if _signature(self.rows[m].says) != this]
                if others or rivals:
                    self.blocked.update([n, *rivals])
                    shut.update([item.id, *(i.id for i in others)])
                    for m in [n, *rivals]:
                        drop_row(m)
                    for i in [item, *others]:
                        drop_item(i.id)
                    continue
            self.take(n, item)
            drop_row(n)
            drop_item(item.id)

    def left_over(self) -> None:
        """Cases 5 and 6: a row with no item is new, unless an item is left
        that it could be, or the file or the library has the book already."""
        landed = {self.book(m) for m, a in enumerate(self.out) if a is not None and a.aside is None}
        any_live = (self.known > 0 or any(not r.deleted for r in self.rows)
                    or any(not i.trashed for i in self.items))
        for n in self.open_rows():
            row = self.rows[n]
            free = [i for i in self.left.values() if may_match(row, i)]
            if row.deleted and (any(not i.trashed for i in free) if self.each else any_live):
                self.out[n] = Answer(DELETED)
            elif not self.each and self.book(n) in landed:
                self.out[n] = Answer(REPEAT)
            elif free or n in self.blocked:
                self.out[n] = Answer(UNSURE)
            else:
                self.out[n] = Answer(NEW)
                landed.add(self.book(n))


def pair(rows: Sequence[Row], items: Iterable[Item], *, each: bool, known: int = 0,
         soft: Set[str] = frozenset(),
         done: Mapping[int, Answer] | None = None) -> list[Answer]:
    """Answer every row of one title, in the order of `rows`.

    `items` are the library's items of that title in id order, Trash included,
    without any that an identifier already gave to a row; `known` counts those.
    `each` is true when every row of the file is an item of its own. Otherwise
    a repeated title is one book. `done` holds the answers of rows that have
    already been written, by index: they stand, and the rest are paired around
    them.

    The steps are the numbered cases of the user guide's matching rule, in
    order. Each row and item are scored once.
    """
    items = list(items)
    done = done or {}
    taken = {a.item.id for a in done.values() if a.item is not None}
    work = _Pairing(
        rows=rows, items=items, each=each, soft=soft,
        known=known + sum(a.aside is None for a in done.values()),
        out=[done.get(n) for n in range(len(rows))],
        left={i.id: i for i in items if i.id not in taken})
    for n, a in done.items():
        if a.aside is None:
            work.raise_bar(n, a.item.says if a.item is not None else rows[n].says)
    work.same_refused_text()
    work.one_of_each()
    work.best_first()
    work.left_over()

    new = sum(a.verdict == NEW for a in work.out)
    for n, answer in enumerate(work.out):
        if n not in done and answer.verdict == MATCH:
            answer.twins = bool(known or new) or any(
                i is not answer.item and may_match(rows[n], i) for i in items)
    return work.out
