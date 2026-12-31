"""Tests for the PWA store mode (routers/store.py)."""
import importlib.util
import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import _assert_ownership_partition, _insert_item
from tests.test_intake import _install_lock_probe

REPO_ROOT = Path(__file__).resolve().parents[1]
SW_PATH = REPO_ROOT / "static" / "sw.js"
MANIFEST_PATH = REPO_ROOT / "static" / "manifest.webmanifest"

# The digest logic lives in the script that stamps SW_VERSION, so the test and
# the generator cannot disagree about what the version should be. Loaded the
# same way tests/test_alpine_csp_lint.py loads its lint.
_SCRIPT = REPO_ROOT / "scripts" / "stamp_sw_version.py"
_spec = importlib.util.spec_from_file_location("stamp_sw_version", _SCRIPT)
stamp_sw_version = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stamp_sw_version)

# scripts/ is not a package -- loaded standalone the same way, for the shared
# "is staleness enforceable here?" predicate (scripts/ci_context.py).
_CI_CONTEXT_SCRIPT = REPO_ROOT / "scripts" / "ci_context.py"
_ci_context_spec = importlib.util.spec_from_file_location("ci_context", _CI_CONTEXT_SCRIPT)
ci_context = importlib.util.module_from_spec(_ci_context_spec)
_ci_context_spec.loader.exec_module(ci_context)


class TestStorePage:
    def test_store_page_renders(self, admin_client):
        resp = admin_client.get("/store")
        assert resp.status_code == 200
        assert "Store Mode" in resp.text
        assert "/static/js/store.js" in resp.text
        assert "manifest.webmanifest" in resp.text

    def test_requires_login(self, client, admin_user):
        resp = client.get("/store", follow_redirects=False)
        assert resp.status_code == 303  # -> /login

    def test_sw_served_from_root_without_auth(self, client, admin_user):
        resp = client.get("/sw.js")
        assert resp.status_code == 200
        assert "javascript" in resp.headers["content-type"]
        assert "shelf-store" in resp.text  # cache name marker

    @pytest.mark.parametrize("who", ["client", "admin_client"])
    def test_manifest_served(self, request, admin_user, who):
        """Signed out too: the browser fetches it without credentials."""
        resp = request.getfixturevalue(who).get(
            "/static/manifest.webmanifest", follow_redirects=False)
        assert resp.status_code == 200
        # Relative to the manifest's own URL, so it is right at any sub-path (#165).
        data = resp.json()
        assert data["start_url"] == "../start"
        assert data["scope"] == "../"
        assert [i["src"] for i in data["icons"]] == [
            "icons/icon-192.png", "icons/icon-512.png", "icons/icon-512.png",
        ]

    def test_manifest_id_is_the_old_start_url(self, client, admin_user):
        """Installs from before the `id` are known by their old start_url."""
        on_disk = json.loads(MANIFEST_PATH.read_text())
        assert "id" not in on_disk
        served = client.get("/static/manifest.webmanifest").json()
        assert served == {**on_disk, "id": "/store"}

    def test_manifest_id_carries_the_base_path(self, client, admin_user, with_base_path):
        on_disk = json.loads(MANIFEST_PATH.read_text())
        served = client.get("/static/manifest.webmanifest").json()
        assert served == {**on_disk, "id": "/ingress/test/store"}

    def test_manifest_headers(self, client, admin_user):
        resp = client.get("/static/manifest.webmanifest")
        assert resp.headers["content-type"] == "application/manifest+json"
        assert resp.headers["cache-control"] == "no-cache"

    def test_sw_resolves_urls_against_its_scope(self, client, admin_user):
        """No quoted root path outside PRECACHE (the stamp input); purge only our caches."""
        import re
        text = client.get("/sw.js").text
        body = re.sub(r"const PRECACHE = \[.*?\];", "", text, flags=re.S)
        body = re.sub(r"//[^\n]*|/\*.*?\*/", "", body, flags=re.S)
        assert re.findall(r"(?<!shelfUrl\()'/[a-z]", body) == []
        assert "self.registration.scope" in text
        assert "n.indexOf('shelf-store-') === 0 && n !== CACHE" in text


def _with_sw_version(version: str) -> str:
    """sw.js with SW_VERSION set to `version`, whatever it holds now.

    Not a replace of the *expected* value: on a pull-request build a precached
    file can have changed without a restamp (by design, see the skip on
    `test_sw_version_matches_precache_digest`), and then that string is not in
    the file at all, so the replace silently did nothing.
    """
    text, n = re.subn(r"SW_VERSION = '[^']*'", f"SW_VERSION = '{version}'", SW_PATH.read_text(), count=1)
    assert n == 1, "SW_VERSION assignment not found in sw.js"
    return text


class TestSwPrecacheDigest:
    """SW_VERSION is derived, not typed — these are the gate that keeps it so.

    Before Lever 2 this class asserted that a human had performed a three-step
    ritual (bump SW_VERSION, recompute the digest, re-pin it in a dict). It now
    asserts the generator ran, which `make css` and `make checks-fast` both do.
    """

    def test_precache_entries_resolve_to_static_files(self):
        _version, entries = stamp_sw_version.parse_sw()

        for url_path in entries:
            # Raises SwParseError with the offending entry if it escapes
            # static/, contains '..', or does not exist on disk.
            stamp_sw_version.resolve_entry(url_path)

    @pytest.mark.skipif(
        not ci_context.staleness_is_enforceable(),
        reason="Unsatisfiable on a PR build: a restamp in each PR collides "
               "across the batch. Enforced on push to main and locally.")
    def test_sw_version_matches_precache_digest(self):
        changed, current, expected = stamp_sw_version.stamp(check_only=True)

        assert not changed, (
            f"SW_VERSION in {SW_PATH} is {current!r} but the precache digest "
            f"says {expected!r}. A precached file's contents changed (a "
            "`make css` rebuild of static/css/app.css is the usual cause), or "
            "SW_VERSION was hand-edited. Fix: run `make css`, then commit "
            "static/sw.js."
        )

    def test_stamp_is_idempotent(self, tmp_path, monkeypatch):
        """Stamping a stale sw.js twice converges — sw.js is not self-precached.

        If sw.js were ever added to PRECACHE, stamping would change the bytes
        the digest is computed from and never settle. This is the tripwire for
        that; it fails the moment someone precaches the worker itself.
        """
        sw_copy = tmp_path / "sw.js"
        sw_copy.write_text(_with_sw_version("vSTALE"))
        monkeypatch.setattr(stamp_sw_version, "SW_PATH", sw_copy)

        first_changed, _current, first_expected = stamp_sw_version.stamp()
        assert first_changed, "a hand-edited SW_VERSION must be detected as stale"

        second_changed, second_current, _second_expected = stamp_sw_version.stamp()
        assert not second_changed, (
            "stamping did not converge — sw.js is probably listed in its own "
            "PRECACHE, which makes SW_VERSION depend on itself."
        )
        assert second_current == first_expected

    def test_hand_edited_version_fails_the_gate(self, tmp_path, monkeypatch):
        sw_copy = tmp_path / "sw.js"
        sw_copy.write_text(_with_sw_version("v9"))
        monkeypatch.setattr(stamp_sw_version, "SW_PATH", sw_copy)

        changed, current, expected = stamp_sw_version.stamp(check_only=True)
        assert changed and current == "v9" and expected != "v9"
        # --check must not rewrite the file it is checking.
        assert "SW_VERSION = 'v9'" in sw_copy.read_text()

    def test_parse_failure_is_loud(self, monkeypatch):
        """A regex that stops matching must raise, not silently disarm."""
        with pytest.raises(stamp_sw_version.SwParseError):
            stamp_sw_version.parse_sw("// no SW_VERSION and no PRECACHE here")

    def test_check_is_advisory_on_pull_request_build(self, tmp_path, monkeypatch, capsys):
        """`main() --check` reports but returns 0 on a PR build with a stale
        stamp -- the CLI-level counterpart to
        tests/test_badge_stamp.py::test_pr_builds_downgrade_staleness_to_advisory,
        since `make check-sw-version` calls `main()`, not `stamp()` directly.
        """
        sw_copy = tmp_path / "sw.js"
        sw_copy.write_text(_with_sw_version("vSTALE"))
        monkeypatch.setattr(stamp_sw_version, "SW_PATH", sw_copy)
        monkeypatch.setattr("sys.argv", ["stamp_sw_version.py", "--check"])
        monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")

        assert stamp_sw_version.main() == 0
        assert "ADVISORY" in capsys.readouterr().err

    def test_check_still_fails_on_push_and_unset(self, tmp_path, monkeypatch, capsys):
        """The same stale stamp fails `--check` everywhere except a PR build."""
        sw_copy = tmp_path / "sw.js"
        sw_copy.write_text(_with_sw_version("vSTALE"))
        monkeypatch.setattr(stamp_sw_version, "SW_PATH", sw_copy)
        monkeypatch.setattr("sys.argv", ["stamp_sw_version.py", "--check"])

        monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
        assert stamp_sw_version.main() == 1
        assert "ADVISORY" not in capsys.readouterr().err

        monkeypatch.delenv("GITHUB_EVENT_NAME")
        assert stamp_sw_version.main() == 1

    def test_parse_failure_is_never_downgraded_on_pull_request(self, tmp_path, monkeypatch):
        """The SwParseError branch answers a different question than staleness
        (G68) -- an unparseable sw.js must still fail `--check` even on a
        pull_request build, where the staleness branch alone is disarmed."""
        sw_copy = tmp_path / "sw.js"
        sw_copy.write_text("// no SW_VERSION and no PRECACHE here")
        monkeypatch.setattr(stamp_sw_version, "SW_PATH", sw_copy)
        monkeypatch.setattr("sys.argv", ["stamp_sw_version.py", "--check"])
        monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")

        assert stamp_sw_version.main() == 1


def _precached_links(text, entries):
    """The precached entries `text` names, with or without the leading slash.
    `static/live/css/app.css` does not contain `static/css/app.css`, so a
    substring test is exact."""
    return [e for e in entries if e.lstrip("/") in text]


class TestPrecachedFilesOutsideStore:
    """Only Store loads a precached file from its `/static/...` address.

    The worker answers those paths from its cache, so a page that loads one
    right after an upgrade gets the previous release's file. Every other page
    takes them from `/static/live/...`, which no worker lists.
    """

    TEMPLATES = REPO_ROOT / "app" / "templates"
    STORE = "store.html"

    def _entries(self):
        _version, entries = stamp_sw_version.parse_sw()
        return [e for e in entries if e.startswith(("/static/css/", "/static/js/"))]

    def test_no_template_but_store_loads_a_precached_path(self):
        entries = self._entries()
        assert "/static/css/app.css" in entries, "the scan found nothing to check"
        hits = []
        for path in sorted(self.TEMPLATES.rglob("*.html")):
            rel = path.relative_to(self.TEMPLATES).as_posix()
            if rel == self.STORE:
                continue
            hits += [(rel, e) for e in _precached_links(path.read_text(encoding="utf-8"), entries)]
        assert not hits, "\n".join(
            f"{rel} loads {entry}, which the service worker caches. "
            f"Fix: use {entry.replace('/static/', '/static/live/', 1)}."
            for rel, entry in hits
        )

    def test_a_relative_link_is_caught_too(self):
        # No leading slash still resolves to the cached address.
        entries = self._entries()
        page = '<script src="static/js/shelf-url.js"></script>'
        assert _precached_links(page, entries) == ["/static/js/shelf-url.js"]
        assert _precached_links('<script src="static/live/js/shelf-url.js"></script>', entries) == []

    def test_store_keeps_the_cached_addresses(self):
        text = (self.TEMPLATES / self.STORE).read_text(encoding="utf-8")
        entries = self._entries()
        assert entries
        # Store loads each from the address the worker holds offline. This also
        # proves the scan above finds something.
        assert [e for e in entries if e not in text] == []

    def test_precache_has_no_live_entry(self):
        _version, entries = stamp_sw_version.parse_sw()
        assert not [e for e in entries if e.startswith("/static/live/")]


class TestStoreData:
    def test_returns_items_with_code_expansion(self, admin_client, db):
        _insert_item(db, title="Owned Book", isbn="9780441013593")
        _insert_item(db, title="Wishlist Book", isbn="9780553283686", owned=0, wishlisted=True)
        db.execute("COMMIT")

        data = admin_client.get("/api/store/data").json()
        assert data["count"] == 2
        by_title = {i["title"]: i for i in data["items"]}

        owned = by_title["Owned Book"]
        assert owned["owned"] is True
        # ISBN-13 stored -> ISBN-10 conversion included for barcode matching
        assert "9780441013593" in owned["codes"]
        assert "0441013597" in owned["codes"]

        assert by_title["Wishlist Book"]["owned"] is False

    def test_isbn10_only_item_gets_isbn13_code(self, admin_client, db):
        _insert_item(db, title="Old Entry", isbn=None, isbn10="0441013597")
        db.execute("COMMIT")

        data = admin_client.get("/api/store/data").json()
        item = data["items"][0]
        assert "9780441013593" in item["codes"]

    def test_an_item_with_no_code_is_there_for_the_title_search(self, admin_client, db):
        _insert_item(db, title="Wished Film", isbn=None, media_type="dvd", owned=0, wishlisted=True)
        db.execute("COMMIT")
        data = admin_client.get("/api/store/data").json()
        assert data["count"] == 1
        assert data["barcodes"] is True
        assert data["items"] == [{"title": "Wished Film", "authors": None, "owned": False,
                                  "codes": [], "kind": "DVD / Blu-ray"}]

    @pytest.mark.parametrize("stored, codes", [
        ("0085391163725", ["0085391163725", "085391163725"]),
        # A row the old padding migration had to leave at 12 digits.
        ("085391163725", ["0085391163725", "085391163725"]),
        ("5051892007191", ["5051892007191"]),
        # A magazine's code is on every issue, so it proves nothing about one.
        ("9771234567003", []),
        ("", []),
    ])
    def test_a_product_has_every_form_of_its_barcode(self, admin_client, db, stored, codes):
        _insert_item(db, title="Disc", isbn=None, media_type="dvd", upc=stored)
        db.execute("COMMIT")
        assert admin_client.get("/api/store/data").json()["items"][0]["codes"] == codes

    @pytest.mark.parametrize("fields, kind", [
        ({"media_type": "dvd", "disc_format": "dvd,bluray"}, "Blu-ray + DVD"),
        ({"media_type": "dvd"}, "DVD / Blu-ray"),
        ({"media_type": "video_game", "platform": "ps5"}, "Video Game · PlayStation 5"),
        ({"media_type": "video_game"}, "Video Game"),
        ({"media_type": "cd"}, "CD"),
        ({"media_type": "audiobook"}, "Audiobook"),
        ({"media_type": "book"}, None),
    ])
    def test_kind_says_what_an_item_is(self, admin_client, db, fields, kind):
        _insert_item(db, title="Thing", isbn=None, **fields)
        db.execute("COMMIT")
        assert admin_client.get("/api/store/data").json()["items"][0].get("kind") == kind

    def test_products_nobody_wants_or_that_are_in_trash_stay_away(self, admin_client, db):
        for title, fields in {
            "Neither": {"owned": 0},
            "Trashed": {"deleted_at": "2026-01-01 00:00:00"},
        }.items():
            _insert_item(db, title=title, isbn=None, media_type="cd", **fields)
        db.execute("COMMIT")
        assert admin_client.get("/api/store/data").json()["items"] == []

    def _trash_films(self, db):
        gone = {"deleted_at": "2026-01-01 00:00:00", "isbn": None, "media_type": "dvd"}
        _insert_item(db, title="Gone", upc="0085391163725", visibility="private", **gone)
        _insert_item(db, title="Gone twin", upc="5051892007191", **gone)
        _insert_item(db, title="Gone, no code", **gone)
        # Here too, although nobody owns or wants it: not "in Trash".
        _insert_item(db, title="Twin", isbn=None, media_type="cd", upc="5051892007191", owned=0)
        db.execute("COMMIT")

    def test_the_barcodes_only_trash_holds_are_listed(self, admin_client, db):
        self._trash_films(db)
        assert admin_client.get("/api/store/data").json()["trashed"] == ["0085391163725", "085391163725"]

    def test_a_viewer_is_not_told_what_is_in_trash(self, viewer_client, db):
        self._trash_films(db)
        resp = viewer_client.get("/api/store/data")
        assert resp.json()["trashed"] == [] and "85391163725" not in resp.text

    def test_a_viewer_never_gets_a_private_item(self, viewer_client, db):
        """With and without a barcode: the title search needs no code."""
        for n, visibility in enumerate(("private", "private", "household")):
            _insert_item(db, title=f"{visibility} film {n}", isbn=None, media_type="dvd",
                         upc="5051892007191" if n == 0 else None, visibility=visibility)
        db.execute("COMMIT")
        resp = viewer_client.get("/api/store/data")
        assert [i["title"] for i in resp.json()["items"]] == ["household film 2"]
        assert "private film" not in resp.text and "5051892007191" not in resp.text

    def test_the_title_search_waits_for_its_script(self, admin_client):
        """Right after an upgrade the page can run with the previous store.js,
        which has no search: the block shows only when the new one says so."""
        page = admin_client.get("/store").text
        block = re.search(r'<div id="title-search-block"[^>]*class="([^"]*)"', page)
        assert "hidden" in block[1].split()

    @pytest.mark.parametrize("box", ["price-links", "title-price-links"])
    def test_the_price_links_wait_for_their_script(self, admin_client, box):
        """The previous store.js fills nothing in, so the row must not show."""
        page = admin_client.get("/store").text
        assert "hidden" in re.search(rf'<p id="{box}"[^>]*class="([^"]*)"', page)[1].split()

    def test_each_row_of_price_links_is_named_by_what_it_is_about(self, admin_client):
        """Both hold a link of one name, so the group must tell them apart."""
        page = admin_client.get("/store").text
        names = re.findall(r'<p id="(?:title-)?price-links"[^>]*role="group" aria-labelledby="([^"]*)"', page)
        assert names == ["verdict-title", "title-search-label"]
        assert all(page.count(f'id="{name}"') == 1 for name in names)

    def test_viewer_can_read(self, client, viewer_user):
        from app.auth import create_token
        token = create_token(viewer_user["id"], viewer_user["username"], viewer_user["role"],
                             viewer_user["display_name"])
        client.cookies.set("access_token", token)
        assert client.get("/api/store/data").status_code == 200

    def test_neither_row_omitted_owned_and_wishlisted_kept(self, admin_client, db):
        """A row that is neither owned nor wishlisted is not "in the library"
        on the device — scanning it in a shop means "I want this" (§6)."""
        _insert_item(db, title="Owned Book", isbn="9780441013593")
        _insert_item(db, title="Wishlist Book", isbn="9780062319005", owned=0, wishlisted=True)
        _insert_item(db, title="Neither Book", isbn="9780340000007", owned=0)
        db.execute("COMMIT")

        data = admin_client.get("/api/store/data").json()
        titles = {i["title"] for i in data["items"]}
        assert titles == {"Owned Book", "Wishlist Book"}
        assert "Neither Book" not in titles


class TestStoreQueue:
    def _meta(self, title="Found Book"):
        return {"title": title, "authors": "An Author"}

    def test_wishlisted_with_metadata(self, admin_client, db):
        with patch("app.routers.items_common._lookup_metadata",
                   new=AsyncMock(return_value=(self._meta(), "openlibrary", {}, False))), \
             patch("app.routers.store.covers.download_cover", new=AsyncMock(return_value=None)):
            resp = admin_client.post("/api/store/queue", json={"isbns": ["9780441013593"]})
        results = resp.json()["results"]
        assert results[0]["status"] == "wishlisted"
        assert results[0]["title"] == "Found Book"

        item = db.execute("SELECT * FROM items WHERE isbn = '9780441013593'").fetchone()
        assert item["owned"] == 0
        _assert_ownership_partition(db)

    def test_google_key_reaches_store_metadata_lookup(self, admin_client, monkeypatch):
        monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", "store-google-key")
        lookup = AsyncMock(return_value=(None, None, {}, False))
        with patch("app.routers.items_common._lookup_metadata", new=lookup):
            admin_client.post("/api/store/queue", json={"isbns": ["9789000000111"]})

        assert lookup.await_args.kwargs["google_api_key"] == "store-google-key"

    def test_bare_add_when_lookup_fails(self, admin_client, db):
        with patch("app.routers.items_common._lookup_metadata",
                   new=AsyncMock(side_effect=Exception("network down"))):
            resp = admin_client.post("/api/store/queue", json={"isbns": ["9780553283686"]})
        results = resp.json()["results"]
        assert results[0]["status"] == "added_bare"

        item = db.execute("SELECT * FROM items WHERE isbn = '9780553283686'").fetchone()
        assert item["owned"] == 0
        assert item["source"] == "store_queue"
        assert "9780553283686" in item["title"]

    def test_bare_add_when_nothing_found(self, admin_client, db):
        with patch("app.routers.items_common._lookup_metadata",
                   new=AsyncMock(return_value=(None, None, {}, False))):
            resp = admin_client.post("/api/store/queue", json={"isbns": ["9789000000111"]})
        assert resp.json()["results"][0]["status"] == "added_bare"

    def test_duplicate_reported(self, admin_client, db):
        _insert_item(db, title="Already Here", isbn="9780441013593")
        db.execute("COMMIT")
        resp = admin_client.post("/api/store/queue", json={"isbns": ["9780441013593"]})
        result = resp.json()["results"][0]
        assert result["status"] == "duplicate"
        assert result["title"] == "Already Here"
        assert result["owned"] is True

    def test_wishlisted_duplicate_still_reported_as_duplicate(self, admin_client, db):
        """An already-wishlisted row is a no-op, same as an owned one."""
        item_id = _insert_item(db, title="Already Wanted", isbn="9780062319005",
                                owned=0, wishlisted=True)
        db.execute("COMMIT")

        lookup = AsyncMock(side_effect=AssertionError("must not look up an existing row"))
        with patch("app.routers.items_common._lookup_metadata", new=lookup):
            resp = admin_client.post("/api/store/queue", json={"isbns": ["9780062319005"]})
        lookup.assert_not_awaited()

        result = resp.json()["results"][0]
        assert result["status"] == "duplicate"
        assert result["title"] == "Already Wanted"
        assert result["owned"] is False

        row = db.execute("SELECT owned FROM items WHERE id = ?", (item_id,)).fetchone()
        assert row["owned"] == 0
        assert db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"] == 1
        _assert_ownership_partition(db)

    def test_flushing_a_neither_isbn_wishlists_it(self, admin_client, db):
        """A neither row scanned in a shop means "I want this" — the flush
        adds membership rather than treating it as a no-op duplicate (§6)."""
        item_id = _insert_item(db, title="Neither Book", isbn="9780340000007", owned=0)
        db.execute("COMMIT")

        lookup = AsyncMock(side_effect=AssertionError("must not look up an existing row"))
        with patch("app.routers.items_common._lookup_metadata", new=lookup):
            resp = admin_client.post("/api/store/queue", json={"isbns": ["9780340000007"]})
        lookup.assert_not_awaited()

        result = resp.json()["results"][0]
        assert result["status"] == "wishlisted"
        assert result["title"] == "Neither Book"
        assert result["item_id"] == item_id

        row = db.execute("SELECT owned FROM items WHERE id = ?", (item_id,)).fetchone()
        assert row["owned"] == 0
        assert db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"] == 1

        from app.services.lists import WISHLISTED_SQL
        member = db.execute(
            f"SELECT 1 FROM items i WHERE i.id = ? AND {WISHLISTED_SQL}", (item_id,)
        ).fetchone()
        assert member is not None

        scan = db.execute(
            "SELECT result, item_id, mode FROM scan_log WHERE isbn = ?", ("9780340000007",)
        ).fetchone()
        assert scan["result"] == "wishlisted"
        assert scan["item_id"] == item_id
        assert scan["mode"] == "wishlist"

        _assert_ownership_partition(db)

    def test_flush_guard_reads_under_the_write_lock(self, admin_client, db, monkeypatch):
        """G18: the existing-row guard and the wishlist write it may trigger
        share the write lock — see `_install_lock_probe` in tests/test_intake.py."""
        from app.routers import store as store_router

        _insert_item(db, title="Neither Book", isbn="9780340000007", owned=0)
        db.execute("COMMIT")

        probe_results = []

        def predicate(sql):
            return "i.media_type = 'book'" in sql

        _install_lock_probe(monkeypatch, store_router, predicate, probe_results)

        resp = admin_client.post("/api/store/queue", json={"isbns": ["9780340000007"]})

        assert resp.status_code == 200
        assert probe_results, "the guard query never ran — the probe did not fire"
        assert probe_results[-1].startswith("locked"), (
            f"a rival writer could take the write lock while the flush's existing-row "
            f"guard was being read (got {probe_results[-1]!r}) — the route is missing "
            "its BEGIN IMMEDIATE, or takes it after the guard SELECT (G18)"
        )

    def test_isbn10_input_normalized(self, admin_client, db):
        with patch("app.routers.items_common._lookup_metadata",
                   new=AsyncMock(return_value=(None, None, {}, False))):
            resp = admin_client.post("/api/store/queue", json={"isbns": ["0441013597"]})
        assert resp.json()["results"][0]["isbn"] == "9780441013593"
        assert resp.json()["results"][0]["code"] == "0441013597"

    @pytest.mark.parametrize("code", ["978-0-441-01359-3", "  9780441013593 "])
    def test_code_is_echoed_byte_for_byte(self, admin_client, db, code):
        with patch("app.routers.items_common._lookup_metadata",
                   new=AsyncMock(return_value=(None, None, {}, False))):
            resp = admin_client.post("/api/store/queue", json={"isbns": [code]})
        result = resp.json()["results"][0]
        assert result["code"] == code
        assert result["isbn"] == "9780441013593"

    def test_invalid_isbn(self, admin_client):
        resp = admin_client.post("/api/store/queue", json={"isbns": ["not-an-isbn"]})
        assert resp.json()["results"][0]["status"] == "unreadable"

    def test_bad_check_digit_is_kept_as_an_unreadable_row(self, admin_client, db):
        """A well-formed but checksum-invalid ISBN-13 never reaches `items.isbn`
        (#54) — but the scan itself survives. The client drops any flushed code
        from its queue, so refusing without writing loses the scan outright
        (test-drive Observation 1)."""
        resp = admin_client.post("/api/store/queue", json={"isbns": ["9780441172710"]})
        result = resp.json()["results"][0]
        assert result["status"] == "unreadable"

        row = db.execute(
            "SELECT title, isbn, owned, source FROM items WHERE id = ?",
            (result["item_id"],),
        ).fetchone()
        assert row["title"] == "Unreadable barcode — 9780441172710"
        assert row["isbn"] is None
        assert row["owned"] == 0
        assert row["source"] == "store_queue"

    def test_unreadable_code_is_bounded_before_it_becomes_a_title(self, admin_client, db):
        resp = admin_client.post("/api/store/queue", json={"isbns": ["9" * 500]})
        result = resp.json()["results"][0]
        assert result["status"] == "unreadable"
        title = db.execute(
            "SELECT title FROM items WHERE id = ?", (result["item_id"],)
        ).fetchone()["title"]
        assert title == "Unreadable barcode — " + "9" * 32

    def test_bare_add_stores_canonical_pair_for_isbn10_input(self, admin_client, db):
        """A valid but unrecognized ISBN-10 falls to the bare-add path; the
        funnel derives both halves of the pair from the ISBN-13 alone."""
        with patch("app.routers.items_common._lookup_metadata",
                   new=AsyncMock(return_value=(None, None, {}, False))):
            resp = admin_client.post("/api/store/queue", json={"isbns": ["054792822X"]})
        assert resp.json()["results"][0]["status"] == "added_bare"

        item = db.execute(
            "SELECT isbn, isbn10 FROM items WHERE isbn = '9780547928227'"
        ).fetchone()
        assert item is not None
        assert item["isbn"] == "9780547928227"
        assert item["isbn10"] == "054792822X"

    def test_batch_deduped_and_capped(self, admin_client):
        isbns = ["junk"] * 10 + [f"junk{i}" for i in range(60)]
        resp = admin_client.post("/api/store/queue", json={"isbns": isbns})
        results = resp.json()["results"]
        assert len(results) <= 50  # deduped ("junk" once) and capped

    def test_bad_body_rejected(self, admin_client):
        assert admin_client.post("/api/store/queue", json={"isbns": "nope"}).status_code == 400
        assert admin_client.post("/api/store/queue", json={"isbns": [123]}).status_code == 400

    def test_viewer_cannot_queue(self, client, viewer_user):
        from app.auth import create_token
        token = create_token(viewer_user["id"], viewer_user["username"], viewer_user["role"],
                             viewer_user["display_name"])
        client.cookies.set("access_token", token)
        resp = client.post("/api/store/queue", json={"isbns": ["9780441013593"]})
        assert resp.status_code == 403


class TestStoreModeRestores:
    """Sites 12-14 of the plan's call-site table.

    G73 is the constraint that shapes this: the client indexes what the
    server tells it, so a restored row must report its real `owned`. The
    server-side contract (every status carries `code` and a bool `owned`)
    is pinned in `TestStoreQueueContract`, which also reads the status
    literals from `store.py` so a new status cannot go untested.
    """

    ISBN = "9780441013593"

    def test_the_unreadable_path_cannot_restore(self, admin_client, db):
        """Site 12 — the insert carries no identifier at all, so the funnel's
        lookup never runs. Pinned so nobody writes a restore pin here that
        could never go red."""
        from app.services import item_write

        original = item_write.insert_item(
            db, title="Unreadable barcode — xyz", media_type="book",
            owned=0, wishlisted=True, source="store_queue")
        item_write.trash_item(db, original)
        db.commit()

        resp = admin_client.post("/api/store/queue", json={"isbns": ["xyz"]})

        result = resp.json()["results"][0]
        assert result["status"] == "unreadable"
        assert result["item_id"] != original

    def test_a_restored_entry_carries_the_rows_real_ownership(
        self, admin_client, db
    ):
        """Site 13. The queue is wishlist mode, but a restored row can be
        owned — and store.js indexes the `owned` it is told (G73), so a
        wrong value makes the next offline scan answer wrongly."""
        from app.services import item_write

        item_id = item_write.insert_item(
            db, title="My Dune", isbn=self.ISBN, media_type="book", owned=1)
        item_write.trash_item(db, item_id)
        db.commit()

        with patch("app.routers.items_common._lookup_metadata",
                   new=AsyncMock(return_value=(
                       {"title": "Dune (provider)", "authors": "FH"},
                       "openlibrary", {}, False))), \
             patch("app.routers.store.covers.download_cover",
                   new=AsyncMock(return_value=None)):
            resp = admin_client.post("/api/store/queue",
                                     json={"isbns": [self.ISBN]})

        result = resp.json()["results"][0]
        assert result["status"] == "restored"
        assert result["item_id"] == item_id
        assert result["title"] == "My Dune"
        assert result["owned"] is True

    def test_the_bare_fallback_reports_its_restore(self, admin_client, db):
        """Site 14 — metadata lookup down, so the bare insert is what meets
        the trashed row. Reported as `added_bare`, the client would index a
        wishlisted book over a restored one."""
        from app.services import item_write

        item_id = item_write.insert_item(
            db, title="My Dune", isbn=self.ISBN, media_type="book",
            owned=0, wishlisted=True)
        item_write.trash_item(db, item_id)
        db.commit()

        with patch("app.routers.items_common._lookup_metadata",
                   new=AsyncMock(side_effect=Exception("down"))):
            resp = admin_client.post("/api/store/queue",
                                     json={"isbns": [self.ISBN]})

        result = resp.json()["results"][0]
        assert result["status"] == "restored"
        assert result["item_id"] == item_id
        assert result["title"] == "My Dune"
        assert result["owned"] is False


class TestStoreQueueContract:
    """The server half of the Store flush contract (G73): every result, on
    every branch, echoes the string sent as `code` and answers `owned` as a
    real bool. The client indexes what it is told, so these two fields are
    what it reads back."""

    ISBN = "9780441013593"
    OTHER = "9780553283686"

    def _meta(self):
        return {"title": "Found Book", "authors": "An Author"}

    def _post(self, client, code, lookup):
        with patch("app.routers.items_common._lookup_metadata", new=lookup), \
             patch("app.routers.store.covers.download_cover",
                   new=AsyncMock(return_value=None)):
            resp = client.post("/api/store/queue", json={"isbns": [code]})
        assert resp.status_code == 200
        return resp.json()["results"][0]

    def _found(self):
        return AsyncMock(return_value=(self._meta(), "openlibrary", {}, False))

    def _missing(self):
        return AsyncMock(return_value=(None, None, {}, False))

    def _trashed(self, db, owned):
        from app.services import item_write

        item_id = item_write.insert_item(
            db, title="Old Row", isbn=self.ISBN, media_type="book",
            owned=1 if owned else 0, wishlisted=not owned)
        item_write.trash_item(db, item_id)
        db.commit()

    CASES = [
        "unreadable", "existing_neither", "existing_owned",
        "existing_wishlisted", "fresh", "fresh_restored", "bare",
        "bare_restored",
    ]
    EXPECTED = {
        "unreadable": "unreadable",
        "existing_neither": "wishlisted",
        "existing_owned": "duplicate",
        "existing_wishlisted": "duplicate",
        "fresh": "wishlisted",
        "fresh_restored": "restored",
        "bare": "added_bare",
        "bare_restored": "restored",
    }

    @pytest.mark.parametrize("case", CASES)
    def test_every_branch_echoes_code_and_a_bool_owned(self, admin_client, db, case):
        code = self.ISBN
        lookup = self._found()
        if case == "unreadable":
            code = "xyz"
        elif case == "existing_neither":
            _insert_item(db, title="Neither", isbn=self.ISBN, owned=0)
            db.execute("COMMIT")
        elif case == "existing_owned":
            _insert_item(db, title="Mine", isbn=self.ISBN, owned=1)
            db.execute("COMMIT")
        elif case == "existing_wishlisted":
            _insert_item(db, title="Wanted", isbn=self.ISBN, owned=0, wishlisted=True)
            db.execute("COMMIT")
        elif case == "fresh_restored":
            self._trashed(db, owned=True)
        elif case == "bare":
            lookup = self._missing()
        elif case == "bare_restored":
            self._trashed(db, owned=False)
            lookup = self._missing()

        result = self._post(admin_client, code, lookup)

        assert result["status"] == self.EXPECTED[case]
        assert result["code"] == code
        assert isinstance(result["owned"], bool)

    def test_owned_matches_the_row_on_each_branch(self, admin_client, db):
        _insert_item(db, title="Mine", isbn=self.ISBN, owned=1)
        db.execute("COMMIT")
        assert self._post(admin_client, self.ISBN, self._found())["owned"] is True
        assert self._post(admin_client, "xyz", self._found())["owned"] is False

    def test_the_cases_cover_every_status_store_py_can_return(self):
        """Anti-drift: statuses are read from the source, so a status added
        to the route without a case above goes red here."""
        src = (Path(__file__).resolve().parents[1]
               / "app" / "routers" / "store.py").read_text()
        fresh = set(re.findall(r'restored_status\(\w+, "([a-z_]+)"\)', src))
        assert "wishlisted" in fresh, "regex no longer sees the fresh-save status"
        statuses = set(re.findall(r'status = "([a-z_]+)"', src)) | fresh
        statuses |= set(re.findall(r'_result\(\s*\w+,\s*\w+,\s*"([a-z_]+)"', src))
        assert {"wishlisted", "duplicate", "unreadable", "added_bare",
                "restored"} <= statuses
        assert statuses <= set(self.EXPECTED.values()), (
            f"untested statuses: {sorted(statuses - set(self.EXPECTED.values()))}")


class TestStoreQueueProducts:
    """The page queues no product barcode, but one from an older release does
    (G239). An item that holds the code answers for it."""

    UPC = "0085391163725"

    def _post(self, client, code):
        resp = client.post("/api/store/queue", json={"isbns": [code]})
        assert resp.status_code == 200
        return resp.json()["results"][0]

    def _count(self, db):
        return db.execute("SELECT COUNT(*) FROM items").fetchone()[0]

    @pytest.mark.parametrize("scanned", ["085391163725", "0085391163725"])
    def test_an_owned_disc_answers_and_writes_nothing(self, admin_client, db, scanned):
        item_id = _insert_item(db, title="Heat", isbn=None, media_type="dvd", upc=self.UPC)
        db.execute("COMMIT")
        assert self._post(admin_client, scanned) == {
            "isbn": self.UPC, "code": scanned, "status": "duplicate", "owned": True,
            "title": "Heat", "item_id": item_id}
        assert self._count(db) == 1

    def test_the_owned_item_wins_over_a_wished_one(self, admin_client, db):
        _insert_item(db, title="Wished", isbn=None, media_type="cd", upc=self.UPC,
                     owned=0, wishlisted=True)
        _insert_item(db, title="Mine", isbn=None, media_type="dvd", upc=self.UPC)
        db.execute("COMMIT")
        assert self._post(admin_client, self.UPC)["title"] == "Mine"

    def test_a_neither_disc_gains_the_wish(self, admin_client, db):
        item_id = _insert_item(db, title="Heat", isbn=None, media_type="dvd", upc=self.UPC, owned=0)
        db.execute("COMMIT")
        result = self._post(admin_client, self.UPC)
        assert (result["status"], result["owned"], result["item_id"]) == ("wishlisted", False, item_id)
        assert self._count(db) == 1
        from app.services import lists
        assert db.execute(f"SELECT {lists.WISHLISTED_SQL} FROM items i").fetchone()[0]
        log = db.execute("SELECT media_type, result FROM scan_log ORDER BY id DESC LIMIT 1").fetchone()
        assert tuple(log) == ("dvd", "wishlisted")

    def test_the_guard_reads_under_the_write_lock(self, admin_client, db, monkeypatch):
        from app.routers import store as store_router

        _insert_item(db, title="Heat", isbn=None, media_type="dvd", upc=self.UPC, owned=0)
        db.execute("COMMIT")
        probed = []
        _install_lock_probe(monkeypatch, store_router, lambda sql: "i.upc IN" in sql, probed)
        self._post(admin_client, self.UPC)
        assert probed and probed[-1].startswith("locked"), probed

    @pytest.mark.parametrize("fields", [
        {"visibility": "private"}, {"deleted_at": "2026-01-01 00:00:00"}])
    def test_a_disc_the_reader_may_not_see_is_not_named(self, admin_client, db, fields):
        from app import household
        from app.routers import store as store_router

        _insert_item(db, title="Hidden Disc", isbn=None, media_type="dvd", upc=self.UPC, **fields)
        db.execute("COMMIT")
        with household.public_scope():
            assert store_router._existing_product_result(self.UPC) is None

    @pytest.mark.parametrize("code", [
        UPC, "085391163725", "0-85391-16372-5", "4005556208167", "40123455",
        "9771234567003", "977123456700312", "977123456700312345"])
    def test_an_unknown_one_is_named_and_filed_nowhere(self, admin_client, db, code):
        """It is no result: an older page reads each result as a wish."""
        resp = admin_client.post("/api/store/queue", json={"isbns": [code, "xyz"]})
        assert resp.json()["unknown"] == [code]
        assert [r["code"] for r in resp.json()["results"]] == ["xyz"]
        assert [r[0] for r in db.execute("SELECT title FROM items")] == ["Unreadable barcode — xyz"]
        assert db.execute("SELECT COUNT(*) FROM scan_log").fetchone()[0] == 1

    def test_one_in_trash_is_said_to_be_there(self, admin_client, db):
        """It stays in `unknown`, which takes it off the queue, and is not restored."""
        _insert_item(db, title="Heat", isbn=None, media_type="dvd", upc=self.UPC,
                     deleted_at="2026-01-01 00:00:00")
        db.execute("COMMIT")
        resp = admin_client.post("/api/store/queue", json={"isbns": [self.UPC, "4005556208166"]}).json()
        assert (resp["unknown"], resp["trashed"]) == ([self.UPC, "4005556208166"], [self.UPC])
        assert db.execute("SELECT deleted_at FROM items").fetchone()[0]


class TestStoreQueueLibrary:
    """D16: a batch names the library it was scanned in; another one is a 409
    that writes nothing."""

    def _post(self, client, body):
        mock = AsyncMock(return_value=(None, None, {}, False))
        with patch("app.routers.items_common._lookup_metadata", new=mock):
            resp = client.post("/api/store/queue", json=body)
        return resp, mock

    def test_active_library_id_is_processed(self, admin_client, db):
        resp, _ = self._post(admin_client, {"isbns": ["9780441013593"], "household_id": 1})
        assert resp.status_code == 200
        assert resp.json()["results"][0]["status"] == "added_bare"

    def test_absent_id_is_the_active_library(self, admin_client, db):
        resp, _ = self._post(admin_client, {"isbns": ["9780441013593"]})
        assert resp.status_code == 200

    def test_other_library_is_409_and_writes_nothing(self, admin_client, db):
        before = db.execute("SELECT COUNT(*) FROM scan_log").fetchone()[0]
        resp, lookup = self._post(admin_client, {"isbns": ["9780441013593", "bad"], "household_id": 2})
        assert resp.status_code == 409
        assert resp.json() == {"error": "library_mismatch"}
        lookup.assert_not_called()
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM scan_log").fetchone()[0] == before

    @pytest.mark.parametrize("hid", [True, 1.0, "1"])
    def test_non_integer_id_is_not_library_1(self, admin_client, db, hid):
        """`true == 1` in Python: a boolean must not pass as library 1."""
        resp, lookup = self._post(admin_client, {"isbns": ["9780441013593"], "household_id": hid})
        assert resp.status_code == 409
        assert resp.json() == {"error": "library_mismatch"}
        lookup.assert_not_called()
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0

    def test_data_names_library_and_user(self, admin_client, admin_user):
        data = admin_client.get("/api/store/data").json()
        assert data["household_id"] == 1
        assert data["user_id"] == admin_user["id"]

    def test_page_carries_library_and_user(self, admin_client, admin_user):
        html = admin_client.get("/store").text
        assert 'data-household-id="1"' in html
        assert f'data-user-id="{admin_user["id"]}"' in html


class TestStoreQueueLostRace:
    """Design decision 4: a save that loses the insert race to another flush
    (a second device, or a retry after a dropped connection) answers as the
    existing row, not a 500. The rival inserts on its own connection while
    this flush is out at the metadata lookup — after the existing-row guard
    has already missed. G115: the route catches broadly, so these assert on
    the response body and the row count, never on a stub being called."""

    ISBN = "9780765326355"

    def _rival(self, owned, wishlisted):
        from app.database import get_db
        from app.services.item_write import insert_item

        def side_effect(*args, **kwargs):
            with get_db() as rival_db:
                insert_item(rival_db, title="Rival", isbn=self.ISBN,
                            media_type="book", owned=owned,
                            wishlisted=wishlisted)
            return metadata_holder[0]

        metadata_holder = [None]
        return side_effect, metadata_holder

    def _flush(self, client, side_effect):
        with patch("app.routers.items_common._lookup_metadata",
                   new=AsyncMock(side_effect=side_effect)), \
             patch("app.routers.store.covers.download_cover",
                   new=AsyncMock(return_value=None)):
            return client.post("/api/store/queue", json={"isbns": [self.ISBN]})

    def _rows(self, db):
        return db.execute(
            "SELECT COUNT(*) FROM items WHERE isbn = ?", (self.ISBN,)
        ).fetchone()[0]

    def test_lookup_path_save_collision_answers_as_the_existing_row(
            self, admin_client, db):
        side_effect, holder = self._rival(owned=1, wishlisted=False)
        holder[0] = ({"title": "Found Book", "authors": "An Author"},
                     "openlibrary", {}, False)
        # The bare fallback has its own IntegrityError recovery, so a
        # collision that fell through to it would still answer correctly and
        # hide a missing lookup-path handler. Make any fall-through red.
        # `_save_item` writes through items_common's own binding, so the
        # rival collision still happens.
        with patch("app.routers.store.insert_item",
                   side_effect=AssertionError(
                       "lookup collision must not reach the bare fallback")):
            resp = self._flush(admin_client, side_effect)
        assert resp.status_code == 200
        [result] = resp.json()["results"]
        assert result["status"] == "duplicate"
        assert result["owned"] is True
        assert result["code"] == self.ISBN
        assert self._rows(db) == 1

    def test_bare_path_insert_collision_answers_as_the_existing_row(
            self, admin_client, db):
        side_effect, holder = self._rival(owned=1, wishlisted=False)
        holder[0] = (None, None, {}, False)
        resp = self._flush(admin_client, side_effect)
        assert resp.status_code == 200
        [result] = resp.json()["results"]
        assert result["status"] == "duplicate"
        assert result["owned"] is True
        assert result["code"] == self.ISBN
        assert self._rows(db) == 1

    def test_rival_neither_row_gains_wishlist_membership(self, admin_client, db):
        """G100: the lost-race answer is the existing-row guard's own block,
        so a rival row that is neither owned nor wishlisted is promoted
        exactly as the early guard would promote it."""
        side_effect, holder = self._rival(owned=0, wishlisted=False)
        holder[0] = (None, None, {}, False)
        resp = self._flush(admin_client, side_effect)
        assert resp.status_code == 200
        [result] = resp.json()["results"]
        assert result["status"] == "wishlisted"
        assert result["owned"] is False
        assert self._rows(db) == 1
        from app.services import lists
        row = db.execute(
            f"SELECT {lists.WISHLISTED_SQL} AS w FROM items_live i WHERE i.isbn = ?",
            (self.ISBN,),
        ).fetchone()
        assert row["w"]


@pytest.mark.parametrize("role, may_add", [("admin", True), ("editor", True), ("viewer", False)])
def test_the_page_says_who_may_add(request, role, may_add):
    """store.js queues nothing for a viewer: `/api/store/queue` would refuse it."""
    html = request.getfixturevalue(f"{role}_client").get("/store").text
    assert f'data-may-add="{int(may_add)}"' in html
    assert ("added to your wishlist automatically" in html) == may_add
