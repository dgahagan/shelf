"""The reading-state push: status and rating in one mutation, the finish
date onto a Hardcover read (design §§ 1, 2; plan T5).

Every test stubs `_graphql_outcome` with `_Fake`, which answers by
operation and records `(operation, query, variables)`; the real client
functions run above it (G31), and nothing reaches the network.
"""
import asyncio
import re
from datetime import date

import pytest

from app import config, household
from app.database import get_db
from app.services import hardcover as hc
from app.services import provider_result, reading, user_settings
from app.services.item_write import update_item_fields
from tests.conftest import _insert_item, personal_state

TODAY = date.today().isoformat()

# Longest name first where one is a prefix of another.
_OPS = ("update_user_book_read", "insert_user_book_read", "user_books_by_pk",
        "update_user_book", "insert_user_book", "user_books", "me")


def _op(query: str) -> str:
    for name in _OPS:
        if re.search(rf"\b{name}\s*[({{]", query):
            return name
    return "other"


class _Fake:
    """Stands in for `_graphql_outcome`: answers each operation, records it."""

    def __init__(self, monkeypatch, *, me=1, reads=None, latest_found=True,
                 update_ok=True, new_read_id=901):
        self.me = me
        self.reads = reads if reads is not None else []
        self.latest_found = latest_found
        self.update_ok = update_ok
        self.new_read_id = new_read_id
        self.calls = []
        monkeypatch.setattr(hc, "_graphql_outcome", self._answer)

    @property
    def ops(self):
        return [c[0] for c in self.calls]

    def sent(self, op):
        return [c for c in self.calls if c[0] == op]

    async def _answer(self, query, variables=None, token=None, client=None):
        op = _op(query)
        self.calls.append((op, query, variables))
        if op == "me":
            data = {"me": [{"id": self.me}]}
        elif op == "update_user_book":
            ubid = int(re.search(r"update_user_book\(id: (\d+)", query).group(1))
            data = {"update_user_book": {"id": ubid} if self.update_ok else None}
        elif op == "insert_user_book":
            data = {"insert_user_book": {"id": 88}}
        elif op == "user_books_by_pk":
            if not self.latest_found:
                return provider_result.transport_failed("hardcover")
            data = {"user_books_by_pk": {"user_book_reads": self.reads}}
        elif op == "insert_user_book_read":
            data = {"insert_user_book_read": {"error": None, "id": self.new_read_id}}
        elif op == "update_user_book_read":
            rid = int(re.search(r"update_user_book_read\(id: (\d+)", query).group(1))
            data = {"update_user_book_read": {"error": None, "id": rid}}
        elif op == "user_books":
            data = {"user_books": []}
        else:
            raise AssertionError(f"unexpected Hardcover call: {query}")
        return provider_result.found("hardcover", data)


def _user_with_token(admin_user):
    uid = admin_user["id"]
    with get_db() as db:
        user_settings.put(db, uid, "hardcover_token", "tok")
    return uid


def _linked(uid, *, ubid=55, isbn="9780441013593", title="Linked", **state):
    with get_db() as db:
        item = _insert_item(db, title=title, isbn=isbn, hardcover_book_id=5,
                            hardcover_user_book_id=ubid, state_user=uid, **state)
        db.commit()
    return item


def _push(uid, item, **kw):
    with household.household_scope(1), household.user_scope(uid):
        asyncio.run(hc.push_reading_state(item, **kw))


def _summary_read_hc_id(uid, item):
    with get_db() as db:
        link = reading.summary_read_link(db, uid, item)
    assert link is not None  # the seed made the read the summary projects
    return link["hardcover_read_id"]


def _link_summary_read(uid, item, hr_id):
    with get_db() as db:
        link = reading.summary_read_link(db, uid, item)
        assert reading.link_hardcover_read(db, uid, link["id"], hr_id)
        db.commit()


# --- status and rating, one mutation -----------------------------------------

def test_the_toggle_sends_status_and_rating_in_one_mutation(admin_user, monkeypatch):
    from app.routers.items import _push_status_to_hardcover
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="reading", rating=7)
    fake = _Fake(monkeypatch)
    with household.household_scope(1), household.user_scope(uid):
        asyncio.run(_push_status_to_hardcover(item, "reading"))
    assert fake.ops == ["me", "update_user_book"]
    _, query, variables = fake.sent("update_user_book")[0]
    assert "status_id: 2" in query
    assert variables == {"rating": 3.5}


def test_an_unrated_book_sends_no_rating_field(admin_user, monkeypatch):
    """Mutation target: sending None whenever Shelf holds no rating reds this."""
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="reading")
    fake = _Fake(monkeypatch)
    _push(uid, item)
    _, query, variables = fake.sent("update_user_book")[0]
    assert "rating" not in query
    assert not variables


def test_a_cleared_rating_goes_out_as_null(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="reading")
    fake = _Fake(monkeypatch)
    _push(uid, item, rating_changed=True)
    _, query, variables = fake.sent("update_user_book")[0]
    assert "rating: $rating" in query
    assert variables == {"rating": None}


def test_a_rating_change_on_a_rated_book_sends_the_rating(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="reading", rating=10)
    fake = _Fake(monkeypatch)
    _push(uid, item, rating_changed=True)
    assert fake.sent("update_user_book")[0][2] == {"rating": 5.0}


# --- the finish date onto a read ---------------------------------------------

def test_no_remote_reads_inserts_one_and_links_it(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY)
    fake = _Fake(monkeypatch, reads=[], new_read_id=901)
    _push(uid, item)
    assert fake.ops == ["me", "update_user_book", "user_books_by_pk", "insert_user_book_read"]
    _, query, variables = fake.sent("insert_user_book_read")[0]
    assert "user_book_id: 55" in query
    assert variables == {"read": {"started_at": None, "finished_at": TODAY}}
    assert _summary_read_hc_id(uid, item) == 901


def test_a_finish_with_no_linked_read_costs_four_requests(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY, rating=8)
    fake = _Fake(monkeypatch)
    _push(uid, item)
    assert len(fake.calls) == 4
    assert fake.ops[0] == "me"


def test_an_open_remote_read_is_updated_and_linked(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY)
    fake = _Fake(monkeypatch, reads=[{"id": 700, "finished_at": None}])
    _push(uid, item)
    assert fake.ops == ["me", "update_user_book", "user_books_by_pk", "update_user_book_read"]
    _, query, variables = fake.sent("update_user_book_read")[0]
    assert "update_user_book_read(id: 700" in query
    assert variables == {"read": {"finished_at": TODAY}}
    assert _summary_read_hc_id(uid, item) == 700


def test_a_remote_read_finished_another_day_is_updated(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY)
    fake = _Fake(monkeypatch, reads=[{"id": 700, "finished_at": "2020-01-01"}])
    _push(uid, item)
    assert fake.ops[-1] == "update_user_book_read"
    assert _summary_read_hc_id(uid, item) == 700


def test_a_remote_read_finished_the_same_day_is_linked_without_a_write(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY)
    fake = _Fake(monkeypatch, reads=[{"id": 700, "finished_at": TODAY}])
    _push(uid, item)
    assert fake.ops == ["me", "update_user_book", "user_books_by_pk"]
    assert _summary_read_hc_id(uid, item) == 700


def test_a_remote_read_another_shelf_read_holds_is_not_this_read(admin_user, monkeypatch):
    """R6: the latest remote read is an earlier read Shelf already links."""
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY)
    with get_db() as db:
        earlier = reading.add_read(db, uid, item, "2019-12-01", "2020-01-01")
        assert reading.link_hardcover_read(db, uid, earlier, 700)
        db.commit()
    fake = _Fake(monkeypatch, reads=[{"id": 700, "finished_at": "2020-01-01"}], new_read_id=901)
    _push(uid, item)
    assert fake.ops[-1] == "insert_user_book_read"
    assert not fake.sent("update_user_book_read")
    assert _summary_read_hc_id(uid, item) == 901
    with get_db() as db:
        held = db.execute("SELECT hardcover_read_id FROM user_reads WHERE id = ?",
                          (earlier,)).fetchone()[0]
    assert held == 700


def test_a_linked_summary_read_is_updated_with_no_read_back(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_started="2026-01-02", date_finished=TODAY)
    _link_summary_read(uid, item, 700)
    fake = _Fake(monkeypatch)
    _push(uid, item)
    assert fake.ops == ["me", "update_user_book", "update_user_book_read"]
    _, query, variables = fake.sent("update_user_book_read")[0]
    assert "update_user_book_read(id: 700" in query
    assert variables == {"read": {"finished_at": TODAY, "started_at": "2026-01-02"}}


def test_a_month_precise_finish_sends_status_and_rating_only(admin_user, monkeypatch):
    """R8: a finish that came from Hardcover at month precision is not sent back."""
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished="2024-05", rating=6)
    fake = _Fake(monkeypatch)
    _push(uid, item)
    assert fake.ops == ["me", "update_user_book"]
    assert fake.sent("update_user_book")[0][2] == {"rating": 3.0}


def test_a_rebind_mid_push_writes_the_read_but_stores_no_id(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY)
    fake = _Fake(monkeypatch, reads=[], new_read_id=901)
    monkeypatch.setattr(hc, "ids_still_bound", lambda db, user_id, hc_id: False)
    _push(uid, item)
    assert fake.ops[-1] == "insert_user_book_read"
    assert _summary_read_hc_id(uid, item) is None


def test_a_failed_update_makes_no_read_request(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY)
    fake = _Fake(monkeypatch, update_ok=False)
    _push(uid, item)
    assert fake.ops == ["me", "update_user_book"]
    assert _summary_read_hc_id(uid, item) is None


def test_an_unreadable_entry_writes_no_read(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY)
    fake = _Fake(monkeypatch, latest_found=False)
    _push(uid, item)
    assert fake.ops == ["me", "update_user_book", "user_books_by_pk"]
    assert _summary_read_hc_id(uid, item) is None


# --- the export and the single push ------------------------------------------

def _events(resp):
    import json
    return [json.loads(line[len("data: "):]) for line in resp.text.splitlines()
            if line.startswith("data: ")]


def test_the_export_sends_ratings_never_a_null_and_reads_nothing(
        admin_client, admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    _linked(uid, ubid=55, isbn="9780441013593", reading_status="read",
            date_finished=TODAY, rating=9)
    _linked(uid, ubid=56, isbn="9780441013594", reading_status="reading")
    fake = _Fake(monkeypatch)
    events = _events(admin_client.get("/api/hardcover/export/stream"))
    assert events[-1]["type"] == "done", events
    updates = {int(re.search(r"update_user_book\(id: (\d+)", q).group(1)): v
               for op, q, v in fake.calls if op == "update_user_book"}
    assert updates == {55: {"rating": 4.5}, 56: None}
    assert all(not (v and "rating" in v and v["rating"] is None) for _, _, v in fake.calls)
    assert not {"user_books_by_pk", "insert_user_book_read", "update_user_book_read"} & set(fake.ops)


@pytest.mark.parametrize("query", ["", "?owned=1"], ids=["all", "owned"])
def test_the_export_sends_books_and_no_film(admin_client, admin_user, monkeypatch, query):
    """A film stays out even with a book's ISBN or a stored Hardcover link."""
    uid = _user_with_token(admin_user)
    state = {"reading_status": "read", "rating": 8}
    _linked(uid, ubid=55, title="Book", isbn="9780441013593", **state)
    _linked(uid, ubid=56, title="Ebook", isbn="9780441013594", media_type="ebook", **state)
    _linked(uid, ubid=57, title="Linked film", isbn="9780441013595", media_type="dvd", **state)
    with get_db() as db:
        _insert_item(db, title="Film with the book's ISBN", isbn="9780441013593",
                     media_type="dvd", state_user=uid, **state)
        db.commit()
    if query:
        _linked(uid, ubid=58, title="Unowned book", isbn="9780441013596", owned=0, **state)
    fake = _Fake(monkeypatch)
    events = _events(admin_client.get(f"/api/hardcover/export/stream{query}"))
    assert events[-1]["type"] == "done", events
    assert (events[-1]["total"], events[-1]["errors"]) == (2, 0), events
    assert [e["title"] for e in events if e["type"] == "progress"] == ["Book", "Ebook"]
    assert [int(re.search(r"update_user_book\(id: (\d+)", q).group(1))
            for _, q, _ in fake.sent("update_user_book")] == [55, 56]
    assert not fake.sent("insert_user_book")


@pytest.mark.parametrize("media_type", sorted(config.MEDIA_TYPES))
def test_the_export_takes_each_book_type_and_no_other(
        admin_client, admin_user, monkeypatch, media_type):
    uid = _user_with_token(admin_user)
    _linked(uid, media_type=media_type)
    _Fake(monkeypatch)
    events = _events(admin_client.get("/api/hardcover/export/stream"))
    assert events[-1]["type"] == "done", events
    assert events[-1]["total"] == (1 if media_type in config.BOOK_MEDIA_TYPES else 0)


def test_the_item_push_never_sends_a_null_rating(monkeypatch):
    """Mutation target too: an unrated dict sends no rating, created or updated."""
    fake = _Fake(monkeypatch)
    for stored in (10, None):
        asyncio.run(hc.push_item_to_hardcover(
            "tok", {"hardcover_book_id": 9, "hardcover_user_book_id": stored,
                    "reading_status": "read"}, client=None, hc_user_id=1,
            library={}))
    assert [(op, v) for op, _, v in fake.calls] == [
        ("update_user_book", None), ("user_books", {"uid": 1, "bid": 9}),
        ("insert_user_book", None)]


def test_the_single_push_reconciles_the_finish(admin_client, admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY, rating=7)
    fake = _Fake(monkeypatch, reads=[], new_read_id=901)
    result = admin_client.post(f"/api/hardcover/push/{item}").json()
    assert result["ok"] is True, result
    assert fake.ops == ["me", "update_user_book", "user_books_by_pk", "insert_user_book_read"]
    assert fake.sent("update_user_book")[0][2] == {"rating": 3.5}
    assert _summary_read_hc_id(uid, item) == 901


@pytest.mark.parametrize("state", [{"reading_status": "reading"},
                                   {"reading_status": "read", "date_finished": "2024-05"}])
def test_the_single_push_skips_the_finish_when_there_is_none(
        admin_client, admin_user, monkeypatch, state):
    uid = _user_with_token(admin_user)
    item = _linked(uid, **state)
    fake = _Fake(monkeypatch)
    assert admin_client.post(f"/api/hardcover/push/{item}").json()["ok"] is True
    assert fake.ops == ["me", "update_user_book"]


# --- diff review findings (codex B2, B4, M1, M3) ------------------------------

def test_a_same_day_remote_read_gets_shelfs_known_start(admin_user, monkeypatch):
    """M1: a matching finish is not enough when Shelf has a start the remote lacks."""
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_started="2024-05-01",
                   date_finished="2024-06-02")
    fake = _Fake(monkeypatch, reads=[{"id": 700, "started_at": None,
                                      "finished_at": "2024-06-02"}])
    _push(uid, item)
    assert fake.ops == ["me", "update_user_book", "user_books_by_pk", "update_user_book_read"]
    _, query, variables = fake.sent("update_user_book_read")[0]
    assert "update_user_book_read(id: 700" in query
    assert variables == {"read": {"finished_at": "2024-06-02", "started_at": "2024-05-01"}}
    assert _summary_read_hc_id(uid, item) == 700


def test_a_same_day_remote_read_with_every_date_matching_is_not_written(
        admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_started="2024-05-01",
                   date_finished="2024-06-02")
    fake = _Fake(monkeypatch, reads=[{"id": 700, "started_at": "2024-05-01",
                                      "finished_at": "2024-06-02"}])
    _push(uid, item)
    assert fake.ops == ["me", "update_user_book", "user_books_by_pk"]
    assert _summary_read_hc_id(uid, item) == 700


def _refuse_read_insert(monkeypatch, fake):
    async def answer(query, variables=None, token=None, client=None):
        if _op(query) == "insert_user_book_read":
            fake.calls.append(("insert_user_book_read", query, variables))
            return provider_result.found("hardcover", {
                "insert_user_book_read": {"error": "temporarily unavailable", "id": None}})
        return await fake._answer(query, variables, token, client)
    monkeypatch.setattr(hc, "_graphql_outcome", answer)


def test_a_refused_finish_on_the_single_push_is_a_partial_success(
        admin_client, admin_user, monkeypatch):
    """B2: status and rating landed, the date did not; the reader is told,
    the entry stays linked, and pushing again lands the date."""
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished="2024-06-02")
    fake = _Fake(monkeypatch, reads=[], new_read_id=901)
    _refuse_read_insert(monkeypatch, fake)
    result = admin_client.post(f"/api/hardcover/push/{item}").json()
    assert result["ok"] is False and result["partial"] is True, result
    assert result["status"] == "updated"
    assert result["hardcover_user_book_id"] == 55
    assert "finish date" in result["message"]
    assert fake.ops == ["me", "update_user_book", "user_books_by_pk", "insert_user_book_read"]
    assert _summary_read_hc_id(uid, item) is None
    with household.household_scope(1), household.user_scope(uid), get_db() as db:
        stored = db.execute("SELECT hardcover_user_book_id FROM items_live WHERE id = ?",
                            (item,)).fetchone()[0]
    assert stored == 55

    fake.calls.clear()
    monkeypatch.setattr(hc, "_graphql_outcome", fake._answer)  # Hardcover recovers
    retry = admin_client.post(f"/api/hardcover/push/{item}").json()
    assert retry["ok"] is True and "partial" not in retry, retry
    assert fake.ops == ["me", "update_user_book", "user_books_by_pk", "insert_user_book_read"]
    assert _summary_read_hc_id(uid, item) == 901


def test_the_background_push_ignores_a_refused_finish(admin_user, monkeypatch):
    """B2's outcome is additive: the fire-and-forget caller still never raises."""
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished="2024-06-02")
    fake = _Fake(monkeypatch, reads=[])
    _refuse_read_insert(monkeypatch, fake)
    _push(uid, item)
    assert fake.ops[-1] == "insert_user_book_read"
    assert _summary_read_hc_id(uid, item) is None


def test_a_create_reply_without_an_id_is_a_refusal_not_a_500(
        admin_client, admin_user, monkeypatch):
    """M3: `insert_user_book` answered with no `id`."""
    uid = _user_with_token(admin_user)
    item = _linked(uid, ubid=None, reading_status="reading", rating=7)
    fake = _Fake(monkeypatch)

    async def answer(query, variables=None, token=None, client=None):
        if _op(query) == "insert_user_book":
            fake.calls.append(("insert_user_book", query, variables))
            return provider_result.found("hardcover", {"insert_user_book": {"status": "ok"}})
        return await fake._answer(query, variables, token, client)
    monkeypatch.setattr(hc, "_graphql_outcome", answer)
    response = admin_client.post(f"/api/hardcover/push/{item}")
    assert response.status_code == 200
    assert response.json() == {"ok": False, "message": "Failed to add book to Hardcover"}
    assert fake.ops[-1] == "insert_user_book"


def test_a_manual_push_holds_the_entry_lock_through_the_finish(admin_user, monkeypatch):
    """B4's no-deadlock half: the route holds the lock `_push_finish` must not take."""
    from app.routers.hardcover import push_to_hardcover
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished="2024-06-02", rating=6)
    fake = _Fake(monkeypatch, reads=[], new_read_id=901)
    with household.household_scope(1), household.user_scope(uid):
        result = asyncio.run(asyncio.wait_for(push_to_hardcover(item, user=admin_user), 5))
    assert result["ok"] is True, result
    assert fake.ops == ["me", "update_user_book", "user_books_by_pk", "insert_user_book_read"]
    assert _summary_read_hc_id(uid, item) == 901
    assert hc._status_locks == {}


def test_a_star_change_during_a_manual_push_is_sent_last(admin_user, monkeypatch):
    """B4: the manual push reads 2 stars and stalls in its write; the reader
    rates 4 meanwhile. The background push must wait and send 4 last."""
    from app.routers.hardcover import push_to_hardcover
    from app.services.item_write import update_item_fields
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="reading", rating=4)
    committed = []

    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        async def answer(query, variables=None, token=None, client=None):
            op = _op(query)
            if op == "me":
                return provider_result.found("hardcover", {"me": [{"id": 1}]})
            if op == "update_user_book":
                stars = variables["rating"]
                if stars == 2:
                    entered.set()
                    await asyncio.wait_for(release.wait(), 4)
                committed.append(stars)
                return provider_result.found("hardcover", {"update_user_book": {"id": 55}})
            raise AssertionError(query)
        monkeypatch.setattr(hc, "_graphql_outcome", answer)

        manual = asyncio.create_task(push_to_hardcover(item, user=admin_user))
        await asyncio.wait_for(entered.wait(), 4)
        with get_db() as db:
            update_item_fields(db, item, {"rating": 8})
        background = asyncio.create_task(hc.push_reading_state(item, rating_changed=True))
        # Let the background push either finish (the bug) or queue on the
        # entry's lock behind the stalled manual push (the fix).
        for _ in range(400):
            if background.done() or hc._status_waiters.get((uid, item), 0) >= 2:
                break
            await asyncio.sleep(0.01)
        release.set()
        return await asyncio.wait_for(asyncio.gather(manual, background), 5)

    with household.household_scope(1), household.user_scope(uid):
        manual_result, _ = asyncio.run(scenario())
    assert manual_result["ok"] is True, manual_result
    assert committed == [2.0, 4.0]


# --- a shared finish is never sent --------------------------------------------

def _finish(uid, item, ended, *, shared, hc_read=None):
    """One finished read of `uid`, committed."""
    with get_db() as db:
        db.execute(
            "INSERT INTO user_reads (user_id, item_id, ended_at, outcome, shared, "
            "hardcover_read_id) VALUES (?, ?, ?, 'finished', ?, ?)",
            (uid, item, ended, shared, hc_read))
        db.commit()


@pytest.mark.parametrize("hc_read", [None, 700], ids=["unlinked", "linked"])
@pytest.mark.parametrize("manual", [False, True], ids=["background", "manual"])
def test_a_shared_finish_sends_status_and_rating_and_no_read(
        admin_client, admin_user, monkeypatch, manual, hc_read):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished="2024-06-02", rating=8)
    _finish(uid, item, "2024-06-02", shared=1, hc_read=hc_read)
    fake = _Fake(monkeypatch)
    if manual:
        result = admin_client.post(f"/api/hardcover/push/{item}").json()
        assert result["ok"] is True and "partial" not in result, result
    else:
        _push(uid, item, rating_changed=True)
    assert fake.ops == ["me", "update_user_book"]
    _, query, variables = fake.sent("update_user_book")[0]
    assert "status_id: 3" in query
    assert variables == {"rating": 4.0}


def test_an_older_shared_read_does_not_hold_back_an_ordinary_finish(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished="2024-06-02")
    _finish(uid, item, "2023-01-01", shared=1)
    _finish(uid, item, "2024-06-02", shared=0)
    fake = _Fake(monkeypatch, reads=[])
    _push(uid, item)
    assert fake.ops == ["me", "update_user_book", "user_books_by_pk", "insert_user_book_read"]
    assert fake.sent("insert_user_book_read")[0][2] == {
        "read": {"started_at": None, "finished_at": "2024-06-02"}}


# --- an inverted pair, and a refusal that leaves a trace ----------------------

def test_an_inverted_stored_pair_sends_the_finish_without_the_start(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_started="2026-12-11",
                   date_finished="2026-12-05")
    fake = _Fake(monkeypatch, reads=[])
    _push(uid, item)
    _, _, variables = fake.sent("insert_user_book_read")[0]
    assert variables == {"read": {"finished_at": "2026-12-05", "started_at": None}}


def test_an_inverted_pair_on_a_linked_read_leaves_the_remote_start_alone(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_started="2026-12-11",
                   date_finished="2026-12-05")
    _link_summary_read(uid, item, 700)
    fake = _Fake(monkeypatch)
    _push(uid, item)
    _, _, variables = fake.sent("update_user_book_read")[0]
    assert variables == {"read": {"finished_at": "2026-12-05"}}


def test_a_refused_status_update_warns_and_never_says_pushed(admin_user, monkeypatch, caplog):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY)
    _Fake(monkeypatch, update_ok=False)
    with caplog.at_level("DEBUG", logger=hc.logger.name):
        _push(uid, item)
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    msg = warnings[0].getMessage()
    assert f"item {item}" in msg and "Failed to update book on Hardcover" in msg
    assert not any("Pushed" in r.getMessage() for r in caplog.records)


def test_a_refused_finish_warns_and_never_says_pushed(admin_user, monkeypatch, caplog):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY)
    _Fake(monkeypatch, latest_found=False)
    with caplog.at_level("DEBUG", logger=hc.logger.name):
        _push(uid, item)
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1 and f"item {item}" in warnings[0]
    assert not any("Pushed" in r.getMessage() for r in caplog.records)


def test_a_successful_push_still_says_pushed(admin_user, monkeypatch, caplog):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="want_to_read")
    _Fake(monkeypatch)
    with caplog.at_level("DEBUG", logger=hc.logger.name):
        _push(uid, item)
    assert any("Pushed" in r.getMessage() for r in caplog.records)
    assert not [r for r in caplog.records if r.levelname == "WARNING"]


@pytest.mark.parametrize("stored", [10, None])
def test_a_refused_item_push_warns_with_the_item_id(monkeypatch, caplog, stored):
    _Fake(monkeypatch, update_ok=False)
    # insert_user_book answers ok in the fake; make it refuse for the create path.
    async def refuse(*a, **k):
        return {"ok": False, "message": "Failed to add book to Hardcover"}
    monkeypatch.setattr(hc, "create_user_book", refuse)
    with caplog.at_level("DEBUG", logger=hc.logger.name):
        asyncio.run(hc.push_item_to_hardcover(
            "tok", {"id": 42, "hardcover_book_id": 9, "hardcover_user_book_id": stored,
                    "reading_status": "read"}, client=None, hc_user_id=1, library={}))
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1 and "item 42" in warnings[0]
    assert not any("Pushed" in r.getMessage() for r in caplog.records)


# --- only books are sent ------------------------------------------------------

_ONLY_BOOKS = {"ok": False, "message": "Only books can be sent to Hardcover"}


@pytest.mark.parametrize("linked", [True, False], ids=["linked", "unlinked"])
def test_the_single_push_refuses_a_film(admin_client, admin_user, monkeypatch, linked):
    uid = _user_with_token(admin_user)
    state = {"media_type": "dvd", "reading_status": "read", "rating": 8}
    if linked:
        item = _linked(uid, **state)
    else:
        with get_db() as db:
            item = _insert_item(db, isbn="9780441013593", state_user=uid, **state)
            db.commit()
    fake = _Fake(monkeypatch)
    assert admin_client.post(f"/api/hardcover/push/{item}").json() == _ONLY_BOOKS
    assert fake.ops == ["me"]
    with get_db() as db:
        book_id = db.execute("SELECT hardcover_book_id FROM items WHERE id = ?",
                             (item,)).fetchone()[0]
        user_book_id = personal_state(db, item)["hardcover_user_book_id"]
    assert (book_id, user_book_id) == ((5, 55) if linked else (None, None))


def test_the_single_push_of_a_missing_item_still_says_not_found(
        admin_client, admin_user, monkeypatch):
    _user_with_token(admin_user)
    _Fake(monkeypatch)
    assert admin_client.post("/api/hardcover/push/999999").json() == {
        "ok": False, "message": "Item not found"}


def test_the_background_push_sends_nothing_for_a_film(admin_user, monkeypatch):
    uid = _user_with_token(admin_user)
    item = _linked(uid, media_type="dvd", reading_status="read", date_finished=TODAY, rating=8)
    fake = _Fake(monkeypatch)
    _push(uid, item)
    assert fake.ops == ["me"]


def _retype_while_answering(monkeypatch, fake, item, during):
    """The book becomes a film while Hardcover answers `during`."""
    async def answer(query, variables=None, token=None, client=None):
        if _op(query) == during:
            with get_db() as db:
                update_item_fields(db, item, {"media_type": "dvd"})
        return await fake._answer(query, variables, token, client)
    monkeypatch.setattr(hc, "_graphql_outcome", answer)


@pytest.mark.parametrize("during, ops", [
    ("me", ["me"]),                                     # after the push was scheduled
    ("update_user_book", ["me", "update_user_book"]),   # before the finish date
])
def test_a_book_that_becomes_a_film_mid_push_sends_no_more(
        admin_user, monkeypatch, caplog, during, ops):
    uid = _user_with_token(admin_user)
    item = _linked(uid, reading_status="read", date_finished=TODAY)
    fake = _Fake(monkeypatch)
    _retype_while_answering(monkeypatch, fake, item, during)
    _push(uid, item)
    assert fake.ops == ops
    with get_db() as db:
        stored = db.execute("SELECT media_type FROM items WHERE id = ?", (item,)).fetchone()[0]
    assert stored == "dvd"
    assert not [r for r in caplog.records if r.levelname == "WARNING"]
