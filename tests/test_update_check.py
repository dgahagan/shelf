"""`app/services/update_check.py`: the optional check for a newer Shelf."""

import asyncio
import json
import logging
import sqlite3
import time

import httpx
import pytest
import respx

from app import config, version
from app.database import get_db, set_setting
from app.live_user import UserGone
from app.services import update_check, user_settings

# Bound at collection, before the autouse `update_check_calls` stub patches it.
from app.services.update_check import _ask as real_ask
from app.version import Build

KEYS = ("update_check", "update_check_tried", "update_check_result", "update_check_answer")
URL = "https://api.github.com/repos/dgahagan/shelf/releases?per_page=100"
OLD = json.dumps({"version": "0.1.0", "notes": "old"})


def _release(**changes):
    data = {"tag_name": "v9.8.7", "draft": False, "prerelease": False, "body": "- New"}
    return {**data, **changes}


def _rows():
    """The four rows as they are stored, without the absent ones."""
    with get_db() as db:
        rows = db.execute("SELECT key, value FROM settings").fetchall()
    return {r["key"]: r["value"] for r in rows if r["key"].startswith("update_check")}


def _store(**rows):
    with get_db() as db:
        for key, value in rows.items():
            set_setting(db, key, value)


def _switch(on):
    with get_db() as db:
        update_check.set_enabled(db, on)


@pytest.fixture
def answers(monkeypatch):
    """`answers(status, body)` makes GitHub answer that; returns the calls."""
    def use(status=200, body=None, during=None):
        calls = []

        async def _stub():
            calls.append(_rows())
            await asyncio.sleep(0)
            if during:
                during()
            return status, json.dumps([_release()]).encode() if body is None else body

        monkeypatch.setattr(update_check, "_ask", _stub)
        return calls
    return use


@pytest.fixture
def github(monkeypatch):
    """The real request, against a router that answers for GitHub."""
    monkeypatch.setattr(update_check, "_ask", real_ask)
    with respx.mock(assert_all_called=False) as router:
        yield router.get(URL)


# --- Off ---


@pytest.mark.parametrize("switch", [None, "0", "", "true", b"1", "1 "])
async def test_off_the_daily_check_sends_nothing_and_writes_nothing(switch, update_check_calls):
    rows = {"update_check_tried": "5", "update_check_result": "ok", "update_check_answer": OLD}
    if switch is not None:
        rows["update_check"] = switch
    _store(**rows)
    await update_check.run_if_due()
    assert await update_check.check(update_check.DAY) == "off"
    assert update_check_calls == []
    assert _rows() == rows


async def test_a_new_database_is_off(update_check_calls):
    await update_check.run_if_due()
    assert await update_check.check(update_check.DAY) == "off"
    assert update_check_calls == [] and _rows() == {}


def test_switching_off_forgets_the_answer():
    _store(update_check="1", update_check_tried="5", update_check_result="ok", update_check_answer=OLD)
    _switch(False)
    assert _rows() == {"update_check_tried": "5", "update_check_result": "forgotten"}


async def test_off_and_on_again_buys_no_second_request(answers):
    calls = answers()
    _switch(True)
    await update_check.run_if_due()
    _switch(False)
    _switch(True)
    await update_check.run_if_due()
    assert len(calls) == 1


# --- A press while the daily check is off ---


def _press():
    return update_check.check(update_check.MINUTE, pressed=True)


@pytest.mark.parametrize("switch", [None, "0", "", "true", b"1", "1 "])
async def test_a_press_while_off_asks_once_and_leaves_the_switch(answers, switch):
    calls = answers()
    before = {} if switch is None else {"update_check": switch}
    _store(**before)
    assert await _press() == "claimed"
    assert await _press() == "wait"
    assert len(calls) == 1
    rows = _rows()
    assert abs(time.time() - float(rows.pop("update_check_tried"))) < 60
    answer = json.loads(rows.pop("update_check_answer"))
    assert (answer["version"], answer["notes"]) == ("9.8.7", "- New")
    assert rows == {**before, "update_check_result": "ok"}


async def test_the_first_daily_check_comes_a_day_after_the_press(answers, monkeypatch):
    now = 1_800_000_000.0
    monkeypatch.setattr(update_check.time, "time", lambda: now)
    calls = answers()
    await _press()
    _switch(True)
    now += 86399
    await update_check.run_if_due()
    assert len(calls) == 1
    now += 1
    await update_check.run_if_due()
    assert len(calls) == 2


async def test_saving_as_off_after_a_press_forgets_the_answer(answers):
    answers()
    await _press()
    assert set(_rows()) == {"update_check_tried", "update_check_result", "update_check_answer"}
    _switch(False)
    assert _rows().keys() == {"update_check_tried", "update_check_result"}
    assert _state().result is None and not _state().is_waiting


# --- One request at a time ---


@pytest.mark.parametrize("on, other", [(True, "press"), (True, "job"), (False, "press")])
async def test_two_at_once_make_one_request(answers, on, other):
    calls = answers()
    _switch(on)
    second = _press() if other == "press" else update_check.run_if_due()
    words = await asyncio.gather(_press(), second)
    assert words[0] == "claimed" and words[1] in ("wait", None)
    assert len(calls) == 1


async def test_the_time_is_stored_and_the_old_result_gone_before_the_request(answers):
    calls = answers()
    _store(update_check="1", update_check_result="unusable", update_check_answer=OLD)
    before = time.time()
    await update_check.check(update_check.MINUTE)
    assert set(calls[0]) == {"update_check", "update_check_tried", "update_check_answer"}
    assert before <= float(calls[0]["update_check_tried"]) <= time.time()


async def test_a_cancelled_call_leaves_the_time(monkeypatch):
    started = asyncio.Event()

    async def hangs():
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(update_check, "_ask", hangs)
    _switch(True)
    task = asyncio.create_task(update_check.check(update_check.MINUTE))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert set(_rows()) == {"update_check", "update_check_tried"}
    assert await update_check.check(update_check.MINUTE) == "wait"


@pytest.mark.parametrize("who, age, asks", [
    ("job", 0, False), ("job", -1, True), ("job", 1, False), ("job", 86399, False), ("job", 86400, True),
    ("press", 0, False), ("press", -1, True), ("press", 1, False), ("press", 59, False), ("press", 60, True),
])
async def test_when_the_next_request_is_due(answers, monkeypatch, who, age, asks):
    now = 1_800_000_000.0
    monkeypatch.setattr(update_check.time, "time", lambda: now)
    calls = answers()
    _store(update_check="1", update_check_tried=str(now - age))
    if who == "job":
        await update_check.run_if_due()
    else:
        await _press()
    assert len(calls) == asks


def _is_locked():
    """Does another connection hold the write lock?"""
    rival = sqlite3.connect(config.DATABASE_PATH, timeout=0)
    try:
        rival.execute("BEGIN IMMEDIATE")
        return False
    except sqlite3.OperationalError:
        return True
    finally:
        rival.close()


async def test_the_switch_is_read_under_the_write_lock(answers, monkeypatch):
    """Before the request and before the save, so no other writer comes between."""
    answers()
    _switch(True)
    locked = []

    def is_on(db, real=update_check.is_on):
        locked.append(_is_locked())
        return real(db)

    monkeypatch.setattr(update_check, "is_on", is_on)
    assert await update_check.check(update_check.MINUTE) == "claimed"
    assert locked == [True, True]


async def test_a_press_reads_the_time_under_the_write_lock(answers, monkeypatch):
    """A press never reads the switch, so the test above says nothing about it."""
    answers()
    locked = []

    def stored(db, key, real=update_check._stored):
        if key == "update_check_tried":
            locked.append(_is_locked())
        return real(db, key)

    monkeypatch.setattr(update_check, "_stored", stored)
    assert await _press() == "claimed"
    assert locked == [True, True]


@pytest.mark.parametrize("tried", ["nan", "inf", "-inf", "", "soon", b"now",
                                   pytest.param("9" * 5000, id="long")])
async def test_a_time_that_is_none_is_due_and_overwritten(answers, tried):
    calls = answers()
    if tried == b"now":  # bytes are no time, even when they spell a recent one
        tried = str(time.time()).encode()
    _store(update_check="1", update_check_tried=tried)
    await update_check.run_if_due()
    assert len(calls) == 1
    assert abs(time.time() - float(_rows()["update_check_tried"])) < 60


# --- What is sent ---


async def test_one_plain_request_is_sent(github):
    github.respond(json=[_release()])
    _switch(True)
    assert await update_check.check(update_check.MINUTE) == "claimed"
    assert github.call_count == 1
    request = github.calls.last.request
    assert (request.method, str(request.url), request.content) == ("GET", URL, b"")
    assert request.headers["user-agent"] == "Shelf/1.0 (+https://github.com/dgahagan/shelf)"
    assert set(request.headers) == {"host", "accept", "accept-encoding", "connection", "user-agent"}
    number = version.current().number
    assert number and not any(number in value for value in request.headers.values())


def test_the_address_can_be_moved_for_the_test_suite(monkeypatch):
    assert config.update_check_url() == URL
    monkeypatch.setenv("SHELF_UPDATE_CHECK_URL", "http://127.0.0.1:1/x")
    assert config.update_check_url() == "http://127.0.0.1:1/x"


# --- What counts as an answer ---


async def _outcome(caplog):
    """Asks once over an older stored answer: the result, and the answer now.
    No case may write a log line of Shelf's own."""
    _store(update_check="1", update_check_answer=OLD)
    with caplog.at_level(logging.DEBUG):
        assert await update_check.check(update_check.MINUTE) == "claimed"
    assert [r for r in caplog.records if r.name.startswith("app")] == []
    rows = _rows()
    return rows["update_check_result"], rows["update_check_answer"]


@pytest.mark.parametrize("notes, kept", [("- New\n", "- New\n"), (None, ""), ("", ""), ("ü 😀 <b>", "ü 😀 <b>")])
async def test_a_usable_answer_is_stored(github, caplog, notes, kept):
    github.respond(json=[_release(body=notes)])
    result, answer = await _outcome(caplog)
    assert result == "ok"
    answer = json.loads(answer)
    assert (answer["version"], answer["notes"]) == ("9.8.7", kept)


BAD_FIELDS = [
    *({"tag_name": tag} for tag in (None, 1, "", "v", "9.8.7", "V9.8.7", "v9.8", "v9.8.7.6", "v9.8.7-rc1",
                                    "vv9.8.7", " v9.8.7", "v9.8.7\n", "v٩.8.7", "v1234567890.0.0",
                                    "v<b>1.0.0", ["v9.8.7"])),
    *({field: value} for field in ("draft", "prerelease") for value in (True, None, 0, "false")),
    *({"body": body} for body in (1, ["x"], {}, False, "\ud800")),
]


@pytest.mark.parametrize("changes", BAD_FIELDS, ids=repr)
async def test_a_bad_field_is_refused(github, caplog, changes):
    github.respond(content=json.dumps([_release(**changes)]).encode())
    assert await _outcome(caplog) == ("unusable", OLD)


@pytest.mark.parametrize("field", ["tag_name", "draft", "prerelease", "body"])
async def test_a_missing_field_is_refused(github, caplog, field):
    data = _release()
    del data[field]
    github.respond(json=[data])
    assert await _outcome(caplog) == ("unusable", OLD)


@pytest.mark.parametrize("body", [
    pytest.param(b"", id="empty"),
    pytest.param(b"<html>", id="html"),
    pytest.param(b"null", id="null"),
    pytest.param(b"[]", id="empty list"),
    pytest.param(b"[null]", id="list of nothing"),
    pytest.param(json.dumps(_release()).encode(), id="one release, no list"),
    pytest.param(b"\xff\xfe\xfa", id="not text"),
    pytest.param(b"[" * 60_000, id="deep"),
    pytest.param(b'{"id": ' + b"9" * 5000 + b"}", id="long number"),
])
async def test_a_body_that_is_no_release_is_refused(github, caplog, body):
    github.respond(content=body)
    assert await _outcome(caplog) == ("unusable", OLD)


@pytest.mark.parametrize("status", [201, 204, 301, 302, 403, 404, 429, 500, 503])
async def test_any_other_status_is_refused(github, caplog, status):
    headers = {"location": "https://elsewhere.test/"} if status in (301, 302) else {}
    github.respond(status, json=[_release()], headers=headers)
    assert await _outcome(caplog) == ("unusable", OLD)
    assert github.call_count == 1  # neither retried nor followed


class _Pieces(httpx.AsyncByteStream):
    def __init__(self, data, size, wait=0.0):
        self.pieces = [data[i:i + size] for i in range(0, len(data), size)]
        self.wait = wait

    async def __aiter__(self):
        for piece in self.pieces:
            await asyncio.sleep(self.wait)
            yield piece


@pytest.mark.parametrize("with_length", [True, False])
@pytest.mark.parametrize("extra, result", [(0, "ok"), (1, "unusable")])
async def test_the_size_limit(github, caplog, with_length, extra, result):
    limit = 2 * 1024 * 1024
    empty = len(json.dumps([_release(body="")]).encode())
    body = json.dumps([_release(body="x" * (limit - empty + extra))]).encode()
    assert len(body) == limit + extra
    if with_length:
        github.respond(content=body)
    else:
        github.mock(return_value=httpx.Response(200, stream=_Pieces(body, 9000)))
    got, answer = await _outcome(caplog)
    assert got == result and (answer == OLD) == (result == "unusable")


async def test_an_answer_that_trickles_in_is_cut_off(github, caplog, monkeypatch):
    """Each piece is quick, so only the total limit can end it."""
    assert update_check.TOTAL_SECONDS == 10
    monkeypatch.setattr(update_check, "TOTAL_SECONDS", 0.2)
    body = json.dumps([_release()]).encode()
    github.mock(return_value=httpx.Response(200, stream=_Pieces(body, 2, wait=0.03)))
    assert await _outcome(caplog) == ("unreachable", OLD)


@pytest.mark.parametrize("error, result", [
    (httpx.ConnectError, "unreachable"),
    (httpx.ConnectTimeout, "unreachable"),
    (httpx.ReadTimeout, "unreachable"),
    (httpx.ReadError, "unreachable"),
    (httpx.RemoteProtocolError, "unreachable"),
    (httpx.DecodingError, "unusable"),
])
async def test_a_failed_request(github, caplog, error, result):
    github.mock(side_effect=error)
    assert await _outcome(caplog) == (result, OLD)
    assert github.call_count == 1


async def test_a_bug_is_not_hidden(monkeypatch):
    async def broken():
        raise KeyError("bug")

    monkeypatch.setattr(update_check, "_ask", broken)
    _switch(True)
    with pytest.raises(KeyError):
        await update_check.check(update_check.MINUTE)


# --- The switch or the database changed while the request was open ---


async def test_a_daily_answer_after_switching_off_is_not_saved(answers):
    calls = answers(during=lambda: _switch(False))
    _store(update_check="1", update_check_answer=OLD)
    await update_check.run_if_due()  # the job's own call, so that its flag counts
    assert len(calls) == 1
    assert _rows().keys() == {"update_check_tried", "update_check_result"}
    assert _state().result is None and not _state().is_waiting


async def test_the_answer_of_a_press_after_switching_off_is_saved(answers):
    calls = answers(during=lambda: _switch(False))
    _store(update_check="1", update_check_answer=OLD)
    assert await _press() == "claimed"
    assert len(calls) == 1
    rows = _rows()
    assert set(rows) == {"update_check_tried", "update_check_result", "update_check_answer"}
    assert rows["update_check_result"] == "ok"
    assert json.loads(rows["update_check_answer"])["version"] == "9.8.7"


@pytest.mark.parametrize("pressed", [False, True])
async def test_an_answer_after_a_restored_backup_is_not_saved(answers, pressed):
    """The backup has the check on too, so only its time tells them apart."""
    restored = {"update_check": "1", "update_check_tried": "1700000000.5",
                "update_check_result": "unreachable", "update_check_answer": OLD}
    calls = answers(during=lambda: _store(**restored))
    _switch(True)
    assert await update_check.check(update_check.MINUTE, pressed=pressed) == "claimed"
    assert len(calls) == 1
    assert _rows() == restored


# --- The background job ---


async def _wakes(monkeypatch, count):
    """Run the loop through `count` waits of five minutes, then cancel it."""
    from app import main

    waits = []

    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) > count:
            raise asyncio.CancelledError

    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await main._periodic_update_check()
    return waits


async def test_the_job_waits_first_and_goes_on_after_a_failure(monkeypatch, caplog):
    passes = []

    async def fails_once():
        passes.append(True)
        if len(passes) == 1:
            raise RuntimeError("bug")

    monkeypatch.setattr(update_check, "run_if_due", fails_once)
    assert await _wakes(monkeypatch, 0) == [300]
    assert passes == []
    assert await _wakes(monkeypatch, 3) == [300] * 4
    assert len(passes) == 3
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert [r.getMessage() for r in errors] == ["Update check failed"]


async def test_the_job_does_nothing_while_the_check_is_off(monkeypatch, update_check_calls):
    await _wakes(monkeypatch, 1)
    assert update_check_calls == [] and _rows() == {}


# --- What the stored answer means ---


def _build(number):
    return Build(number, True, ())


def _answer(number, notes="- New"):
    return json.dumps({"version": number, "notes": notes})


def _newer(running):
    with get_db() as db:
        return update_check.newer(db, _build(running))


def _state(running="1.0.0"):
    with get_db() as db:
        return update_check.state(db, _build(running))


@pytest.mark.parametrize("stored, running, shown", [
    ("0.10.0", "0.9.9", True),
    ("1.0.0", "0.99.99", True),
    ("0.9.9", "0.10.0", False),
    ("1.0.0", "1.0.0", False),
    ("1.0.0", None, False),
])
def test_versions_compare_as_numbers(stored, running, shown):
    _store(update_check="1", update_check_answer=_answer(stored))
    assert (_newer(running) is not None) == shown


def test_a_newer_version_comes_with_its_notes_and_links():
    """The stored form is the one Shelf wrote before 0.182.0: one version, and
    nothing about the versions before it."""
    _store(update_check="1", update_check_answer=_answer("1.2.0", "### Added\n- **One** [x](https://x.test)"))
    url = "https://github.com/dgahagan/shelf/releases/tag/v1.2.0"
    assert _newer("1.1.0") == update_check.Newer(
        version="1.2.0",
        running_version="1.1.0",
        releases=[update_check.NewerRelease("1.2.0", [("heading", "Added"), ("item", "One x")], url)],
        is_complete=False,
        found=None,
        release_url=url,
        upgrade_url="https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md",
    )


def test_while_off_home_and_the_bell_are_quiet_and_the_version_page_is_not(admin_user):
    _store(update_check="0", update_check_tried="1700000000", update_check_result="ok",
           update_check_answer=_answer("1.2.0"))
    assert _newer("1.1.0").version == "1.2.0"
    assert _state() == update_check.State(False, "2023-11-14 22:13 UTC", "ok")
    with get_db() as db:
        assert update_check.newest(db, _build("1.1.0")) is None
    assert _on_home(admin_user) is None


BROKEN_ANSWERS = [
    pytest.param(_answer("9.0.0").encode(), id="bytes"),
    pytest.param('{"version": "9.0.0"', id="broken"),
    pytest.param("", id="empty"),
    pytest.param("[]", id="list"),
    pytest.param("null", id="null"),
    pytest.param("[" * 60_000, id="deep"),
    pytest.param('{"version": "9.0.0"}', id="no notes"),
    pytest.param(_answer("9.0.0", None), id="null notes"),
    pytest.param(_answer("9.0.0", "\ud800"), id="half a character"),
    pytest.param(_answer("9.0"), id="short version"),
    pytest.param(_answer("<b>9.0.0</b>"), id="markup version"),
    pytest.param(_answer(9), id="number version"),
]


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("value", BROKEN_ANSWERS)
def test_a_stored_answer_that_is_not_usable_shows_nothing(value, on):
    _store(update_check="1" if on else "0", update_check_tried="1700000000", update_check_result="ok",
           update_check_answer=value)
    assert _newer("1.0.0") is None
    assert _state() == update_check.State(is_on=on, tried="2023-11-14 22:13 UTC")
    assert _state(None).newest is None


def test_newest_compares_numbers_and_leaves_the_notes_alone(monkeypatch):
    _store(update_check="1", update_check_answer=_answer("1.10.0"))
    monkeypatch.setattr(update_check.release_notes, "reduce_notes",
                        lambda notes: pytest.fail("the notes were reduced"))
    with get_db() as db:
        assert update_check.newest(db, _build("1.9.0")) == "1.10.0"
        assert update_check.newest(db, _build("1.10.0")) is None
        assert update_check.newest(db, _build(None)) is None
    _switch(False)
    with get_db() as db:
        assert update_check.newest(db, _build("1.9.0")) is None


def test_a_dismissal_covers_that_version_and_older_ones(admin_user):
    _store(update_check="1", update_check_answer=_answer("1.10.0"))
    with get_db() as db:
        assert update_check.is_dismissed(db, admin_user["id"], "1.10.0") is False
    _dismiss(admin_user, "1.10.0")
    with get_db() as db:
        asked = {v: update_check.is_dismissed(db, admin_user["id"], v) for v in ("1.9.0", "1.10.0", "1.11.0")}
    assert asked == {"1.9.0": True, "1.10.0": True, "1.11.0": False}


def test_an_update_takes_the_notice_away(monkeypatch, update_check_calls):
    _store(update_check="1", update_check_answer=_answer("1.2.0"))

    def shown():
        with get_db() as db:
            return update_check.newer(db, version.current())

    monkeypatch.setattr(version, "_build", _build("1.1.0"))
    assert shown().version == "1.2.0"
    monkeypatch.setattr(version, "_build", _build("1.2.0"))
    assert shown() is None
    assert update_check_calls == []


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("result", ["ok", "unreachable", "unusable"])
def test_the_state_after_an_attempt(result, on):
    _store(update_check="1" if on else "0", update_check_tried="1700000000.25", update_check_result=result,
           update_check_answer=_answer("1.2.0"))
    assert _state() == update_check.State(on, "2023-11-14 22:13 UTC", result)
    assert _state(None).newest == ("1.2.0" if result == "ok" else None)


@pytest.mark.parametrize("rows", [
    {}, {"update_check_tried": "nan"}, {"update_check_tried": "inf"}, {"update_check_tried": "1e300"},
    {"update_check_tried": "soon"}, {"update_check_tried": b"1700000000"},
], ids=repr)
def test_an_unreadable_time_reads_as_never_tried(rows):
    _store(update_check="1", update_check_result="ok", update_check_answer=_answer("1.2.0"), **rows)
    assert _state() == update_check.State(is_on=True)
    _store(update_check="0")
    assert _state() == update_check.State(is_on=False)


@pytest.mark.parametrize("result", [None, "", "<b>", b"ok"])
def test_an_unreadable_result_reads_as_absent(result):
    rows = {} if result is None else {"update_check_result": result}
    _store(update_check="1", update_check_tried="1700000000", update_check_answer=_answer("1.2.0"), **rows)
    assert _state() == update_check.State(is_on=True, tried="2023-11-14 22:13 UTC")


# --- Every version in between ---


def _listed(*numbers, **changes):
    return [_release(tag_name=f"v{n}", body=f"- In {n}", **changes) for n in numbers]


async def _check(github, monkeypatch, running, releases):
    """What is stored after a check by a copy of version `running`."""
    monkeypatch.setattr(version, "_build", _build(running))
    github.respond(json=releases)
    assert await _press() == "claimed"
    return json.loads(_rows()["update_check_answer"])


def _shown(running):
    newer = _newer(running)
    return [release.number for release in newer.releases], newer.is_complete


async def test_every_version_since_the_running_one_is_kept(github, monkeypatch):
    """By number and not in GitHub's order, without what is no published version."""
    before = time.time()
    stored = await _check(github, monkeypatch, "1.9.0", [
        *_listed("1.11.0"), *_listed("3.0.0", draft=True), *_listed("2.0.0", prerelease=True),
        *_listed("1.12.0", "1.10.0"), _release(tag_name="demo-files"), *_listed("1.9.0", "1.8.0")])
    assert github.call_count == 1
    assert before <= stored.pop("at") <= time.time()
    assert stored == {
        "version": "1.12.0", "notes": "- In 1.12.0", "reaches": "1.9.0",
        "earlier": [{"version": "1.11.0", "notes": "- In 1.11.0"}, {"version": "1.10.0", "notes": "- In 1.10.0"}]}
    assert _shown("1.9.0") == (["1.12.0", "1.11.0", "1.10.0"], True)
    assert _newer("1.9.0").releases[1] == update_check.NewerRelease(
        "1.11.0", [("item", "In 1.11.0")], "https://github.com/dgahagan/shelf/releases/tag/v1.11.0")


async def test_a_list_that_does_not_reach_the_running_version_says_so(github, monkeypatch):
    stored = await _check(github, monkeypatch, "1.0.0", _listed("1.9.0", "1.8.0", "1.7.0"))
    assert stored["reaches"] == "1.7.0"
    assert _shown("1.0.0") == (["1.9.0", "1.8.0", "1.7.0"], False)
    # Updated half-way since: what is left has no gap.
    assert _shown("1.7.0") == (["1.9.0", "1.8.0"], True)


async def test_a_downgrade_after_the_check_leaves_a_gap(github, monkeypatch):
    await _check(github, monkeypatch, "1.8.0", _listed("1.9.0", "1.8.0", "1.7.0"))
    assert _shown("1.8.0") == (["1.9.0"], True)
    assert _shown("1.6.0") == (["1.9.0"], False)


@pytest.mark.parametrize("running", [None, "1.9.0", "2.0.0"])
async def test_a_copy_that_is_unknown_or_not_older_keeps_only_the_newest(github, monkeypatch, running):
    stored = await _check(github, monkeypatch, running, _listed("1.9.0", "1.8.0"))
    assert (stored["version"], stored["earlier"]) == ("1.9.0", [])
    assert _newer(running) is None


async def test_one_unusable_release_refuses_the_list(github, monkeypatch, caplog):
    """Leaving it out would hide a hole."""
    github.respond(json=[*_listed("1.9.0"), _release(tag_name="v1.8.0", body=5), *_listed("1.7.0")])
    assert await _outcome(caplog) == ("unusable", OLD)


GOOD = {"version": "1.9.0", "notes": "- New", "earlier": [{"version": "1.8.0", "notes": "- x"}],
        "reaches": "1.0.0", "at": 1700000000.5}


def test_the_stored_form_that_the_next_cases_damage():
    _store(update_check_answer=json.dumps(GOOD))
    assert _shown("1.0.0") == (["1.9.0", "1.8.0"], True)
    assert _newer("1.0.0").found == "2023-11-14 22:13 UTC"


@pytest.mark.parametrize("damage", [
    {"earlier": None}, {"earlier": {}}, {"earlier": [None]}, {"earlier": [{"version": "1.8.0"}]},
    {"earlier": [{"version": "<b>", "notes": ""}]}, {"earlier": [{"version": "1.8.0", "notes": "\ud800"}]},
    {"reaches": None}, {"reaches": 1}, {"reaches": "1.0"},
], ids=repr)
def test_damage_beside_a_good_version_shows_that_version_and_the_gap(damage):
    _store(update_check_answer=json.dumps({**GOOD, **damage}))
    assert _shown("1.0.0") == (["1.9.0"], False)


@pytest.mark.parametrize("at", [None, True, "1700000000", 1e300, float("nan"), []], ids=repr)
def test_a_damaged_time_is_not_shown(at):
    _store(update_check_answer=json.dumps({**GOOD, "at": at}))
    assert _newer("1.0.0").found is None
    assert _shown("1.0.0") == (["1.9.0", "1.8.0"], True)


async def test_shelf_0_181_reads_what_is_stored_now(github, monkeypatch):
    """After a downgrade. It took these two keys and looked at no other."""
    stored = await _check(github, monkeypatch, "1.0.0", _listed("1.9.0", "1.8.0"))
    assert update_check._checked(stored.get("version"), stored.get("notes")) == ("1.9.0", "- In 1.9.0")


def test_home_reduces_no_notes(admin_user, monkeypatch):
    _store(update_check="1", update_check_answer=json.dumps(GOOD))
    monkeypatch.setattr(update_check.release_notes, "reduce_notes",
                        lambda notes: pytest.fail("the notes were reduced"))
    assert _on_home(admin_user) == "1.9.0"


@pytest.mark.parametrize("age, waiting", [(0, True), (19, True), (21, False), (-5, False)])
def test_waiting_for_an_answer(monkeypatch, age, waiting):
    monkeypatch.setattr(update_check.time, "time", lambda: 1_800_000_000.0)
    _store(update_check="1", update_check_tried=str(1_800_000_000.0 - age))
    assert _state().is_waiting is waiting
    _store(update_check_result="unreachable")
    assert _state().is_waiting is False


# --- Dismissing ---


def _dismiss(user, number):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        update_check.dismiss(db, user["id"], number)


def _on_home(user, running="1.0.0"):
    with get_db() as db:
        notice = update_check.home_notice(db, user["id"], _build(running))
    return notice and notice.version


def _dismissed_rows():
    with get_db() as db:
        rows = db.execute("SELECT user_id, value FROM user_settings WHERE key = 'update_check_dismissed'")
        return {r["user_id"]: r["value"] for r in rows}


def test_dismissing_hides_it_for_that_person_until_a_newer_version(admin_user, viewer_user):
    _store(update_check="1", update_check_answer=_answer("1.9.0"))
    assert _on_home(admin_user) == _on_home(viewer_user) == "1.9.0"
    _dismiss(admin_user, "1.9.0")
    assert _on_home(admin_user) is None
    assert _on_home(viewer_user) == "1.9.0"
    assert _newer("1.0.0").version == "1.9.0"
    _store(update_check_answer=_answer("1.10.0"))
    assert _on_home(admin_user) == "1.10.0"


@pytest.mark.parametrize("number", ["1.4.0", "1.5.0", "1.6.1", "9.0.0", "", "1.6", "1.6.0 ", "<b>", None])
def test_a_version_that_may_not_be_dismissed_writes_nothing(admin_user, number):
    _store(update_check="1", update_check_answer=_answer("1.5.0"))
    _dismiss(admin_user, "1.5.0")
    _store(update_check_answer=_answer("1.6.0"))
    _dismiss(admin_user, number)
    assert _dismissed_rows() == {admin_user["id"]: "1.5.0"}


def test_nothing_is_dismissed_without_a_stored_answer(admin_user):
    _dismiss(admin_user, "1.0.0")
    _store(update_check="1")
    _dismiss(admin_user, "1.0.0")
    assert _dismissed_rows() == {}


def test_nothing_is_dismissed_while_the_check_is_off(admin_user):
    _store(update_check_answer=_answer("1.2.0"))
    _dismiss(admin_user, "1.2.0")
    assert _dismissed_rows() == {}
    _store(update_check="1")
    _dismiss(admin_user, "1.2.0")
    assert _dismissed_rows() == {admin_user["id"]: "1.2.0"}


@pytest.mark.parametrize("stored", ["soon", "1.9", b"1.9.0"])
def test_an_unreadable_dismissal_counts_as_none(admin_user, stored):
    _store(update_check="1", update_check_answer=_answer("1.2.0"))
    with get_db() as db:
        user_settings.put(db, admin_user["id"], "update_check_dismissed", "1.2.0")
        db.execute("UPDATE user_settings SET value = ?", (stored,))
    assert _on_home(admin_user) == "1.2.0"
    _dismiss(admin_user, "1.2.0")
    assert _on_home(admin_user) is None


@pytest.mark.parametrize("key", KEYS)
def test_a_stored_text_that_is_not_utf8_reads_as_absent(admin_user, key):
    """SQLite accepts it, but the driver raises on reading it as text."""
    rows = {"update_check": "1", "update_check_tried": "1700000000", "update_check_result": "ok",
            "update_check_answer": _answer("1.2.0")}
    _store(**{k: v for k, v in rows.items() if k != key})
    absent = (_state(), _on_home(admin_user))
    _store(**rows)
    with get_db() as db:
        db.execute("UPDATE settings SET value = CAST(x'80' AS TEXT) WHERE key = ?", (key,))
    assert (_state(), _on_home(admin_user)) == absent


def test_a_dismissal_that_is_not_utf8_counts_as_none(admin_user):
    _store(update_check="1", update_check_answer=_answer("1.2.0"))
    _dismiss(admin_user, "1.2.0")
    with get_db() as db:
        db.execute("UPDATE user_settings SET value = CAST(x'80' AS TEXT)")
    assert _on_home(admin_user) == "1.2.0"


def test_an_account_deleted_before_the_write(admin_user):
    _store(update_check="1", update_check_answer=_answer("1.2.0"))
    with get_db() as db:
        db.execute("DELETE FROM users WHERE id = ?", (admin_user["id"],))
    with pytest.raises(UserGone):
        _dismiss(admin_user, "1.2.0")
