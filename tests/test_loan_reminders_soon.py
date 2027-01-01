"""The reminder before a due date, for what we lent and what we borrowed (#368):
what is announced, when, once for each date, to whom, and in which words."""

import datetime as dt
import json
import os
import time
from unittest.mock import AsyncMock, patch

import pytest

from app import household
from app.database import get_db, get_setting
from app.services import borrowings, item_write, loan_reminders, notices, user_settings
from app.version import Build
from tests.conftest import _add_member, _create_user, _insert_item, signed_in

SERVER, MINE = "https://ntfy.example/server", "https://ntfy.example/mine"


def _day(n):
    return (dt.date.today() + dt.timedelta(days=n)).isoformat()


def _run(sql, *params):
    with get_db() as db:
        return db.execute(sql, params).fetchall()


def _set(key, value):
    _run("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
         key, str(value))


def _lent(title="Emma", due=None, made=-1, by=None, hid=1, **item):
    with household.household_scope(hid), get_db() as db:
        borrower = db.execute("SELECT id FROM borrowers_live WHERE name = 'Anna'").fetchone()
        borrower = borrower[0] if borrower else db.execute(
            "INSERT INTO borrowers (name, household_id) VALUES ('Anna', ?)", (hid,)).lastrowid
        item_id = _insert_item(db, title=title, isbn=None, household_id=hid, **item)
        moment = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=made)
        return db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out, due_date, lent_by) VALUES (?, ?, ?, ?, ?)",
            (item_id, borrower, moment.strftime("%Y-%m-%d %H:%M:%S"),
             None if due is None else _day(due), by)).lastrowid


def _borrowed(title="Dune", due=None, made=-1, by=None, hid=1, lender="City library", **item):
    with household.household_scope(hid), get_db() as db:
        item_id = _insert_item(db, title=title, isbn=None, owned=0, household_id=hid, **item)
        return db.execute(
            "INSERT INTO borrowings (item_id, lender, borrowed_on, due_date, recorded_by) VALUES (?, ?, ?, ?, ?)",
            (item_id, lender, _day(made), None if due is None else _day(due), by)).lastrowid


async def _pass(ok=True):
    """One pass: `[(url, title, message)]` of what was sent."""
    from app.main import check_loan_reminders

    send = AsyncMock(return_value=ok)
    with patch("app.services.notify.send_notification", new=send):
        answered = await check_loan_reminders()
    assert answered is bool(send.await_count and ok)
    return [call.args[:3] for call in send.await_args_list]


def _next_day():
    """The 24 hours of every URL are over. Dates are moved by the tests."""
    _run("DELETE FROM settings WHERE key = 'loan_reminder_last_sent'")
    _run("DELETE FROM user_settings WHERE key = 'loan_reminder_last_sent'")


@pytest.fixture
def server(admin_user):
    _set("notify_url", SERVER)
    return admin_user


# --- What and when ---


@pytest.mark.asyncio
@pytest.mark.parametrize("make, line", [
    (_lent, "Emma — Anna, due {}"), (_borrowed, "Dune — City library, due {}")])
@pytest.mark.parametrize("due, made, said", [
    (3, -1, True), (0, -1, True),  # the first and the last day of the window
    (4, -1, False), (None, -1, False),
    (2, 0, False),  # made today: tomorrow is early enough
])
async def test_the_window(server, make, line, due, made, said):
    make(due=due, made=made)
    sent = await _pass()
    assert len(sent) == int(said)
    if said:
        assert sent[0][2].split("\n")[1] == line.format(_day(due))


@pytest.mark.asyncio
@pytest.mark.parametrize("make", [_lent, _borrowed])
async def test_once_for_each_due_date(server, make):
    loan = make(due=2)
    table = "checkouts" if make is _lent else "borrowings"
    assert len(await _pass()) == 1
    _next_day()
    assert await _pass() == []
    # After a renewal it is a new date, and is said again.
    _run(f"UPDATE {table} SET due_date = ? WHERE id = ?", _day(3), loan)
    assert _day(3) in (await _pass())[0][2]


@pytest.mark.asyncio
@pytest.mark.parametrize("make", [_lent, _borrowed])
async def test_an_overdue_loan_comes_every_day(server, make):
    make(due=-1)
    assert len(await _pass()) == 1
    assert await _pass() == []  # within the 24 hours
    _next_day()
    assert len(await _pass()) == 1


@pytest.mark.asyncio
async def test_a_borrowed_book_without_a_date_is_never_overdue(server):
    _borrowed(due=None, made=-400)
    assert await _pass() == []


@pytest.mark.asyncio
async def test_a_failed_send_tries_again(server):
    _borrowed(due=2)
    assert len(await _pass(ok=False)) == 1
    assert len(await _pass()) == 1
    assert await _pass() == []


@pytest.mark.asyncio
async def test_a_loan_that_appears_within_the_24_hours_waits_and_is_not_lost(server):
    _borrowed(due=-1)
    await _pass()
    _borrowed("Later", due=1)
    assert await _pass() == []
    _next_day()
    assert "Later — City library" in (await _pass())[0][2]


@pytest.mark.asyncio
async def test_a_date_changed_while_the_message_is_on_its_way(server):
    from app.main import check_loan_reminders

    loan = _borrowed(due=1)

    async def send(url, title, body, fmt):
        _run("UPDATE borrowings SET due_date = ? WHERE id = ?", _day(3), loan)
        return True

    with patch("app.services.notify.send_notification", new=send):
        assert await check_loan_reminders() is True
    _next_day()
    assert _day(3) in (await _pass())[0][2]


@pytest.mark.asyncio
@pytest.mark.parametrize("setting, due, said", [("0", 1, 0), ("10", 10, 1), ("10", 11, 0), ("rubbish", 3, 1)])
async def test_the_setting(server, setting, due, said):
    _set("lending_remind_days", setting)
    _borrowed(due=due)
    _lent(due=due)
    sent = await _pass()
    assert len(sent) == said


@pytest.mark.asyncio
async def test_off_still_names_what_is_overdue(server):
    _set("lending_remind_days", 0)
    _borrowed(due=-1)
    assert "Bring back, overdue:" in (await _pass())[0][2]


@pytest.mark.asyncio
@pytest.mark.parametrize("hour, sent", [(0, 0), (7, 0), (8, 1), (23, 1)])
async def test_nothing_before_eight(server, monkeypatch, hour, sent):
    monkeypatch.setattr(loan_reminders, "local_hour", lambda: hour)
    _lent(due=-1)  # also the message that existed before
    assert len(await _pass()) == sent


def test_the_hour_and_the_day_are_the_servers(monkeypatch):
    """01:30 UTC on 5 January is still the 4th in New York and the 5th, 10:30, in Tokyo."""
    was = os.environ.get("TZ")
    try:
        hours = set()
        for zone in ("Asia/Tokyo", "America/New_York"):
            os.environ["TZ"] = zone
            time.tzset()
            hours.add(dt.datetime.now().hour)
            with get_db() as db:
                rule = loan_reminders.BORROWED_SOON_AT.replace("b.returned_on IS NULL", "1")
                moment = "2027-01-05 01:30:00.000"
                days = [d for d in range(1, 12) if db.execute(
                    f"SELECT {rule} FROM (SELECT ? AS due_date, '2026-12-01' AS borrowed_on) b",
                    (moment, moment, moment, 3, f"2027-01-{d:02d}")).fetchone()[0]]
            assert days == ([5, 6, 7, 8] if zone == "Asia/Tokyo" else [4, 5, 6, 7])
        assert len(hours) == 2
    finally:
        os.environ.pop("TZ") if was is None else os.environ.update(TZ=was)
        time.tzset()


@pytest.mark.asyncio
async def test_what_ended_is_not_named(server):
    loan = _borrowed(due=1)
    lent = _lent(due=1)
    trashed = _borrowed("Thrown", due=1)
    with get_db() as db:
        borrowings.give_back(db, loan)
        db.execute("UPDATE checkouts SET checked_in = datetime('now') WHERE id = ?", (lent,))
        item_write.trash_item(db, db.execute(
            "SELECT item_id FROM borrowings WHERE id = ?", (trashed,)).fetchone()[0])
    assert await _pass() == []


# --- The words ---


@pytest.mark.asyncio
async def test_all_four_parts(server):
    _borrowed("A", due=2)
    _borrowed("B", due=-2, lender="")
    _lent("C", due=1)
    _lent("D", due=-1)
    _lent("E", made=-40)
    [(_, title, body)] = await _pass()
    assert title == "Shelf: 5 loan reminders"
    assert body == (
        f"Bring back soon:\nA — City library, due {_day(2)}\n\n"
        f"Bring back, overdue:\nB — due {_day(-2)}\n\n"
        f"Lent, due soon:\nC — Anna, due {_day(1)}\n\n"
        f"Lent, overdue:\nE — Anna (40 days out)\nD — Anna, due {_day(-1)}")


@pytest.mark.asyncio
async def test_only_overdue_lent_loans_keep_the_text_of_before(server):
    _lent("E", made=-40)
    [(_, title, body)] = await _pass()
    assert (title, body) == ("Shelf: 1 overdue loan", "E — Anna (40 days out)")


# --- Who ---


@pytest.mark.asyncio
async def test_the_person_who_recorded_it_then_the_server(server):
    mia = _create_user("mia", "password123", "Mia", "editor")
    with get_db() as db:
        user_settings.put(db, mia["id"], "notify_url", MINE)
    _borrowed("Hers", due=2, by=mia["id"])
    _lent("Lent by her", due=2, by=mia["id"])
    _borrowed("Nobody's", due=2)
    sent = {url: body for url, _, body in await _pass()}
    assert set(sent) == {MINE, SERVER}
    assert "Hers" in sent[MINE] and "Lent by her" in sent[MINE] and "Nobody's" not in sent[MINE]
    assert "Nobody's" in sent[SERVER] and "Hers" not in sent[SERVER]
    # Each is announced once, whichever way it went.
    _next_day()
    assert await _pass() == []


@pytest.mark.asyncio
async def test_two_libraries_in_one_digest_are_both_marked(server):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Riverside')")
        _add_member(db, server["id"], household_id=2, role="owner")
    _borrowed("Here", due=2)
    _borrowed("There", due=2, hid=2)
    [(_, _, body)] = await _pass()
    assert "Here" in body and "There" in body
    _next_day()
    assert await _pass() == []


@pytest.mark.asyncio
async def test_a_library_without_a_server_admin_stays_silent(server):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Riverside')")
    _borrowed("There", due=2, hid=2)
    assert await _pass() == []


# --- Change date, for a loan we made ---


def test_change_date_of_a_lent_loan(editor_client):
    loan = _lent(due=-1)
    item = _run("SELECT item_id FROM checkouts")[0][0]
    page = editor_client.get(f"/item/{item}").text
    assert f'action="/api/checkouts/{loan}/due"' in page and 'aria-label="Change date: Emma · Anna"' in page
    url = f"/api/checkouts/{loan}/due"
    resp = editor_client.post(url, data={"due_date": _day(9)}, follow_redirects=False)
    assert (resp.status_code, resp.headers["location"]) == (303, f"/item/{item}")
    assert _run("SELECT due_date FROM checkouts")[0][0] == _day(9)
    editor_client.post(url, data={"due_date": "soon"})
    assert _run("SELECT due_date FROM checkouts")[0][0] == _day(9)
    editor_client.post(url, data={"due_date": ""})
    assert _run("SELECT due_date FROM checkouts")[0][0] is None
    editor_client.post(f"/api/checkouts/{loan}/checkin")
    editor_client.post(url, data={"due_date": _day(9)})
    assert _run("SELECT due_date FROM checkouts")[0][0] is None
    assert editor_client.post("/api/checkouts/999/due", data={"due_date": ""}).status_code == 404


def test_a_viewer_cannot_change_a_date(viewer_client):
    assert viewer_client.post(f"/api/checkouts/{_lent(due=1)}/due", data={"due_date": ""}).status_code == 403
    assert _run("SELECT due_date FROM checkouts")[0][0] == _day(1)


# --- The setting on the Lending card ---


def _save(client, **data):
    client.post("/api/settings/lending", data={
        "lending_overdue_days": "28", "notify_url": "", "notify_format": "ntfy", **data}, follow_redirects=False)
    with get_db() as db:
        return get_setting(db, "lending_remind_days")


def test_the_card_saves_the_days(admin_client):
    assert _save(admin_client, lending_remind_days="7") == "7"
    assert _save(admin_client) == "7"  # a page drawn before the update has no such field
    for bad in ("61", "-1", "soon", "1.5"):
        assert _save(admin_client, lending_remind_days=bad) == "7", bad
    assert _save(admin_client, lending_remind_days="0") == "0"
    assert _save(admin_client, lending_remind_days="") == "3"


# --- The bell ---


@pytest.fixture
def bell(editor_user):
    person = {**editor_user, "household_id": 1, "role": "editor", "is_server_admin": False}

    def ask():
        """`{kind: (count, new, path)}` of the loan lines, by opening the bell."""
        with household.household_scope(1), household.user_scope(person["id"]):
            allowed = notices.kinds(person) & {"overdue", "lent_soon", "borrowed"}
            with get_db() as db:
                lit = notices.has_new(db, person, allowed, Build("1.0.0", True, ()))
                entries = notices.open_bell(db, person, allowed, Build("1.0.0", True, ()))
        assert lit is any(e["new"] for e in entries)
        return {e["kind"]: (e["count"], e["new"], e["path"]) for e in entries}

    ask.person = person
    return ask


def test_the_bell_lists_both_ways_and_is_new_once(bell):
    _borrowed(due=2)
    _borrowed("Late", due=-2)
    _borrowed("Far", due=30)
    _borrowed("Undated")
    _lent(due=1)
    assert bell() == {"borrowed": (2, True, "/borrowing"), "lent_soon": (1, True, "/browse?lent_out=1")}
    assert bell() == {"borrowed": (2, False, "/borrowing"), "lent_soon": (1, False, "/browse?lent_out=1")}


def _opened(who, days_ago):
    """As if the bell had been opened some days ago, with the same ids."""
    then = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)
    _run("UPDATE user_settings SET value = json_set(value, '$.at', ?) WHERE user_id = ? AND key = 'bell_seen.1'",
         then.strftime("%Y-%m-%d %H:%M:%S.000"), who["id"])


def test_the_dot_comes_back_when_the_date_passes(bell):
    _borrowed(due=-1, made=-20)
    _lent(due=3, made=-20)
    bell()
    _opened(bell.person, 1)  # yesterday the one was due that day, and the other was 4 days off
    assert bell() == {"borrowed": (1, True, "/borrowing"), "lent_soon": (1, True, "/browse?lent_out=1")}
    _run("UPDATE borrowings SET due_date = ?", _day(-3))
    _run("UPDATE checkouts SET due_date = ?", _day(1))
    _opened(bell.person, 1)  # both were in the list yesterday already
    assert bell() == {"borrowed": (1, False, "/borrowing"), "lent_soon": (1, False, "/browse?lent_out=1")}


def test_the_setting_off_leaves_what_is_overdue(bell):
    _set("lending_remind_days", 0)
    _borrowed(due=2)
    _borrowed("Late", due=-2)
    _lent(due=1)
    assert bell() == {"borrowed": (1, True, "/borrowing")}
    assert bell() == {"borrowed": (1, False, "/borrowing")}


def test_a_row_stored_before_the_update_stays_valid(bell):
    """It has no `borrowed` and no `lent_soon`: the rest of it still counts."""
    loan = _lent(due=-9, made=-30)
    with get_db() as db:
        user_settings.put(db, bell.person["id"], "bell_seen.1", json.dumps({
            "request": 0, "loan": loan, "price": 0, "release": 0, "at": "2027-01-01 00:00:00.000"
            if dt.date.today() > dt.date(2027, 1, 1) else f"{_day(-1)} 00:00:00.000"}))
    assert bell() == {"overdue": (1, False, "/browse?lent_out=1")}


def test_the_bell_says_it_in_words(client, editor_user):
    _borrowed(due=2)
    _lent(due=1)
    page = signed_in(client, editor_user).post("/api/notices/open", data={"household_id": "1"}).text
    assert "1 borrowed item is due soon or overdue." in page, page
    assert "1 loan is due back to you soon." in page
