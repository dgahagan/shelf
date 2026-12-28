"""Paced rows draw on their own bucket, and every limiter 429 carries its wait.

Buckets are seeded by writing timestamps into the live limiter's `_hits`
(G151), never by patching `time.time`, which also drives JWT expiry.
"""

import json
import time

import pytest

from app.services import api_tokens
from tests.test_login_rate_limit import _limiter

IP = "203.0.113.9"
RPM = 60
GENERAL = "/api/users"

# The method, the path, the row's name and the status of a request let through.
ROWS = [
    ("GET", "/api/audits/summary", "audit-summary", 200),
    ("GET", "/api/shelf-fill/summary", "shelf-fill-summary", 200),
    ("GET", "/api/covers/review/next", "cover-review-skip", 200),
    ("POST", "/api/page-check", "page-check", 204),
]
ROW_IDS = [row[2] for row in ROWS]


@pytest.fixture
def limiter(monkeypatch):
    """The live RateLimitMiddleware, limiting on, empty before and after."""
    monkeypatch.delenv("SHELF_DISABLE_RATE_LIMIT", raising=False)
    monkeypatch.setattr("app.main.get_client_ip", lambda request: IP)
    node = _limiter()
    node._hits.clear()
    yield node
    node._hits.clear()


def _fill(limiter, key, oldest_age=30.0, n=RPM):
    """Fill `key` with `n` hits, the oldest `oldest_age` seconds ago."""
    now = time.time()
    limiter._hits[key] = [now - oldest_age + i * 0.001 for i in range(n)]


def _htmx():
    return {"HX-Request": "true"}


# --- Paced rows -------------------------------------------------------------


@pytest.mark.parametrize("method,path,row,passed", ROWS, ids=ROW_IDS)
def test_a_row_allows_60_requests_then_refuses_and_leaves_the_ip_bucket_open(
        admin_client, limiter, method, path, row, passed):
    limiter._hits.clear()  # the fixture's own setup requests
    for i in range(RPM):
        assert admin_client.request(method, path).status_code == passed, i
    refused = admin_client.request(method, path)
    assert refused.status_code == 429
    assert "Retry-After" in refused.headers
    assert admin_client.get(GENERAL).status_code == 200
    assert len(limiter._hits[f"paced:{row}:{IP}"]) == RPM
    assert len(limiter._hits[IP]) == 1


def test_a_full_ip_bucket_leaves_every_row_open(admin_client, limiter):
    _fill(limiter, IP)
    for method, path, _, passed in ROWS:
        assert admin_client.request(method, path).status_code == passed, path
    assert admin_client.post("/api/scan", data={"isbn": "9780000000002"}).status_code == 429


@pytest.mark.parametrize("method,path,row,passed", ROWS, ids=ROW_IDS)
def test_filling_one_row_leaves_the_others_open(admin_client, limiter, method, path, row, passed):
    _fill(limiter, f"paced:{row}:{IP}")
    assert admin_client.request(method, path).status_code == 429
    for other_method, other, _, other_passed in ROWS:
        if other != path:
            assert admin_client.request(other_method, other).status_code == other_passed, other


def test_the_page_check_leaves_the_last_slot_to_the_save(admin_client, limiter, db):
    """A plain form asks first and then goes out: two requests, with room for one."""
    _fill(limiter, IP, n=RPM - 1)
    assert admin_client.post("/api/page-check").status_code == 204
    saved = admin_client.post("/api/borrowers", data={"name": "Last Slot"}, follow_redirects=False)
    assert saved.status_code == 303
    assert db.execute("SELECT COUNT(*) FROM borrowers WHERE name = 'Last Slot'").fetchone()[0] == 1
    # The save itself is charged as before.
    assert len(limiter._hits[IP]) == RPM
    assert admin_client.post("/api/borrowers", data={"name": "Too Many"}).status_code == 429


def test_artwork_thumbnails_draw_on_their_own_bucket(admin_client, limiter):
    """A release with many images must not spend the bucket its pick needs.

    The item does not exist, so a request the limiter lets through is a 404.
    """
    path = "/api/items/999999/cover-thumbnail"
    limiter._hits.clear()
    for i in range(RPM):
        assert admin_client.get(path).status_code == 404, i
    assert admin_client.get(path).status_code == 429
    assert IP not in limiter._hits
    assert admin_client.get(GENERAL).status_code == 200

    limiter._hits.clear()
    _fill(limiter, IP)
    assert admin_client.get(path).status_code == 404
    assert admin_client.get("/api/items/999999/cover-search").status_code == 429


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/audits/summary"),
    ("GET", "/api/audits/summary/"),
    ("POST", "/api/covers/review/next"),
    ("GET", "/api/page-check"),
])
def test_a_near_miss_is_charged_to_the_ip_bucket(admin_client, limiter, method, path):
    _fill(limiter, IP)
    r = admin_client.request(method, path, follow_redirects=False)
    assert r.status_code == 429
    assert not any(k.startswith("paced:") for k in limiter._hits)


# --- _retry_after -------------------------------------------------------------


def test_retry_after_rounds_up_to_when_the_window_frees(limiter):
    now = 1_000_000.0
    key = "probe"
    limiter._hits[key] = [now - 47.3 + i * 0.01 for i in range(RPM)]
    assert limiter._retry_after(key, now) == 13
    assert limiter._charge(key, now + 12) is False
    assert limiter._charge(key, now + 13) is True


def test_retry_after_honours_a_smaller_limit(limiter):
    now = 1_000_000.0
    limiter._hits["small"] = [now - 50.0, now - 20.0, now - 5.0]
    # Room for one more under limit 2 frees when the 2nd-newest (now-20) leaves.
    assert limiter._retry_after("small", now, 2) == 40


@pytest.mark.parametrize("age", [0.0, 0.0001, 1.0, 30.0, 59.0, 59.9999])
def test_retry_after_is_between_1_and_60(limiter, age):
    now = 1_000_000.0
    limiter._hits["k"] = [now - age] * RPM
    assert 1 <= limiter._retry_after("k", now) <= 60


def test_retry_after_is_1_for_a_bucket_with_room(limiter):
    now = 1_000_000.0
    limiter._hits["k"] = [now - 1.0] * (RPM - 1)
    assert limiter._retry_after("k", now) == 1
    assert limiter._retry_after("empty", now) == 1


def test_retry_after_is_never_above_60_for_a_future_hit(limiter):
    now = 1_000_000.0
    limiter._hits["k"] = [now + 30.0] * RPM
    assert limiter._retry_after("k", now) == 60


# --- Retry-After on every refusal ----------------------------------------------


def _token(db, user):
    created = api_tokens.create(db, user["id"], "dashboard", household_id=1)
    db.execute("COMMIT")
    return created["token"]


def _token_key(token):
    import hashlib

    return "token:" + hashlib.sha256(token.encode()).hexdigest()[:32]


def _wait(r):
    return int(r.headers["Retry-After"])


def test_the_general_refusal_carries_its_wait(admin_client, limiter):
    _fill(limiter, IP, oldest_age=47.3)
    r = admin_client.get(GENERAL)
    assert r.status_code == 429
    assert _wait(r) == 13


def test_a_paced_refusal_carries_its_wait(admin_client, limiter):
    _fill(limiter, f"paced:audit-summary:{IP}", oldest_age=47.3)
    r = admin_client.get("/api/audits/summary")
    assert r.status_code == 429
    assert _wait(r) == 13


def test_a_sign_in_refusal_carries_its_wait(client, admin_user, limiter):
    _fill(limiter, "login:" + IP, oldest_age=47.3, n=10)
    r = client.post("/login", data={"username": "admin", "password": "x"}, follow_redirects=False)
    assert r.status_code == 429
    assert _wait(r) == 13


def test_a_throttled_share_page_carries_its_wait(client, limiter):
    _fill(limiter, IP, oldest_age=47.3)
    r = client.get("/share/some-token")
    assert r.status_code == 429
    assert _wait(r) == 13


def test_a_bearer_refused_for_a_full_ip_bucket_carries_its_wait(client, limiter, viewer_user, db):
    token = _token(db, viewer_user)
    _fill(limiter, IP, oldest_age=47.3)
    r = client.get("/api/v1/stats", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 429
    assert _wait(r) == 13


def test_a_bearer_refused_for_a_full_token_bucket_carries_its_wait(client, limiter, viewer_user, db):
    token = _token(db, viewer_user)
    _fill(limiter, _token_key(token), oldest_age=47.3)
    r = client.get("/api/v1/stats", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 429
    assert _wait(r) == 13


def test_a_bearer_with_both_buckets_full_waits_for_the_later(client, limiter, viewer_user, db):
    """codex-R2: a bearer needs room in both, so the token bucket's later wait wins."""
    token = _token(db, viewer_user)
    _fill(limiter, IP, oldest_age=50.0)               # frees in ~10 s
    _fill(limiter, _token_key(token), oldest_age=10.5)  # frees in ~50 s
    r = client.get("/api/v1/stats", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 429
    assert _wait(r) == 50


# --- The rendering rule -------------------------------------------------------


@pytest.mark.parametrize("seed,path", [
    ("ip", GENERAL),
    ("paced", "/api/covers/review/next"),
], ids=["general", "paced"])
def test_an_htmx_refusal_is_an_event_with_an_empty_body(admin_client, limiter, seed, path):
    key = IP if seed == "ip" else f"paced:cover-review-skip:{IP}"
    _fill(limiter, key, oldest_age=47.3)
    r = admin_client.get(path, headers=_htmx())
    assert r.status_code == 429
    n = _wait(r)
    assert json.loads(r.headers["HX-Trigger"]) == {
        "shelfRefused": {"target": "body", "kind": "rate", "retry_after": n}}
    assert r.content == b""


def test_an_htmx_sign_in_refusal_is_the_login_page(client, admin_user, limiter):
    # A full sign-in bucket is answered by the route itself (design §4): the
    # login page at 429 with its wait, even for an htmx POST. The login form
    # is a plain form post; the page, not a toast, is what the user sees.
    _fill(limiter, "login:" + IP, oldest_age=47.3, n=10)
    r = client.post("/login", data={"username": "admin", "password": "x"},
                    headers=_htmx(), follow_redirects=False)
    assert r.status_code == 429
    assert _wait(r) == 13
    assert 'name="password"' in r.text
    assert "set-cookie" not in r.headers


def test_a_plain_refusal_has_the_text_and_no_event(admin_client, limiter):
    _fill(limiter, IP)
    r = admin_client.get(GENERAL)
    assert r.status_code == 429
    assert r.text == "Rate limit exceeded"
    assert "HX-Trigger" not in r.headers


@pytest.mark.parametrize("full", ["ip", "token"])
def test_a_bearer_refusal_is_plain_even_from_htmx(client, limiter, viewer_user, db, full):
    token = _token(db, viewer_user)
    _fill(limiter, IP if full == "ip" else _token_key(token))
    r = client.get("/api/v1/stats",
                   headers={"Authorization": f"Bearer {token}", **_htmx()})
    assert r.status_code == 429
    assert r.text == "Rate limit exceeded"
    assert "HX-Trigger" not in r.headers
    assert "Retry-After" in r.headers


def test_a_refusal_keeps_the_security_headers(admin_client, limiter):
    _fill(limiter, IP)
    r = admin_client.get(GENERAL)
    assert r.status_code == 429
    assert "Content-Security-Policy" in r.headers
