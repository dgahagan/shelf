"""The notice bell: who has which notice, what lights the dot, what opening
marks as seen, and the route and page around it.

Seeds are committed on their own connection before a reader opens one (G48),
and each reader's connection is opened inside its library's scope (G174).
"""

import json
import re
import sqlite3
from contextlib import contextmanager
from html import unescape

import pytest

from app import features, household, version
from app.auth import resolve_memberships
from app.database import get_db, set_setting
from app.services import notices, price_alerts, release_radar, update_check, user_settings
from app.version import Build
from tests.conftest import (
    _add_member,
    _create_reader,
    _create_user,
    _insert_borrow_request,
    _insert_borrower,
    _insert_item,
    signed_in,
)

BUILD = Build("1.0.0", True, ())
ALL = {"requests", "overdue", "lent_soon", "borrowed", "price", "releases", "updated", "version", "trash", "covers"}
SERVER = {"updated", "version"}


# --- Seeds. Each returns the id its notice is known by. ---


@contextmanager
def _seed():
    with household.household_scope(None), get_db() as db:
        yield db


def _item(db, title, hid=1, **kw):
    kw = {"cover_path": "c.jpg", "isbn": None, **kw}
    return _insert_item(db, title=title, household_id=hid, **kw)


def _request(requester, hid=1, title="Asked for"):
    with _seed() as db:
        return _insert_borrow_request(db, _item(db, title, hid), requester["id"], household_id=hid)


def _loan(due=None, out=1, hid=1, title="Lent"):
    """A loan made `out` days ago, due `due` days from today."""
    with _seed() as db:
        borrower = _insert_borrower(db, f"Bo {db.execute('SELECT COUNT(*) FROM borrowers').fetchone()[0]}")
        return db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out, due_date) "
            "VALUES (?, ?, datetime('now', ?), "
            + ("NULL)" if due is None else "date('now', 'localtime', ?))"),
            (_item(db, title, hid), borrower, f"-{out} days") + (() if due is None else (f"{due} days",)),
        ).lastrowid


def _borrowing(due=None, since=1, hid=1, title="Borrowed"):
    """Something the library borrowed `since` days ago, due `due` days from today."""
    with _seed() as db:
        return db.execute(
            "INSERT INTO borrowings (item_id, lender, borrowed_on, due_date) "
            "VALUES (?, 'City library', date('now', 'localtime', ?), "
            + ("NULL)" if due is None else "date('now', 'localtime', ?))"),
            (_item(db, title, hid, owned=0), f"-{since} days") + (() if due is None else (f"{due} days",)),
        ).lastrowid


def _drop(title="Wanted", hid=1, prices=(20.0, 10.0)):
    with _seed() as db:
        item = _item(db, title, hid, owned=0, wishlisted=True)
        for price in prices:
            last = db.execute("INSERT INTO price_history (item_id, price) VALUES (?, ?)", (item, price)).lastrowid
    return last


def _release(n=1, hid=1):
    with _seed() as db:
        watch = db.execute(
            "INSERT INTO release_watches (series_name, household_id) VALUES (?, ?) "
            "ON CONFLICT DO UPDATE SET check_state = NULL RETURNING id", (f"Series {hid}", hid)).fetchone()[0]
        return db.execute("INSERT INTO upcoming_releases (watch_id, hc_book_id, title) VALUES (?, ?, ?)",
                          (watch, n, f"Announced {n}")).lastrowid


def _version(number="2.0.0"):
    with _seed() as db:
        set_setting(db, "update_check", "1")
        set_setting(db, "update_check_answer", json.dumps({"version": number, "notes": "- x"}))


def _updated(number="1.0.0", previous="0.9.0"):
    """The rows a start of `number` leaves after `previous` ran here."""
    with _seed() as db:
        db.execute("DELETE FROM settings WHERE key LIKE 'app_version%'")
        set_setting(db, "app_version", number)
        if previous:
            set_setting(db, "app_version_previous", previous)


def _trash(hid=1):
    with _seed() as db:
        item = _item(db, "Old", hid)
        db.execute("UPDATE items SET deleted_at = datetime('now', '-400 days') WHERE id = ?", (item,))


def _coverless(hid=1):
    with _seed() as db:
        _item(db, "Bare", hid, cover_path=None)


@pytest.fixture
def people():
    """One account for each role in library 1. `chief` is a viewer who is a
    server admin; `boss` is the owner and a server admin."""
    who = {name: _create_user(name, "password123", name.title(), role) for name, role in (
        ("owner", "admin"), ("member", "editor"), ("viewer", "viewer"), ("chief", "viewer"), ("boss", "admin"))}
    with _seed() as db:
        db.execute("UPDATE users SET is_server_admin = (username IN ('chief', 'boss'))")
    return who


@pytest.fixture
def everything(people):
    """One of each notice in library 1."""
    _request(people["viewer"])
    _loan(due=-3)
    _loan(due=1, out=9)
    _borrowing(due=1, since=9)
    _drop()
    _release()
    _version()
    _updated()
    _trash()
    _coverless()


@pytest.fixture
def second(people):
    """Library 2, with `owner` in it too."""
    with _seed() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, people["owner"]["id"], 2)
    return 2


# --- Readers, as the page and the route call them. ---


def _user(who, hid=1):
    """The user as a request resolves it."""
    with _seed() as db:
        admin = db.execute("SELECT is_server_admin FROM users WHERE id = ?", (who["id"],)).fetchone()[0]
        return {"id": who["id"], "is_server_admin": bool(admin), **resolve_memberships(db, who["id"], hid)}


def _call(function, who, hid=1, begin="BEGIN", build=BUILD):
    user = _user(who, hid)
    allowed = notices.kinds(user)
    with household.household_scope(hid), household.user_scope(who["id"]), get_db() as db:
        db.execute(begin)
        return function(db, user, allowed, build)


def _new(who, hid=1, **kw):
    return _call(notices.has_new, who, hid, **kw)


def _open(who, hid=1, **kw):
    return _call(notices.open_bell, who, hid, begin="BEGIN IMMEDIATE", **kw)


def _new_kinds(entries):
    return {e["kind"] for e in entries if e["new"]}


def _row(who, key="bell_seen.1"):
    with _seed() as db:
        return user_settings.get(db, who["id"], key)


def _run(sql, *params):
    with _seed() as db:
        db.execute(sql, params)


# --- Who has which notice. ---


class TestWho:
    @pytest.mark.parametrize("who,expected", [
        ("boss", ALL), ("owner", ALL - SERVER), ("member", ALL - SERVER - {"trash"}),
        ("chief", SERVER), ("viewer", set())])
    def test_each_role_lists_its_own(self, people, everything, who, expected):
        assert _new(people[who]) is bool(expected)
        assert {e["kind"] for e in _open(people[who])} == expected

    def test_nobody_and_nowhere(self):
        assert notices.kinds(None) == frozenset()
        assert notices.kinds({"id": 1, "role": None, "household_id": None, "is_server_admin": True}) == frozenset()

    @pytest.mark.parametrize("feature,gone,function", [
        ("lending", {"requests", "overdue", "lent_soon", "borrowed"}, "app.services.borrow_requests.actionable_summary"),
        ("lending", {"requests", "overdue", "lent_soon", "borrowed"}, "app.services.borrow_requests.any_actionable_after"),
        ("lending", {"requests", "overdue", "lent_soon", "borrowed"}, "app.services.notices._overdue"),
        ("lending", {"requests", "overdue", "lent_soon", "borrowed"}, "app.services.notices._lent_soon"),
        ("lending", {"requests", "overdue", "lent_soon", "borrowed"}, "app.services.notices._borrowed"),
        ("price_alerts", {"price"}, "app.services.price_alerts.recent_drops"),
        ("release_radar", {"releases"}, "app.services.release_radar.iter_recent"),
        ("hardcover", {"releases"}, "app.services.release_radar.iter_recent")])
    def test_a_feature_off_takes_its_notice_and_its_query(
            self, people, everything, monkeypatch, feature, gone, function):
        with _seed() as db:
            features.set_feature_enabled(db, feature, False)
        # Everything but the kinds in question is seen, so the dot is theirs.
        _open(people["boss"])
        monkeypatch.setattr(function, lambda *a, **kw: pytest.fail("a switched-off notice was read"))
        assert _new(people["boss"]) is False
        assert {e["kind"] for e in _open(people["owner"])} == ALL - SERVER - gone

    def test_the_update_check_off_takes_the_version(self, people):
        _version()
        assert _new(people["chief"]) is True
        with _seed() as db:
            update_check.set_enabled(db, False)
        assert _new(people["chief"]) is False
        assert _open(people["chief"]) == []

    def test_a_version_found_by_hand_waits_for_the_daily_check(self, people, update_check_calls):
        """A press leaves its answer and no switch row."""
        _version()
        _run("DELETE FROM settings WHERE key = 'update_check'")
        assert _new(people["chief"]) is False
        assert _open(people["chief"]) == []
        with _seed() as db:
            update_check.set_enabled(db, True)
        assert _new(people["chief"]) is True
        assert _new_kinds(_open(people["chief"])) == {"version"}
        assert update_check_calls == []


# --- New, seen, new again. ---


@pytest.mark.parametrize("kind,seed", [
    ("requests", lambda p, n: _request(p[("viewer", "chief")[n]])),
    ("overdue", lambda p, n: _loan(due=-3)),
    ("lent_soon", lambda p, n: _loan(due=2)),
    ("borrowed", lambda p, n: _borrowing(due=(2, -3)[n])),
    ("price", lambda p, n: _drop(f"Wanted {n}")),
    ("releases", lambda p, n: _release(n)),
    ("version", lambda p, n: _version(f"2.{n}.0"))])
def test_new_then_seen_then_new_for_a_later_one(people, kind, seed):
    boss = people["boss"]
    assert _new(boss) is False
    for n in (0, 1):
        seed(people, n)
        assert _new(boss) is True
        assert _new_kinds(_open(boss)) == {kind}
        assert _new(boss) is False
        again = _open(boss)
        assert [e["kind"] for e in again if e["kind"] == kind] and not _new_kinds(again)


def test_trash_and_covers_never_light_the_dot(people):
    _trash()
    _coverless()
    assert _new(people["owner"]) is False
    assert [(e["kind"], e["new"], e["count"]) for e in _open(people["owner"])] == [
        ("trash", False, 1), ("covers", False, 1)]


def test_what_each_entry_holds(people, everything):
    entries = {e.pop("kind"): e for e in _open(people["boss"])}
    price = entries.pop("price")
    assert price.pop("path").startswith("/item/")
    assert price == {"new": True, "title": "Wanted", "previous": 20.0, "price": 10.0}
    assert entries == {
        "requests": {"new": True, "path": "/borrow-requests", "count": 1},
        "overdue": {"new": True, "path": "/browse?lent_out=1", "count": 1},
        "lent_soon": {"new": True, "path": "/browse?lent_out=1", "count": 1},
        "borrowed": {"new": True, "path": "/borrowing", "count": 1},
        "releases": {"new": True, "path": "/upcoming", "count": 1},
        "updated": {"new": True, "path": "/settings/version#releases", "version": "1.0.0"},
        "version": {"new": True, "path": "/settings/version#updates", "version": "2.0.0", "running": "1.0.0"},
        "trash": {"new": False, "path": "/trash?expired=1", "count": 1},
        "covers": {"new": False, "path": "/cover-review", "count": 1}}


class TestUpdated:
    """`BUILD` is version 1.0.0."""

    def _close(self, who, build=BUILD):
        def close(db, user, allowed, build):
            notices.close_update(db, user, build)

        _call(close, who, begin="BEGIN IMMEDIATE", build=build)

    def test_new_once_then_listed_until_the_page_was_opened(self, people):
        chief = people["chief"]
        _updated()
        assert _new(chief) is True
        assert [(e["kind"], e["new"]) for e in _open(chief)] == [("updated", True)]
        assert _new(chief) is False
        assert [(e["kind"], e["new"]) for e in _open(chief)] == [("updated", False)]
        self._close(chief)
        assert _open(chief) == [] and _new(chief) is False
        assert _new(people["boss"]) is True, "one person's reading closed it for another"

    def test_the_page_opened_first_takes_the_dot_too(self, people):
        _updated()
        self._close(people["chief"])
        assert _new(people["chief"]) is False and _open(people["chief"]) == []

    @pytest.mark.parametrize("closed", [True, False])
    def test_the_next_update_is_one_new_entry(self, people, closed):
        chief, later = people["chief"], Build("1.1.0", True, ())
        _updated()
        _open(chief)
        if closed:
            self._close(chief)
        _updated("1.1.0", "1.0.0")
        assert _new(chief, build=later) is True
        assert [(e["version"], e["new"]) for e in _open(chief, build=later)] == [("1.1.0", True)]

    @pytest.mark.parametrize("number, previous", [
        ("1.0.0", None), ("1.0.0", "1.1.0"), ("0.9.0", "0.8.0"), ("1.0.0", "<b>")],
        ids=["fresh install or nothing recorded", "downgrade", "restored backup", "damaged"])
    def test_no_update_no_entry(self, people, number, previous):
        _updated(number, previous)
        assert _new(people["chief"]) is False and _open(people["chief"]) == []
        self._close(people["chief"])
        assert _row(people["chief"], "update_notes_seen") == ""

    def test_an_unknown_version_has_no_entry(self, people):
        _updated()
        assert _new(people["chief"], build=Build(None, False, ())) is False
        assert _open(people["chief"], build=Build(None, False, ())) == []

    def test_beside_a_newer_version(self, people):
        """The version seen as available is 2.0.0, higher than the one that runs:
        neither notice may count for the other."""
        chief = people["chief"]
        _version()
        assert _new_kinds(_open(chief)) == {"version"}
        _updated()
        assert _new(chief) is True
        assert [(e["kind"], e["version"], e["new"]) for e in _open(chief)] == [
            ("updated", "1.0.0", True), ("version", "2.0.0", False)]

    @pytest.mark.parametrize("value", [b"\xff", "", "1.0"])
    def test_a_damaged_row_reads_as_nothing_seen(self, people, value):
        _updated()
        for key in ("bell_seen_update", "update_notes_seen"):
            _put(people["chief"], value, key)
        assert _new(people["chief"]) is True
        assert _new_kinds(_open(people["chief"])) == {"updated"}


class TestOverdue:
    def test_one_returned_and_another_gone_overdue_is_new(self, people):
        """The count stays the same, so a count could not tell. Nor could the
        id: the second loan is the older one, below the id already seen."""
        member = people["member"]
        waiting, late = _loan(out=20), _loan(due=-3)
        assert _open(member)[0]["count"] == 1
        assert json.loads(_row(member))["loan"] == late > waiting
        _run("UPDATE checkouts SET checked_in = datetime('now') WHERE id = ?", late)
        assert _new(member) is False
        # The bell was opened two days ago; the second loan crossed the window since.
        self._opened_earlier(member, 2)
        _run("UPDATE checkouts SET checked_out = datetime('now', '-29 days') WHERE id = ?", waiting)
        assert _new(member) is True
        assert [(e["count"], e["new"]) for e in _open(member)] == [(1, True)]
        assert _new(member) is False

    def test_a_due_date_that_passed_since_is_new(self, people):
        member = people["member"]
        _loan(due=-1, out=10)
        _open(member)
        self._opened_earlier(member, 3)
        assert _new(member) is True

    def test_a_loan_overdue_at_the_last_opening_is_not_new(self, people):
        member = people["member"]
        _loan(due=-10, out=20)
        _loan(out=60)
        _open(member)
        self._opened_earlier(member, 3)
        assert _new(member) is False

    def test_a_loan_made_with_a_past_due_date_is_new(self, people):
        _loan(due=-3)
        _open(people["member"])
        _loan(due=-3)
        assert _new(people["member"]) is True

    def test_a_loan_on_a_trashed_item_does_not_count(self, people):
        loan = _loan(due=-3)
        _run("UPDATE items SET deleted_at = datetime('now')")
        assert _new(people["member"]) is False
        assert _open(people["member"]) == []
        assert json.loads(_row(people["member"]))["loan"] == 0 < loan

    @staticmethod
    def _opened_earlier(who, days):
        row = json.loads(_row(who))
        with _seed() as db:
            row["at"] = db.execute(
                "SELECT strftime('%Y-%m-%d %H:%M:%f', 'now', ?)", (f"-{days} days",)).fetchone()[0]
            user_settings.put(db, who["id"], "bell_seen.1", json.dumps(row))


class TestPrices:
    def test_five_are_named_and_all_count_as_seen(self, people):
        for n in range(7):
            _drop(f"Wanted {n}")
        entries = _open(people["member"])
        assert [e.get("title") for e in entries] == [f"Wanted {n}" for n in (6, 5, 4, 3, 2)] + [None]
        rest = entries[-1]
        assert (rest["kind"], rest["new"], rest["path"], rest["count"]) == ("more_prices", True, None, 2)
        assert [d["title"] for d in rest["drops"]] == ["Wanted 1", "Wanted 0"]
        with _seed() as db:
            ids = dict(db.execute("SELECT title, id FROM items").fetchall())
        assert rest["drops"][0] == {"new": True, "path": f"/item/{ids['Wanted 1']}", "title": "Wanted 1",
                                    "previous": 20.0, "price": 10.0}
        assert rest["drops"][1]["path"] == f"/item/{ids['Wanted 0']}"
        assert _new(people["member"]) is False
        assert not _new_kinds(_open(people["member"]))

    def test_only_the_unseen_drops_are_marked_new(self, people):
        for n in range(3):
            _drop(f"Seen {n}")
        _open(people["member"])
        for n in range(6):
            _drop(f"Fresh {n}")
        *named, rest = _open(people["member"])
        assert [(e["title"], e["new"]) for e in named] == [(f"Fresh {n}", True) for n in (5, 4, 3, 2, 1)]
        assert rest["new"] is True
        assert [(d["title"], d["new"]) for d in rest["drops"]] == [
            ("Fresh 0", True), ("Seen 2", False), ("Seen 1", False), ("Seen 0", False)]

    def test_an_equal_price_the_next_night_is_not_new(self, people):
        _drop()
        _open(people["member"])
        _run("INSERT INTO price_history (item_id, price) SELECT item_id, 10.0 FROM price_history LIMIT 1")
        assert _new(people["member"]) is False
        assert [e["kind"] for e in _open(people["member"])] == ["price"]


@pytest.mark.parametrize("sql", [
    "UPDATE upcoming_releases SET dismissed = 1",
    "INSERT INTO items (title, series_name, owned, cover_path) VALUES ('Announced 1', 'Series 1', 1, 'c.jpg')",
    "INSERT INTO items (title, hardcover_book_id, owned, cover_path) VALUES ('Else', 1, 1, 'c.jpg')",
    "UPDATE upcoming_releases SET created_at = datetime('now', '-15 days')"])
def test_a_volume_dismissed_held_or_old_is_no_notice(people, sql):
    _release()
    assert _new(people["member"]) is True
    _run(sql)
    assert _new(people["member"]) is False
    assert _open(people["member"]) == []


def test_a_version_dismissed_on_home_is_listed_but_not_new(people):
    _version("2.0.0")
    with _seed() as db:
        db.execute("BEGIN IMMEDIATE")
        update_check.dismiss(db, people["chief"]["id"], "2.0.0")
    assert _new(people["chief"]) is False
    assert [(e["kind"], e["new"]) for e in _open(people["chief"])] == [("version", False)]
    _version("2.0.1")
    assert _new(people["chief"]) is True


# --- Whose state it is. ---


def test_two_people_in_one_library_are_apart(people, everything):
    _open(people["boss"])
    assert _new(people["boss"]) is False
    assert _new(people["owner"]) is True
    assert _new(people["member"]) is True
    assert _new(people["chief"]) is True


@pytest.mark.parametrize("opened,other", [(1, 2), (2, 1)])
def test_one_person_in_two_libraries(people, second, opened, other):
    """Both ways round: library 2's ids are the higher ones, so state shared
    between the two would hide library 1's notices, not its own."""
    owner = people["owner"]
    for hid in (1, 2):
        _drop(f"Only in {hid}", hid)
        for _ in range(hid):
            _loan(due=-3, hid=hid)
        _release(hid, hid)
        _trash(hid)
    entries = _open(owner, opened)
    assert _new(owner, opened) is False
    assert _new(owner, other) is True, "opening in one library marked the other"
    assert f"Only in {opened}" in str(entries) and f"Only in {other}" not in str(entries)
    assert {e["kind"]: e.get("count") for e in entries} == {
        "overdue": opened, "price": None, "releases": 1, "trash": 1}
    assert _new_kinds(_open(owner, other)) == {"overdue", "price", "releases"}


def test_a_request_in_another_library_stays_there(people, second):
    _request(people["viewer"], hid=2)
    assert _new(people["owner"], 1) is False and _open(people["owner"], 1) == []
    assert _new(people["owner"], 2) is True


def test_the_version_is_seen_for_every_library(people, second):
    _run("UPDATE users SET is_server_admin = 1 WHERE id = ?", people["owner"]["id"])
    _version()
    _open(people["owner"], 1)
    assert _new(people["owner"], 2) is False


def test_the_account_takes_its_rows_with_it(people, everything):
    _open(people["boss"])
    assert _row(people["boss"]) and _row(people["boss"], "bell_seen_version") == "2.0.0"
    _run("DELETE FROM users WHERE id = ?", people["boss"]["id"])
    with _seed() as db:
        assert db.execute("SELECT COUNT(*) FROM user_settings").fetchone()[0] == 0


# --- The stored row. ---


def test_a_seen_id_never_goes_down(people):
    """The newest request is answered, the bell opened with an older one left,
    and a request in between comes back with its item."""
    hidden = _request(people["chief"], title="Hidden for a while")
    first, last = _request(people["viewer"]), _request(people["viewer"], title="Answered")
    _open(people["member"])
    _run("UPDATE borrow_requests SET status = 'declined' WHERE id = ?", last)
    _run("UPDATE items SET visibility = 'private' WHERE title = 'Asked for'")
    _open(people["member"])
    assert json.loads(_row(people["member"]))["request"] == last > first > hidden
    _run("UPDATE items SET visibility = 'public'")
    assert _new(people["member"]) is False


def test_a_seen_version_never_goes_down(people):
    for number in ("2.5.0", "2.1.0"):
        _version(number)
        _open(people["chief"])
        assert _row(people["chief"], "bell_seen_version") == "2.5.0"


_GOOD = {"request": 10**6, "loan": 10**6, "price": 10**6, "release": 10**6, "at": "2026-01-01 00:00:00.000"}


def test_a_good_row_is_believed(people):
    _drop()
    _put(people["member"], json.dumps(_GOOD))
    assert _new(people["member"]) is False


def _put(who, value, key="bell_seen.1"):
    _run("INSERT OR REPLACE INTO user_settings (user_id, key, value) VALUES (?, ?, ?)", who["id"], key, value)


@pytest.mark.parametrize("value", [
    "not json", "null", "[]", "[" * 100_000, "9" * 5000, "{}", b"\xff\xfe\xfa",
    *(json.dumps({**_GOOD, "release": bad}) for bad in ("5", -1, 2**63, True, None, 1.0)),
    *(json.dumps({**_GOOD, "at": bad}) for bad in (
        "2999-01-01 00:00:00.000", "yesterday", "", None, 5, "2026-1-1 00:00:00.000",
        "2026-01-01", "2026-13-01 00:00:00.000", "2026-01-01 00:00:00.000 ")),
])
def test_a_damaged_row_reads_as_nothing_seen(people, value):
    assert _release() == 1  # so that a stored `true` would hide it
    _put(people["member"], value)
    assert _new(people["member"]) is True
    assert _new_kinds(_open(people["member"])) == {"releases"}
    assert _new(people["member"]) is False


@pytest.mark.parametrize("value", [b"\xff", "9", "9.9", "v9.0.0", "9.0.0\n"])
def test_a_damaged_version_reads_as_nothing_seen(people, value):
    _version()
    _put(people["chief"], value, "bell_seen_version")
    assert _new(people["chief"]) is True


def test_a_page_load_never_asks_the_slow_reads(people, everything, monkeypatch):
    for target in ("app.services.release_radar.visible_rows", "app.routers.cover_review.queue_total",
                   "app.services.trash.expired_count", "app.services.release_notes.reduce_notes"):
        monkeypatch.setattr(target, lambda *a, **kw: pytest.fail("too slow for a page load"))
    assert _new(people["boss"]) is True
    with _seed() as db:
        yesterday = db.execute("SELECT strftime('%Y-%m-%d %H:%M:%f', 'now', '-1 day')").fetchone()[0]
    _put(people["boss"], json.dumps({**_GOOD, "borrowed": 10**6, "lent_soon": 10**6, "at": yesterday}))
    _put(people["boss"], "9.0.0", "bell_seen_version")
    _put(people["boss"], "1.0.0", "bell_seen_update")
    assert _new(people["boss"]) is False


def test_the_dot_stops_at_the_first_new_notice(people, everything, monkeypatch):
    for module, name in ((price_alerts, "recent_drops"), (release_radar, "iter_recent"), (update_check, "newest")):
        monkeypatch.setattr(module, name, lambda *a, **kw: pytest.fail("the answer was already yes"))
    assert _new(people["boss"]) is True


# --- The route. ---


OPEN = "/api/notices/open"


@pytest.fixture
def as_(client, people):
    """`as_("owner")` signs the client in as that person."""
    def use(who):
        return signed_in(client, people[who])
    return use


def _post(client, library=1, **kw):
    return client.post(OPEN, data={} if library is None else {"household_id": str(library)}, **kw)


def _listed(html):
    """`{kind: (text, is new)}` of the answer's entries, in order."""
    found = {}
    for link in re.findall(r'<a href.*?</a>', html, re.S):
        kind = re.search(r'data-notice="(\w+)"', link)[1]
        new = 'data-testid="notice-new"' in link
        text = re.sub(r'<span data-testid="notice-new".*?</span>', "", link, flags=re.S)
        found[kind] = (unescape(" ".join(re.sub(r"<[^>]+>", " ", text).split())), new)
    return found


class TestOpenRoute:
    def test_the_sentences_and_a_second_opening(self, as_, everything, monkeypatch):
        monkeypatch.setattr(version, "_build", BUILD)
        boss = as_("boss")
        resp = _post(boss)
        assert resp.status_code == 200
        assert "data-bell-seen" in resp.text and 'data-bell-message=""' in resp.text
        assert _listed(resp.text) == {
            "requests": ("1 borrow request is waiting for an answer.", True),
            "overdue": ("1 loan is overdue.", True),
            "lent_soon": ("1 loan is due back to you soon.", True),
            "borrowed": ("1 borrowed item is due soon or overdue.", True),
            "price": ("Wanted: $20.00 → $10.00", True),
            "releases": ("1 new volume was announced in the last 14 days.", True),
            "updated": ("Shelf was updated to 1.0.0.", True),
            "version": ("Shelf 2.0.0 is available. You run 1.0.0.", True),
            "trash": ("1 item in Trash has been there longer than your retention window.", False),
            "covers": ("1 item has no cover.", False)}
        again = _listed(_post(boss).text)
        assert {k: v[0] for k, v in again.items()} == {k: v[0] for k, v in _listed(resp.text).items()}
        assert not any(new for _, new in again.values())

    @pytest.mark.parametrize("drops, phrase", [
        (5, None), (6, "and 1 more price drop"), (7, "and 2 more price drops")])
    def test_the_rest_of_the_drops_stand_in_a_line_that_opens(self, as_, drops, phrase):
        for n in range(drops):
            _drop(f"Wanted {n}")
        html = _post(as_("owner")).text
        assert re.findall(r">Wanted (\d): \$20.00 → \$10.00<", html) == [str(n) for n in reversed(range(drops))]
        assert len(re.findall(r'data-notice="price"', html)) == drops
        assert "/browse?owned=0" not in html
        summary = re.search(r"<summary.*?</summary>", html, re.S)
        if phrase is None:
            assert summary is None and "<details" not in html
            return
        assert html.index("Wanted 2:") < summary.start() < html.index("Wanted 0:")
        said = re.sub(r"<span aria-hidden.*?</span>|<[^>]+>", " ", summary[0], flags=re.S)
        assert " ".join(said.split()) == f"{phrase} New"

    def test_nothing_to_list(self, as_):
        resp = _post(as_("owner"))
        assert 'data-bell-message="Nothing needs your attention."' in resp.text
        assert "data-bell-seen" in resp.text and "<ul" not in resp.text

    def test_a_title_is_escaped(self, as_):
        _drop("<b>Bold</b> & Co")
        html = _post(as_("owner")).text
        assert "<b>" not in html
        assert _listed(html)["price"][0] == "<b>Bold</b> & Co: $20.00 → $10.00"

    def test_links_carry_the_mount_prefix(self, as_, everything, with_base_path, monkeypatch):
        monkeypatch.setattr(version, "_build", BUILD)
        html = _post(as_("boss")).text
        links = re.findall(r'href="([^"]*)"', html)
        assert len(links) == 10 and all(link.startswith(f"{with_base_path}/") for link in links)

    def test_a_viewer_is_refused(self, as_, everything, people):
        assert _post(as_("viewer"), follow_redirects=False).status_code == 403
        assert _post(as_("viewer"), headers={"HX-Request": "true"}).status_code == 403
        assert _row(people["viewer"]) == ""

    def test_nobody_signed_in(self, client, people):
        resp = _post(client, follow_redirects=False)
        assert resp.status_code == 303 and resp.headers["location"].startswith("/login")

    def test_no_csrf_token(self, as_, people):
        owner = as_("owner")
        owner.headers.pop("X-CSRF-Token", None)
        assert _post(owner).status_code == 403
        assert _row(people["owner"]) == ""

    @pytest.mark.parametrize("library", [2, 99, "", "1 ", "x", None])
    def test_a_page_drawn_for_another_library_writes_nothing(self, as_, people, second, everything, library):
        resp = _post(as_("owner"), library)
        assert resp.status_code == 200
        assert "You switched to another library in the meantime." in resp.text
        assert "data-bell-seen" not in resp.text and _listed(resp.text) == {}
        with _seed() as db:
            assert db.execute("SELECT COUNT(*) FROM user_settings").fetchone()[0] == 0

    def test_the_other_library_once_switched(self, as_, people, second):
        _drop("Only in 1")
        _drop("Only in 2", hid=2)
        owner = as_("owner")
        owner.cookies.set(household.LIBRARY_COOKIE, "2")
        html = _post(owner, 2).text
        assert "Only in 2" in html and "Only in 1" not in html
        assert _row(people["owner"], "bell_seen.2") and not _row(people["owner"])

    def test_an_account_deleted_meanwhile(self, as_, people, ghost_user):
        """No gate reads the database after `identify`, so the route's own
        check under the lock is what answers (G210)."""
        owner = as_("owner")
        ghost_user(people["owner"])
        resp = _post(owner, headers={"HX-Request": "true"})
        assert resp.status_code == 401 and resp.headers["HX-Redirect"] == "/login"

    def test_a_member_removed_meanwhile(self, as_, people, everything, removed_member):
        member = as_("member")
        removed_member(people["member"])
        assert _listed(_post(member).text) == {}
        assert _row(people["member"]) == ""

    def test_the_flags_and_the_version_are_read_before_the_lock(self, as_, everything, monkeypatch):
        """Either can log, and a log waits on this route's own lock (G3)."""
        held = []
        real_open, real_flags, real_build = get_db, features._flags, version.current

        @contextmanager
        def watched():
            with real_open() as db:
                held.append(db)
                try:
                    yield db
                finally:
                    held.remove(db)

        def outside(real):
            def call():
                assert not any(db.in_transaction for db in held), "read under the write lock"
                return real()
            return call

        monkeypatch.setattr("app.routers.notices.get_db", watched)
        monkeypatch.setattr(features, "_flags", outside(real_flags))
        monkeypatch.setattr(version, "current", outside(real_build))
        features.invalidate_cache()
        assert len(_listed(_post(as_("boss")).text)) == 9  # 1.0.0 does not run, so no "updated"


# --- One render's bell. ---


class TestBellObject:
    @pytest.fixture
    def opened(self, monkeypatch):
        """Every database connection, whoever opens it. Building a user opens
        some too, so clear the list before the reads that count."""
        count = []
        real = sqlite3.connect
        monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: count.append(1) or real(*a, **kw))
        return count

    @staticmethod
    def _bell(who, reading_as=None):
        from app.main import _NoticeBell

        return _NoticeBell(who and _user(who), reading_as)

    @pytest.mark.parametrize("seen", [False, True])
    def test_one_connection_however_often_it_is_read(self, people, everything, opened, monkeypatch, seen):
        """With everything seen, `has_new` goes through all its reads."""
        boss, last_read = people["boss"], []
        if seen:
            _open(boss)
        features.feature_enabled("lending")  # a cold flag cache opens one of its own
        real = release_radar.iter_recent
        monkeypatch.setattr(release_radar, "iter_recent", lambda *a, **kw: last_read.append(1) or real(*a, **kw))
        with household.household_scope(1), household.user_scope(boss["id"]):
            bell = self._bell(boss)
            opened.clear()
            assert bell.shown is True and bell.household_id == 1
            assert opened == []
            assert bell.new is not seen and bell.new is not seen
        assert opened == [1]
        assert last_read == ([1] if seen else [])

    def test_no_bell_and_no_read(self, people, everything, opened):
        bells = (self._bell(people["viewer"]), self._bell(None),
                 self._bell(people["owner"], reading_as={"id": 9, "name": "Mia"}))
        opened.clear()
        for bell in bells:
            assert bell.shown is False and bell.new is False
        assert opened == []

    def test_a_failing_read_gives_no_dot_and_one_warning(self, people, monkeypatch, caplog):
        monkeypatch.setattr(notices, "has_new", lambda *a: 1 / 0)
        with household.household_scope(1), household.user_scope(people["owner"]["id"]):
            bell = self._bell(people["owner"])
            assert bell.shown is True and bell.new is False and bell.new is False
        assert [r.getMessage() for r in caplog.records if r.name.startswith("app")] == ["Could not read the notices"]

    def test_the_dot_reads_one_moment(self, as_, monkeypatch):
        """Another process switches the check off and a press finds a version,
        both between the header's read of the switch and its read of the answer."""
        with _seed() as db:
            update_check.set_enabled(db, True)
        chief, real, asked = as_("chief"), update_check.is_on, []

        def then_changed(db):
            on = real(db)
            if not asked:
                with _seed() as other:
                    update_check.set_enabled(other, False)
                    set_setting(other, "update_check_answer", json.dumps({"version": "999.0.0", "notes": ""}))
            asked.append(on)
            return on

        monkeypatch.setattr(update_check, "is_on", then_changed)
        assert 'data-fresh=""' in chief.get("/browse").text
        assert asked == [True]

    def test_a_fragment_asks_nothing(self, as_, everything, monkeypatch):
        monkeypatch.setattr(notices, "has_new", lambda *a: pytest.fail("a fragment asked for the dot"))
        assert as_("owner").get("/api/recent-scans").status_code == 200

    @pytest.mark.parametrize("positional", [True, False])
    def test_the_wrapper_injects_it_in_both_branches(self, people, positional, monkeypatch):
        import app.main as main_mod
        from starlette.requests import Request

        seen = {}
        monkeypatch.setattr(main_mod, "_original_template_response",
                            lambda *a, **kw: seen.update(kw.get("context") or a[2]))
        request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""})
        request.state.user = _user(people["owner"])
        if positional:
            main_mod._template_response_with_user(request, "x.html", {})
        else:
            main_mod._template_response_with_user(request, "x.html", context={})
        assert isinstance(seen["bell"], main_mod._NoticeBell)


# --- The header. ---


class TestHeader:
    @pytest.mark.parametrize("who,has_bell", [
        ("owner", True), ("member", True), ("chief", True), ("viewer", False)])
    def test_who_has_a_bell(self, as_, who, has_bell):
        page = as_(who).get("/")
        assert page.status_code == 200
        assert (page.text.count('data-testid="notice-bell"') == 1) is has_bell

    def test_the_dot_follows_what_was_seen(self, as_, everything, monkeypatch):
        asked = []
        real = notices.has_new
        monkeypatch.setattr(notices, "has_new", lambda *a: asked.append(1) or real(*a))
        owner = as_("owner")
        assert 'data-fresh="1"' in owner.get("/").text
        assert asked == [1], "the dot was asked for more than once in one page"
        _post(owner)
        assert 'data-fresh=""' in owner.get("/").text

    def test_a_failing_read_leaves_the_page_whole(self, as_, everything, monkeypatch):
        monkeypatch.setattr(notices, "has_new", lambda *a: 1 / 0)
        page = as_("owner").get("/")
        assert page.status_code == 200 and 'data-fresh=""' in page.text

    def test_no_bell_while_reading_as(self, as_, people):
        reader = _create_reader("Mia", guardians=(people["owner"]["id"],))
        owner = as_("owner")
        owner.cookies.set("shelf_reading_as", str(reader))
        page = owner.get("/").text
        assert 'data-testid="reading-as-switcher"' in page
        assert 'data-testid="notice-bell"' not in page

    def test_the_form_goes_to_the_mount_and_names_the_library(self, as_, second, with_base_path):
        owner = as_("owner")
        owner.cookies.set(household.LIBRARY_COOKIE, "2")
        page = owner.get("/").text
        assert f'hx-post="{with_base_path}/api/notices/open"' in page
        assert """hx-vals='{"household_id": "2"}'""" in page
