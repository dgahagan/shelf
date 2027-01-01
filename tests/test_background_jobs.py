"""T8: each of the five background jobs skips its pass while its feature is
off — no service call, no last-sync/last-sent stamp written — and resumes on
the very next pass once the feature is turned back on (no restart needed).

See tests/test_loan_reminders.py for the pre-existing digest-task tests,
which this file leaves unchanged; it only adds feature-gate coverage on top.
"""
import json
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import respx

from app.features import set_feature_enabled
from tests.conftest import _insert_borrower, _insert_item


def _set_setting(db, key, value):
    db.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = ?",
        (key, value, value),
    )


def _stamp(db, key):
    return db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()


def _toggle(key, enabled):
    """Flip a feature flag on its own committed connection.

    `set_feature_enabled` drops the flag/nav caches itself, but only once its
    write actually commits — a fresh `get_db()` connection (rather than the
    test's own `db` fixture connection, which stays open/uncommitted until
    teardown) is what makes the flip visible to the pass under test.
    """
    from app.database import get_db
    with get_db() as conn:
        set_feature_enabled(conn, key, enabled)


class TestAbsSyncPassFeatureGate:
    def _seed(self, db):
        _set_setting(db, "abs_sync_interval", "daily")
        _set_setting(db, "abs_url", "https://abs.example")
        _set_setting(db, "abs_token", "tok")
        db.execute("COMMIT")

    @pytest.mark.asyncio
    async def test_off_skips_sync_and_writes_no_stamp(self, db):
        from app.main import _abs_sync_pass
        self._seed(db)
        _toggle("abs_sync", False)

        with patch("app.services.audiobookshelf.sync", new=AsyncMock()) as sync:
            assert await _abs_sync_pass() is False
        sync.assert_not_awaited()
        assert _stamp(db, "abs_last_sync") is None

    @pytest.mark.asyncio
    async def test_on_after_off_syncs_and_writes_stamp(self, db):
        from app.main import _abs_sync_pass
        self._seed(db)
        _toggle("abs_sync", False)
        with patch("app.services.audiobookshelf.sync", new=AsyncMock()) as sync:
            assert await _abs_sync_pass() is False
        sync.assert_not_awaited()
        assert _stamp(db, "abs_last_sync") is None

        _toggle("abs_sync", True)
        with patch("app.services.audiobookshelf.sync", new=AsyncMock()) as sync:
            assert await _abs_sync_pass() is True
        sync.assert_awaited_once()
        assert _stamp(db, "abs_last_sync") is not None


class TestHardcoverSyncPassFeatureGate:
    """The pass is per user (Households 2b, D13): the instance token stands in
    for the lowest-id server admin (`admin_user`), and the stamp is theirs."""

    def _seed(self, db):
        _set_setting(db, "hc_sync_interval", "daily")
        _set_setting(db, "hardcover_token", "tok")
        db.execute("COMMIT")

    @staticmethod
    def _user_stamp(db, user):
        return db.execute(
            "SELECT value FROM user_settings WHERE user_id = ? AND key = 'hc_last_sync'", (user["id"],)
        ).fetchone()

    @pytest.mark.asyncio
    async def test_off_skips_sync_and_writes_no_stamp(self, admin_user, db):
        from app.main import _hardcover_sync_pass
        self._seed(db)
        _toggle("hardcover", False)

        with patch("app.services.hardcover.sync_reading_statuses", new=AsyncMock()) as sync:
            assert await _hardcover_sync_pass() is False
        sync.assert_not_awaited()
        assert self._user_stamp(db, admin_user) is None

    @pytest.mark.asyncio
    async def test_on_after_off_syncs_and_writes_stamp(self, admin_user, db):
        from app.main import _hardcover_sync_pass
        self._seed(db)
        _toggle("hardcover", False)
        with patch("app.services.hardcover.sync_reading_statuses", new=AsyncMock()) as sync:
            assert await _hardcover_sync_pass() is False
        sync.assert_not_awaited()
        assert self._user_stamp(db, admin_user) is None

        _toggle("hardcover", True)
        with patch("app.services.hardcover.sync_reading_statuses", new=AsyncMock()) as sync:
            assert await _hardcover_sync_pass() is True
        sync.assert_awaited_once()
        assert self._user_stamp(db, admin_user) is not None


class TestLoanRemindersFeatureGate:
    def _seed_overdue(self, db):
        item_id = _insert_item(db, title="Very Late Book", isbn="9789000002019")
        borrower_id = _insert_borrower(db, name="Slow Reader")
        db.execute(
            "INSERT INTO checkouts (item_id, borrower_id, checked_out, due_date, checked_in) "
            "VALUES (?, ?, datetime('now', '-60 days'), NULL, NULL)",
            (item_id, borrower_id),
        )
        _set_setting(db, "notify_url", "https://ntfy.example/shelf")
        db.execute("COMMIT")

    @pytest.mark.asyncio
    async def test_off_skips_send_and_writes_no_stamp(self, db):
        from app.main import check_loan_reminders
        self._seed_overdue(db)
        _toggle("lending", False)

        with patch("app.services.notify.send_notification", new=AsyncMock()) as send:
            assert await check_loan_reminders() is False
        send.assert_not_awaited()
        assert _stamp(db, "loan_reminder_last_sent") is None

    @pytest.mark.asyncio
    async def test_on_after_off_sends_and_writes_stamp(self, admin_user, db):
        # a server admin in library 1, so the server-wide URL reaches its loans
        from app.main import check_loan_reminders
        self._seed_overdue(db)
        _toggle("lending", False)
        with patch("app.services.notify.send_notification", new=AsyncMock()) as send:
            assert await check_loan_reminders() is False
        send.assert_not_awaited()
        assert _stamp(db, "loan_reminder_last_sent") is None

        _toggle("lending", True)
        with patch("app.services.notify.send_notification", new=AsyncMock(return_value=True)) as send:
            assert await check_loan_reminders() is True
        send.assert_awaited_once()
        assert _stamp(db, "loan_reminder_last_sent") is not None


class TestPriceAlertsFeatureGate:
    def _seed(self, db):
        _insert_item(db, title="Wanted Book", isbn="9780306406157", wishlisted=True)
        _set_setting(db, "isbndb_api_key", "test-key")
        db.execute("COMMIT")

    @pytest.fixture(autouse=True)
    def _no_cache_file(self):
        # isbndb.CACHE_FILE is frozen at import and not redirected by conftest.
        with patch("app.services.isbndb._load_cache", return_value={}), \
             patch("app.services.isbndb._save_cache"):
            yield

    @pytest.mark.asyncio
    async def test_off_skips_lookup_and_writes_no_stamp(self, db):
        from app.main import check_price_alerts
        self._seed(db)
        _toggle("price_alerts", False)

        with patch("app.services.isbndb.lookup_price", new=AsyncMock()) as lookup:
            assert await check_price_alerts() is False
        lookup.assert_not_awaited()
        assert _stamp(db, "price_alert_last_run") is None

    @pytest.mark.asyncio
    async def test_on_after_off_runs_and_writes_stamp(self, db):
        from app.main import check_price_alerts
        self._seed(db)
        _toggle("price_alerts", False)
        with patch("app.services.isbndb.lookup_price", new=AsyncMock()) as lookup:
            assert await check_price_alerts() is False
        lookup.assert_not_awaited()

        _toggle("price_alerts", True)
        with patch("app.services.isbndb.lookup_price",
                   new=AsyncMock(return_value={"msrp": "12.99"})) as lookup:
            assert await check_price_alerts() is True
        lookup.assert_awaited_once()
        assert _stamp(db, "price_alert_last_run") is not None


class TestReleaseRadarFeatureGate:
    def _seed(self, db):
        _insert_item(db, title="Dune", isbn=None, series_name="Dune")
        db.execute("INSERT INTO release_watches (series_name) VALUES ('Dune')")
        _set_setting(db, "hardcover_token", "test-token")
        db.execute("COMMIT")

    def _found(self):
        from app.services import provider_result
        return AsyncMock(return_value=provider_result.found("hardcover", []))

    @pytest.mark.asyncio
    @pytest.mark.parametrize("key", ["release_radar", "hardcover"])
    async def test_off_skips_lookup_and_writes_no_stamp(self, db, key):
        from app.main import check_release_radar
        self._seed(db)
        _toggle(key, False)

        with patch("app.services.hardcover.get_series_upcoming", new=self._found()) as lookup:
            assert await check_release_radar() is False
        lookup.assert_not_awaited()
        assert _stamp(db, "release_radar_last_run") is None

    @pytest.mark.asyncio
    async def test_on_after_off_runs_and_writes_stamp(self, db):
        from app.main import check_release_radar
        self._seed(db)
        _toggle("release_radar", False)
        with patch("app.services.hardcover.get_series_upcoming", new=self._found()) as lookup:
            assert await check_release_radar() is False
        lookup.assert_not_awaited()

        _toggle("release_radar", True)
        with patch("app.services.hardcover.get_series_upcoming", new=self._found()) as lookup:
            assert await check_release_radar() is True
        lookup.assert_awaited_once()
        assert _stamp(db, "release_radar_last_run") is not None


ABS = "http://abs.example:13378"


class FakeTime:
    """Stands in for `time` inside `app.main` and `retry_wait` only: patching `time.monotonic`
    itself would freeze the event loop's clock. Starts well above zero (G171)."""

    now = 1000.0

    @classmethod
    def time(cls):
        return cls.now

    @classmethod
    def monotonic(cls):
        return cls.now


@pytest.fixture
def clock(monkeypatch):
    import app.main as main
    FakeTime.now = 1000.0
    from app.services import retry_wait
    monkeypatch.setattr(main, "time", FakeTime)
    monkeypatch.setattr(retry_wait, "time", FakeTime)
    return FakeTime


def _seed_abs(db):
    _set_setting(db, "abs_sync_interval", "daily")
    _set_setting(db, "abs_url", ABS)
    _set_setting(db, "abs_token", "tok")
    db.commit()


def _libs(*pairs):
    return httpx.Response(200, json={"libraries": [
        {"id": lib_id, "name": name, "mediaType": "book"} for lib_id, name in pairs
    ]})


def _item(abs_id, title):
    return {"id": abs_id, "media": {"metadata": {"title": title}, "numAudioFiles": 1,
                                    "duration": 3600}}


def _listing(*items):
    return httpx.Response(200, json={"results": list(items)})


class TestAbsSyncPassStamp:
    """The real `sync()` over `respx`: which outcomes write the stamp."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("failure", [
        dict(side_effect=httpx.ReadTimeout("slow")),
        dict(side_effect=httpx.ConnectError("dropped")),
        dict(return_value=httpx.Response(503)),
        dict(return_value=httpx.Response(200, text="<html>nope</html>")),
    ], ids=["timeout", "dropped", "503", "html"])
    @respx.mock
    async def test_every_listing_failed_writes_no_stamp(self, db, clock, failure):
        from app.main import _abs_sync_pass
        _seed_abs(db)
        respx.get(f"{ABS}/api/libraries").mock(return_value=_libs(("a", "Alpha"), ("b", "Beta")))
        route_a = respx.get(f"{ABS}/api/libraries/a/items").mock(**failure)
        route_b = respx.get(f"{ABS}/api/libraries/b/items").mock(**failure)

        assert await _abs_sync_pass() is False
        assert route_a.called and route_b.called
        assert _stamp(db, "abs_last_sync") is None

    @pytest.mark.asyncio
    @respx.mock
    async def test_one_of_two_failed_is_stamped(self, db, clock, caplog):
        from app.main import _abs_sync_pass
        _seed_abs(db)
        respx.get(f"{ABS}/api/libraries").mock(
            return_value=_libs(("bad", "Bad Shelf"), ("good", "Audiobooks")))
        respx.get(f"{ABS}/api/libraries/bad/items").mock(return_value=httpx.Response(503))
        respx.get(f"{ABS}/api/libraries/good/items").mock(
            return_value=_listing(_item("li_good", "Healthy Book")))
        respx.get(f"{ABS}/api/items/li_good/cover").mock(return_value=httpx.Response(404))

        with caplog.at_level(logging.WARNING):
            assert await _abs_sync_pass() is True
        assert _stamp(db, "abs_last_sync") is not None
        assert [r["title"] for r in db.execute("SELECT title FROM items")] == ["Healthy Book"]
        assert any("Bad Shelf" in r.getMessage() for r in caplog.records
                   if r.levelno == logging.WARNING)

    @pytest.mark.asyncio
    @respx.mock
    async def test_a_single_bad_item_is_stamped(self, db, clock):
        from app.main import _abs_sync_pass
        from app.services import audiobookshelf
        _seed_abs(db)
        respx.get(f"{ABS}/api/libraries").mock(return_value=_libs(("a", "Alpha")))
        respx.get(f"{ABS}/api/libraries/a/items").mock(
            return_value=_listing(_item("li_bad", "Bad Book")))
        insert = MagicMock(side_effect=audiobookshelf.ItemValueError("forced for the test", value=None))

        with patch("app.services.audiobookshelf.insert_item", insert):
            assert await _abs_sync_pass() is True
        insert.assert_called_once()
        assert _stamp(db, "abs_last_sync") is not None

    @pytest.mark.asyncio
    @respx.mock
    async def test_no_eligible_library_is_stamped(self, db, clock):
        from app.main import _abs_sync_pass
        _seed_abs(db)
        _set_setting(db, "abs_excluded_libraries", json.dumps(["a"]))
        db.commit()
        respx.get(f"{ABS}/api/libraries").mock(return_value=_libs(("a", "Alpha")))
        items = respx.get(f"{ABS}/api/libraries/a/items").mock(return_value=_listing())

        assert await _abs_sync_pass() is True
        assert not items.called
        assert _stamp(db, "abs_last_sync") is not None

    @pytest.mark.asyncio
    @respx.mock
    async def test_an_empty_list_is_stamped(self, db, clock):
        from app.main import _abs_sync_pass
        _seed_abs(db)
        respx.get(f"{ABS}/api/libraries").mock(return_value=_libs())

        assert await _abs_sync_pass() is True
        assert _stamp(db, "abs_last_sync") is not None


class TestAbsSyncBackoff:
    """`sync` patched: only the wait between failed scheduled runs."""

    WAITS = (0, 900, 1800, 3600, 3600)

    @staticmethod
    def _failing(calls, raises):
        """A `sync` that fails the way `raises[len(calls)]` says."""
        async def sync(*args, **kwargs):
            calls.append(1)
            if raises[(len(calls) - 1) % len(raises)]:
                raise RuntimeError("boom")
            return {"error": "Failed to connect"}
        return sync

    @pytest.mark.asyncio
    @pytest.mark.parametrize("raises", [(False,), (True,), (True, False)],
                             ids=["error", "raise", "mixed"])
    async def test_waits_grow_with_each_failure(self, db, clock, raises):
        from app.main import _abs_sync_pass
        _seed_abs(db)
        calls = []

        with patch("app.services.audiobookshelf.sync", new=self._failing(calls, raises)):
            for n, wait in enumerate(self.WAITS, start=1):
                assert await _abs_sync_pass() is False
                assert len(calls) == n
                if wait:
                    clock.now += wait - 1
                    assert await _abs_sync_pass() is False
                    assert len(calls) == n  # one second early: no call
                    clock.now += 1
        assert _stamp(db, "abs_last_sync") is None

    @pytest.mark.asyncio
    async def test_the_wait_runs_from_the_end_of_a_slow_failure(self, db, clock):
        from app.main import _abs_sync_pass
        _seed_abs(db)
        calls = []

        async def slow(*args, **kwargs):
            calls.append(1)
            clock.now += 500  # the failure itself took 500 s
            return {"error": "Failed to connect"}

        with patch("app.services.audiobookshelf.sync", new=slow):
            await _abs_sync_pass()  # failure 1: wait 0
            await _abs_sync_pass()  # failure 2: wait 900 from here
            clock.now += 899
            assert await _abs_sync_pass() is False
            assert len(calls) == 2
            clock.now += 1
            await _abs_sync_pass()
        assert len(calls) == 3

    @pytest.mark.asyncio
    async def test_a_skipped_poll_logs_nothing(self, db, clock, caplog):
        from app.main import _abs_sync_pass
        _seed_abs(db)
        calls = []

        with patch("app.services.audiobookshelf.sync", new=self._failing(calls, (False,))):
            await _abs_sync_pass()
            await _abs_sync_pass()  # failure 2: wait 900
            caplog.set_level(logging.INFO, logger="app")
            caplog.clear()
            clock.now += 60
            assert await _abs_sync_pass() is False
        assert len(calls) == 2
        assert [r for r in caplog.records
                if r.name.startswith("app.main") and r.levelno >= logging.INFO] == []

    @pytest.mark.asyncio
    async def test_a_success_clears_the_count(self, db, clock):
        from app.main import _abs_sync_pass
        _seed_abs(db)
        calls = []
        outcomes = [{"error": "down"}, {"error": "down"}, {}, {"error": "down"}, {"error": "down"}]

        async def sync(*args, **kwargs):
            calls.append(1)
            return outcomes[len(calls) - 1]

        with patch("app.services.audiobookshelf.sync", new=sync):
            assert await _abs_sync_pass() is False   # failure 1, no wait
            assert await _abs_sync_pass() is False   # failure 2, wait 900
            clock.now += 900
            assert await _abs_sync_pass() is True    # success: clears, stamps
            clock.now += 86401                       # past the daily interval
            assert await _abs_sync_pass() is False   # failure 1 again, no wait
            assert await _abs_sync_pass() is False   # called at once
        assert len(calls) == 5
