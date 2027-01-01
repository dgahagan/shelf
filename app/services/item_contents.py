"""The contents of an item: the articles of an issue of a magazine or journal (#312).

One row of `item_contents` is one article: a title, and as text its authors and
its pages. It belongs to an item and is no item itself, so it has no status, no
rating and no cover. This module is the only one that writes the table.

- **Who has contents.** They are offered for a magazine (`offered`). An item that
  has some keeps them, and shows them, whatever type it is given later.
- **The order** is `position`, then `id`. The numbers may have gaps: a person sees
  the `number` that `of_item` counts.
- **Two people at once.** A form carries the `stamp` of what it was drawn from. A
  change or a deletion with an old stamp writes nothing and raises `Changed`.
- **The search** (`condition`) reads `search_text`, which is folded when a row is
  written. `word_search.fold` keeps its answers in a cache that the items of a big
  library already fill, and the articles would push them out. So whoever changes
  `fold` must fold the stored rows again in a migration
  (`tests/test_item_contents.py` says when).

Every write expects the caller's `BEGIN IMMEDIATE` (G18).
"""

import hashlib
import json
import re

from app import i18n
from app.services import archive_values, word_search

#: Articles that can be added to one item. A merge may pass it, so that nothing is lost.
MAX_ARTICLES = 500
MAX_TITLE = 500
MAX_AUTHORS = 500
MAX_PAGES = 60
#: Articles named under one search result. The others are counted.
MATCHES_SHOWN = 3

_CONTROLS = re.compile("[\x00-\x1f\x7f-\x9f]")


class Refused(ValueError):
    """The message is translated and meant for the person. `field` is the name of the
    form field it is about, if it is about one."""

    def __init__(self, message: str, field: str | None = None):
        super().__init__(message)
        self.field = field


class Changed(Exception):
    """Somebody else wrote first. `row` is what is stored now, None when it is gone."""

    def __init__(self, row: dict | None = None):
        super().__init__("changed")
        self.row = row


def clean(value) -> str:
    """One line of plain text: every run of spaces, line ends and control
    characters is one space."""
    text = str(value or "").encode("utf-8", "replace").decode("utf-8")
    return " ".join(_CONTROLS.sub(" ", text).split())


def article(title, authors="", pages="") -> dict:
    """The three fields, cleaned and checked. Raises `Refused`."""
    out = {"title": clean(title), "authors": clean(authors) or None, "pages": clean(pages) or None}
    if not out["title"]:
        raise Refused(i18n.gettext("An article needs a title."), "title")
    for field, limit, message in (
        ("title", MAX_TITLE, i18n.gettext("The title is longer than %(limit)s characters.")),
        ("authors", MAX_AUTHORS, i18n.gettext("The author is longer than %(limit)s characters.")),
        ("pages", MAX_PAGES, i18n.gettext("The pages are longer than %(limit)s characters.")),
    ):
        if out[field] and len(out[field]) > limit:
            raise Refused(message % {"limit": limit}, field)
    return out


def stamp(row) -> str:
    """Changes with every field a form shows."""
    fields = json.dumps([row["title"], row["authors"], row["pages"]])
    return hashlib.sha256(fields.encode()).hexdigest()[:16]


def likeness(title, authors) -> tuple[str, str]:
    """Two articles with the same one are the same to a person."""
    return clean(title).casefold(), clean(authors).casefold()


def list_stamp(rows) -> str:
    """The same for the whole list and its order."""
    return hashlib.sha256(" ".join(f"{r['id']}:{r['stamp']}" for r in rows).encode()).hexdigest()[:16]


# --- reading ------------------------------------------------------------------


def of_item(db, item_id: int) -> list[dict]:
    """The articles in their order, each with its `number` from 1 and its `stamp`."""
    rows = db.execute(
        "SELECT c.id, c.title, c.authors, c.pages FROM item_contents_live c "
        "JOIN items_live i ON i.id = c.item_id WHERE c.item_id = ? ORDER BY c.position, c.id",
        (item_id,)).fetchall()
    return [{**dict(row), "number": n, "stamp": stamp(row)} for n, row in enumerate(rows, 1)]


def offered(media_type: str | None, rows) -> bool:
    return media_type == "magazine" or bool(rows)


def is_offered(db, item_id: int) -> bool:
    """Whether the live item may get articles."""
    row = db.execute("SELECT media_type FROM items_live WHERE id = ?", (item_id,)).fetchone()
    return row is not None and offered(row["media_type"], db.execute(
        "SELECT 1 FROM item_contents_live WHERE item_id = ? LIMIT 1", (item_id,)).fetchone())


# --- writing ------------------------------------------------------------------


def _insert(db, item_id: int, articles) -> None:
    last = db.execute("SELECT COALESCE(MAX(position), 0) FROM item_contents_live WHERE item_id = ?",
                      (item_id,)).fetchone()[0]
    db.executemany(
        "INSERT INTO item_contents (household_id, item_id, position, title, authors, pages, search_text) "
        "VALUES ((SELECT household_id FROM temp._scope), ?, ?, ?, ?, ?, ?)",
        [(item_id, last + n, a["title"], a["authors"], a["pages"], _search_text(a))
         for n, a in enumerate(articles, 1)])


def _search_text(a: dict) -> str:
    # Around the cache, as the module's docstring says. A line each, so that
    # initials are not joined across the two.
    return word_search.fold.__wrapped__(f"{a['title']}\n{a['authors'] or ''}")


def room(db, item_id: int) -> int:
    """How many articles can still be added."""
    count = db.execute("SELECT COUNT(*) FROM item_contents_live WHERE item_id = ?", (item_id,)).fetchone()[0]
    return max(0, MAX_ARTICLES - count)


def add(db, item_id: int, articles: list[dict]) -> None:
    """Put `articles` (from `article`) at the end. Raises `Refused` when they are
    too many."""
    if len(articles) > room(db, item_id):
        raise Refused(i18n.gettext("An issue can have up to %(limit)s articles.") % {"limit": MAX_ARTICLES})
    _insert(db, item_id, articles)


def add_again(db, item_id: int, new: dict, seen: int, tried: list[dict]) -> bool:
    """Store an article that was sent before without an answer, so it may be here already.

    `tried` are the texts sent then, from `article`, and `new` may be a correction of
    them. What came after the article with the id `seen` and is equal to one of them is
    that article: it gets the new text. An id is never used twice, so an equal one that
    was there before does not count. Returns whether the article was there. Raises
    `Refused` like `add`."""
    since = [r for r in of_item(db, item_id) if r["id"] > seen]
    for text in (new, *tried):
        for row in since:
            if all(row[k] == text[k] for k in ("title", "authors", "pages")):
                if text != new:
                    change(db, item_id, row["id"], row["stamp"], new)
                return True
    add(db, item_id, [new])
    return False


def _checked(db, item_id: int, article_id: int, was: str) -> dict:
    row = next((r for r in of_item(db, item_id) if r["id"] == article_id), None)
    if row is None or row["stamp"] != was:
        raise Changed(row)
    return row


def change(db, item_id: int, article_id: int, was: str, new: dict) -> None:
    """Store `new` over the article a form was drawn from. Raises `Changed`."""
    _checked(db, item_id, article_id, was)
    db.execute(
        "UPDATE item_contents SET title = ?, authors = ?, pages = ?, search_text = ? "
        "WHERE id = ? AND item_id = ? AND household_id = (SELECT household_id FROM temp._scope)",
        (new["title"], new["authors"], new["pages"], _search_text(new), article_id, item_id))


def delete(db, item_id: int, article_id: int, was: str) -> None:
    """Raises `Changed`, also when the article is already gone."""
    _checked(db, item_id, article_id, was)
    db.execute("DELETE FROM item_contents WHERE id = ? AND item_id = ? "
               "AND household_id = (SELECT household_id FROM temp._scope)", (article_id, item_id))


def delete_all(db, item_id: int, was: str) -> None:
    """Empty the list a person saw. Raises `Changed` when it is another one now."""
    if list_stamp(of_item(db, item_id)) != was:
        raise Changed
    db.execute("DELETE FROM item_contents WHERE item_id = ? "
               "AND household_id = (SELECT household_id FROM temp._scope)", (item_id,))


def move(db, item_id: int, article_id: int, number: int) -> int | None:
    """Make the article number `number`, or the nearest there is. Returns its new
    number, None when it is gone."""
    ids = [r["id"] for r in of_item(db, item_id)]
    if article_id not in ids:
        return None
    ids.remove(article_id)
    number = min(max(number, 1), len(ids) + 1)
    ids.insert(number - 1, article_id)
    db.executemany("UPDATE item_contents SET position = ? WHERE id = ? "
                   "AND household_id = (SELECT household_id FROM temp._scope)",
                   list(enumerate(ids, 1)))
    return number


def reparent(db, keep_id: int, other_id: int) -> None:
    """Carry the contents of a merged-away item to the kept one, before it is
    deleted (G208). They go to the end, without those the kept item has word for
    word. The limit does not count here, and neither does the type of the kept item."""
    def key(row):
        return row["title"], row["authors"], row["pages"]

    def stored(item_id):
        return db.execute(
            "SELECT id, title, authors, pages, position FROM item_contents_live WHERE item_id = ? "
            "ORDER BY position, id", (item_id,)).fetchall()

    kept = stored(keep_id)
    held = {key(r) for r in kept}
    last = max((r["position"] for r in kept), default=0)
    moving = [r["id"] for r in stored(other_id) if key(r) not in held]
    db.executemany("UPDATE item_contents SET item_id = ?, position = ? WHERE id = ? "
                   "AND household_id = (SELECT household_id FROM temp._scope)",
                   [(keep_id, last + n, row_id) for n, row_id in enumerate(moving, 1)])


# --- the library search ---------------------------------------------------------


def _match(q: str) -> tuple[str, list]:
    """The condition on one article, alias `c`, beside its item, alias `i`. The
    rules are those of the item search: the typed text in one piece, or every main
    word. A word may also stand in the item's own fields, so that "early christian
    behr" finds the article by Behr in that journal. One must stand in the article.

    Every statement of a Browse page asks this about every article, so it is one
    LIKE for one word. The item's fields come last and are only folded for the few
    articles that hold one of the words."""
    main = word_search.main_words(q)
    if not main:
        # No word, such as "?!" or "&": only the text as it is.
        return "(c.title LIKE ? OR c.authors LIKE ?)", [f"%{q}%"] * 2
    # No ESCAPE: `fold` leaves no `%` or `_`.
    phrase = word_search.fold(q).strip()
    whole, words = f"%{phrase}%", [word_search.like(w) for w in main]
    if main == [phrase]:
        return "c.search_text LIKE ?", [whole]
    some = " OR ".join(["c.search_text LIKE ?"] * (len(words) + 1))
    every = " AND ".join([f"(c.search_text LIKE ? OR {word_search.TEXT_SQL} LIKE ?)"] * len(words))
    return (f"({some}) AND (c.search_text LIKE ? OR ({every}))",
            [whole, *words, whole, *(w for w in words for _ in range(2))])


def condition(q: str) -> tuple[str, list]:
    """An article of the item `i` fits `q`. For a WHERE clause on `items_live i`.
    CROSS JOIN keeps the articles the outer loop: a library has few beside its items."""
    sql, params = _match(q)
    return ("i.id IN (SELECT c.item_id FROM item_contents_live c "
            f"CROSS JOIN items_live i ON i.id = c.item_id WHERE {sql})"), params


def matches(db, item_ids, q: str | None) -> dict[int, dict]:
    """The articles that fit `q`, for the results on one page:
    `{item_id: {"rows": [the first few], "more": how many others}}`."""
    ids = list(item_ids)
    if not ids or not (q or "").strip():
        return {}
    sql, params = _match(q)
    found: dict[int, dict] = {}
    for row in db.execute(
            "SELECT c.item_id, c.title, c.authors, c.pages FROM item_contents_live c "
            f"CROSS JOIN items_live i ON i.id = c.item_id WHERE c.item_id IN ({','.join('?' * len(ids))}) "
            f"AND {sql} ORDER BY c.item_id, c.position, c.id", [*ids, *params]):
        entry = found.setdefault(row["item_id"], {"rows": [], "more": 0})
        if len(entry["rows"]) < MATCHES_SHOWN:
            entry["rows"].append(dict(row))
        else:
            entry["more"] += 1
    return found


# --- the archive ------------------------------------------------------------------


def for_archive(db) -> dict[int, list[dict]]:
    """Every article of the library by item id, in order, items in Trash included."""
    out: dict[int, list[dict]] = {}
    for row in db.execute("SELECT item_id, title, authors, pages FROM item_contents_live "
                          "ORDER BY item_id, position, id"):
        out.setdefault(row["item_id"], []).append(
            {"title": row["title"], "authors": row["authors"], "pages": row["pages"]})
    return out


def from_archive(record: dict) -> list[dict]:
    """The checked `contents` of one archived item; none when the key is missing, as
    in every archive before 0.184.0. Raises `ValueError` before anything is
    written (G85)."""
    raw = record.get("contents")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(archive_values.field_refused("contents"))
    out = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError(archive_values.field_refused("contents"))
        values = [entry.get(k) for k in ("title", "authors", "pages")]
        if any(v is not None and not (isinstance(v, str) and archive_values.sendable(v)) for v in values):
            raise ValueError(archive_values.field_refused("contents"))
        out.append(article(*values))
    return out


def import_archived(db, item_id: int, articles: list[dict]) -> None:
    """Write what `from_archive` gave, unless the item has contents of its own."""
    if articles and not db.execute("SELECT 1 FROM item_contents_live WHERE item_id = ? LIMIT 1",
                                   (item_id,)).fetchone():
        _insert(db, item_id, articles)
