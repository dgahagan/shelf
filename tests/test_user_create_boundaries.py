"""Regression coverage for user-creation request boundaries."""


def test_create_user_rejects_invalid_role_without_creating_account(admin_client, db):
    response = admin_client.post(
        "/api/users",
        data={
            "username": "invalid-role-user",
            "display_name": "Invalid Role",
            "password": "correct-horse-battery-staple",
            "role": "admin",
        },
    )

    assert response.status_code == 200
    assert response.json() == {"ok": False, "message": "Invalid role"}
    assert db.execute(
        "SELECT id FROM users WHERE username = ?", ("invalid-role-user",)
    ).fetchone() is None


def test_duplicate_username_answers_fast_and_logs_outside_the_transaction(
        admin_client, db, caplog):
    """The refusal is logged after the write transaction closes (G3).

    Logged inside `BEGIN IMMEDIATE`, the log handler's own connection waits
    out the busy timeout (~5 s) on this request's lock and the row is lost.
    """
    import logging
    import time

    caplog.set_level(logging.INFO, logger="app")  # G170
    start = time.monotonic()
    response = admin_client.post(
        "/api/users",
        data={"username": "admin", "display_name": "Dup",
              "password": "correct-horse-battery-staple", "role": "viewer"},
    )
    elapsed = time.monotonic() - start

    assert response.json() == {"ok": False, "message": "Username already exists"}
    assert elapsed < 1.0
    assert db.execute(
        "SELECT COUNT(*) FROM log_entries WHERE message LIKE "
        "'Failed to create user%username already exists'"
    ).fetchone()[0] == 1
