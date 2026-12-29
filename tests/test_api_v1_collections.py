"""`GET /api/v1/loans`, `/series` and `/upcoming`: the collection reads.

Read with a bearer token. Seeds commit before the first request (G48).
"""

from datetime import date, timedelta

import pytest

from app.services import api_tokens
from tests.conftest import _insert_borrower, _insert_item
from tests.test_features_gate import assert_json_403, off

LOANS, SERIES, UPCOMING = "/api/v1/loans", "/api/v1/series", "/api/v1/upcoming"


@pytest.fixture
def token(client, viewer_user, db):
    created = api_tokens.create(db, viewer_user["id"], "script", household_id=1)
    db.execute("COMMIT")
    client.cookies.clear()
    return {"Authorization": f"Bearer {created['token']}"}


def _lend(db, title, isbn, due_date=None, returned=False):
    item_id = _insert_item(db, title=title, isbn=isbn, owned=1)
    borrower = _insert_borrower(db, name=f"Borrower of {title}")
    db.execute(
        "INSERT INTO checkouts (item_id, borrower_id, checked_out, due_date, checked_in) "
        "VALUES (?, ?, datetime('now', '-3 days'), ?, "
        + ("datetime('now')" if returned else "NULL") + ")",
        (item_id, borrower, due_date),
    )
    return item_id


def _watch(db, name):
    return db.execute("INSERT INTO release_watches (series_name) VALUES (?)", (name,)).lastrowid


def _release(db, wid, hc_id, title, release_date=None, pos=None):
    return db.execute(
        "INSERT INTO upcoming_releases (watch_id, hc_book_id, title, authors, "
        "series_position, release_date) VALUES (?, ?, ?, 'A. Writer', ?, ?)",
        (wid, hc_id, title, pos, release_date),
    ).lastrowid


# --- loans ---

def test_loans_flags_overdue_and_omits_returned(client, token, db):
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    next_week = (date.today() + timedelta(days=7)).isoformat()
    late = _lend(db, "Late", "9780000000201", due_date=yesterday)
    _lend(db, "On time", "9780000000202", due_date=next_week)
    _lend(db, "Back", "9780000000203", due_date=yesterday, returned=True)
    db.commit()
    body = client.get(LOANS, headers=token).json()
    assert body["total"] == 2
    by_title = {entry["item_title"]: entry for entry in body["loans"]}
    assert set(by_title) == {"Late", "On time"}
    assert by_title["Late"]["overdue"] is True
    assert by_title["Late"]["item_id"] == late
    assert by_title["Late"]["borrower"] == "Borrower of Late"
    assert by_title["Late"]["due_date"] == yesterday
    assert by_title["On time"]["overdue"] is False
    stats = client.get("/api/v1/stats", headers=token).json()["loans"]
    assert stats["overdue"] == sum(e["overdue"] for e in body["loans"])
    assert stats["open"] == body["total"]


def test_loans_empty(client, token):
    assert client.get(LOANS, headers=token).json() == {"loans": [], "total": 0}


# --- series ---

def test_series_reports_gaps_and_media_types(client, token, db):
    _insert_item(db, "Dune 1", isbn="9780000000301", series_name="Dune", series_position=1, owned=1)
    _insert_item(db, "Dune 3", isbn="9780000000302", series_name="Dune", series_position=3, owned=1)
    _insert_item(db, "Dune 4", isbn="9780000000303", series_name="Dune", series_position=4,
                 owned=0, wishlisted=True, media_type="dvd")
    db.commit()
    body = client.get(SERIES, headers=token).json()
    assert body["total"] == 1
    entry = body["series"][0]
    assert entry["name"] == "Dune"
    assert entry["gaps"] == [2]
    assert entry["media_types"] == ["book", "dvd"]
    assert entry["item_count"] == 3
    assert entry["owned_count"] == 2
    assert entry["wishlist_count"] == 1
    assert entry["owned_positions"] == [1.0, 3.0]
    assert entry["complete"] is None
    assert [i["position"] for i in entry["items"]] == [1.0, 3.0, 4.0]
    assert entry["items"][2]["wishlisted"] is True


def test_series_complete_is_a_bool(client, token, db):
    _insert_item(db, "Solo 1", isbn="9780000000311", series_name="Solo", series_position=1, owned=1)
    db.execute("INSERT INTO series_meta (name, complete) VALUES ('Solo', 1)")
    db.commit()
    assert client.get(SERIES, headers=token).json()["series"][0]["complete"] is True


def test_a_started_series_answers_the_same_nine_keys(client, token, viewer_user, db):
    """The next volume is the reader's own state, so the answer never carries it."""
    _insert_item(db, "Dune 1", isbn="9780000000321", series_name="Dune", series_position=1,
                 reading_status="read", state_user=viewer_user["id"])
    _insert_item(db, "Dune 2", isbn="9780000000322", series_name="Dune", series_position=2)
    db.commit()
    resp = client.get(SERIES, headers=token)
    assert [set(entry) for entry in resp.json()["series"]] == [{
        "name", "media_types", "item_count", "owned_count", "wishlist_count", "owned_positions",
        "gaps", "complete", "items"}]
    assert "next_volume" not in resp.text and "reading_status" not in resp.text


def test_series_empty(client, token):
    assert client.get(SERIES, headers=token).json() == {"series": [], "total": 0}


# --- upcoming ---

def test_upcoming_is_the_pages_rows_in_its_order(client, token, db):
    from app.services import release_radar

    dune, expanse = _watch(db, "Dune"), _watch(db, "Expanse")
    _release(db, expanse, 1, "Expanse 10", "2027-03-01", pos=10)
    _release(db, dune, 2, "Dune 7", "2026-11-15", pos=7)
    _release(db, dune, 3, "Dune 8", None, pos=8)
    db.commit()
    body = client.get(UPCOMING, headers=token).json()
    expected = [r["title"] for r in release_radar.visible_rows(db)]
    assert [e["title"] for e in body["upcoming"]] == expected == ["Dune 7", "Expanse 10", "Dune 8"]
    assert body["total"] == 3
    first = body["upcoming"][0]
    assert first["series_name"] == "Dune"
    assert first["series_position"] == 7.0
    assert first["release_date"] == "2026-11-15"
    assert first["authors"] == "A. Writer"
    assert first["cover_url"] is None


def test_upcoming_empty(client, token):
    assert client.get(UPCOMING, headers=token).json() == {"upcoming": [], "total": 0}


def test_upcoming_returns_the_first_500_and_counts_all(client, token, db):
    wid = _watch(db, "Long")
    db.executemany(
        "INSERT INTO upcoming_releases (watch_id, hc_book_id, title, release_date) "
        "VALUES (?, ?, ?, '2027-03-01')",
        [(wid, n, f"Vol {n:04d}") for n in range(1, 502)],
    )
    db.commit()
    body = client.get(UPCOMING, headers=token).json()
    assert len(body["upcoming"]) == 500
    assert body["total"] == 501


# --- gates, HEAD, caching ---

ROUTES = [
    (LOANS, ["lending"], "lending", "Lending"),
    (SERIES, ["series"], "series", "Series"),
    (UPCOMING, ["release_radar"], "release_radar", "Release radar"),
    (UPCOMING, ["hardcover"], "hardcover", "Hardcover"),
    (UPCOMING, ["release_radar", "hardcover"], "release_radar", "Release radar"),
]


@pytest.mark.parametrize("path,keys,reported,label", ROUTES)
def test_feature_off_answers_the_json_403(client, token, path, keys, reported, label):
    off(*keys)
    assert_json_403(client.get(path, headers=token), reported, label)


@pytest.mark.parametrize("path", [LOANS, SERIES, UPCOMING])
def test_api_off_answers_the_json_403(client, token, path):
    off("api")
    assert_json_403(client.get(path, headers=token), "api", "API tokens")


@pytest.mark.parametrize("path", [LOANS, SERIES, UPCOMING])
def test_head_answers_200(client, token, path):
    resp = client.head(path, headers=token)
    assert resp.status_code == 200
    assert resp.content == b""


@pytest.mark.parametrize("path", [LOANS, SERIES, UPCOMING])
def test_responses_are_no_store(client, token, path):
    assert client.get(path, headers=token).headers["Cache-Control"] == "no-store"
