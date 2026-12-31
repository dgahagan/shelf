"""Other libraries' owned codes in the Store Mode dataset (`elsewhere`).

`/api/store/data` carries `elsewhere`: one `{"name", "codes"}` entry per other
library of the user's that owns a coded item, from `cross_library.owned_codes`.
Libraries 2 and 3 are seeded on an unscoped connection and committed before the
request (G48); every seed names its `household_id=` (G200). ISBNs are
checksum-valid, so the 13/10 conversions match real barcodes.
"""

import logging
import sqlite3
from contextlib import contextmanager

import pytest

from app import household
from app.auth import resolve_memberships
from app.database import get_db
from app.services import cross_library
from app.services import isbn as isbn_svc
from tests.conftest import _add_member, _insert_item

LOGGER = "app.services.cross_library"


def _isbn(n: int) -> str:
    """A valid ISBN-13 in a range no other fixture uses."""
    body = f"978000078{n:03d}"
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(body))
    return body + str((10 - total % 10) % 10)


def _ten(isbn13: str) -> str:
    return isbn_svc.isbn13_to_isbn10(isbn13)


def _libraries(*names, start=2):
    """Libraries `start`, `start + 1`, ... named in order."""
    with household.household_scope(None), get_db() as db:
        for hid, name in enumerate(names, start=start):
            db.execute("INSERT INTO households (id, name) VALUES (?, ?)", (hid, name))


def _join(user_id, hid, role="member"):
    with household.household_scope(None), get_db() as db:
        _add_member(db, user_id, household_id=hid, role=role)


def _put(hid, **kw):
    """One row in library `hid`, on its own committed connection."""
    kw.setdefault("title", "Seed")
    kw.setdefault("isbn", None)
    with household.household_scope(None), get_db() as db:
        return _insert_item(db, household_id=hid, **kw)


def _data(client):
    resp = client.get("/api/store/data")
    assert resp.status_code == 200
    return resp.json()


def _user(user_id, active=1):
    with household.household_scope(None), get_db() as db:
        return {"id": user_id, **resolve_memberships(db, user_id, active)}


def _library_1_name():
    with household.household_scope(None), get_db() as db:
        return db.execute("SELECT name FROM households WHERE id = 1").fetchone()[0]


@pytest.fixture
def two_libs(admin_client, admin_user):
    """The admin is in library 1 (active) and library 2 ("Second")."""
    _libraries("Second")
    _join(admin_user["id"], 2)
    return admin_client


# --- shape and content -----------------------------------------------------

def test_one_library_user_gets_an_empty_list(admin_client):
    _put(1, title="Mine", isbn=_isbn(1))
    data = _data(admin_client)
    assert data["elsewhere"] == []
    assert data["count"] == 1


def test_key_order(two_libs):
    assert list(_data(two_libs)) == [
        "generated_at", "household_id", "user_id", "barcodes", "price_links", "count", "items", "trashed", "elsewhere"]


def test_other_librarys_owned_public_item_is_listed_by_name(two_libs):
    code = _isbn(2)
    _put(2, title="Their Secret Title", isbn=code)
    data = _data(two_libs)
    assert data["elsewhere"] == [{"name": "Second", "codes": sorted([code, _ten(code)])}]
    assert all(set(e) == {"name", "codes"} for e in data["elsewhere"])
    assert "Their Secret Title" not in str(data)


def test_owned_only_not_private_not_trashed(two_libs):
    owned, private, trashed, wished, neither = (_isbn(n) for n in range(10, 15))
    _put(2, isbn=owned)
    _put(2, isbn=private, visibility="private")
    _put(2, isbn=trashed, deleted_at="2026-01-01 00:00:00")
    _put(2, isbn=wished, owned=0, wishlisted=True)
    _put(2, isbn=neither, owned=0)
    _put(2, title="No ISBN", isbn=None)
    assert _data(two_libs)["elsewhere"] == [
        {"name": "Second", "codes": sorted([owned, _ten(owned)])}]


def test_a_library_whose_only_owned_item_has_no_isbn_is_omitted(two_libs):
    _put(2, title="No ISBN", isbn=None)
    assert _data(two_libs)["elsewhere"] == []


def test_another_librarys_disc_gives_its_barcodes_and_no_title(two_libs):
    _put(2, title="Their Secret Film", media_type="dvd", upc="0085391163725", disc_format="bluray")
    _put(2, title="Private Film", media_type="dvd", upc="5051892007191", visibility="private")
    _put(2, title="Wished Film", media_type="cd", upc="4005556208166", owned=0, wishlisted=True)
    _put(2, title="Magazine", media_type="magazine", upc="9771234567003")
    data = _data(two_libs)
    assert data["elsewhere"] == [{"name": "Second", "codes": ["0085391163725", "085391163725"]}]
    assert "Film" not in str(data)


def test_private_item_is_absent_even_for_the_other_librarys_owner(admin_client, admin_user):
    _libraries("Second")
    _join(admin_user["id"], 2, role="owner")
    private = _isbn(20)
    _put(2, isbn=private, visibility="private")
    assert _data(admin_client)["elsewhere"] == []


def test_active_library_items_never_reach_elsewhere(two_libs):
    """Own items, private or not, are in `items`; no entry names library 1."""
    own_public, own_private, theirs = _isbn(30), _isbn(31), _isbn(32)
    _put(1, title="Mine Public", isbn=own_public)
    _put(1, title="Mine Private", isbn=own_private, visibility="private")
    _put(2, isbn=theirs)
    data = _data(two_libs)
    assert {i["title"] for i in data["items"]} == {"Mine Public", "Mine Private"}
    assert [e["name"] for e in data["elsewhere"]] == ["Second"]
    assert _library_1_name() not in [e["name"] for e in data["elsewhere"]]
    codes = {c for e in data["elsewhere"] for c in e["codes"]}
    assert codes == {theirs, _ten(theirs)}


def test_a_library_the_user_is_not_in_never_appears(two_libs):
    _libraries("Third", start=3)
    _put(2, isbn=_isbn(40))
    _put(3, isbn=_isbn(41))
    assert [e["name"] for e in _data(two_libs)["elsewhere"]] == ["Second"]


def test_removed_membership_stops_on_the_next_request(two_libs, admin_user):
    _put(2, isbn=_isbn(50))
    assert [e["name"] for e in _data(two_libs)["elsewhere"]] == ["Second"]
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ? AND household_id = 2",
                   (admin_user["id"],))
    assert _data(two_libs)["elsewhere"] == []


def test_isbn10_only_row_yields_both_forms(two_libs):
    code = _isbn(60)
    _put(2, isbn=None, isbn10=_ten(code))
    assert _data(two_libs)["elsewhere"] == [
        {"name": "Second", "codes": sorted([code, _ten(code)])}]


def test_malformed_isbn13_in_another_library_does_not_500(two_libs):
    bad = "97800000X0001"
    _put(2, isbn=bad)
    assert _data(two_libs)["elsewhere"] == [{"name": "Second", "codes": [bad]}]


def test_libraries_in_id_order_with_codes_unioned(admin_client, admin_user):
    _libraries("Second", "Third")
    _join(admin_user["id"], 2)
    _join(admin_user["id"], 3)
    a, b = _isbn(70), _isbn(71)
    _put(3, isbn=a)
    _put(2, isbn=b)
    _put(2, title="Dup", isbn=a)
    assert _data(admin_client)["elsewhere"] == [
        {"name": "Second", "codes": sorted([a, _ten(a), b, _ten(b)])},
        {"name": "Third", "codes": sorted([a, _ten(a)])},
    ]


def test_viewer_in_the_active_library_still_gets_elsewhere(viewer_client, viewer_user):
    _libraries("Second")
    _join(viewer_user["id"], 2)
    code = _isbn(80)
    _put(2, isbn=code)
    assert _data(viewer_client)["elsewhere"] == [
        {"name": "Second", "codes": sorted([code, _ten(code)])}]


# --- helper level ----------------------------------------------------------

def test_owned_codes_reads_nothing_for_a_public_request(admin_user):
    _libraries("Second")
    _join(admin_user["id"], 2)
    _put(2, isbn=_isbn(90))
    user = _user(admin_user["id"])
    assert cross_library.owned_codes(user)  # the seed is visible outside the guard
    with household.public_scope():
        assert cross_library.owned_codes(user) == []
    assert cross_library.owned_codes(None) == []


# --- failure paths (G47, G115: every raising stub records its calls) ----------

def _two_others(admin_user):
    """Libraries 2 and 3, each owning one coded item the admin can see."""
    _libraries("Second", "Third")
    _join(admin_user["id"], 2)
    _join(admin_user["id"], 3)
    two, three = _isbn(100), _isbn(101)
    _put(2, title="Two Secret", isbn=two)
    _put(3, title="Three Secret", isbn=three)
    return two, three


def _break_library_2(monkeypatch):
    """`execute` on library 2's scoped connection raises; library 3 reads normally."""
    calls = []
    real = cross_library.get_db

    class Proxy:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, *a, **kw):
            if household.current_household.get() == 2:
                calls.append(2)
                raise sqlite3.OperationalError("database is locked")
            return self._conn.execute(*a, **kw)

    @contextmanager
    def wrapped():
        with real() as conn:
            yield Proxy(conn)

    monkeypatch.setattr(cross_library, "get_db", wrapped)
    return calls


def _assert_one_quiet_warning(caplog, *secrets):
    records = [r for r in caplog.records if r.name == LOGGER]
    assert len(records) == 1 and records[0].levelno == logging.WARNING
    text = records[0].getMessage()
    for s in secrets:
        assert s not in text


def test_one_failed_library_is_left_out_of_the_helper(admin_user, monkeypatch, caplog):
    two, three = _two_others(admin_user)
    calls = _break_library_2(monkeypatch)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        out = cross_library.owned_codes(_user(admin_user["id"]))
    assert calls == [2]
    assert out == [{"name": "Third", "codes": sorted([three, _ten(three)])}]
    _assert_one_quiet_warning(caplog, "Second", "Third", "Two Secret", two, _ten(two), three)


def test_one_failed_library_leaves_the_dataset_whole(admin_client, admin_user, monkeypatch, caplog):
    two, three = _two_others(admin_user)
    _put(1, title="Mine", isbn=_isbn(102))
    calls = _break_library_2(monkeypatch)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        data = _data(admin_client)
    assert calls == [2]
    assert [i["title"] for i in data["items"]] == ["Mine"] and data["count"] == 1
    assert data["elsewhere"] == [{"name": "Third", "codes": sorted([three, _ten(three)])}]
    _assert_one_quiet_warning(caplog, "Second", "Third", "Two Secret", two, three)


def test_a_failed_open_gives_no_entries_and_one_warning(admin_client, admin_user,
                                                        monkeypatch, caplog):
    two, three = _two_others(admin_user)
    _put(1, title="Mine", isbn=_isbn(103))
    calls = []

    def broken(user, fn):
        calls.append(user["id"])
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(cross_library, "find", broken)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert cross_library.owned_codes(_user(admin_user["id"])) == []
    assert calls
    _assert_one_quiet_warning(caplog, "Second", "Third", two, three)

    caplog.clear()
    calls.clear()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        data = _data(admin_client)
    assert calls
    assert data["elsewhere"] == [] and [i["title"] for i in data["items"]] == ["Mine"]
    _assert_one_quiet_warning(caplog, "Second", "Third", two, three)


def test_a_non_sqlite_error_propagates(admin_user, monkeypatch):
    _two_others(admin_user)
    calls = []

    def bad(user, fn):
        calls.append(1)
        raise ValueError("x")

    monkeypatch.setattr(cross_library, "find", bad)
    with pytest.raises(ValueError):
        cross_library.owned_codes(_user(admin_user["id"]))
    assert calls
