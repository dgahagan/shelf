"""The CSRF stage refuses a request another site or port started.

`Sec-Fetch-Site` decides when present; `Origin` host:port against `Host` is the
fallback; with neither header the token check alone applies. The TestClient
sends no fetch metadata, so every header here is set explicitly.
"""

import pytest

from tests.conftest import _TEST_CSRF_TOKEN as TOKEN

REFUSED = b"Cross-site request refused"

STREAMS = [
    "/api/hardcover/export/stream",
    "/api/hardcover/import/stream",
    "/api/synopses/backfill/stream",
    "/api/hardcover/series-backfill/stream",
    "/api/covers/bulk-retry/stream",
    "/api/komga/sync/stream",
    "/api/kavita/sync/stream",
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


# --- the token must match whole -----------------------------------------------
#
# POST /api/locations takes an ordinary and a multipart form. It answers a name
# it refuses with a redirect too, so each case reads the table. No request here
# sends fetch metadata: with it, the check above would answer first.

LOCATIONS = "/api/locations"
NAME = "Token shelf"
WRONG_TOKENS = [
    pytest.param(TOKEN[:-1], id="cut_short"),
    pytest.param(TOKEN + "x", id="one_more_character"),
    pytest.param(TOKEN.upper(), id="other_case"),
    pytest.param("wrong", id="wrong"),
]


def _post_form(client, kind, token):
    """Send the token in the `_csrf` field alone, without the header."""
    client.headers.pop("X-CSRF-Token")
    fields = {"name": NAME, "_csrf": token}
    if kind == "multipart":
        body = {"files": {key: (None, value) for key, value in fields.items()}}
    else:
        body = {"data": fields}
    resp = client.post(LOCATIONS, follow_redirects=False, **body)
    sent = resp.request.headers["content-type"]
    assert sent.startswith("multipart/form-data") == (kind == "multipart"), sent
    return resp


def _created(db):
    return db.execute("SELECT COUNT(*) FROM locations WHERE name = ?", (NAME,)).fetchone()[0]


def _assert_token_refused(resp, db):
    assert resp.status_code == 403
    assert resp.content == b"CSRF validation failed"
    assert _created(db) == 0


@pytest.mark.parametrize("token", WRONG_TOKENS)
def test_a_header_token_that_does_not_match_whole_writes_nothing(admin_client, db, token):
    resp = admin_client.post(LOCATIONS, data={"name": NAME}, headers={"X-CSRF-Token": token},
                             follow_redirects=False)
    _assert_token_refused(resp, db)


@pytest.mark.parametrize("kind", ["urlencoded", "multipart"])
@pytest.mark.parametrize("token", [*WRONG_TOKENS, pytest.param("", id="empty")])
def test_a_form_token_that_does_not_match_whole_writes_nothing(admin_client, db, kind, token):
    _assert_token_refused(_post_form(admin_client, kind, token), db)


def test_the_right_header_token_writes_the_row(admin_client, db):
    resp = admin_client.post(LOCATIONS, data={"name": NAME}, follow_redirects=False)
    assert resp.status_code == 303
    assert _created(db) == 1


@pytest.mark.parametrize("kind", ["urlencoded", "multipart"])
def test_the_right_form_token_writes_the_row(admin_client, db, kind):
    assert _post_form(admin_client, kind, TOKEN).status_code == 303
    assert _created(db) == 1
