"""Every entry point opens its household scope (Households 1a, T3; design §3).

A probe route, registered only for the test, reports the household its own
`get_db()` connection was scoped to. Removed at teardown so the registry lints
and the route census never see it.
"""

import asyncio
import json

import pytest

from app import household
from app.database import get_db
from app.services import api_tokens

# The event static/js/app.js words as "You no longer have access here …".
ACCESS = {"shelfRefused": {"target": "body", "kind": "access"}}


def _scope_on_a_connection():
    with get_db() as conn:
        row = conn.execute("SELECT household_id FROM temp._scope").fetchone()
    return row[0] if row else None


@pytest.fixture
def probes(monkeypatch):
    from app import main
    from app.main import app

    def sync_probe():
        return {"scope": _scope_on_a_connection()}

    async def async_probe():
        return {"scope": _scope_on_a_connection()}

    async def task_probe():
        seen = await asyncio.create_task(asyncio.to_thread(_scope_on_a_connection))
        return {"scope": seen}

    before = list(app.router.routes)
    app.router.add_api_route("/_probe/sync", sync_probe, methods=["GET"])
    app.router.add_api_route("/_probe/async", async_probe, methods=["GET"])
    app.router.add_api_route("/_probe/task", task_probe, methods=["GET"])
    app.router.add_api_route("/_probe/skip", sync_probe, methods=["GET"])
    app.router.add_api_route("/api/v1/_probe", sync_probe, methods=["GET"])
    monkeypatch.setattr(main, "_SKIP_AUTH_PATHS", main._SKIP_AUTH_PATHS | {"/_probe/skip"})
    yield
    app.router.routes[:] = before


def _bearer(db, user):
    created = api_tokens.create(db, user["id"], "probe", household_id=1)
    db.execute("COMMIT")
    return {"Authorization": f"Bearer {created['token']}"}


def test_a_cookie_request_is_scoped_to_its_household(admin_client, probes):
    for path in ("/_probe/sync", "/_probe/async"):
        resp = admin_client.get(path)
        assert resp.status_code == 200, path
        assert resp.json() == {"scope": 1}, path


def test_a_task_started_inside_a_request_inherits_the_scope(admin_client, probes):
    assert admin_client.get("/_probe/task").json() == {"scope": 1}


def test_a_bearer_request_is_scoped_to_its_household(client, admin_user, db, probes):
    resp = client.get("/api/v1/_probe", headers=_bearer(db, admin_user))
    assert resp.status_code == 200
    assert resp.json() == {"scope": 1}


def test_an_anonymous_auth_skipped_path_has_no_scope(client, admin_user, probes):
    assert client.get("/_probe/skip").json() == {"scope": None}


def test_the_middleware_value_wins_over_an_ambient_one(admin_client, probes):
    """Decision 7: the suite's ambient household never reaches a route."""
    with household.household_scope(99):
        assert admin_client.get("/_probe/sync").json() == {"scope": 1}
        admin_client.cookies.clear()
        assert admin_client.get("/_probe/skip").json() == {"scope": None}


def test_a_user_with_no_membership_is_refused(admin_client, admin_user, db, probes):
    db.execute("DELETE FROM household_members WHERE user_id = ?", (admin_user["id"],))
    db.commit()
    resp = admin_client.get("/", follow_redirects=False)
    assert resp.status_code == 403
    assert 'data-testid="no-library"' in resp.text
    assert "You are not in any library yet. Ask an owner for an invite." in resp.text
    assert "hx-trigger" not in resp.headers
    api = admin_client.get("/api/items/suggest?q=x", follow_redirects=False)
    assert api.status_code == 403
    assert api.text == "No library membership"
    assert json.loads(api.headers["hx-trigger"]) == ACCESS
    htmx = admin_client.get("/browse", headers={"HX-Request": "true"}, follow_redirects=False)
    assert htmx.status_code == 403
    assert htmx.text == "No library membership"
    assert json.loads(htmx.headers["hx-trigger"]) == ACCESS
    assert admin_client.post("/logout", follow_redirects=False).status_code in (302, 303)


def test_a_token_with_no_membership_is_refused(client, viewer_user, db, probes):
    headers = _bearer(db, viewer_user)
    db.execute("DELETE FROM household_members WHERE user_id = ?", (viewer_user["id"],))
    db.commit()
    resp = client.get("/api/v1/items", headers=headers)
    assert resp.status_code == 401
    assert resp.json()["error"] == "unauthorized"


def test_setup_makes_the_first_user_an_owner(client):
    resp = client.post("/setup", data={
        "username": "founder", "display_name": "", "password": "password123",
        "password_confirm": "password123", "profile": "standard",
    }, follow_redirects=False)
    assert resp.status_code == 303
    with get_db() as db:
        rows = db.execute(
            "SELECT m.household_id, m.role FROM household_members m "
            "JOIN users u ON u.id = m.user_id WHERE u.username = 'founder'"
        ).fetchall()
    assert [tuple(r) for r in rows] == [(1, "owner")]


def test_create_user_joins_the_creators_household(admin_client, db):
    resp = admin_client.post("/api/users", data={
        "username": "newbie", "password": "password123", "role": "member",
    })
    assert resp.json()["ok"] is True
    rows = db.execute(
        "SELECT m.household_id, m.role FROM household_members m "
        "JOIN users u ON u.id = m.user_id WHERE u.username = 'newbie'"
    ).fetchall()
    assert [tuple(r) for r in rows] == [(1, "member")]


def test_create_user_into_another_library_has_one_membership(admin_client, db):
    lib = db.execute("INSERT INTO households (name) VALUES ('Second') RETURNING id").fetchone()[0]
    db.commit()
    resp = admin_client.post("/api/users", data={
        "username": "second", "password": "password123", "role": "member", "household_id": lib,
    })
    assert resp.json()["ok"] is True
    rows = db.execute(
        "SELECT m.household_id, m.role, u.is_server_admin FROM household_members m "
        "JOIN users u ON u.id = m.user_id WHERE u.username = 'second'"
    ).fetchall()
    assert [tuple(r) for r in rows] == [(lib, "member", 0)]


def test_create_user_into_a_missing_library_is_not_a_taken_username(admin_client, db):
    resp = admin_client.post("/api/users", data={
        "username": "ghost", "password": "password123", "role": "member", "household_id": 9999,
    })
    assert resp.json() == {"ok": False, "message": "Library not found"}
    assert db.execute("SELECT 1 FROM users WHERE username = 'ghost'").fetchone() is None


def test_the_removed_role_route_is_gone(admin_client, editor_user):
    resp = admin_client.post(f"/api/users/{editor_user['id']}/role", data={"role": "viewer"})
    assert resp.status_code in (404, 405)


def test_users_list_carries_flag_and_memberships(admin_client, admin_user):
    rows = {u["id"]: u for u in admin_client.get("/api/users").json()}
    me = rows[admin_user["id"]]
    assert me["is_server_admin"] is True
    assert me["memberships"][0]["role"] == "owner"


def test_deleting_a_user_through_the_route_removes_the_membership(admin_client, editor_user, db):
    """G149: through the route, whose connection has foreign_keys on."""
    resp = admin_client.delete(f"/api/users/{editor_user['id']}")
    assert resp.json()["ok"] is True
    assert db.execute(
        "SELECT COUNT(*) FROM household_members WHERE user_id = ?", (editor_user["id"],)
    ).fetchone()[0] == 0


def _share_link(admin_client, db, scope="collection"):
    admin_client.post("/api/share", data={"scope": scope, "label": "probe"})
    return db.execute("SELECT * FROM share_links ORDER BY id DESC LIMIT 1").fetchone()


def test_a_share_page_reads_under_its_links_household(admin_client, db, monkeypatch):
    from app.routers import share

    link = _share_link(admin_client, db)
    assert link["household_id"] == 1
    seen = []
    real_get_db = share.get_db

    def spy():
        cm = real_get_db()

        class _Wrap:
            def __enter__(self):
                conn = cm.__enter__()
                row = conn.execute("SELECT household_id FROM temp._scope").fetchone()
                seen.append(row[0] if row else None)
                return conn

            def __exit__(self, *exc):
                return cm.__exit__(*exc)

        return _Wrap()

    monkeypatch.setattr(share, "get_db", spy)
    admin_client.cookies.clear()  # anonymous, after the link exists (G173)
    with household.household_scope(None):
        assert admin_client.get(f"/share/{link['token']}").status_code == 200
        admin_client.get(f"/share/{link['token']}/cover/1")
    # Each route: the token lookup unscoped, then its reads under household 1.
    assert seen == [None, 1, None, 1]


def test_revoking_a_share_link_of_another_household_deletes_nothing(admin_client, db):
    link = _share_link(admin_client, db)
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Other')")
    db.execute("UPDATE share_links SET household_id = 2 WHERE id = ?", (link["id"],))
    db.commit()
    resp = admin_client.post(f"/api/share/{link['id']}/delete", follow_redirects=False)
    assert resp.status_code == 404
    assert db.execute("SELECT COUNT(*) FROM share_links WHERE id = ?", (link["id"],)).fetchone()[0] == 1


# --- The signed-in user rides in the scope (Households 2b, T1; plan D3) -----


def _user_on_a_connection():
    with get_db() as conn:
        row = conn.execute("SELECT user_id FROM temp._scope").fetchone()
    return row[0] if row else None


@pytest.fixture
def user_probes(monkeypatch):
    """Report the request's user as its own connection sees it, and the
    contextvar itself — the latter is the only witness on a path that opens
    no household row."""
    from app import main
    from app.main import app

    def sync_probe():
        return {"user": _user_on_a_connection(), "ambient": household.current_user.get()}

    async def async_probe():
        return {"user": _user_on_a_connection(), "ambient": household.current_user.get()}

    async def task_probe():
        seen = await asyncio.create_task(asyncio.to_thread(_user_on_a_connection))
        return {"user": seen}

    before = list(app.router.routes)
    app.router.add_api_route("/_uprobe/sync", sync_probe, methods=["GET"])
    app.router.add_api_route("/_uprobe/async", async_probe, methods=["GET"])
    app.router.add_api_route("/_uprobe/task", task_probe, methods=["GET"])
    app.router.add_api_route("/_uprobe/skip", sync_probe, methods=["GET"])
    app.router.add_api_route("/api/v1/_uprobe", sync_probe, methods=["GET"])
    monkeypatch.setattr(main, "_SKIP_AUTH_PATHS", main._SKIP_AUTH_PATHS | {"/_uprobe/skip"})
    yield
    app.router.routes[:] = before


def _sign_in(client, user):
    from app.auth import create_token

    client.cookies.set(
        "access_token",
        create_token(user["id"], user["username"], user["role"], user["display_name"]),
    )


def test_a_cookie_request_opens_its_connections_with_its_user(admin_client, admin_user, user_probes):
    for path in ("/_uprobe/sync", "/_uprobe/async"):
        resp = admin_client.get(path)
        assert resp.status_code == 200, path
        assert resp.json() == {"user": admin_user["id"], "ambient": admin_user["id"]}, path


def test_a_bearer_request_opens_its_connections_with_the_token_owner(
    client, admin_user, editor_user, db, user_probes
):
    resp = client.get("/api/v1/_uprobe", headers=_bearer(db, editor_user))
    assert resp.status_code == 200
    assert resp.json()["user"] == editor_user["id"]


def test_a_task_started_inside_a_request_sees_the_requests_user(admin_client, admin_user, user_probes):
    assert admin_client.get("/_uprobe/task").json() == {"user": admin_user["id"]}


def test_a_request_does_not_inherit_the_previous_requests_user(
    client, admin_user, editor_user, user_probes
):
    with household.user_scope(99):  # an ambient value no request may see
        _sign_in(client, admin_user)
        assert client.get("/_uprobe/sync").json()["user"] == admin_user["id"]
        _sign_in(client, editor_user)
        assert client.get("/_uprobe/sync").json()["user"] == editor_user["id"]
        client.cookies.clear()
        assert client.get("/_uprobe/skip").json() == {"user": None, "ambient": None}


def test_an_anonymous_auth_skipped_path_keeps_a_null_user(client, admin_user, user_probes):
    assert client.get("/_uprobe/skip").json() == {"user": None, "ambient": None}
