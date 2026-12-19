"""audiobookshelf.finished_listens: one GET /api/me, read as untrusted input.
And abs_finished.classify: what one finish means beside the reader's reads.
"""
import logging
import time
from datetime import datetime

import httpx
import pytest
import respx

from app.services import audiobookshelf
from app.services.abs_finished import CLOSES, IMPORTED, IN_HISTORY, MAYBE, NEW, classify
from app.services.audiobookshelf import AbsFailure, Finish, FinishedListens, finished_listens

ABS = "http://abs.example:13378"
KEY = "key-SECRET-123"
OWN_TOKEN = "account-token-SECRET-xyz"

# 2026-03-14 12:00 and 2026-03-10 12:00, local clock
FIN = int(datetime(2026, 3, 14, 12).timestamp() * 1000)
STA = int(datetime(2026, 3, 10, 12).timestamp() * 1000)


def row(**over):
    base = {
        "id": "p1", "libraryItemId": "li_1", "episodeId": None,
        "mediaItemType": "book", "isFinished": True,
        "startedAt": STA, "finishedAt": FIN,
    }
    base.update(over)
    return {k: v for k, v in base.items() if v is not ...}


def me(rows, **over):
    body = {"id": "u1", "username": "dana", "token": OWN_TOKEN, "mediaProgress": rows}
    body.update(over)
    return httpx.Response(200, json=body)


async def run(response, url=ABS):
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ABS}/api/me").mock(return_value=response)
        return await finished_listens(url, KEY)


async def test_a_finished_book_is_read():
    out = await run(me([row()]))
    assert isinstance(out, FinishedListens)
    assert out.account_id == "u1" and out.username == "dana" and out.unusable == 0
    (f,) = out.finishes
    assert f.identity == f"p1:{FIN}"
    assert f.library_item_id == "li_1"
    assert f.finished_ms == FIN
    assert f.day == "2026-03-14"
    assert f.start == "2026-03-10"


async def test_sends_the_key_as_bearer_and_tolerates_a_trailing_slash():
    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{ABS}/api/me").mock(return_value=me([]))
        await finished_listens(ABS + "/", KEY)
    assert route.calls.last.request.headers["authorization"] == f"Bearer {KEY}"


async def test_an_empty_list_is_a_good_answer_and_a_missing_one_is_not():
    out = await run(me([]))
    assert isinstance(out, FinishedListens) and out.finishes == []
    body = {"id": "u1", "username": "dana"}
    assert await run(httpx.Response(200, json=body)) == AbsFailure("unexpected")
    assert await run(me("nope")) == AbsFailure("unexpected")
    assert await run(me(None)) == AbsFailure("unexpected")


@pytest.mark.parametrize("started", [FIN, FIN + 1000, None, True, "x", 1.5, 0, -5])
async def test_a_start_is_kept_only_when_earlier_than_the_finish(started):
    out = await run(me([row(startedAt=started)]))
    assert out.finishes[0].start is None


async def test_a_missing_started_at_key_leaves_the_start_empty():
    out = await run(me([row(startedAt=...)]))
    assert out.finishes[0].start is None and out.unusable == 0


@pytest.mark.parametrize("bad", [True, 1.5e12, "1700000000000", 0, -1, None, 10**30, 10**18])
async def test_an_unusable_finished_at_is_counted_not_imported(bad):
    out = await run(me([row(finishedAt=bad), row(id="p2", libraryItemId="li_2")]))
    assert [f.library_item_id for f in out.finishes] == ["li_2"]
    assert out.unusable == 1


async def test_a_missing_finished_at_is_counted():
    out = await run(me([row(finishedAt=...)]))
    assert out.finishes == [] and out.unusable == 1


async def test_a_finish_a_day_ahead_is_usable_and_two_days_ahead_is_not():
    now = int(time.time() * 1000)
    soon = await run(me([row(finishedAt=now + 23 * 3600 * 1000)]))
    far = await run(me([row(finishedAt=now + 48 * 3600 * 1000)]))
    assert len(soon.finishes) == 1
    assert far.finishes == [] and far.unusable == 1


@pytest.mark.parametrize("field,value", [
    ("id", None), ("id", ""), ("id", 7), ("id", "x" * 101), ("id", "a\nb"),
    ("libraryItemId", None), ("libraryItemId", ""), ("libraryItemId", ["x"]),
    ("libraryItemId", "y" * 101),
])
async def test_an_unusable_id_is_counted(field, value):
    out = await run(me([row(**{field: value})]))
    assert out.finishes == [] and out.unusable == 1


async def test_an_id_of_exactly_100_characters_is_usable():
    out = await run(me([row(id="x" * 100)]))
    assert len(out.finishes) == 1


async def test_rows_that_are_not_finished_books_are_ignored_not_counted():
    rows = [
        row(isFinished=False, finishedAt=None, id="a"),
        row(isFinished="true", id="b"),
        row(isFinished=1, id="c"),
        row(episodeId="ep1", id="d"),
        row(mediaItemType="podcast", id="e"),
        row(mediaItemType="podcastEpisode", id="f"),
        "junk", None, 5,
    ]
    out = await run(me(rows))
    assert out.finishes == [] and out.unusable == 0


async def test_an_absent_media_item_type_and_an_ebook_row_count():
    rows = [row(id="a", mediaItemType=...), row(id="b", episodeId=...)]
    out = await run(me(rows))
    assert {f.identity.split(":")[0] for f in out.finishes} == {"a", "b"}


async def test_a_replayed_row_with_one_identity_is_one_finish():
    out = await run(me([row(), row()]))
    assert len(out.finishes) == 1


async def test_a_second_listen_on_the_same_progress_id_is_a_second_identity():
    out = await run(me([row(), row(finishedAt=FIN + 86400000)]))
    assert len(out.finishes) == 2


async def test_finishes_come_newest_first():
    rows = [row(id="a", finishedAt=FIN), row(id="b", finishedAt=FIN + 86400000),
            row(id="c", finishedAt=FIN - 86400000)]
    out = await run(me(rows))
    assert [f.identity.split(":")[0] for f in out.finishes] == ["b", "a", "c"]


async def test_the_username_is_cut_and_a_non_string_is_blank():
    assert (await run(me([], username="n" * 300))).username == "n" * 100
    assert (await run(me([], username=42))).username == ""
    assert (await run(me([], username=None))).username == ""


@pytest.mark.parametrize("account_id", [None, 5, "", ["u"]])
async def test_an_account_without_a_string_id_is_unexpected(account_id):
    assert await run(me([], id=account_id)) == AbsFailure("unexpected")


async def test_the_accounts_own_token_is_not_in_the_result():
    out = await run(me([row()]))
    assert OWN_TOKEN not in repr(out)


@pytest.mark.parametrize("status", [401, 403])
async def test_a_refused_key_never_parses_the_body(status):
    resp = httpx.Response(status, content=b"Unauthorized")
    assert await run(resp) == AbsFailure("refused")


@pytest.mark.parametrize("status", [404, 429, 500, 502, 204, 304])
async def test_other_statuses_are_unexpected(status):
    assert await run(httpx.Response(status, content=b"")) == AbsFailure("unexpected")


async def test_a_reply_that_is_not_json_or_not_an_object_is_unexpected():
    assert await run(httpx.Response(200, content=b"<html>")) == AbsFailure("unexpected")
    assert await run(httpx.Response(200, content=b"")) == AbsFailure("unexpected")
    assert await run(httpx.Response(200, json=[1, 2])) == AbsFailure("unexpected")
    assert await run(httpx.Response(200, json="x")) == AbsFailure("unexpected")


async def test_a_deeply_nested_reply_is_unexpected_not_a_crash():
    deep = b"[" * 200000 + b"]" * 200000
    assert await run(httpx.Response(200, content=deep)) == AbsFailure("unexpected")


async def test_a_reply_over_the_cap_is_unexpected(monkeypatch):
    monkeypatch.setattr(audiobookshelf, "_ME_MAX_BYTES", 200)
    big = me([row(id=f"p{i}") for i in range(20)])
    assert await run(big) == AbsFailure("unexpected")


@pytest.mark.parametrize("exc", [
    httpx.ConnectError("no"), httpx.ReadTimeout("slow"),
    httpx.RemoteProtocolError("bad"), httpx.LocalProtocolError(f"Illegal header {KEY}"),
])
async def test_a_transport_error_is_unreachable(exc):
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ABS}/api/me").mock(side_effect=exc)
        assert await finished_listens(ABS, KEY) == AbsFailure("unreachable")


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_a_redirect_is_unexpected_and_the_other_host_sees_nothing(status):
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ABS}/api/me").mock(return_value=httpx.Response(
            status, headers={"Location": "http://evil.example/api/me"}))
        other = router.get("http://evil.example/api/me").mock(return_value=me([row()]))
        out = await finished_listens(ABS, KEY)
    assert out == AbsFailure("unexpected")
    assert other.call_count == 0


async def test_nothing_secret_is_logged(caplog):
    caplog.set_level(logging.DEBUG)
    await run(me([row()]))
    await run(httpx.Response(401, content=b"Unauthorized"))
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ABS}/api/me").mock(
            side_effect=httpx.LocalProtocolError(f"Illegal header value {KEY}"))
        await finished_listens(ABS, KEY)
    logged = caplog.text
    assert KEY not in logged and OWN_TOKEN not in logged
    assert "dana" not in logged


@pytest.mark.parametrize("effect", [
    {"return_value": httpx.Response(503, content=b"")},
    {"side_effect": httpx.ConnectError("no")},
])
async def test_there_is_one_attempt_and_no_retry(effect, monkeypatch):
    async def no_sleep(_):
        pass
    monkeypatch.setattr("app.services.outbound._sleep", no_sleep)
    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{ABS}/api/me").mock(**effect)
        out = await finished_listens(ABS, KEY)
    assert isinstance(out, AbsFailure)
    assert route.call_count == 1


# --- classify ----------------------------------------------------------------

DAY = "2026-03-14"


def finish(day=DAY, start=None):
    return Finish(f"p1:{day}", "li_1", 0, day, start)


def read(outcome="finished", ended=None, started=None, *, id=1, created="2026-06-01"):
    return {"id": id, "started_at": started, "ended_at": ended, "outcome": outcome,
            "sort_day": (ended or created)[:10]}


def rule_of(*reads, held=False, status="read", **over):
    return classify(finish(**over), list(reads), status, held).rule


def test_a_held_identity_is_already_imported_before_any_other_rule():
    v = classify(finish(start="2026-03-10"), [read(ended=DAY)], "read", True)
    assert (v.rule, v.start, v.status_after) == (IMPORTED, None, "read")


@pytest.mark.parametrize("ended,rule", [
    ("2026-03-12", NEW), ("2026-03-13", IN_HISTORY), (DAY, IN_HISTORY),
    ("2026-03-15", IN_HISTORY), ("2026-03-16", NEW),
])
def test_a_finished_read_within_one_day_is_the_same_read(ended, rule):
    assert rule_of(read(ended=ended)) == rule


def test_within_one_day_crosses_a_month_and_a_year():
    assert rule_of(read(ended="2026-02-28"), day="2026-03-01") == IN_HISTORY
    assert rule_of(read(ended="2026-01-01"), day="2025-12-31") == IN_HISTORY


@pytest.mark.parametrize("ended,rule", [
    (None, MAYBE), ("", MAYBE),
    ("2026-03", MAYBE), ("2026", MAYBE),
    ("2026-02", NEW), ("2026-04", NEW), ("2025", NEW),
    # Not a date of any precision: never a match, never a crash.
    ("2026-02-31", NEW), ("2", NEW), ("sometime..", NEW),
])
def test_a_finished_read_without_a_full_day_may_be_the_same(ended, rule):
    r = read(ended=ended)
    v = classify(finish(), [r], "read", False)
    assert v.rule == rule
    assert v.read == (r if rule == MAYBE else None)


def test_a_month_that_ends_the_day_before_the_finish_does_not_contain_it():
    assert rule_of(read(ended="2026-02"), day="2026-03-01") == NEW


@pytest.mark.parametrize("ended,rule", [
    ("2026-03-12", NEW), ("2026-03-13", MAYBE), (DAY, MAYBE),
    ("2026-03-15", MAYBE), ("2026-03-16", NEW), (None, NEW), ("2026-03", NEW),
])
def test_a_dnf_read_may_be_the_same_only_within_one_day(ended, rule):
    assert rule_of(read("dnf", ended), status="dnf") == rule


@pytest.mark.parametrize("started,rule", [
    ("2026-03-13", CLOSES), (DAY, CLOSES), ("2026-03-15", NEW),
    ("2026-03", CLOSES), ("2026-04", NEW), ("2026", CLOSES), (None, CLOSES),
])
@pytest.mark.parametrize("status", ["reading", "paused"])
def test_an_open_read_that_had_started_is_finished_by_it(started, rule, status):
    r = read(None, started=started)
    v = classify(finish(), [r], status, False)
    assert v.rule == rule
    assert v.read == (r if rule == CLOSES else None)
    # A later re-read keeps its status; a closed read makes the item Read.
    assert v.status_after == ("read" if rule == CLOSES else status)


def test_the_first_rule_wins_whatever_the_order_of_the_reads():
    open_read, undated, same = read(None, id=3), read(id=2), read(ended=DAY, id=1)
    assert rule_of(open_read, undated, same, status="reading") == IN_HISTORY
    assert rule_of(open_read, undated, status="reading") == MAYBE
    assert rule_of(open_read, read(ended="2020-01-01"), status="reading") == CLOSES


def test_no_reads_is_new_and_the_start_is_kept():
    v = classify(finish(start="2026-03-10"), [], "want_to_read", False)
    assert (v.rule, v.read, v.start, v.status_after) == (NEW, None, "2026-03-10", "read")


@pytest.mark.parametrize("ended,start", [
    ("2026-03-09", "2026-03-10"),  # the earlier listen ended before this start
    ("2026-03-10", None), ("2026-03-11", None), ("2026-05-01", None),
    ("2026-03", None), ("2026-02", "2026-03-10"), (None, "2026-03-10"),
])
def test_a_start_that_belongs_to_an_earlier_listen_is_dropped(ended, start):
    v = classify(finish(start="2026-03-10"), [read(ended=ended)], "read", False)
    assert v.start == start


def test_a_dnf_read_does_not_claim_the_start():
    v = classify(finish(start="2026-03-01"), [read("dnf", "2026-03-05")], "dnf", False)
    assert v.start == "2026-03-01"


def test_on_an_open_read_the_start_fills_only_a_blank_one():
    blank = classify(finish(start="2026-03-10"), [read(None)], "reading", False)
    dated = classify(finish(start="2026-03-10"), [read(None, started="2026-03-02")],
                     "reading", False)
    earlier = classify(finish(start="2026-03-10"), [read(None, id=2), read(ended="2026-03-11")],
                       "reading", False)
    assert (blank.start, dated.start) == ("2026-03-10", None)
    # That listen ended three days before the finish: too far to be the same read.
    assert (earlier.rule, earlier.start) == (CLOSES, None)
