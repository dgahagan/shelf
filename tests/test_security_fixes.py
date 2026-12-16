"""Tests covering the security and correctness fixes applied on 2026-03-28.

Covers:
- H2: Cover download redirect bypass (final URL validation)
- H3: GraphQL mutation injection (int() coercion)
- M1: Login timing oracle (dummy bcrypt for unknown usernames)
- M2: Display name change token_version bug
- M4: X-Frame-Options header removed (contradicts CSP frame-ancestors)
- M6: Scan log retention pruning
- L3: CSV import text field length caps (authors, publisher, series_name)
"""

import io
from unittest.mock import MagicMock, patch

import pytest

from app.database import get_db


# ---------------------------------------------------------------------------
# ABS URL validator — scheme and hostname only (private-IP rejection removed:
# Shelf is meant to point at a self-hosted ABS on the same LAN)
# ---------------------------------------------------------------------------


class TestABSURLValidation:
    def test_allows_private_lan_address(self):
        from app.routers.sync import _validate_abs_url
        assert _validate_abs_url("http://192.168.1.50:13378") is None

    def test_allows_localhost(self):
        from app.routers.sync import _validate_abs_url
        assert _validate_abs_url("http://localhost:13378") is None

    def test_allows_public_url(self):
        from app.routers.sync import _validate_abs_url
        assert _validate_abs_url("https://example.com") is None

    def test_rejects_non_http_scheme(self):
        from app.routers.sync import _validate_abs_url
        assert _validate_abs_url("ftp://example.com") is not None

    def test_rejects_url_with_no_hostname(self):
        from app.routers.sync import _validate_abs_url
        assert _validate_abs_url("http://") is not None


# ---------------------------------------------------------------------------
# H2 — Cover redirect bypass: final URL is validated against allowlist
# ---------------------------------------------------------------------------


class TestCoverRedirectValidation:
    @staticmethod
    def _client(final_host: str, body: bytes):
        """A real httpx client whose transport redirects once, to `final_host`."""
        import httpx

        def handler(request):
            if request.url.host == "covers.openlibrary.org" and request.url.path.endswith("-L.jpg"):
                return httpx.Response(302, headers={"location": f"https://{final_host}/b/id/123-M.jpg"})
            return httpx.Response(200, content=body)

        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    @pytest.mark.anyio
    async def test_rejects_redirect_to_untrusted_domain(self):
        """If a redirect lands on a domain not in ALLOWED_COVER_DOMAINS, download fails."""
        from app.services import covers

        async with self._client("evil.example.com", b"\xff\xd8\xff" + b"x" * 2000) as client:
            result = await covers._download("https://covers.openlibrary.org/b/id/123-L.jpg", "1.jpg", client)
        assert result is False
        assert not (covers.COVERS_DIR / "1.jpg").exists()

    @pytest.mark.anyio
    async def test_accepts_redirect_within_allowlist(self):
        """Redirect that stays within a trusted domain should succeed."""
        from app.services import covers

        async with self._client("covers.openlibrary.org", b"\xff\xd8\xff" + b"x" * 2000) as client:
            result = await covers._download("https://covers.openlibrary.org/b/id/123-L.jpg", "1.jpg", client)
        assert result is True
        assert (covers.COVERS_DIR / "1.jpg").exists()

    def test_google_books_cdn_in_allowlist(self):
        """lh3.googleusercontent.com is a common Google Books redirect target."""
        from app.services.covers import ALLOWED_COVER_DOMAINS
        assert "lh3.googleusercontent.com" in ALLOWED_COVER_DOMAINS

    def test_internet_archive_suffix_allowed(self):
        """Open Library covers redirect to rotating ia*.us.archive.org hosts."""
        from app.services.covers import is_allowed_cover_url
        assert is_allowed_cover_url("https://ia800505.us.archive.org/view_archive.php?x=1")
        assert is_allowed_cover_url("https://ia601601.us.archive.org/img.jpg")
        # Suffix must not be spoofable and scheme still matters
        assert not is_allowed_cover_url("https://evilus.archive.org.attacker.com/a.jpg")
        assert not is_allowed_cover_url("https://fake-us.archive.org/a.jpg")
        assert not is_allowed_cover_url("http://ia800505.us.archive.org/a.jpg")


_COVER_JPEG = b"\xff\xd8\xff" + b"x" * 2000
_OL_COVER = "https://covers.openlibrary.org/b/id/123-L.jpg"
_IA_IMAGE = "https://ia800505.us.archive.org/view_archive.php?x=1"


class TestCoverRedirectHops:
    """Each redirect target is checked before it is requested (G11).

    Pacing is off: the chains visit the same host more than once.
    """

    @pytest.fixture(autouse=True)
    def _unpaced(self, monkeypatch):
        from app.services import outbound

        async def _now(_host):
            return None

        monkeypatch.setattr(outbound, "acquire", _now)

    @staticmethod
    async def _run(start, redirects, download=None):
        """Download `start` through `redirects` ({url: Location}).

        Any other address answers with an image, so a refusal can only come
        from the code under test. Returns (result, requested URLs, files).
        """
        import httpx

        from app.services import covers

        requested = []

        def handler(request):
            url = str(request.url)
            requested.append(url)
            if url in redirects:
                return httpx.Response(302, headers={"location": redirects[url]})
            return httpx.Response(200, content=_COVER_JPEG)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            if download is None:
                result = await covers._download(start, "1.jpg", client)
            else:
                result = await download(1, start, client)
        files = [p.name for p in covers.COVERS_DIR.iterdir()] if covers.COVERS_DIR.exists() else []
        return result, requested, files

    @pytest.mark.anyio
    @pytest.mark.parametrize("chain", [
        # Measured live, 2026-12-15.
        [_OL_COVER, "https://archive.org/download/l_covers_0012/123-L.jpg", _IA_IMAGE],
        ["https://coverartarchive.org/release/abc/1.jpg",
         "https://archive.org/download/mbid-abc/mbid-abc-1.jpg",
         "https://dn710309.ca.archive.org/0/items/mbid-abc/mbid-abc-1.jpg"],
    ], ids=["open-library", "cover-art-archive"])
    async def test_a_real_chain_through_archive_org_saves_a_cover(self, chain):
        result, requested, files = await self._run(chain[0], dict(zip(chain, chain[1:])))
        assert result is True
        assert requested == chain
        assert files == ["1.jpg"]

    @pytest.mark.anyio
    @pytest.mark.parametrize("bad", [
        "https://evil.example/x.jpg",
        "http://ia800505.us.archive.org/x.jpg",
        "http://archive.org/download/x.jpg",
        "https://evil-archive.org/x.jpg",
        "https://archive.org.evil.example/x.jpg",
        "https://www.archive.org/x.jpg",
    ])
    @pytest.mark.parametrize("position", ["first", "second", "last"])
    async def test_a_refused_address_is_never_requested(self, bad, position):
        """Every chain ends on a good image, so only the hop check refuses it."""
        chain = {
            "first": [bad, _IA_IMAGE],
            "second": [_OL_COVER, bad, _IA_IMAGE],
            "last": [_OL_COVER, "https://archive.org/download/x.jpg", bad],
        }[position]
        result, requested, files = await self._run(chain[0], dict(zip(chain, chain[1:])))
        assert bad not in requested
        assert requested == chain[:chain.index(bad)]
        assert result is False
        assert files == []

    @pytest.mark.anyio
    async def test_archive_org_may_not_supply_the_image(self):
        """Regression: the final address must still pass the allowlist."""
        hop = "https://archive.org/download/x.jpg"
        result, requested, files = await self._run(_OL_COVER, {_OL_COVER: hop})
        assert requested == [_OL_COVER, hop]
        assert result is False
        assert files == []

    @pytest.mark.anyio
    @pytest.mark.parametrize("through_item", [True, False])
    async def test_archive_org_is_refused_as_a_starting_address(self, through_item):
        from app.services import covers

        start = "https://archive.org/download/x.jpg"
        result, requested, files = await self._run(
            start, {start: _IA_IMAGE}, covers._download_to_item if through_item else None)
        assert requested == []
        assert not result
        assert files == []

    @pytest.mark.anyio
    async def test_a_relative_location_is_resolved(self):
        result, requested, files = await self._run(_OL_COVER, {_OL_COVER: "/b/id/123-M.jpg"})
        assert requested == [_OL_COVER, "https://covers.openlibrary.org/b/id/123-M.jpg"]
        assert result is True
        assert files == ["1.jpg"]

    @pytest.mark.anyio
    @pytest.mark.parametrize("count, saved", [(5, True), (6, False)])
    async def test_five_redirects_work_and_six_do_not(self, count, saved):
        chain = [f"https://covers.openlibrary.org/b/id/{n}-L.jpg" for n in range(count + 1)]
        result, requested, files = await self._run(chain[0], dict(zip(chain, chain[1:])))
        assert requested == chain[:6]
        assert result is saved
        assert files == (["1.jpg"] if saved else [])


# ---------------------------------------------------------------------------
# H3 — GraphQL mutation injection: int() coercion enforced
# ---------------------------------------------------------------------------


class TestGraphQLIntCoercion:
    @pytest.mark.anyio
    async def test_create_user_book_rejects_non_int_book_id(self):
        """Non-integer book_id must raise ValueError before any query is built."""
        from app.services.hardcover import create_user_book
        with pytest.raises((ValueError, TypeError)):
            await create_user_book("token", "malicious}")

    @pytest.mark.anyio
    async def test_create_user_book_rejects_non_int_status_id(self):
        from app.services.hardcover import create_user_book
        with pytest.raises((ValueError, TypeError)):
            await create_user_book("token", 123, "1; DROP TABLE books")

    @pytest.mark.anyio
    async def test_update_user_book_rejects_non_int_user_book_id(self):
        from app.services.hardcover import update_user_book
        with pytest.raises((ValueError, TypeError)):
            await update_user_book("token", "bad_id", 3)

    @pytest.mark.anyio
    async def test_update_user_book_rejects_non_int_status_id(self):
        from app.services.hardcover import update_user_book
        with pytest.raises((ValueError, TypeError)):
            await update_user_book("token", 42, "1}")

    @pytest.mark.anyio
    async def test_create_user_book_query_contains_only_ints(self):
        """Verify the mutation string embeds integers only when valid ints are passed."""
        from app.services import hardcover

        captured = {}

        async def mock_graphql(query, variables=None, token=None, client=None):
            captured["query"] = query
            return {"insert_user_book": {"id": 99}}

        with patch.object(hardcover, "_graphql", side_effect=mock_graphql):
            await hardcover.create_user_book("tok", 42, 3)

        assert "book_id: 42" in captured["query"]
        assert "status_id: 3" in captured["query"]
        # No stray braces or strings
        assert "malicious" not in captured["query"]


# ---------------------------------------------------------------------------
# M1 — Login timing oracle: dummy bcrypt runs for unknown usernames
# ---------------------------------------------------------------------------


class TestLoginTimingOracle:
    def test_unknown_username_returns_401(self, client, admin_user):
        resp = client.post("/login", data={
            "username": "nonexistent_user_xyz",
            "password": "password123",
        })
        assert resp.status_code == 401
        assert b"Invalid" in resp.content

    def test_wrong_password_returns_401(self, client, admin_user):
        resp = client.post("/login", data={
            "username": "admin",
            "password": "wrongpassword",
        })
        assert resp.status_code == 401
        assert b"Invalid" in resp.content

    def test_dummy_bcrypt_runs_on_unknown_user(self, client, monkeypatch):
        """Verify bcrypt.checkpw is invoked even when the user doesn't exist."""
        import bcrypt as bcrypt_mod
        calls = []
        real_checkpw = bcrypt_mod.checkpw

        def spy_checkpw(pw, hashed):
            calls.append(pw)
            return real_checkpw(pw, hashed)

        monkeypatch.setattr(bcrypt_mod, "checkpw", spy_checkpw)

        # Create a user so the DB is initialized, then login with a different name
        from app.auth import hash_password
        with get_db() as db:
            db.execute(
                "INSERT INTO users (username, password, display_name, role) VALUES (?, ?, ?, ?)",
                ("realuser", hash_password("pass"), "Real", "viewer"),
            )

        resp = client.post("/login", data={
            "username": "ghost_user",
            "password": "anything",
        })
        assert resp.status_code == 401
        # The dummy bcrypt check should have been called
        assert any(pw == b"dummy" for pw in calls)


# ---------------------------------------------------------------------------
# M2 — Display name change preserves token_version
# ---------------------------------------------------------------------------


class TestDisplayNameTokenVersion:
    def test_display_name_change_preserves_token_version(self, client, db):
        """JWT issued after display-name change must carry the user's actual token_version."""
        import jwt as pyjwt
        from app.auth import hash_password, get_secret_key, JWT_ALGORITHM, create_token

        # Create a user with token_version = 3 (simulating password resets)
        db.execute(
            "INSERT INTO users (username, password, display_name, role, token_version) "
            "VALUES (?, ?, ?, ?, ?)",
            ("tvuser", hash_password("pass123"), "TV User", "viewer", 3),
        )
        from tests.conftest import _add_member
        _add_member(db, db.execute("SELECT id FROM users WHERE username = 'tvuser'").fetchone()[0])
        db.commit()

        row = db.execute("SELECT id, username, role FROM users WHERE username = 'tvuser'").fetchone()
        token = create_token(row["id"], row["username"], row["role"], "TV User", 3)
        client.cookies.set("access_token", token)

        resp = client.post("/api/account/display-name", data={"display_name": "New Name"})
        assert resp.status_code == 200

        # Extract the new cookie and decode it
        new_token = resp.cookies.get("access_token")
        assert new_token, "No access_token cookie in response"
        payload = pyjwt.decode(new_token, get_secret_key(), algorithms=[JWT_ALGORITHM])
        assert payload["tv"] == 3, (
            f"Expected token_version=3 in refreshed JWT, got {payload['tv']}"
        )
        assert payload["display_name"] == "New Name"

    def test_display_name_change_with_default_version(self, client, db):
        """Works correctly for users with the default token_version (1)."""
        import jwt as pyjwt
        from app.auth import hash_password, get_secret_key, JWT_ALGORITHM, create_token

        db.execute(
            "INSERT INTO users (username, password, display_name, role) "
            "VALUES (?, ?, ?, ?)",
            ("defaultver", hash_password("pass123"), "Default", "viewer"),
        )
        from tests.conftest import _add_member
        _add_member(db, db.execute("SELECT id FROM users WHERE username = 'defaultver'").fetchone()[0])
        db.commit()

        row = db.execute("SELECT id, username, role FROM users WHERE username = 'defaultver'").fetchone()
        token = create_token(row["id"], row["username"], row["role"], "Default", 1)
        client.cookies.set("access_token", token)

        resp = client.post("/api/account/display-name", data={"display_name": "Updated"})
        assert resp.status_code == 200

        new_token = resp.cookies.get("access_token")
        payload = pyjwt.decode(new_token, get_secret_key(), algorithms=[JWT_ALGORITHM])
        assert payload["tv"] == 1


class TestIdentityComesFromTheRow:
    def test_reused_id_does_not_inherit_the_old_session(self, admin_client, admin_user, db):
        # No route renames a user; a different username on the same id means id reuse after a restore.
        db.execute("UPDATE users SET username = 'someone_else' WHERE id = ?", (admin_user["id"],))
        db.commit()
        resp = admin_client.get("/browse", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login"

    def test_role_is_read_from_the_row(self, admin_client, admin_user, db):
        # Households 2a: the role is the active library's membership row.
        db.execute("UPDATE household_members SET role = 'viewer' WHERE user_id = ?", (admin_user["id"],))
        db.commit()
        assert admin_client.post("/api/items/bulk-update", json={}).status_code == 403

    def test_server_admin_is_read_from_the_row(self, admin_client, admin_user, db):
        # The instance twin (Households 2a): clearing the flag refuses /api/users next request.
        db.execute("UPDATE users SET is_server_admin = 0 WHERE id = ?", (admin_user["id"],))
        db.commit()
        assert admin_client.get("/api/users").status_code == 403

    def test_display_name_is_read_from_the_row(self, admin_client, admin_user, db):
        import re
        db.execute("UPDATE users SET display_name = 'Renamed' WHERE id = ?", (admin_user["id"],))
        db.commit()
        html = admin_client.get("/").text
        button = html[html.index('data-testid="account-menu-button"'):]
        name = re.search(r'text-shelf-text truncate[^"]*">([^<]*)</span>', button).group(1)
        assert name == "Renamed"


# ---------------------------------------------------------------------------
# M4 — X-Frame-Options removed; CSP frame-ancestors is sole framing control
# ---------------------------------------------------------------------------


class TestSecurityHeaders:
    def test_no_x_frame_options_header(self, admin_client):
        """X-Frame-Options must be absent — CSP frame-ancestors 'none' takes precedence."""
        resp = admin_client.get("/browse")
        assert "x-frame-options" not in {h.lower() for h in resp.headers}

    def test_csp_frame_ancestors_none(self, admin_client):
        """CSP must still include frame-ancestors 'none'."""
        resp = admin_client.get("/browse")
        csp = resp.headers.get("content-security-policy", "")
        assert "frame-ancestors 'none'" in csp

    def test_other_security_headers_intact(self, admin_client):
        resp = admin_client.get("/browse")
        assert "x-content-type-options" in {h.lower() for h in resp.headers}

    def test_hsts_present_over_https(self, admin_client):
        resp = admin_client.get("https://testserver/browse")
        assert "strict-transport-security" in {h.lower() for h in resp.headers}

    def test_hsts_absent_over_http(self, admin_client):
        resp = admin_client.get("http://testserver/browse")
        assert "strict-transport-security" not in {h.lower() for h in resp.headers}


# ---------------------------------------------------------------------------
# M6 — Scan log retention: entries older than 90 days are pruned
# ---------------------------------------------------------------------------


class TestScanLogRetention:
    def test_old_entries_are_pruned(self, db, monkeypatch):
        """Entries older than SCAN_LOG_RETENTION_DAYS must be deleted on next _log_scan call."""
        from app.routers import items_common

        # Insert an old scan_log entry (91 days ago)
        db.execute(
            "INSERT INTO scan_log (isbn, media_type, result, mode, created_at) "
            "VALUES (?, ?, ?, ?, datetime('now', '-91 days'))",
            ("9780000000026", "book", "added", "add"),
        )
        db.commit()

        old_count = db.execute("SELECT COUNT(*) FROM scan_log WHERE created_at < datetime('now', '-90 days')").fetchone()[0]
        assert old_count == 1

        # Force the prune to run immediately by resetting the last-prune timer
        monkeypatch.setattr(items_common, "_scan_log_last_prune", float("-inf"))

        # Trigger _log_scan, which should prune in the same transaction
        items_common._log_scan("9780000000002", "book", "added", mode="add")

        with get_db() as check_db:
            old_count_after = check_db.execute(
                "SELECT COUNT(*) FROM scan_log WHERE created_at < datetime('now', '-90 days')"
            ).fetchone()[0]
        assert old_count_after == 0

    def test_recent_entries_are_kept(self, db, monkeypatch):
        """Entries within the retention window must not be deleted."""
        from app.routers import items_common

        db.execute(
            "INSERT INTO scan_log (isbn, media_type, result, mode, created_at) "
            "VALUES (?, ?, ?, ?, datetime('now', '-10 days'))",
            ("9780000000996", "book", "added", "add"),
        )
        db.commit()

        monkeypatch.setattr(items_common, "_scan_log_last_prune", float("-inf"))
        items_common._log_scan("9780000001009", "book", "added", mode="add")

        with get_db() as check_db:
            recent = check_db.execute(
                "SELECT COUNT(*) FROM scan_log WHERE isbn = '9780000000996'"
            ).fetchone()[0]
        assert recent == 1

    def test_prune_interval_prevents_excessive_db_hits(self, db, monkeypatch):
        """Second _log_scan call within the interval must skip the DELETE."""
        from app.routers import items_common

        db.execute(
            "INSERT INTO scan_log (isbn, media_type, result, mode, created_at) "
            "VALUES (?, ?, ?, ?, datetime('now', '-91 days'))",
            ("9780000000507", "book", "added", "add"),
        )
        db.commit()

        # First call: prune runs (last_prune = 0)
        monkeypatch.setattr(items_common, "_scan_log_last_prune", 0.0)
        items_common._log_scan("9780000000514", "book", "added", mode="add")

        # Re-insert the old row to simulate it coming back
        with get_db() as reinsert_db:
            reinsert_db.execute(
                "INSERT INTO scan_log (isbn, media_type, result, mode, created_at) "
                "VALUES (?, ?, ?, ?, datetime('now', '-91 days'))",
                ("9780000000521", "book", "added", "add"),
            )

        # Second call immediately after: prune should be skipped (interval not elapsed)
        items_common._log_scan("9780000000538", "book", "added", mode="add")

        with get_db() as check_db:
            still_old = check_db.execute(
                "SELECT COUNT(*) FROM scan_log WHERE isbn = '9780000000521'"
            ).fetchone()[0]
        # The old entry should still be there — prune was skipped
        assert still_old == 1


# ---------------------------------------------------------------------------
# L3 — CSV import: authors, publisher, series_name are length-capped
# ---------------------------------------------------------------------------


class TestCSVFieldLengthCaps:
    def _make_csv(self, **overrides):
        fields = {
            "title": "Test Book",
            "authors": "Author Name",
            "publisher": "Publisher",
            "series_name": "Series",
            "isbn": "9780000012340",
            "media_type": "book",
        }
        fields.update(overrides)
        header = ",".join(fields.keys())
        row = ",".join(str(v) for v in fields.values())
        return f"{header}\n{row}\n"

    def test_long_authors_rejected(self, admin_client):
        long_authors = "A" * 1001
        csv_content = self._make_csv(authors=long_authors)
        resp = admin_client.post(
            "/api/import/csv",
            files={"file": ("test.csv", io.BytesIO(csv_content.encode()), "text/csv")},
            data={"mode": "skip"},
        )
        data = resp.json()
        assert data["imported"] == 0
        assert any("authors" in e for e in data["errors"])

    def test_long_publisher_rejected(self, admin_client):
        long_publisher = "P" * 1001
        csv_content = self._make_csv(publisher=long_publisher)
        resp = admin_client.post(
            "/api/import/csv",
            files={"file": ("test.csv", io.BytesIO(csv_content.encode()), "text/csv")},
            data={"mode": "skip"},
        )
        data = resp.json()
        assert data["imported"] == 0
        assert any("publisher" in e for e in data["errors"])

    def test_long_series_name_rejected(self, admin_client):
        long_series = "S" * 1001
        csv_content = self._make_csv(series_name=long_series)
        resp = admin_client.post(
            "/api/import/csv",
            files={"file": ("test.csv", io.BytesIO(csv_content.encode()), "text/csv")},
            data={"mode": "skip"},
        )
        data = resp.json()
        assert data["imported"] == 0
        assert any("series_name" in e for e in data["errors"])

    def test_normal_fields_import_successfully(self, admin_client):
        csv_content = self._make_csv()
        resp = admin_client.post(
            "/api/import/csv",
            files={"file": ("test.csv", io.BytesIO(csv_content.encode()), "text/csv")},
            data={"mode": "skip"},
        )
        data = resp.json()
        assert data["imported"] == 1
        assert data["errors"] == []

    def test_at_limit_fields_import_successfully(self, admin_client):
        """Exactly 1000 characters should be accepted."""
        csv_content = self._make_csv(authors="A" * 1000, isbn="9780000012357")
        resp = admin_client.post(
            "/api/import/csv",
            files={"file": ("test.csv", io.BytesIO(csv_content.encode()), "text/csv")},
            data={"mode": "skip"},
        )
        data = resp.json()
        assert data["imported"] == 1


# ---------------------------------------------------------------------------
# Client IP extraction — the (rewritten) peer; app/proxy_trust.py owns proxy trust
# ---------------------------------------------------------------------------


class TestClientIPIsTheSocketPeer:
    def _request(self, headers=None, peer="9.9.9.9"):
        req = MagicMock()
        req.headers = headers or {}
        if peer is None:
            req.client = None
        else:
            req.client.host = peer
        return req

    def test_returns_peer_without_trust_proxy(self, monkeypatch):
        monkeypatch.delenv("SHELF_TRUST_PROXY", raising=False)
        from app.config import get_client_ip
        req = self._request({"x-forwarded-for": "1.2.3.4", "cf-connecting-ip": "5.6.7.8"})
        assert get_client_ip(req) == "9.9.9.9"

    def test_ignores_xff_even_with_trust_proxy(self, monkeypatch):
        monkeypatch.setenv("SHELF_TRUST_PROXY", "1")
        from app.config import get_client_ip
        req = self._request({"x-forwarded-for": "1.2.3.4, 10.0.0.1"})
        assert get_client_ip(req) == "9.9.9.9"

    def test_ignores_cf_header_even_with_trust_proxy(self, monkeypatch):
        monkeypatch.setenv("SHELF_TRUST_PROXY", "1")
        from app.config import get_client_ip
        req = self._request({"cf-connecting-ip": "5.6.7.8"})
        assert get_client_ip(req) == "9.9.9.9"

    def test_unknown_without_a_peer(self, monkeypatch):
        monkeypatch.delenv("SHELF_TRUST_PROXY", raising=False)
        from app.config import get_client_ip
        assert get_client_ip(self._request({}, peer=None)) == "unknown"


# ---------------------------------------------------------------------------
# Restore keeps the secret key (so Fernet-encrypted settings stay readable)
# and invalidates sessions via token_version instead
# ---------------------------------------------------------------------------


class TestRestoreSecretKeyPreserved:
    def test_restore_preserves_key_and_bumps_token_version(self, admin_client, monkeypatch):
        import app.config as config
        # routers.settings binds these at import time; align them with the
        # per-test tmp paths patched into app.config by the _isolated_db fixture
        monkeypatch.setattr("app.routers.settings.DATA_DIR", config.DATA_DIR)
        monkeypatch.setattr("app.routers.settings.DATABASE_PATH", config.DATABASE_PATH)

        from app.database import get_db
        import app.auth as auth_mod
        from app.auth import get_secret_key

        # Since 0.30 the signing key is a key file, not a settings row, so the
        # property this test guards is read through the accessor: the key file
        # is untouched by a restore, and the *value* survives it.
        key_before = get_secret_key()
        with get_db() as db:
            tv_before = db.execute(
                "SELECT token_version FROM users WHERE username = 'admin'"
            ).fetchone()["token_version"]

        backup = admin_client.get("/api/settings/backup")
        assert backup.status_code == 200

        resp = admin_client.post(
            "/api/settings/restore",
            files={"file": ("backup.db", io.BytesIO(backup.content), "application/octet-stream")},
        )
        data = resp.json()
        assert data["ok"] is True, data

        monkeypatch.setattr(auth_mod, "_cached_secret_key", None)
        key_after = get_secret_key()
        with get_db() as db:
            tv_after = db.execute(
                "SELECT token_version FROM users WHERE username = 'admin'"
            ).fetchone()["token_version"]
            secret_row = db.execute(
                "SELECT 1 FROM settings WHERE key = 'secret_key'"
            ).fetchone()

        assert key_after == key_before  # rotation would orphan encrypted settings
        assert tv_after == tv_before + 1  # all sessions invalidated
        # A restored backup may carry the pre-0.30 row; the post-restore
        # startup step prunes it, so no key material survives in the database.
        assert secret_row is None

class TestRestoreOutranksEveryPriorSession:
    def _restore_after_live_bump(self, admin_client, admin_user, monkeypatch, live_tv):
        """Back up at tv 1, move the live admin to live_tv (a password change), then restore
        with a session minted at live_tv. Returns that session's token."""
        import app.config as config
        from app.auth import create_token
        from app.database import get_db
        monkeypatch.setattr("app.routers.settings.DATA_DIR", config.DATA_DIR)
        monkeypatch.setattr("app.routers.settings.DATABASE_PATH", config.DATABASE_PATH)

        backup = admin_client.get("/api/settings/backup")
        assert backup.status_code == 200
        with get_db() as db:
            db.execute("UPDATE users SET token_version = ? WHERE id = ?", (live_tv, admin_user["id"]))
        token = create_token(
            admin_user["id"], admin_user["username"], admin_user["role"], admin_user["display_name"], live_tv,
        )
        admin_client.cookies.set("access_token", token)
        resp = admin_client.post(
            "/api/settings/restore",
            files={"file": ("backup.db", io.BytesIO(backup.content), "application/octet-stream")},
        )
        assert resp.json()["ok"] is True, resp.json()
        return token

    def test_restored_versions_exceed_the_pre_restore_max(self, admin_client, admin_user, monkeypatch):
        from app.database import get_db
        self._restore_after_live_bump(admin_client, admin_user, monkeypatch, live_tv=5)
        with get_db() as db:
            versions = [r[0] for r in db.execute("SELECT token_version FROM users")]
        assert versions and all(v > 5 for v in versions), versions

    def test_a_session_minted_before_restore_is_refused(self, admin_client, admin_user, monkeypatch):
        self._restore_after_live_bump(admin_client, admin_user, monkeypatch, live_tv=2)
        resp = admin_client.get("/browse", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login"

    def test_a_deleted_users_ended_session_stays_refused(self, admin_client, admin_user, monkeypatch):
        """A user deleted after the backup can hold a version above every live row;
        restoring them must still outrank their old sessions."""
        import app.config as config
        from app.auth import create_token, hash_password
        from app.database import get_db
        monkeypatch.setattr("app.routers.settings.DATA_DIR", config.DATA_DIR)
        monkeypatch.setattr("app.routers.settings.DATABASE_PATH", config.DATABASE_PATH)

        with get_db() as db:
            db.execute(
                "INSERT INTO users (username, password, display_name, role) VALUES ('bob', ?, 'Bob', 'editor')",
                (hash_password("password123"),),
            )
            bob_id = db.execute("SELECT id FROM users WHERE username = 'bob'").fetchone()[0]
            from tests.conftest import _add_member
            _add_member(db, bob_id, role="member")
        backup = admin_client.get("/api/settings/backup")
        assert backup.status_code == 200

        # Two password changes after the backup: tv 1 -> 3. A tv-2 cookie is a session bob ended.
        ended_session = create_token(bob_id, "bob", "editor", "Bob", 2)
        with get_db() as db:
            db.execute("UPDATE users SET token_version = 3 WHERE id = ?", (bob_id,))
        assert admin_client.delete(f"/api/users/{bob_id}").json()["ok"] is True

        resp = admin_client.post(
            "/api/settings/restore",
            files={"file": ("backup.db", io.BytesIO(backup.content), "application/octet-stream")},
        )
        assert resp.json()["ok"] is True, resp.json()
        admin_client.cookies.set("access_token", ended_session)
        resp = admin_client.get("/browse", follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/login"


# ---------------------------------------------------------------------------
# Restore rejects views and virtual tables (ported from dbe47c3)
# ---------------------------------------------------------------------------


class TestRestoreRejectsRiskySchema:
    def _get_backup_with(self, admin_client, tmp_path, extra_sql):
        """Download a valid backup, inject extra schema objects, return bytes."""
        import sqlite3 as sq
        backup = admin_client.get("/api/settings/backup")
        assert backup.status_code == 200
        p = tmp_path / "tampered.db"
        p.write_bytes(backup.content)
        conn = sq.connect(str(p))
        conn.execute(extra_sql)
        conn.commit()
        conn.close()
        return p.read_bytes()

    def _align_paths(self, monkeypatch):
        import app.config as config
        monkeypatch.setattr("app.routers.settings.DATA_DIR", config.DATA_DIR)
        monkeypatch.setattr("app.routers.settings.DATABASE_PATH", config.DATABASE_PATH)

    def test_rejects_views(self, admin_client, tmp_path, monkeypatch):
        self._align_paths(monkeypatch)
        content = self._get_backup_with(
            admin_client, tmp_path, "CREATE VIEW sneaky AS SELECT 1"
        )
        resp = admin_client.post(
            "/api/settings/restore",
            files={"file": ("backup.db", io.BytesIO(content), "application/octet-stream")},
        )
        data = resp.json()
        assert data["ok"] is False
        assert "views" in data["message"]

    def test_rejects_virtual_tables(self, admin_client, tmp_path, monkeypatch):
        import sqlite3 as sq
        self._align_paths(monkeypatch)
        try:
            content = self._get_backup_with(
                admin_client, tmp_path,
                "CREATE VIRTUAL TABLE sneaky_fts USING fts5(content)",
            )
        except sq.OperationalError:
            pytest.skip("SQLite build lacks FTS5")
        resp = admin_client.post(
            "/api/settings/restore",
            files={"file": ("backup.db", io.BytesIO(content), "application/octet-stream")},
        )
        data = resp.json()
        assert data["ok"] is False
        assert "virtual tables" in data["message"]


# ---------------------------------------------------------------------------
# Hardening #5 — CSP base-uri/form-action + Permissions-Policy
# ---------------------------------------------------------------------------


class TestHardenedHeaders:
    def test_csp_base_uri_and_form_action(self, admin_client):
        csp = admin_client.get("/settings").headers["Content-Security-Policy"]
        assert "base-uri 'self'" in csp
        assert "form-action 'self'" in csp
        assert "connect-src 'self'" in csp

    def test_permissions_policy_camera_self_only(self, admin_client):
        pp = admin_client.get("/settings").headers["Permissions-Policy"]
        assert "camera=(self)" in pp
        assert "microphone=()" in pp
        assert "geolocation=()" in pp
