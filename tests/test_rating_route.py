"""POST /api/items/{id}/rating — the item page's star control (reading-life T3).

A rating is personal state: a viewer rates their own copy, as they set a
status. The `items_live` read is the route's only visibility gate, because
the funnel writes physical rows. Refusals keep their 4xx, so the error toast
in `HX-Trigger` is the channel the user sees (G145); these tests pin it.

One `TestClient` (G173): every user is created first, and each test switches
identity with `signed_in`.
"""

import json
import re

import pytest

from app import household
from app.database import get_db
from tests.conftest import _create_user, _insert_item, signed_in


@pytest.fixture
def people(client):
    return {
        "owner": _create_user("owner", "password123", "Owner", "admin"),
        "viewer": _create_user("viewer", "password123", "Viewer", "viewer"),
    }


@pytest.fixture
def items(people, db):
    shown = _insert_item(db, title="Shown Volume", isbn="9780000000101", owned=1)
    hidden = _insert_item(db, title="Hidden Volume", isbn="9780000000202", owned=1,
                          visibility="private")
    trashed = _insert_item(db, title="Binned Volume", isbn="9780000000303", owned=1)
    db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (trashed,))
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    elsewhere = db.execute(
        "INSERT INTO items (title, isbn, media_type, household_id) "
        "VALUES ('Other Library Volume', '9780000000404', 'book', 2) RETURNING id"
    ).fetchone()[0]
    db.commit()  # G48
    return {"shown": shown, "hidden": hidden, "trashed": trashed, "elsewhere": elsewhere}


def _rate(client, item_id, value):
    return client.post(f"/api/items/{item_id}/rating", data={"rating": value})


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]


def _live(item_id, user_id, column="rating"):
    """`column` as `user_id` reads it through `items_live`."""
    with household.user_scope(user_id), get_db() as db:
        row = db.execute(f"SELECT {column} FROM items_live WHERE id = ?", (item_id,)).fetchone()
    return row[column] if row else None


def _state_rows(item_id, user_id):
    with get_db() as db:
        return db.execute(
            "SELECT COUNT(*) FROM user_item_state WHERE item_id = ? AND user_id = ?",
            (item_id, user_id),
        ).fetchone()[0]


# --- the write -------------------------------------------------------------------


def test_a_viewer_rates_a_visible_item_for_themselves(client, people, items):
    signed_in(client, people["viewer"])
    resp = _rate(client, items["shown"], "7")

    assert resp.status_code == 200
    assert 'data-testid="rating-value">3½<' in resp.text
    assert resp.text.count('data-star-fill="full"') == 3
    assert resp.text.count('data-star-fill="half"') == 1
    assert _toast(resp) == {"message": "Rated 3½", "type": "success"}
    assert _live(items["shown"], people["viewer"]["id"]) == 7
    assert _live(items["shown"], people["owner"]["id"]) is None


def test_the_fragment_is_the_control_alone_and_marks_the_pressed_half(client, people, items):
    signed_in(client, people["viewer"])
    html = _rate(client, items["shown"], "7").text
    item_id = items["shown"]

    assert html.lstrip().startswith("<div data-rating-control")
    assert 'id="reading-status-section"' not in html
    pressed = re.findall(r'id="rating-%d-(\d+)"[^>]*aria-pressed="true"' % item_id, html, re.S)
    assert pressed == ["7"]


def test_each_star_button_label_is_singular_up_to_one_star(client, people, items):
    """diff-triage gemini-F5.1: no "Rate 1 stars" or "Rate ½ stars"."""
    signed_in(client, people["viewer"])
    html = _rate(client, items["shown"], "4").text
    labels = re.findall(r'<button\b[^>]*aria-label="(Rate [^"]+)"', html, re.S)

    assert labels == ["Rate ½ star", "Rate 1 star", "Rate 1½ stars", "Rate 2 stars",
                      "Rate 2½ stars", "Rate 3 stars", "Rate 3½ stars", "Rate 4 stars",
                      "Rate 4½ stars", "Rate 5 stars"]


def test_every_button_swaps_its_own_control_and_keeps_a_stable_id(client, people, items):
    """G54 + codex-R6: each button's own tag names the target and the swap,
    and carries an id htmx can find again after the outerHTML swap."""
    signed_in(client, people["viewer"])
    item_id = items["shown"]
    html = _rate(client, item_id, "4").text
    tags = re.findall(r"<button\b[^>]*>", html, re.S)
    ids = [re.search(r'id="([^"]+)"', t).group(1) for t in tags]

    assert ids == [f"rating-{item_id}-{n}" for n in range(1, 11)] + [f"rating-{item_id}-clear"]
    for tag in tags:
        assert 'hx-target="closest [data-rating-control]"' in tag
        assert 'hx-swap="outerHTML"' in tag
        assert f'hx-post="/api/items/{item_id}/rating"' in tag


def test_a_blank_rating_clears(client, people, items):
    signed_in(client, people["viewer"])
    _rate(client, items["shown"], "7")
    resp = _rate(client, items["shown"], "")

    assert resp.status_code == 200
    assert _toast(resp) == {"message": "Rating cleared", "type": "success"}
    assert _live(items["shown"], people["viewer"]["id"]) is None
    assert "data-star-fill" not in resp.text
    assert f'id="rating-{items["shown"]}-clear"' not in resp.text


@pytest.mark.parametrize("bad", ["0", "11", "abc", "7.5"])
def test_an_invalid_value_is_400_with_an_error_toast_and_changes_nothing(client, people, items, bad):
    signed_in(client, people["viewer"])
    _rate(client, items["shown"], "6")
    resp = _rate(client, items["shown"], bad)

    assert resp.status_code == 400
    assert _toast(resp)["type"] == "error"
    assert _live(items["shown"], people["viewer"]["id"]) == 6


# --- the visibility gate ---------------------------------------------------------


def test_a_viewer_rating_a_private_item_gets_404_and_writes_nothing(client, people, items):
    signed_in(client, people["viewer"])
    resp = _rate(client, items["hidden"], "7")

    assert resp.status_code == 404
    assert _toast(resp) == {"message": "Not found", "type": "error"}
    assert _state_rows(items["hidden"], people["viewer"]["id"]) == 0


@pytest.mark.parametrize("which", ["trashed", "elsewhere"])
def test_a_trashed_or_other_library_item_is_404(client, people, items, which):
    signed_in(client, people["owner"])
    resp = _rate(client, items[which], "7")

    assert resp.status_code == 404
    assert _toast(resp)["type"] == "error"
    assert _state_rows(items[which], people["owner"]["id"]) == 0


def test_an_anonymous_post_is_redirected_to_login(client, people, items):
    """G117: the auth middleware answers before the role check."""
    resp = client.post(f"/api/items/{items['shown']}/rating", data={"rating": "7"},
                       follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].endswith("/login")
    assert _state_rows(items["shown"], people["owner"]["id"]) == 0


# --- the rating and the status are independent -------------------------------------


def test_rating_leaves_the_status_and_its_date_alone(client, people, db):
    viewer = people["viewer"]
    item_id = _insert_item(db, title="Half Read", isbn="9780000000505", owned=1,
                           reading_status="reading", date_started="2026-11-01",
                           state_user=viewer["id"])
    db.commit()
    signed_in(client, viewer)

    assert _rate(client, item_id, "7").status_code == 200
    assert _live(item_id, viewer["id"], "reading_status") == "reading"
    assert _live(item_id, viewer["id"], "date_started") == "2026-11-01"


def test_the_status_toggle_keeps_the_rating_and_re_renders_the_control(client, people, items):
    """The second renderer: reading_status.html carries the control."""
    signed_in(client, people["viewer"])
    _rate(client, items["shown"], "7")
    resp = client.post(f"/api/items/{items['shown']}/reading-status", data={"status": "read"})

    assert resp.status_code == 200
    assert _live(items["shown"], people["viewer"]["id"]) == 7
    assert "data-rating-control" in resp.text
    assert 'data-testid="rating-value">3½<' in resp.text


# --- the item page -----------------------------------------------------------------


def test_the_item_page_shows_the_section_for_a_rated_non_status_type(client, people, db):
    owner = people["owner"]
    rated = _insert_item(db, title="Rated Record", isbn=None, upc="000000000505",
                         media_type="vinyl", rating=8, state_user=owner["id"])
    unrated = _insert_item(db, title="Plain Record", isbn=None, upc="000000000606",
                           media_type="vinyl")
    db.commit()
    signed_in(client, owner)

    page = client.get(f"/item/{rated}").text
    assert "data-rating-control" in page
    assert 'data-testid="rating-value">4<' in page
    assert "data-rating-control" not in client.get(f"/item/{unrated}").text


def test_the_item_page_offers_the_control_on_an_unrated_book(client, people, items):
    signed_in(client, people["viewer"])
    page = client.get(f"/item/{items['shown']}").text
    assert "data-rating-control" in page
    assert 'data-testid="rating-value"' not in page


# --- the write lock (G18) and no outbound call -----------------------------------


def test_the_visibility_gate_is_read_under_the_write_lock(client, people, items, monkeypatch):
    """G18: `BEGIN IMMEDIATE` comes before the `items_live` gate.

    A rival connection with `timeout=0` tries to take the write lock the
    moment the gate query runs. If it gets it, an owner could hide or trash
    the item between the gate and the write.
    """
    import sqlite3
    from contextlib import contextmanager

    import app.config
    from app.routers import items_rating

    probe_results = []
    real_get_db = items_rating.get_db

    class LockProbingConnection:
        def __init__(self, conn):
            self._conn = conn

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def execute(self, sql, *args, **kwargs):
            result = self._conn.execute(sql, *args, **kwargs)
            if sql.startswith("SELECT id FROM items_live"):
                rival = sqlite3.connect(str(app.config.DATABASE_PATH), timeout=0)
                try:
                    rival.execute("BEGIN IMMEDIATE")
                    probe_results.append("acquired")
                    rival.rollback()
                except sqlite3.OperationalError as exc:
                    probe_results.append(f"locked: {exc}")
                finally:
                    rival.close()
            return result

    @contextmanager
    def probing_get_db():
        with real_get_db() as conn:
            yield LockProbingConnection(conn)

    monkeypatch.setattr(items_rating, "get_db", probing_get_db)
    signed_in(client, people["viewer"])
    assert _rate(client, items["shown"], "7").status_code == 200

    assert probe_results, "the gate query never ran — the probe did not fire"
    assert probe_results[0].startswith("locked"), (
        f"a rival writer took the write lock during the gate ({probe_results[0]!r}) — "
        "the route is missing BEGIN IMMEDIATE, or takes it after the gate (G18)"
    )


def test_an_item_gone_after_the_write_is_a_404_toast_and_nothing_is_kept(
        client, people, items, monkeypatch):
    """The re-read guard: a `None` re-read answers 404, never a 500 after a commit."""
    from app.routers import items_rating

    real_update = items_rating.update_item_fields

    def update_then_vanish(db, item_id, fields):
        real_update(db, item_id, fields)
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item_id,))

    monkeypatch.setattr(items_rating, "update_item_fields", update_then_vanish)
    viewer = people["viewer"]
    signed_in(client, viewer)
    resp = _rate(client, items["shown"], "7")

    assert resp.status_code == 404
    assert _toast(resp) == {"message": "Not found", "type": "error"}
    assert _state_rows(items["shown"], viewer["id"]) == 0


def test_rating_makes_no_outbound_call(client, people, db, monkeypatch):
    """No Hardcover push, even on a book linked to Hardcover (impl capability table)."""
    import httpx

    class NoNetwork:
        def __init__(self, *args, **kwargs):
            raise AssertionError("the rating route made an outbound HTTP call")

    monkeypatch.setattr(httpx, "AsyncClient", NoNetwork)
    monkeypatch.setattr(httpx, "Client", NoNetwork)
    viewer = people["viewer"]
    item_id = _insert_item(db, title="Linked Volume", isbn="9780000000707", owned=1,
                           hardcover_book_id=4242, hardcover_user_book_id=777,
                           state_user=viewer["id"])
    db.commit()
    from app.services import user_settings
    with get_db() as conn:
        user_settings.put(conn, viewer["id"], "hardcover_token", "a-live-looking-token")
    signed_in(client, viewer)

    assert _rate(client, item_id, "9").status_code == 200
    assert _live(item_id, viewer["id"]) == 9
