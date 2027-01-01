"""Cross-library `search` and `owners` (`app/services/cross_library.py`).

Libraries 2 and 3 are seeded on an unscoped connection, committed before the
helper opens its own (G48). Only real media types are used (G140).
"""

import sqlite3

import pytest

from app import household
from app.auth import resolve_memberships
from app.database import get_db
from app.services import cross_library
from app.services import upc as upc_svc
from tests.conftest import _add_member, _create_user, _insert_item


@pytest.fixture
def owner():
    return _create_user("dana", "password123", "Dana", "admin")


def _user(user_id, active=1):
    with household.household_scope(None), get_db() as db:
        return {"id": user_id, **resolve_memberships(db, user_id, active)}


def _libs(user_id, *ids):
    with household.household_scope(None), get_db() as db:
        for hid in ids:
            db.execute("INSERT INTO households (id, name) VALUES (?, ?)", (hid, f"Lib{hid}"))
            _add_member(db, user_id, household_id=hid, role="member")


def _put(hid, **kw):
    with household.household_scope(None), get_db() as db:
        kw.setdefault("title", "Seed")
        _insert_item(db, household_id=hid, **kw)


@pytest.mark.parametrize("field,value,q", [
    ("title", "Zebra Chronicles", "zebra"),
    ("authors", "Ursula Quimby", "quimby"),
    ("isbn", "9781111111113", "1111111"),
    ("upc", "0123456789012", "3456789"),
    ("narrator", "Narrator Nobody", "nobody"),
    ("asin", "B00XASIN99", "xasin99"),
    ("original_title", "Titre Originel", "originel"),
])
def test_search_hits_each_browse_column(owner, field, value, q):
    _libs(owner["id"], 2)
    kw = {"title": "Plain", "isbn": "9782222222220", field: value}
    _put(2, **kw)
    [group] = cross_library.search(_user(owner["id"]), q)
    assert group["id"] == 2 and group["name"] == "Lib2"
    assert len(group["rows"]) == 1


def test_search_excludes_wishlist_private_and_trashed(owner):
    _libs(owner["id"], 2)
    _put(2, title="Needle Visible", isbn="9783333333331")
    _put(2, title="Needle Wish", isbn="9783333333348", owned=0)
    _put(2, title="Needle Private", isbn="9783333333355", visibility="private")
    _put(2, title="Needle Trashed", isbn="9783333333362", deleted_at="2026-01-01 00:00:00")
    [group] = cross_library.search(_user(owner["id"]), "needle")
    assert [r["title"] for r in group["rows"]] == ["Needle Visible"]
    assert group["more"] == 0


def test_search_caps_at_five_with_more_and_orders_by_title(owner):
    _libs(owner["id"], 2)
    for n in range(7):
        _put(2, title=f"Cap {chr(ord('g') - n)}", isbn=f"97844444444{n}0"[:13])
    [group] = cross_library.search(_user(owner["id"]), "cap")
    assert len(group["rows"]) == 5 and group["more"] == 2
    titles = [r["title"] for r in group["rows"]]
    assert titles == sorted(titles, key=str.lower)


def test_search_shapes_and_empty_libraries(owner):
    _libs(owner["id"], 2, 3)
    _put(2, title="Shape One", authors="A B", isbn="9785555555556")
    _put(3, title="Other", isbn="9785555555563")
    groups = cross_library.search(_user(owner["id"]), "shape")
    assert [set(g) for g in groups] == [{"id", "name", "rows", "more"}]
    assert set(groups[0]["rows"][0]) == {"title", "authors", "media_type"}


def test_search_the_q_condition_is_browses_own_item_search(owner):
    """R8a: the call shape is `item_search(q) -> (sql, params)`: seven for the
    text as typed and one for each main word (`word_search`). Browse's own `q`
    adds one for the articles of an issue, which this search leaves out. The condition
    carries no `ESCAPE` (that is Browse's own, unchanged behaviour), so a `%`
    is a wildcard here exactly as it is on the active grid: `q=%` matches every
    owned public row, and still no private one."""
    from app.browse_filters import BY_NAME, item_search

    sql, params = item_search("x")
    assert sql.count("?") == len(params) == 7 + 1
    browse_sql, browse_params = BY_NAME["q"].condition("x")
    assert sql in browse_sql and browse_params == params + ["%x%"]
    _libs(owner["id"], 2)
    _put(2, title="Plain Title", isbn="9786666666665")
    _put(2, title="Hidden Title", isbn="9786666666672", visibility="private")
    user = _user(owner["id"])
    assert cross_library.search(user, "%zzz%") == []
    [group] = cross_library.search(user, "%")
    assert [r["title"] for r in group["rows"]] == ["Plain Title"]


def test_search_passes_q_to_the_condition_unstripped(owner):
    """The cross-library condition takes `q` exactly as Browse's does, so a
    leading space finds the same rows in both places. It is part of the typed
    text and no part of a word."""
    from app.browse_filters import BY_NAME

    _libs(owner["id"], 2)
    _put(2, title="Zebra Crossing", isbn="9786666666689")
    user = _user(owner["id"])
    _put(2, title="Azebra", isbn="9786666666696")  # "zebra" only inside a word
    for q, titles in ((" zebra", ["Zebra Crossing"]), ("zebra", ["Zebra Crossing", "Azebra"])):
        [group] = cross_library.search(user, q)
        assert [r["title"] for r in group["rows"]] == titles
        with household.household_scope(2), get_db() as db:
            where, params = BY_NAME["q"].condition(q)
            found = {r["title"] for r in db.execute(f"SELECT i.title FROM items_live i WHERE {where}", params)}
        assert found == set(titles)


def test_search_reads_rows_and_count_in_one_statement(owner, monkeypatch):
    """A trash committed between two reads would make `more` negative; one
    `SELECT` per library on `items_live` leaves no gap to commit into."""
    _libs(owner["id"], 2)
    for n in range(7):
        _put(2, title=f"Snap {n}", isbn=f"97866666667{n}0"[:13])
    import contextlib

    seen = []
    real = cross_library.get_db

    @contextlib.contextmanager
    def traced():
        with real() as db:
            db.set_trace_callback(seen.append)
            yield db

    monkeypatch.setattr(cross_library, "get_db", traced)
    [group] = cross_library.search(_user(owner["id"]), "snap")
    assert group["more"] == 2
    assert len([s for s in seen if "items_live" in s]) == 1


def test_search_blank_q_never_calls_find(owner, monkeypatch):
    calls = []
    monkeypatch.setattr(cross_library, "find", lambda *a, **k: calls.append(1) or [])
    for q in ("", "   ", None):
        assert cross_library.search(_user(owner["id"]), q) == []
    assert calls == []


ISBN = "9787777777774"
COPY = "9780306406157"  # a scannable shape that only a copy label holds


def test_owners_key_shapes(owner):
    _libs(owner["id"], 2)
    user = _user(owner["id"])
    _put(2, title="Book", isbn=ISBN, media_type="book")
    upc = upc_svc.normalize_upc("036000291452")  # G130
    _put(2, title="Disc", isbn=None, upc=upc, media_type="dvd")
    assert cross_library.owners(user, isbn=ISBN, media_type="book") == ["Lib2"]
    assert cross_library.owners(user, isbn=ISBN) == ["Lib2"]
    assert cross_library.owners(user, upc=upc) == ["Lib2"]
    assert cross_library.owners(user, barcode=ISBN) == ["Lib2"]
    assert cross_library.owners(user, barcode="036000291452") == ["Lib2"]
    assert cross_library.owners(user) == []


def test_owners_media_type_miss_but_barcode_hit(owner):
    _libs(owner["id"], 2)
    _put(2, title="Audio", isbn=ISBN, media_type="audiobook")
    user = _user(owner["id"])
    assert cross_library.owners(user, isbn=ISBN, media_type="book") == []
    assert cross_library.owners(user, barcode=ISBN) == ["Lib2"]


def test_owners_never_reads_a_periodical_carrier(owner):
    """A 977 carrier never identifies an issue, even one filed by hand as a UPC."""
    _libs(owner["id"], 2)
    carrier = "9771234567003"  # valid 977 EAN-13 (ISSN 1234-5679)
    _put(2, title="Hand-filed Magazine", isbn=None, upc=carrier, media_type="book")
    user = _user(owner["id"])
    assert cross_library.owners(user, barcode=carrier) == []
    assert cross_library.owners(user, barcode=carrier + "05") == []  # with an add-on
    # the same row is still found by its own key: the miss is the 977 rule, not the data
    assert cross_library.owners(user, upc=carrier) == ["Lib2"]


def test_owners_never_matches_a_copy_barcode(owner):
    _libs(owner["id"], 2)
    with household.household_scope(None), get_db() as db:
        iid = _insert_item(db, title="Copied", isbn=ISBN, household_id=2)
        db.execute("INSERT INTO item_copies (item_id, copy_number, copy_barcode) VALUES (?, 1, ?)",
                   (iid, COPY))
    assert cross_library.owners(_user(owner["id"]), barcode=COPY) == []


def test_owners_excludes_unowned_private_trashed_and_orders_by_id(owner):
    _libs(owner["id"], 2, 3, 4)
    _put(4, title="A", isbn=ISBN)
    _put(2, title="B", isbn=ISBN)
    _put(3, title="C", isbn=ISBN, owned=0)
    user = _user(owner["id"])
    assert cross_library.owners(user, isbn=ISBN) == ["Lib2", "Lib4"]
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE items SET visibility='private' WHERE household_id=2")
        db.execute("UPDATE items SET deleted_at='2026-01-01 00:00:00' WHERE household_id=4")
    assert cross_library.owners(user, isbn=ISBN) == []


def test_owners_no_key_opens_no_connection(owner, monkeypatch):
    calls = []
    monkeypatch.setattr(cross_library, "find", lambda *a, **k: calls.append(1) or [])
    assert cross_library.owners(_user(owner["id"])) == []
    assert cross_library.owners(_user(owner["id"]), barcode="not a code") == []
    assert calls == []


def test_owners_swallows_sqlite_error_only(owner, monkeypatch, caplog):
    calls = []

    def boom(user, fn):
        calls.append(1)
        raise sqlite3.OperationalError("locked secret-title")

    monkeypatch.setattr(cross_library, "find", boom)
    with caplog.at_level("WARNING"):
        assert cross_library.owners(_user(owner["id"]), isbn=ISBN) == []
    assert calls  # G115: the stub was reached
    assert ISBN not in caplog.text and "secret-title" not in caplog.text
    assert len(caplog.records) == 1

    def bad(user, fn):
        raise ValueError("x")

    monkeypatch.setattr(cross_library, "find", bad)
    with pytest.raises(ValueError):
        cross_library.owners(_user(owner["id"]), isbn=ISBN)
