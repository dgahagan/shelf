"""Every entry point opens its household scope (Households 1a, T3; design §3).

A probe route, registered only for the test, reports the household its own
`get_db()` connection was scoped to. Removed at teardown so the registry lints
and the route census never see it.
"""

import asyncio

import pytest

from app import household
from app.database import get_db
from app.services import api_tokens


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
    created = api_tokens.create(db, user["id"], "probe")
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
    assert resp.text == "No library membership"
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
        "username": "newbie", "password": "password123", "role": "editor",
    })
    assert resp.json()["ok"] is True
    rows = db.execute(
        "SELECT m.household_id, m.role FROM household_members m "
        "JOIN users u ON u.id = m.user_id WHERE u.username = 'newbie'"
    ).fetchall()
    assert [tuple(r) for r in rows] == [(1, "member")]


def test_a_role_change_moves_both_roles(admin_client, editor_user, db):
    resp = admin_client.post(f"/api/users/{editor_user['id']}/role", data={"role": "viewer"})
    assert resp.json()["ok"] is True
    row = db.execute(
        "SELECT u.role, m.role AS member_role FROM users u "
        "JOIN household_members m ON m.user_id = u.id WHERE u.id = ?",
        (editor_user["id"],),
    ).fetchone()
    assert (row["role"], row["member_role"]) == ("viewer", "viewer")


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
