"""A whole file against the library (`import_pairs`): the read, the rows an
identifier decides, a row that fails, and the check that the next import of the
same file would get the same answers.

The rule for one title is `test_title_pairs.py`'s.
"""

import itertools
import random
from dataclasses import replace

import pytest

from app import household
from app.database import get_db
from app.services import import_pairs, item_write, title_pairs
from app.services.import_pairs import FilePairs, FileRow, Library, Settled, read_library
from app.services.title_pairs import Item, Row, says
from tests.conftest import _insert_item, _insert_location

BAD, OTHER_BAD = "9780441013590", "9780441013591"
KEY = ("twin", "a", "book")
P = {"publish_year": 2001, "publisher": "P1"}
Q = {"publish_year": 2019, "publisher": "P2"}


def _items(*details, start=1):
    return [Item(n, says(d), refused=d.get("isbn"), trashed=bool(d.get("trashed")),
                 barcode=d.get("upc"))
            for n, d in enumerate(details, start)]


def _library(items, key=KEY):
    return Library((key, i, {"upc": i.barcode, "asin": None, "isbn": None}) for i in items)


def _rows(*details, **more):
    return [FileRow(n, KEY, Row(says(d), refused=d.get("isbn"), deleted=bool(d.get("trashed"))),
                    barcode=d.get("upc"), **more)
            for n, d in enumerate(details)]


def _update(r, answer, item, same_title):
    """An Update import: what the row says replaces what the item holds. A
    refused ISBN is not stored."""
    if item is None:
        return Item(0, r.row.says, trashed=r.row.deleted, barcode=r.barcode)
    if r.row.deleted:
        return item
    values = dict(r.row.says)
    if answer.keep_year and "publish_year" in item.says:
        values.pop("publish_year", None)
    return replace(item, says={**item.says, **values}, trashed=False,
                   barcode=r.barcode or item.barcode)


def _skip(r, answer, item, same_title):
    if item is None:
        return _update(r, answer, item, same_title)
    return item if r.row.deleted else replace(item, trashed=False)


def _archive(r, answer, item, same_title):
    """An archive's Update: a restored item keeps its own details."""
    if item is not None and item.trashed and not r.row.deleted:
        return replace(item, trashed=False)
    return _update(r, answer, item, same_title)


def _run(rows, items, *, each=True, project=_update, **kw):
    pairs = FilePairs(_library(items), rows, (), each=each, project=project,
                      skip=project is _skip, **kw)
    return pairs.answers


def _after(rows, items, answers, project=_update):
    """The library once the file has landed, by the test's own hand."""
    out = {i.id: i for i in items}
    for r in rows:
        a = answers[r.pos]
        if a.aside:
            continue
        item = project(r, a, a.item, 0)
        if a.item is None:
            item = replace(item, id=max(out, default=0) + 1)
        out[item.id] = item
    return [out[i] for i in sorted(out)]


def _short(answers):
    return [answers[n].item.id if answers[n].item else answers[n].verdict for n in sorted(answers)]


def _same_again(rows, items, *, each=True, project=_update):
    """Import twice; the answers of the first, once the second agrees."""
    first = _run(rows, items, each=each, project=project)
    landed = _after(rows, items, first, project)
    second = _run(rows, landed, each=each, project=project)
    new = iter(i.id for i in landed if i.id not in {j.id for j in items})
    for r in rows:
        a, b = first[r.pos], second[r.pos]
        if a.aside:
            assert b.aside
        elif project is _skip:  # rows that say the same may change places
            assert b.item is not None
        else:
            assert b.item is not None and b.item.id == (a.item.id if a.item else next(new))
    assert _after(rows, landed, second, project) == landed
    return first


# The three groups the first trial of the rule did not import the same way
# twice: the items, the rows, whether every row is an item, and the answers now.
# The last group needs no setting aside: the row that contradicts nothing goes
# before the one that does.
UNSTABLE = {
    "three-rows-one-exact": (
        [{"publish_year": 2001, "trashed": True}, Q | {"publisher": "P1"},
         {"publisher": "P1", "owned": 0, "isbn": OTHER_BAD, "trashed": True}],
        [{"publish_year": 2001, "publisher": "P1", "owned": 0, "trashed": True},
         {"publish_year": 2019, "publisher": "P1", "owned": 0, "trashed": True},
         {"publish_year": 2001, "owned": 1, "isbn": OTHER_BAD}],
        True, ["unsure"] * 3),
    "two-deleted-rows": (
        [{"publisher": "P2", "owned": 0, "trashed": True}, {"publish_year": 2001}],
        [{"publish_year": 2019, "publisher": "P2", "owned": 1, "trashed": True},
         {"publish_year": 2019}, {"publish_year": 2019, "publisher": "P1", "trashed": True}],
        True, ["unsure"] * 3),
    "hand-made": (
        [{"publish_year": 2010, "publisher": "P1", "trashed": True}],
        [{"publish_year": 2001, "publisher": "P1"}, {"publish_year": 2010}, {"trashed": True}],
        False, ["repeat", 1, "deleted"]),
}


@pytest.mark.parametrize("items, rows, each, expected", UNSTABLE.values(), ids=UNSTABLE)
def test_the_trials_unstable_groups_are_answered_the_same_twice(items, rows, each, expected):
    # Deleted rows run last, as the CSV import runs them.
    got = _same_again(_rows(*sorted(rows, key=lambda d: bool(d.get("trashed")))),
                      _items(*items), each=each)
    assert _short(got) == expected


def _random_group(rng, *, least=1):
    def one():
        d = {}
        if rng.random() < .6:
            d["publish_year"] = rng.choice((2001, 2010, 2019))
        if rng.random() < .6:
            d["publisher"] = rng.choice(("P1", "P2"))
        if rng.random() < .3:
            d["owned"] = rng.choice((0, 1))
        if rng.random() < .15:
            d["isbn"] = rng.choice((BAD, OTHER_BAD))
        if rng.random() < .25:
            d["trashed"] = True
        return d
    return ([one() for _ in range(rng.randint(least, 3))],
            sorted((one() for _ in range(rng.randint(1, 3))), key=lambda d: "trashed" in d))


def test_no_random_group_changes_on_the_second_import():
    set_aside = 0
    for seed in range(5000):
        rng = random.Random(seed)
        items, rows = _random_group(rng)
        each, project = rng.random() < .6, rng.choice((_update, _skip))
        try:
            got = _same_again(_rows(*rows), _items(*items), each=each, project=project)
        except AssertionError as e:
            raise AssertionError(f"seed {seed}: {items} {rows} {each}") from e
        set_aside += any(a.aside for a in got.values())
    assert 0 < set_aside < 5000


def _import(rows, items, each, project, failing):
    """Run the rows one by one, the `failing` ones rolled back. The item each
    row wrote, None for a row that failed or was set aside, and the library
    afterwards."""
    pairs = FilePairs(_library(items), rows, (), each=each, project=project,
                      skip=project is _skip)
    out, did = {i.id: i for i in items}, []
    for r in rows:
        a = pairs.answers[r.pos]
        if a.aside:
            did.append(None)
        elif r.pos in failing:
            pairs.failed(r.pos)
            did.append(None)
        else:
            item = project(r, a, out[a.item.id] if a.item else None, 0)
            if a.item is None:
                item = replace(item, id=max(out, default=0) + 1)
            out[item.id] = item
            did.append(item.id)
    wrote = [d for d in did if d is not None]
    assert len(set(wrote)) == len(wrote)
    return did, [out[i] for i in sorted(out)]


def test_an_item_an_archive_restores_is_looked_at_once_more():
    """It keeps its own details, and the import after refreshes them. So the
    third import is the one to compare."""
    for seed in range(5000):
        items, rows = _random_group(random.Random(seed))
        rows, items = _rows(*rows), _items(*items)
        did = []
        for _ in range(3):
            wrote, items = _import(rows, items, True, _archive, ())
            did.append(wrote)
        assert did[0] == did[1] == did[2], f"seed {seed}"


@pytest.mark.parametrize("project", [_update, _skip])
def test_no_row_is_lost_when_others_fail(project):
    """Every row that did not fail wrote an item of its own or was set aside
    for a reason that is true: in a file whose rows are all items, one is new
    whenever nothing is left that it could be."""
    checked = {"items": 0, "books": 0}
    for seed in range(5000):
        rng = random.Random(seed)
        items, details = _random_group(rng, least=0)
        each = rng.random() < .6
        failing = {n for n in range(len(details)) if rng.random() < .4}
        rows, items = _rows(*details), _items(*items)
        did, landed = _import(rows, items, each, project, failing)
        where = f"seed {seed}: {items} {details} {each} {failing}"
        named = [r for r, d in zip(rows, did) if d is None and r.pos not in failing]
        if each and not items:
            assert not named, where
            checked["items"] += bool(failing)
        if not each and not items:
            # Each book of the file is there, unless all of its rows failed.
            books = {(r.row.refused, r.row.deleted) for r in rows if r.pos not in failing}
            live = any(not deleted for _, deleted in books)
            wanted = {b for b in books if not (b[1] and live)}
            assert len(landed) >= len(wanted), where
            checked["books"] += bool(failing and wanted)
    assert min(checked.values()) > 100, checked


@pytest.mark.parametrize("project", [_update, _skip])
def test_an_item_whose_identifier_row_fails_is_as_if_that_row_were_not_there(project):
    """The rows after it get the answers they get in a file without it."""
    moved = 0
    for seed in range(3000):
        rng = random.Random(seed)
        items, details = _random_group(rng)
        each = rng.random() < .6
        items, rows = _items(*items), _rows(*details)
        for r in rows:
            r.pos += 1
        found = rng.choice(items)
        pairs = FilePairs(_library(items), rows, [Settled(0, KEY, found)], each=each,
                          project=project, skip=project is _skip)
        before = _short(pairs.answers)
        pairs.failed(0)
        alone = _short(_run(rows, items, each=each, project=project))
        assert _short(pairs.answers) == alone, f"seed {seed}: {items} {details} {each} {found.id}"
        moved += before != alone
    assert moved > 100


class TestRowsAnIdentifierDecides:
    def test_an_item_it_found_leaves_the_pairing_and_counts_as_an_edition(self):
        items = _items(P, Q)
        settled = [Settled(0, KEY, items[0])]
        [row] = _rows(P)
        row.pos = 1
        got = FilePairs(_library(items), [row], settled, each=True, project=_update).answers
        assert got[1].verdict == "unsure"
        # Alone, the same row is the one item left.
        assert _short(_run(_rows(P), items[1:])) == [2]

    def test_a_new_item_it_makes_counts_until_its_row_fails(self):
        [row] = _rows(P)
        row.pos = 1
        pairs = FilePairs(_library(_items(Q)), [row], [Settled(0, KEY, None)],
                          each=True, project=_update)
        assert pairs.answers[1].verdict == "unsure"
        pairs.failed(0)
        assert _short(pairs.answers) == [1]

    @staticmethod
    def _repeats(count, *, keys=None):
        """`count` rows with one new barcode, then a row with the title alone."""
        [row] = _rows(P)
        row.pos = count
        settled = [Settled(n, (keys or {}).get(n, KEY), None, follows=n - 1 if n else None)
                   for n in range(count)]
        return FilePairs(_library(_items(Q)), [row], settled, each=True, project=_update)

    @pytest.mark.parametrize("count, failing, known", [
        (3, [], 1), (3, [1], 1),            # the first row still makes the one item
        (2, [0], 1), (3, [0], 1),           # the next row makes it instead
        (3, [0, 1], 1), (3, [0, 1, 2], 0),
    ])
    def test_a_repeated_new_barcode_is_one_item_until_all_its_rows_fail(self, count, failing, known):
        pairs = self._repeats(count)
        for pos in failing:
            pairs.failed(pos)
        assert pairs._known(pairs._titles[KEY]) == (known, False)
        assert _short(pairs.answers) == (["unsure"] if known else [1])

    def test_a_second_title_on_the_barcode_is_paired_again_when_the_first_row_fails(self):
        pairs = self._repeats(2, keys={0: ("other", "a", "book")})
        # The barcode's item is the other title's, so this row has the one here.
        assert _short(pairs.answers) == [1]
        pairs.failed(0)
        assert _short(pairs.answers) == ["unsure"]

    def test_a_row_that_has_run_keeps_its_answer_when_a_barcode_row_fails(self):
        rows = _rows(P, P)
        rows[0].pos, rows[1].pos = 0, 3
        settled = [Settled(1, ("other", "a", "book"), None), Settled(2, KEY, None, follows=1)]
        pairs = FilePairs(_library(_items({}, {})), rows, settled, each=True, project=_update)
        first = pairs.answers[0]
        assert first.item is not None
        pairs.failed(1)
        assert pairs.answers[0] is first

    def test_an_item_stays_out_while_another_row_holds_it(self):
        items = _items(P)
        [row] = _rows(P)
        row.pos = 2
        pairs = FilePairs(_library(items), [row], [Settled(0, KEY, items[0]), Settled(1, KEY, items[0])],
                          each=True, project=_update)
        assert pairs.answers[2].verdict == "new"
        pairs.failed(0)
        assert pairs.answers[2].verdict == "new"
        pairs.failed(1)
        assert _short(pairs.answers) == [1]

    def test_a_barcode_in_trash_waits_for_a_live_item_of_the_title(self):
        gone, live = _items({"upc": "1", "trashed": True}, {})
        [row] = _rows({"upc": "1"})
        row.in_trash = gone
        for items, expected in (([gone, live], 2), ([gone], 1)):
            got = FilePairs(_library(items), [row], (), each=True, project=_update).answers
            assert _short(got) == [expected]

    def test_a_second_row_with_one_new_asin_waits_for_the_first_to_fail(self):
        rows = [FileRow(n, KEY, Row(says({"asin": "B0AAAAAAA1"}), stamps=True)) for n in (0, 1)]
        rows[1].follows = 0
        pairs = FilePairs(_library(_items({}, {})), rows, (), each=True, project=_update)
        assert _short(pairs.answers) == [1]
        pairs.failed(0)
        assert pairs.answers[1].item.id == 1

    @staticmethod
    def _asins(count, items=(), *, keys=None):
        """`count` rows with one new ASIN, then a row with the title alone."""
        rows = [FileRow(n, (keys or {}).get(n, KEY), Row(says({"asin": "B0AAAAAAA1"}), stamps=True),
                        follows=n - 1 if n else None) for n in range(count)]
        [alone] = _rows(P)
        alone.pos = count
        return FilePairs(_library(items), [*rows, alone], (), each=True, project=_update)

    @pytest.mark.parametrize("count, failing", [
        (count, failing) for count in (3, 4) for size in range(count + 1)
        for failing in itertools.combinations(range(count), size)])
    def test_a_repeated_new_asin_waits_for_every_earlier_row(self, count, failing):
        """The rows that are left are one book, whichever of them fail, so the
        title alone is the other book. Once they all fail it is the only one."""
        pairs, held = self._asins(count), self._asins(count, _items(Q))
        for pos in failing:
            pairs.failed(pos)
            held.failed(pos)
        assert pairs.answers[count].verdict == "new"
        assert held.answers[count].verdict == ("match" if len(failing) == count else "new")

    def test_a_second_title_on_the_asin_waits_for_the_first_titles_rows(self):
        other = ("other", "a", "book")
        for failing in ([1], [0, 1]):  # rows fail in the order of the file
            pairs = self._asins(3, keys={0: other, 1: other})
            for pos in failing:
                assert 2 not in pairs.answers
                pairs.failed(pos)
            # While the other title's first row stands, it makes the ASIN's item.
            assert (2 in pairs.answers) == (failing == [0, 1])
        assert pairs.answers[2].verdict == "new"


def test_alike_rows_may_change_places_where_a_match_writes_nothing():
    """The new item agrees with both rows better than the old one, so the next
    import swaps them. In Skip mode that changes nothing."""
    rows = _rows({"source": "manual"}, {"source": "manual"})
    items = _items({"source": "other"})
    assert _short(_same_again(rows, items, project=_skip)) == [1, "new"]


class TestAFailedRow:
    def test_its_item_goes_to_the_next_row_of_the_title(self):
        pairs = FilePairs(_library(_items({})), _rows(P, Q), (), each=True, project=_update)
        assert _short(pairs.answers) == [1, "new"]
        pairs.failed(0)
        assert pairs.answers[1].item.id == 1

    def test_its_place_as_the_one_book_is_free(self):
        pairs = FilePairs(_library([]), _rows(P, Q, P), (), each=False, project=_update)
        assert _short(pairs.answers) == ["new", "repeat", "repeat"]
        pairs.failed(0)
        assert _short(pairs.answers)[1:] == ["new", "repeat"]
        pairs.failed(1)
        assert pairs.answers[2].verdict == "new"

    def test_a_row_that_has_run_keeps_its_answer(self):
        pairs = FilePairs(_library(_items({}, {})), _rows(P, Q, P), (), each=True, project=_update)
        first = pairs.answers[0]
        assert _short(pairs.answers) == [1, 2, "new"]
        pairs.failed(1)
        assert pairs.answers[0] is first
        assert pairs.answers[2].item.id == 2

    @pytest.mark.parametrize("each, expected", [(False, ["new", "repeat"]), (True, ["new", "new"])])
    def test_a_row_that_is_sure_to_fail_takes_nothing_from_another(self, each, expected):
        rows = _rows(P, Q)
        rows[1].doomed = True
        got = _run(rows, [], each=each)
        assert _short(got) == expected
        rows = _rows(P, Q)
        rows[1].doomed = True
        # It agrees best, and still the good row gets the item. A match it will
        # never write is not reported as one: it goes on to its own refusal.
        assert _short(_run(rows, _items(Q), each=False)) == [1, "new"]


@pytest.mark.parametrize("row", [P, {**P, "trashed": True}, {**P, "isbn": BAD}])
@pytest.mark.parametrize("item", [None, {}, Q, {**Q, "trashed": True}, {**P, "isbn": BAD},
                                  {"isbn": OTHER_BAD}, {"isbn": BAD, "trashed": True}])
@pytest.mark.parametrize("each", [True, False])
@pytest.mark.parametrize("project", [_update, _skip])
def test_one_row_and_one_item_need_no_check(monkeypatch, row, item, each, project):
    """`_holds` lets them through unlooked at, and the second import agrees."""
    with monkeypatch.context() as m:
        m.setattr(FilePairs, "_land", lambda *a: pytest.fail("checked"))
        _run(_rows(row), _items(*([] if item is None else [item])), each=each, project=project)
    _same_again(_rows(row), _items(*([] if item is None else [item])), each=each, project=project)


class TestTheLibrary:
    def test_it_holds_live_and_trashed_items_of_this_household_only(self, db):
        live = _insert_item(db, title="Twin", authors="A", isbn=None)
        gone = _insert_item(db, title="twin", authors="a", isbn=BAD)
        item_write.trash_item(db, gone)
        db.commit()
        other = db.execute("INSERT INTO households (name) VALUES ('Other')").lastrowid
        db.commit()
        with household.household_scope(other), get_db() as conn:
            item_write.insert_item(conn, title="Twin", authors="A")
        with get_db() as conn:
            library = read_library(conn)
        assert [(i.id, i.trashed, i.refused) for i in library.by_title[KEY]] == [
            (live, False, None), (gone, True, BAD)]
        assert set(library.keys) == {live, gone}

    @pytest.mark.parametrize("pad", [" ", "\t", "\u00a0", "\n"])
    def test_outer_white_space_of_any_kind_is_no_difference(self, db, pad):
        item = _insert_item(db, title=f"Twin{pad}", authors=f"{pad}A", isbn=f"{BAD}{pad}")
        db.commit()
        library = read_library(db)
        assert [(i.id, i.refused) for i in library.by_title[KEY]] == [(item, BAD)]
        assert library.same_title("Twin", "A", "book", BAD) == 1

    def test_it_reads_what_the_rule_compares(self, db):
        shelf = _insert_location(db, "Den")
        _insert_item(db, title="Twin", authors="A", isbn=None, owned=0, wishlisted=True,
                     location_id=shelf, publish_year="2001-03-04", language="en",
                     upc="5012345678900")
        db.commit()
        [item] = read_library(db).by_title[KEY]
        assert item.says == {
            "owned": False, "wishlisted": True, "location": "den", "publish_year": 2001,
            "language": "en", "source": item.says["source"], "upc": "5012345678900"}
        assert item.barcode == "5012345678900"

    def test_a_bound_leaves_out_newer_items(self, db):
        first = _insert_item(db, title="Twin", authors="A", isbn=None)
        _insert_item(db, title="Twin", authors="A", isbn=None)
        db.commit()
        assert list(read_library(db, first).keys) == [first]

    def test_same_title_counts_what_a_record_could_be(self, db):
        for isbn in (None, BAD, OTHER_BAD, "9780441013593"):
            _insert_item(db, title="Twin", authors="A", isbn=isbn)
        db.commit()
        library = read_library(db)
        assert library.same_title("twin", "a", "book", None) == 1
        assert library.same_title("twin", "a", "book", BAD) == 2
        assert library.same_title("twin", "a", "dvd", BAD) == 0

    def test_an_identifier_is_looked_up_exactly_and_live_first(self):
        gone, live = _items({"upc": "1", "trashed": True}, {"upc": "1"})
        library = _library([gone, live])
        assert library.holding("upc", "1", "book") is live
        assert library.holding("upc", "01", "book") is None
        assert library.holding("upc", "1", "dvd") is None


def test_text_that_is_a_valid_isbn_is_not_refused_text():
    assert import_pairs.refused_text(f" {BAD}\t") == BAD
    assert import_pairs.refused_text("978-0-441-01359-3") is None
    assert import_pairs.refused_text(" ") is None
    assert title_pairs.UNSURE == "unsure"
