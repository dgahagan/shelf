"""The growing wait of the jobs that run by themselves, for each person alone."""
from unittest.mock import patch

import pytest

from app.database import get_db
from app.services import retry_wait, user_settings

WAITS = (0, 900, 1800, 3600, 3600)


class FakeTime:
    """For `app.main` and `retry_wait`; the event loop keeps its own clock."""

    now = 1_000_000.0
    time = monotonic = classmethod(lambda cls: cls.now)


@pytest.fixture
def clock(monkeypatch):
    import app.main as main
    FakeTime.now = 1_000_000.0
    monkeypatch.setattr(main, "time", FakeTime)
    monkeypatch.setattr(retry_wait, "time", FakeTime)
    return FakeTime


def _set(key, value):
    with get_db() as db:
        db.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def _put(user, key, value):
    with get_db() as db:
        user_settings.put(db, user["id"], key, value)


def test_each_has_a_wait_of_their_own(clock):
    waits = retry_wait.Backoffs()
    for _ in range(3):
        waits.of(1, "token").failed()
    assert waits.of(1, "token").waiting()
    assert not waits.of(2, "token").waiting()
    clock.now += 1800
    assert not waits.of(1, "token").waiting()


def test_another_value_starts_with_no_wait_and_no_value_is_kept(clock):
    waits = retry_wait.Backoffs()
    for _ in range(2):
        waits.of(1, "secret-token", "ntfy").failed()
    assert waits.of(1, "secret-token", "ntfy").waiting()
    assert "secret-token" not in repr(waits.__dict__)
    assert not waits.of(1, "secret-token", "webhook").waiting()
    assert waits.of(1, "secret-token", "webhook").failures == 0


# --- the Audiobookshelf and Kavita syncs -------------------------------------


@pytest.fixture(params=["abs", "kavita"])
def server_sync(request, clock, monkeypatch):
    """A scheduled sync that always fails: (its pass, its address setting, its key
    setting, the addresses and keys it was started with)."""
    import app.main as main
    from app.services import audiobookshelf, kavita_sync
    for name in ("ABS_URL", "ABS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    which, asked = request.param, []
    key = {"abs": "abs_token", "kavita": "kavita_api_key"}[which]
    _set(f"feature.{'abs_sync' if which == 'abs' else which}", "1")
    _set(f"{which}_sync_interval", "daily")
    _set(f"{which}_url", "http://one.example")
    _set(key, "key-one")

    async def abs_sync(url, token):
        asked.append((url, token))
        return {"error": "refused"}

    async def scheduled_sync():
        now = kavita_sync.configuration()
        asked.append((now["url"], now["api_key"]))
        raise kavita_sync.KavitaError("refused")

    monkeypatch.setattr(audiobookshelf, "sync", abs_sync)
    monkeypatch.setattr(kavita_sync, "scheduled_sync", scheduled_sync)
    return getattr(main, f"_{which}_sync_pass"), f"{which}_url", key, asked


@pytest.mark.parametrize("changed", ["address", "key"])
async def test_another_address_or_key_ends_the_wait_of_a_server(server_sync, changed):
    run, url, key, asked = server_sync
    for _ in range(4):
        await run()
    assert asked == [("http://one.example", "key-one")] * 2  # the rest fell into the wait
    _set(*((url, "http://two.example") if changed == "address" else (key, "key-two")))
    await run()
    assert asked[2:] == [("http://two.example", "key-one") if changed == "address"
                         else ("http://one.example", "key-two")]


async def test_the_same_address_and_key_go_on_waiting(server_sync, clock):
    run, url, _key, asked = server_sync
    for _ in range(2):
        await run()
    _set(url, "http://one.example")  # saved again, unchanged
    clock.now += 899
    await run()
    assert len(asked) == 2
    clock.now += 1
    await run()
    assert len(asked) == 3


# --- the Hardcover reading status -------------------------------------------


@pytest.fixture
def hardcover(admin_user, editor_user, clock):
    """Two people with a token of their own. `bad` holds the refused tokens,
    `asked` every token a sync was started with."""
    _set("hc_sync_interval", "daily")
    _put(admin_user, "hardcover_token", "tok-a")
    _put(editor_user, "hardcover_token", "tok-e")

    class Service:
        bad, asked, raises = {"tok-a"}, [], False

        async def sync(self, token):
            self.asked.append(token)
            if token in self.bad:
                if self.raises:
                    raise RuntimeError("boom")
                return {"error": "Could not get user ID"}
            return {"updated": 0}

    service = Service()
    with patch("app.services.hardcover.sync_reading_statuses", new=service.sync):
        yield service


@pytest.mark.parametrize("raises", [False, True], ids=["error", "raise"])
async def test_a_refused_token_waits_longer_each_time(hardcover, clock, raises):
    from app.main import _hardcover_sync_pass
    hardcover.raises = raises
    for n, wait in enumerate(WAITS, start=1):
        await _hardcover_sync_pass()
        assert hardcover.asked.count("tok-a") == n
        if wait:
            clock.now += wait - 1
            assert await _hardcover_sync_pass() is False
            assert hardcover.asked.count("tok-a") == n
            clock.now += 1
    assert hardcover.asked.count("tok-e") == 1  # once a day, as ever


async def test_one_persons_failure_does_not_delay_another(hardcover, editor_user, clock):
    from app.main import _hardcover_sync_pass
    for _ in range(3):
        await _hardcover_sync_pass()
    hardcover.asked.clear()
    _put(editor_user, "hc_last_sync", "0")
    assert await _hardcover_sync_pass() is True
    assert hardcover.asked == ["tok-e"]


async def test_a_changed_token_is_tried_at_the_next_poll(hardcover, admin_user):
    from app.main import _hardcover_sync_pass
    for _ in range(3):
        await _hardcover_sync_pass()
    assert hardcover.asked.count("tok-a") == 2
    _put(admin_user, "hardcover_token", "tok-new")
    assert await _hardcover_sync_pass() is True
    assert hardcover.asked[-1] == "tok-new"


async def test_a_success_starts_the_count_again(hardcover, admin_user, clock):
    from app.main import _hardcover_sync_pass
    for _ in range(2):
        await _hardcover_sync_pass()
    clock.now += 900
    hardcover.bad = set()
    assert await _hardcover_sync_pass() is True
    hardcover.bad = {"tok-a"}
    clock.now += 86401
    hardcover.asked.clear()
    for _ in range(3):
        await _hardcover_sync_pass()
    assert hardcover.asked.count("tok-a") == 2


async def test_a_changed_account_is_no_failure(admin_user, clock):
    from app.main import _hardcover_sync_pass
    _set("hc_sync_interval", "daily")
    _put(admin_user, "hardcover_token", "tok-a")
    asked = []

    async def sync(token):
        asked.append(token)
        return {"error": "Hardcover account changed during the sync", "account_changed": True}

    with patch("app.services.hardcover.sync_reading_statuses", new=sync):
        for _ in range(4):
            await _hardcover_sync_pass()
    assert len(asked) == 4


# --- the loan reminder --------------------------------------------------------


SERVER, OWN = "https://server.example/topic", "https://own.example/topic"


@pytest.fixture
def reminders(admin_user, editor_user, clock):
    """Two overdue loans: the editor's, for their own address, and one that
    nobody recorded, for the server-wide one. `down` holds the addresses that
    accept nothing, `sent` what was posted where."""
    from tests.conftest import _insert_borrower, _insert_item
    _set("notify_url", SERVER)
    _put(editor_user, "notify_url", OWN)
    with get_db() as db:
        for title, lender in (("Theirs", editor_user["id"]), ("Nobody's", None)):
            db.execute("INSERT INTO checkouts (item_id, borrower_id, checked_out, lent_by) "
                       "VALUES (?, ?, datetime('now', '-60 days'), ?)",
                       (_insert_item(db, title=title, isbn=None), _insert_borrower(db, name=title), lender))

    class Service:
        down, sent, raises = {OWN, SERVER}, [], False

        async def send(self, url, title, body, fmt="ntfy"):
            self.sent.append((url, fmt))
            if url in self.down and self.raises:
                raise RuntimeError("boom")
            return url not in self.down

        def count(self, url):
            return [u for u, _ in self.sent].count(url)

    service = Service()
    with patch("app.services.notify.send_notification", new=service.send):
        yield service


async def test_a_reminder_nobody_accepts_waits_longer_each_time(reminders, clock):
    from app.main import check_loan_reminders
    for n, wait in enumerate(WAITS, start=1):
        assert await check_loan_reminders() is False
        assert (reminders.count(OWN), reminders.count(SERVER)) == (n, n)
        if wait:
            clock.now += wait - 1
            await check_loan_reminders()
            assert len(reminders.sent) == 2 * n
            clock.now += 1


async def test_a_reminder_that_was_late_goes_out_once(reminders, clock):
    from app.main import check_loan_reminders
    for _ in range(2):
        await check_loan_reminders()
    reminders.down = set()
    reminders.sent.clear()
    clock.now += 900
    assert await check_loan_reminders() is True
    for _ in range(3):
        clock.now += 3600
        assert await check_loan_reminders() is False
    assert sorted(reminders.sent) == [(OWN, "ntfy"), (SERVER, "ntfy")]
    clock.now += 86400
    assert await check_loan_reminders() is True


@pytest.mark.parametrize("down,works", [(OWN, SERVER), (SERVER, OWN)])
async def test_one_address_does_not_delay_the_other(reminders, clock, down, works):
    from app.main import check_loan_reminders
    reminders.down = {down}
    for _ in range(4):
        await check_loan_reminders()
    assert reminders.count(down) == 2
    assert reminders.count(works) == 1


@pytest.mark.parametrize("changed", ["address", "format"])
async def test_a_changed_address_is_tried_at_the_next_poll(reminders, editor_user, changed):
    from app.main import check_loan_reminders
    for _ in range(3):
        await check_loan_reminders()
    reminders.sent.clear()
    if changed == "address":
        _set("notify_url", SERVER + "2")
        _put(editor_user, "notify_url", OWN + "2")
        expected = [(OWN + "2", "ntfy"), (SERVER + "2", "ntfy")]
    else:
        _set("notify_format", "webhook")
        _put(editor_user, "notify_format", "webhook")
        expected = [(OWN, "webhook"), (SERVER, "webhook")]
    await check_loan_reminders()
    assert sorted(reminders.sent) == expected


async def test_an_error_of_one_persons_address_counts_as_a_failure(reminders):
    from app.main import check_loan_reminders
    reminders.down, reminders.raises = {OWN}, True
    for _ in range(4):
        await check_loan_reminders()
    assert (reminders.count(OWN), reminders.count(SERVER)) == (2, 1)
