"""The CSRF stage refuses a request another site or port started.

`Sec-Fetch-Site` decides when present; `Origin` host:port against `Host` is the
fallback; with neither header the token check alone applies. The TestClient
sends no fetch metadata, so every header here is set explicitly.
"""

import pytest

REFUSED = b"Cross-site request refused"

STREAMS = [
    "/api/hardcover/export/stream",
    "/api/hardcover/import/stream",
    "/api/synopses/backfill/stream",
    "/api/hardcover/series-backfill/stream",
    "/api/covers/bulk-retry/stream",
    "/api/komga/sync/stream",
    "/api/romm/sync/stream",
    "/api/sync/audiobookshelf/stream",
    "/api/valuate/stream",
]

BULK = "/api/items/bulk-update"
BULK_BODY = {"item_ids": [], "updates": {}}


def _assert_refused(resp):
    assert resp.status_code == 403
    assert resp.content == REFUSED


@pytest.mark.parametrize("site", ["same-site", "cross-site"])
def test_a_foreign_mutation_is_refused_even_with_the_token(admin_client, site):
    resp = admin_client.post(BULK, json=BULK_BODY, headers={"Sec-Fetch-Site": site})
    _assert_refused(resp)


@pytest.mark.parametrize("path", ["/login", "/setup", "/logout", "/join/some-invite-token"])
def test_the_skip_paths_refuse_a_same_site_post(client, admin_user, path):
    resp = client.post(
        path,
        data={"username": "admin", "password": "password123"},
        headers={"Sec-Fetch-Site": "same-site"},
        follow_redirects=False,
    )
    _assert_refused(resp)
    assert "set-cookie" not in resp.headers


@pytest.mark.parametrize("path", STREAMS)
def test_a_same_site_stream_get_is_refused(admin_client, path):
    _assert_refused(admin_client.get(path, headers={"Sec-Fetch-Site": "same-site"}))


def test_a_refused_stream_does_no_work(admin_client, monkeypatch):
    from app.routers import valuation

    calls = []

    def spy(*args, **kwargs):
        calls.append(args)
        raise AssertionError("the stream ran")

    monkeypatch.setattr(valuation, "get_db", spy)
    _assert_refused(admin_client.get("/api/valuate/stream", headers={"Sec-Fetch-Site": "same-site"}))
    assert calls == []


@pytest.mark.parametrize("site", ["same-origin", "none"])
def test_own_origin_and_user_initiated_api_requests_pass(admin_client, site):
    resp = admin_client.get("/api/v1/stats", headers={"Sec-Fetch-Site": site})
    assert resp.status_code == 200
    resp = admin_client.post(BULK, json=BULK_BODY, headers={"Sec-Fetch-Site": site})
    assert resp.status_code == 200


def test_a_v1_bearer_without_fetch_metadata_passes(client, viewer_user, db):
    from app.services import api_tokens

    created = api_tokens.create(db, viewer_user["id"], "dashboard", household_id=1)
    db.execute("COMMIT")
    client.cookies.clear()
    resp = client.get("/api/v1/stats", headers={"Authorization": f"Bearer {created['token']}"})
    assert resp.status_code == 200


@pytest.mark.parametrize(
    "origin,refused",
    [
        ("https://testserver", False),
        ("https://TESTSERVER:443", False),
        ("https://testserver:8443", True),
        ("https://evil.example", True),
        ("null", True),
        ("not a url", True),
    ],
)
def test_origin_is_the_fallback_without_fetch_metadata(admin_client, origin, refused):
    resp = admin_client.post(BULK, json=BULK_BODY, headers={"Origin": origin})
    if refused:
        _assert_refused(resp)
    else:
        assert resp.status_code == 200


def test_fetch_metadata_wins_over_a_mismatching_origin(admin_client):
    resp = admin_client.post(
        BULK, json=BULK_BODY,
        headers={"Sec-Fetch-Site": "same-origin", "Origin": "https://evil.example"},
    )
    assert resp.status_code == 200


def test_a_cross_site_page_get_is_not_gated(admin_client):
    resp = admin_client.get("/browse", headers={"Sec-Fetch-Site": "cross-site"})
    assert resp.status_code == 200


def test_a_post_with_neither_header_keeps_the_token_check(admin_client):
    assert admin_client.post(BULK, json=BULK_BODY).status_code == 200
    resp = admin_client.post(BULK, json=BULK_BODY, headers={"X-CSRF-Token": "wrong"})
    assert resp.status_code == 403
    assert resp.content == b"CSRF validation failed"
