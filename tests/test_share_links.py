"""Tests for public share links (routers/share.py) — the one unauthenticated page."""
from tests.conftest import _insert_borrower, _insert_item, _insert_location


def _create_link(admin_client, scope="wishlist", label="Test Link"):
    resp = admin_client.post("/api/share", data={"scope": scope, "label": label},
                             follow_redirects=False)
    assert resp.status_code == 303
    from app.database import get_db
    with get_db() as db:
        return dict(db.execute(
            "SELECT * FROM share_links ORDER BY id DESC LIMIT 1").fetchone())


class TestShareLinkLifecycle:
    def test_create_and_view(self, admin_client, client, db):
        _insert_item(db, title="Wish Book", isbn="9789040000119", owned=0, wishlisted=True)
        db.execute("COMMIT")
        link = _create_link(admin_client)
        assert len(link["token"]) >= 20  # token_urlsafe(16)

        # Fresh client without auth cookies — public access must work
        client.cookies.clear()
        resp = client.get(f"/share/{link['token']}")
        assert resp.status_code == 200
        assert "Wish Book" in resp.text
        assert "Test Link" in resp.text

    def test_invalid_token_404(self, client, admin_user):
        client.cookies.clear()
        assert client.get("/share/not-a-real-token").status_code == 404

    def test_revoked_link_404(self, admin_client, client, db):
        link = _create_link(admin_client)
        resp = admin_client.post(f"/api/share/{link['id']}/delete", follow_redirects=False)
        assert resp.status_code == 303
        client.cookies.clear()
        assert client.get(f"/share/{link['token']}").status_code == 404

    def test_revoke_missing_link_404(self, admin_client):
        resp = admin_client.post("/api/share/999999/delete", follow_redirects=False)
        assert resp.status_code == 404
        assert resp.json() == {"ok": False, "message": "Share link not found"}

    def test_viewer_cannot_create_or_revoke(self, client, viewer_user):
        from app.auth import create_token
        token = create_token(viewer_user["id"], viewer_user["username"], viewer_user["role"],
                             viewer_user["display_name"])
        client.cookies.set("access_token", token)
        assert client.post("/api/share", data={"scope": "wishlist"}).status_code == 403
        assert client.post("/api/share/1/delete").status_code == 403

    def test_noindex_header(self, admin_client, client):
        link = _create_link(admin_client)
        client.cookies.clear()
        resp = client.get(f"/share/{link['token']}")
        assert resp.headers.get("x-robots-tag") == "noindex"
        assert client.get("/share/bad").headers.get("x-robots-tag") == "noindex"

    def test_invalid_scope_rejected_without_creating_link(self, admin_client, db):
        before = db.execute("SELECT COUNT(*) FROM share_links").fetchone()[0]
        resp = admin_client.post(
            "/api/share",
            data={"scope": "everything", "label": "Forged"},
            follow_redirects=False,
        )
        after = db.execute("SELECT COUNT(*) FROM share_links").fetchone()[0]

        assert resp.status_code == 400
        assert resp.json() == {"ok": False, "message": "Invalid share scope"}
        assert after == before


class TestShareScoping:
    def test_wishlist_scope_excludes_owned(self, admin_client, client, db):
        _insert_item(db, title="Owned Thing", isbn="9789040000287", owned=1)
        _insert_item(db, title="Wished Thing", isbn="9789040000355", owned=0, wishlisted=True)
        db.execute("COMMIT")
        link = _create_link(admin_client, scope="wishlist")
        client.cookies.clear()
        html = client.get(f"/share/{link['token']}").text
        assert "Wished Thing" in html
        assert "Owned Thing" not in html

    def test_collection_scope_excludes_wishlist(self, admin_client, client, db):
        _insert_item(db, title="Owned Thing", isbn="9789040000287", owned=1)
        _insert_item(db, title="Wished Thing", isbn="9789040000355", owned=0, wishlisted=True)
        db.execute("COMMIT")
        link = _create_link(admin_client, scope="collection")
        client.cookies.clear()
        html = client.get(f"/share/{link['token']}").text
        assert "Owned Thing" in html
        assert "Wished Thing" not in html


class TestShareDataExposure:
    def test_sensitive_fields_never_rendered(self, admin_client, client, db):
        """The share page must not leak location, borrower, value, notes, or ISBN."""
        loc_id = _insert_location(db, name="SecretRoom")
        item_id = _insert_item(
            db, title="Exposed Book", isbn="9789040000423", owned=1,
            location_id=loc_id, notes="private-note-text", estimated_value=99.99,
        )
        borrower_id = _insert_borrower(db, name="SecretBorrower")
        db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)",
                   (item_id, borrower_id))
        db.execute("COMMIT")

        link = _create_link(admin_client, scope="collection")
        client.cookies.clear()
        html = client.get(f"/share/{link['token']}").text

        assert "Exposed Book" in html
        for leaked in ("SecretRoom", "SecretBorrower", "private-note-text",
                       "99.99", "9789040000423"):
            assert leaked not in html, f"share page leaked: {leaked}"

    def test_settings_page_lists_links(self, admin_client):
        _create_link(admin_client, label="Gift Ideas")
        html = admin_client.get("/settings").text
        assert "Gift Ideas" in html
        assert "Revoke" in html


class TestShareRateLimitPredicate:
    def test_share_paths_are_rate_limited(self, admin_client, client, monkeypatch, db):
        """Token guessing on /share/ must hit the rate limiter."""
        monkeypatch.delenv("SHELF_DISABLE_RATE_LIMIT", raising=False)
        client.cookies.clear()
        statuses = {client.get(f"/share/guess-{i}").status_code for i in range(70)}
        assert 429 in statuses


# --- Paging (#209) -----------------------------------------------------------
import re  # noqa: E402

import pytest  # noqa: E402

from app.routers import share  # noqa: E402

_TITLE = re.compile(r'<p class="text-sm font-medium mt-2 leading-snug">([^<]*)</p>')
_AUTHORS = re.compile(r'<p class="text-xs text-shelf-muted truncate">([^<·]*)')


def _href(html, testid):
    """The first rendered href carrying `data-testid=testid` (the pager renders twice)."""
    m = re.search(rf'<a href="([^"]*)" data-testid="{testid}"', html)
    return m.group(1).replace("&amp;", "&") if m else None


def _titles(html):
    return _TITLE.findall(html)


def _seed(db, scope, titles, start=0, **extra):
    """Seed in-scope rows for `scope`, one distinct ISBN-free row per title.

    `start` offsets the generated UPCs, for a second call in one test.
    """
    in_scope = {"owned": 1} if scope == "collection" else {"owned": 0, "wishlisted": True}
    for n, title in enumerate(titles, start):
        _insert_item(db, title=title, isbn=None, upc=f"20900000{n:04d}", **in_scope, **extra)


def _walk(client, token):
    """Follow Next from page 1 by the rendered link; return every page's HTML."""
    url, pages = f"/share/{token}", []
    while url:
        resp = client.get(url)
        assert resp.status_code == 200, url
        pages.append(resp.text)
        url = _href(resp.text, "share-pager-next")
    return pages


@pytest.fixture
def small_pages(monkeypatch):
    monkeypatch.setattr(share, "SHARE_PAGE_SIZE", 3)
    return 3


@pytest.mark.parametrize("scope", ["collection", "wishlist"])
class TestSharePaging:
    def test_next_links_reach_every_item_once(self, admin_client, client, db, small_pages, scope):
        titles = [f"Paged {c}" for c in "ABCDEFG"]
        _seed(db, scope, titles)
        db.execute("COMMIT")
        token = _create_link(admin_client, scope=scope)["token"]
        client.cookies.clear()

        pages = _walk(client, token)
        assert len(pages) == 3
        seen = [t for html in pages for t in _titles(html)]
        assert sorted(seen) == titles  # every item, exactly once
        assert _href(pages[0], "share-pager-prev") is None

        # Walk back by Previous from the last page to a parameterless page 1.
        url = _href(pages[-1], "share-pager-prev")
        while True:
            html = client.get(url).text
            prev = _href(html, "share-pager-prev")
            if prev is None:
                break
            url = prev
        assert url == f"/share/{token}"
        assert _titles(html) == _titles(pages[0])

    def test_pager_only_when_more_than_one_page(self, admin_client, client, db, small_pages, scope):
        _seed(db, scope, ["One", "Two", "Three"])
        db.execute("COMMIT")
        token = _create_link(admin_client, scope=scope)["token"]
        client.cookies.clear()
        assert 'data-testid="share-pager"' not in client.get(f"/share/{token}").text

        _seed(db, scope, ["Four"], start=3)
        db.execute("COMMIT")
        html = client.get(f"/share/{token}").text
        assert 'data-testid="share-pager"' in html
        assert re.search(r'data-testid="share-pager-status"[^>]*>Page 1 of 2<', html)

    def test_header_reports_total_in_scope_on_every_page(self, admin_client, client, db, small_pages, scope):
        _seed(db, scope, [f"Count {c}" for c in "ABCDEFG"])
        other = "wishlist" if scope == "collection" else "collection"
        in_other = {"owned": 1} if other == "collection" else {"owned": 0, "wishlisted": True}
        _insert_item(db, title="Out Of Scope", isbn="9789040000119", **in_other)
        db.execute("COMMIT")
        token = _create_link(admin_client, scope=scope)["token"]
        client.cookies.clear()
        header = ("7 items in this collection" if scope == "collection"
                  else "7 books on this wishlist")
        for html in _walk(client, token):
            assert header in html
            assert "Out Of Scope" not in html

    def test_title_ties_across_a_seam_each_appear_once(self, admin_client, client, db, small_pages, scope):
        in_scope = {"owned": 1} if scope == "collection" else {"owned": 0, "wishlisted": True}
        for n in range(4):
            _insert_item(db, title="Same Title", isbn=None, upc=f"20911111{n:04d}",
                         authors=f"marker-{n}", **in_scope)
        db.execute("COMMIT")
        token = _create_link(admin_client, scope=scope)["token"]
        client.cookies.clear()
        authors = [a.strip() for html in _walk(client, token) for a in _AUTHORS.findall(html)]
        assert sorted(authors) == [f"marker-{n}" for n in range(4)]


class TestSharePageParameter:
    @pytest.fixture
    def four(self, admin_client, client, db, small_pages):
        _seed(db, "collection", ["P A", "P B", "P C", "P D"])
        db.execute("COMMIT")
        token = _create_link(admin_client, scope="collection")["token"]
        client.cookies.clear()
        return token

    @pytest.mark.parametrize("raw", ["", "0", "-2", "abc", "1.5", "9" * 5000])
    def test_junk_means_page_one(self, client, four, raw):
        resp = client.get(f"/share/{four}", params={"page": raw})
        assert resp.status_code == 200
        assert _titles(resp.text) == ["P A", "P B", "P C"]
        assert ">Page 1 of 2<" in resp.text

    @pytest.mark.parametrize("raw", ["2", "3", "999999", "9" * 50])
    def test_past_the_end_means_last_page(self, client, four, raw):
        resp = client.get(f"/share/{four}", params={"page": raw})
        assert resp.status_code == 200
        assert _titles(resp.text) == ["P D"]
        assert ">Page 2 of 2<" in resp.text


class TestShareNotFoundIdentity:
    def test_unknown_token_and_disabled_sharing_answer_identically(self, admin_client, client):
        token = _create_link(admin_client)["token"]
        client.cookies.clear()

        def snap(url):
            r = client.get(url)
            return r.status_code, r.content, r.headers.get("x-robots-tag")

        baseline = snap("/share/nope")
        assert baseline[0] == 404
        assert snap("/share/nope?page=2") == baseline
        assert snap("/share/nope?page=abc") == baseline

        from tests.test_features_gate import off
        off("share")
        assert snap(f"/share/{token}") == baseline
        assert snap(f"/share/{token}?page=2") == baseline


class TestSharePagingExposure:
    def test_page_two_leaks_nothing_and_stays_noindex(self, admin_client, client, db, small_pages):
        _seed(db, "collection", ["Aaa One", "Aaa Two", "Aaa Three"])
        loc_id = _insert_location(db, name="SecretRoom")
        item_id = _insert_item(
            db, title="Zzz Exposed", isbn="9789040000423", owned=1,
            location_id=loc_id, notes="private-note-text", estimated_value=99.99,
        )
        borrower_id = _insert_borrower(db, name="SecretBorrower")
        db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)",
                   (item_id, borrower_id))
        db.execute("COMMIT")
        token = _create_link(admin_client, scope="collection")["token"]
        client.cookies.clear()

        first = client.get(f"/share/{token}")
        assert first.headers.get("x-robots-tag") == "noindex"
        second = client.get(_href(first.text, "share-pager-next"))
        assert second.headers.get("x-robots-tag") == "noindex"
        assert "Zzz Exposed" in second.text
        for leaked in ("SecretRoom", "SecretBorrower", "private-note-text",
                       "99.99", "9789040000423"):
            assert leaked not in second.text, f"share page 2 leaked: {leaked}"


def test_pager_links_carry_the_base_path(admin_client, client, db, small_pages, with_base_path):
    _seed(db, "collection", ["B A", "B B", "B C", "B D"])
    db.execute("COMMIT")
    token = _create_link(admin_client, scope="collection")["token"]
    client.cookies.clear()
    nxt = _href(client.get(f"/share/{token}").text, "share-pager-next")
    assert nxt == f"/ingress/test/share/{token}?page=2"
    prev = _href(client.get(f"/share/{token}?page=2").text, "share-pager-prev")
    assert prev == f"/ingress/test/share/{token}"
