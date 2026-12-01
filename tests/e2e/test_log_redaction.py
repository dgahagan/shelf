"""A share or invite token never reaches the server's output or `log_entries`.

Only a running uvicorn shows what the process writes (G76), so this reads the
captured stdout/stderr of a real server.
"""
import sqlite3
import time

import httpx
import pytest

from tests.e2e.conftest import _run_setup_wizard

pytestmark = pytest.mark.e2e

SHARE_TOKEN = "E2eShareTokenQ7xZ9kLm"
JOIN_MARKER = "E2eJoinMarkerW4pT8vRn"


def test_tokens_absent_from_server_output_and_log_entries(server_factory, browser):
    server = server_factory()
    _run_setup_wizard(browser, server["url"])
    db_path = server["data_dir"] / "shelf.db"
    conn = sqlite3.connect(str(db_path))
    try:
        hid = conn.execute("SELECT id FROM households ORDER BY id LIMIT 1").fetchone()[0]
        conn.execute(
            "INSERT INTO share_links (token, scope, label, household_id) VALUES (?, 'wishlist', NULL, ?)",
            (SHARE_TOKEN, hid),
        )
        conn.commit()
    finally:
        conn.close()

    share = httpx.get(f"{server['url']}/share/{SHARE_TOKEN}", follow_redirects=False)
    assert share.status_code == 200, "the share link must be real for this test to mean anything"
    httpx.get(f"{server['url']}/share/{SHARE_TOKEN}/cover/12", follow_redirects=False)
    httpx.get(f"{server['url']}/join/{JOIN_MARKER}", follow_redirects=False)

    # Positive control: the access lines are captured, and carry the redaction.
    out = ""
    for _ in range(50):
        out = server["output"].tail()
        if "/join/…" in out and "/share/…/cover/12" in out:
            break
        time.sleep(0.1)
    assert "GET /share/… HTTP" in out
    assert "/share/…/cover/12" in out
    assert "/join/…" in out
    assert SHARE_TOKEN not in out
    assert JOIN_MARKER not in out

    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute("SELECT message FROM log_entries").fetchall()
    finally:
        conn.close()
    assert not any(SHARE_TOKEN in r[0] or JOIN_MARKER in r[0] for r in rows)
