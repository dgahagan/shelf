"""Claim and release a gift (gift wishlists, T6).

`POST /api/gifts/{id}/claim` and `/release` serve a viewer whose owner allowed
them to see gift ideas. Each takes the write lock first, re-checks the user and
their flag under it, and answers 200 with the re-rendered row; a refusal the
gifter can act on carries an inline `gift-error` (G145, decision 12). An item
that left the visible wishlist answers a title-free row (codex-R8). Anyone else
gets an unknown path's 404 (decision 11). Nothing logs a claim (decision 13).

Seeds commit before any request (G48). One `TestClient` serves every session
and is re-signed between them (G173). Each seed for library 2 names it (G200).
English assertions run with `SHELF_I18N=off` (G166).
"""

import logging
import re

import pytest
from fastapi import Request

from app import household
from app.database import get_db
from app.services import gifts
from tests.conftest import _create_user, _insert_item, signed_in

UNKNOWN_API = "/api/gifts-no-such-endpoint"
HX = {"HX-Request": "true"}


@pytest.fixture(autouse=True)
def _english(monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "off")


def _grant(user_id, household_id=1):
    with household.household_scope(None), get_db() as db:
        db.execute(
            "UPDATE household_members SET can_see_wishlist = 1 "
            "WHERE household_id = ? AND user_id = ? AND role = 'viewer'",
            (household_id, user_id),
        )
        db.commit()


def _claim_row(db, item_id, user_id, household_id=1):
    db.execute(
        "INSERT INTO wishlist_claims (household_id, item_id, claimed_by) VALUES (?, ?, ?)",
        (household_id, item_id, user_id),
    )


def _claims():
    """Every claim row, read physically on a fresh connection."""
    with household.household_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT household_id, item_id, claimed_by FROM wishlist_claims ORDER BY id")]


def _post(client, item_id, action):
    return client.post(f"/api/gifts/{item_id}/{action}", headers=HX, follow_redirects=False)


def _state(html):
    m = re.search(r'data-testid="gift-state"\s+data-state="(\w+)">\s*(.*?)\s*</span>', html, re.S)
    assert m, "no state badge"
    return m.group(1), m.group(2)


def _error(html):
    m = re.search(r'data-testid="gift-error"[^>]*>(.*?)</p>', html, re.S)
    return m.group(1).strip() if m else None


@pytest.fixture
def owner():
    return _create_user("own1", "password123", "Owner One", "admin")


@pytest.fixture
def gifter(owner):
    user = _create_user("gift1", "password123", "Gifter One", "viewer")
    _grant(user["id"])
    return user


@pytest.fixture
def other_gifter(owner):
    user = _create_user("gift2", "password123", "Bea Gifter", "viewer")
    _grant(user["id"])
    return user


@pytest.fixture
def wanted(db, owner):
    item = _insert_item(db, title="Wanted Book", isbn="9780000000101", owned=0, wishlisted=True)
    db.commit()
    return item


# --- 1. a claim -------------------------------------------------------------------

def test_a_gifter_claims_an_unclaimed_item(client, gifter, wanted):
    resp = _post(signed_in(client, gifter), wanted, "claim")

    assert resp.status_code == 200
    assert _claims() == [(1, wanted, gifter["id"])]
    assert resp.text.lstrip().startswith(f'<li id="gift-{wanted}" data-testid="gift-row"')
    assert _state(resp.text) == ("mine", "Claimed by you")
    assert 'data-testid="gift-release"' in resp.text
    assert 'data-testid="gift-claim"' not in resp.text
    assert _error(resp.text) is None


def test_a_repeat_claim_by_the_holder_answers_claimed_by_you(client, gifter, wanted):
    """A retried claim (a double tap, a stale page) is idempotent: the holder
    sees their own claim and no "Someone else claimed this first." (codex-m1).
    The row's control skips the busy-disable on that promise (G188)."""
    session = signed_in(client, gifter)
    assert _post(session, wanted, "claim").status_code == 200

    resp = _post(session, wanted, "claim")

    assert resp.status_code == 200
    assert _error(resp.text) is None
    assert 'data-testid="gift-error"' not in resp.text
    assert _state(resp.text) == ("mine", "Claimed by you")
    assert _claims() == [(1, wanted, gifter["id"])]


# --- 2. two gifters, one item ---------------------------------------------------------

def test_the_second_claimer_is_told_who_won(client, gifter, other_gifter, wanted):
    assert _post(signed_in(client, other_gifter), wanted, "claim").status_code == 200

    resp = _post(signed_in(client, gifter), wanted, "claim")

    assert resp.status_code == 200
    assert _error(resp.text) == "Someone else claimed this first."
    assert _state(resp.text) == ("other", "Claimed by Bea Gifter")
    assert 'data-testid="gift-claim"' not in resp.text
    assert 'data-testid="gift-release"' not in resp.text
    assert _claims() == [(1, wanted, other_gifter["id"])]


def test_a_collision_the_pre_read_missed_still_answers_taken(
        client, gifter, other_gifter, wanted, monkeypatch):
    """The IntegrityError backstop: the physical pre-read is made to miss, so
    the INSERT itself collides. TestClient re-raises a server exception, so the
    200 is also the "never 500" half."""
    with get_db() as db:
        _claim_row(db, wanted, other_gifter["id"])
        db.commit()
    monkeypatch.setattr(gifts, "_claim_holder", lambda db, item_id: None)

    resp = _post(signed_in(client, gifter), wanted, "claim")

    assert resp.status_code == 200
    assert _error(resp.text) == "Someone else claimed this first."
    assert _state(resp.text) == ("other", "Claimed by Bea Gifter")
    assert _claims() == [(1, wanted, other_gifter["id"])]


# --- 3. items that are not on the visible wishlist ---------------------------------------

@pytest.mark.parametrize("kind", ["private", "owned", "trashed", "other_library", "no_such_id"])
def test_a_claim_on_an_item_off_the_visible_wishlist_is_gone(client, gifter, db, kind):
    if kind == "private":
        item = _insert_item(db, title="Secret Wish", isbn="9780000000201", owned=0,
                            wishlisted=True, visibility="private")
    elif kind == "owned":
        item = _insert_item(db, title="Secret Wish", isbn="9780000000202")
    elif kind == "trashed":
        item = _insert_item(db, title="Secret Wish", isbn="9780000000203", owned=0, wishlisted=True)
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item,))
    elif kind == "other_library":
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        item = _insert_item(db, title="Secret Wish", isbn="9780000000204", owned=0,
                            wishlisted=True, household_id=2)
    else:
        item = 987654
    db.commit()

    resp = _post(signed_in(client, gifter), item, "claim")

    assert resp.status_code == 200
    assert "Secret Wish" not in resp.text
    assert f"/item/{item}" not in resp.text
    assert resp.text.lstrip().startswith(f'<li id="gift-{item}" data-testid="gift-hidden"')
    assert _error(resp.text) == "This item is no longer on the wishlist."
    assert "hx-post" not in resp.text
    assert _claims() == []


@pytest.mark.parametrize("action", ["claim", "release"])
def test_an_id_sqlite_cannot_store_is_a_404(client, gifter, action):
    resp = _post(signed_in(client, gifter), 2 ** 63, action)
    assert resp.status_code == 404
    assert _claims() == []


# --- 4. release ----------------------------------------------------------------------

def test_the_claimer_releases_their_claim(client, gifter, wanted):
    with get_db() as db:
        _claim_row(db, wanted, gifter["id"])
        db.commit()

    resp = _post(signed_in(client, gifter), wanted, "release")

    assert resp.status_code == 200
    assert _claims() == []
    assert _state(resp.text) == ("unclaimed", "Unclaimed")
    assert 'data-testid="gift-claim"' in resp.text
    assert _error(resp.text) is None


def test_another_gifter_cannot_release_my_claim(client, gifter, other_gifter, wanted):
    with get_db() as db:
        _claim_row(db, wanted, gifter["id"])
        db.commit()

    resp = _post(signed_in(client, other_gifter), wanted, "release")

    assert resp.status_code == 200
    assert _claims() == [(1, wanted, gifter["id"])]
    assert _error(resp.text) == "You can only release your own claim."
    assert _state(resp.text) == ("other", "Claimed by Gifter One")


def test_releasing_a_claim_whose_item_went_private_answers_empty(client, gifter, db):
    item = _insert_item(db, title="Secret Wish", isbn="9780000000301", owned=0, wishlisted=True)
    _claim_row(db, item, gifter["id"])
    db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (item,))
    db.commit()

    resp = _post(signed_in(client, gifter), item, "release")

    assert resp.status_code == 200
    assert resp.text == ""
    assert _claims() == []


def test_a_refused_release_of_a_hidden_item_names_nothing(client, gifter, other_gifter, db):
    item = _insert_item(db, title="Secret Wish", isbn="9780000000302", owned=0, wishlisted=True)
    _claim_row(db, item, gifter["id"])
    db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (item,))
    db.commit()

    resp = _post(signed_in(client, other_gifter), item, "release")

    assert resp.status_code == 200
    assert "Secret Wish" not in resp.text
    assert resp.text.lstrip().startswith(f'<li id="gift-{item}" data-testid="gift-hidden"')
    assert _error(resp.text) == "You can only release your own claim."
    assert _claims() == [(1, item, gifter["id"])]


# --- 5. everyone else gets an unknown path's 404 ---------------------------------------

@pytest.mark.parametrize("who", ["owner", "member", "viewer"])
@pytest.mark.parametrize("action", ["claim", "release"])
def test_a_non_gifter_gets_an_unknown_paths_404_and_writes_nothing(
        client, owner, gifter, wanted, who, action):
    with get_db() as db:
        if action == "release":
            _claim_row(db, wanted, gifter["id"])
        db.commit()
    before = _claims()
    user = {
        "owner": owner,
        "member": _create_user("mem1", "password123", "Member One", "editor"),
        "viewer": _create_user("view1", "password123", "Viewer One", "viewer"),
    }[who]
    signed_in(client, user)

    got = _post(client, wanted, action)
    unknown = client.post(UNKNOWN_API, headers=HX)

    assert got.status_code == unknown.status_code == 404
    assert got.content == unknown.content == b'{"detail":"Not Found"}'
    assert "hx-trigger" not in {k.lower() for k in got.headers}
    assert _claims() == before


@pytest.mark.parametrize("path", ["/api/gifts/{item_id}/claim", "/api/gifts/{item_id}/release"])
def test_the_gifter_check_is_declared_between_role_and_feature(path):
    from app.main import app
    from app.routers.gifts import require_gifter

    route = next(r for r in app.routes if getattr(r, "path", None) == path)
    calls = [d.call for d in route.dependant.dependencies]
    role = next(i for i, c in enumerate(calls) if hasattr(c, "gate"))
    feature = next(i for i, c in enumerate(calls) if getattr(c, "feature_key", None) == "gifts")
    assert role < calls.index(require_gifter) < feature


# --- 6. the user is deleted mid-request ---------------------------------------------------

def test_a_gifter_deleted_after_auth_gets_401_and_nothing_is_written(
        client, gifter, wanted, ghost_user):
    """The deletion lands before the gate (ghost_user patches `identify`): the
    gate itself answers as for an expired session, not with a 404."""
    signed_in(client, gifter)
    ghost_user(gifter)

    resp = client.post(f"/api/gifts/{wanted}/claim", follow_redirects=False)

    assert resp.status_code == 401
    assert resp.text == "Unauthorized"
    assert _claims() == []


def test_a_gifter_deleted_after_the_gate_gets_401_from_the_locked_re_check(
        client, gifter, wanted):
    """The deletion lands after `require_gifter` and before the route's write,
    so only the in-lock `require_live_user` answers 401 (without it the flag
    re-check would answer 404). HX: the login redirect."""
    from app.main import app
    from app.routers.gifts import require_gifter

    async def _gate_then_delete(request: Request):
        user = await require_gifter(request)
        with get_db() as db:
            db.execute("DELETE FROM users WHERE id = ?", (user["id"],))
        return user

    signed_in(client, gifter)
    app.dependency_overrides[require_gifter] = _gate_then_delete
    try:
        resp = _post(client, wanted, "claim")
    finally:
        app.dependency_overrides.pop(require_gifter, None)

    assert resp.status_code == 401
    assert resp.headers.get("HX-Redirect") == "/login"
    assert _claims() == []


# --- 7. CSRF ---------------------------------------------------------------------------

def test_a_claim_without_the_csrf_token_is_refused(client, gifter, wanted):
    signed_in(client, gifter)
    client.headers.pop("X-CSRF-Token")

    resp = _post(client, wanted, "claim")

    assert resp.status_code == 403
    assert _claims() == []


# --- 8. nothing logs a claim -----------------------------------------------------------

def test_neither_a_claim_nor_a_release_writes_a_log_line(client, gifter, wanted, caplog):
    caplog.set_level(logging.INFO, logger="app")  # G170: else an INFO line could not land
    signed_in(client, gifter)
    with get_db() as db:
        last = db.execute("SELECT COALESCE(MAX(id), 0) FROM log_entries").fetchone()[0]

    assert _post(client, wanted, "claim").status_code == 200
    assert _post(client, wanted, "release").status_code == 200

    with get_db() as db:
        new = db.execute("SELECT module, message FROM log_entries WHERE id > ?", (last,)).fetchall()
    assert [tuple(r) for r in new] == []
    # The instrument works: an INFO line from the router's logger does land.
    logging.getLogger("app.routers.gifts").info("probe-line")
    with get_db() as db:
        assert db.execute("SELECT 1 FROM log_entries WHERE id > ? AND message = 'probe-line'",
                          (last,)).fetchone()


# --- the controls settle their own destination (G54) ---------------------------------

def test_each_control_replaces_its_own_row(client, gifter, other_gifter, db):
    free = _insert_item(db, title="Free", isbn="9780000000401", owned=0, wishlisted=True)
    mine = _insert_item(db, title="Mine", isbn="9780000000402", owned=0, wishlisted=True)
    theirs = _insert_item(db, title="Theirs", isbn="9780000000403", owned=0, wishlisted=True)
    _claim_row(db, mine, gifter["id"])
    _claim_row(db, theirs, other_gifter["id"])
    db.commit()

    html = signed_in(client, gifter).get("/gifts").text

    tags = re.findall(r"<button\b[^>]*>", html, re.S)
    claim = [t for t in tags if 'data-testid="gift-claim"' in t]
    release = [t for t in tags if 'data-testid="gift-release"' in t]
    assert len(claim) == 1 and len(release) == 1  # no button on another's claim
    assert f'hx-post="/api/gifts/{free}/claim"' in claim[0]
    assert f'hx-target="#gift-{free}"' in claim[0]
    assert f'hx-post="/api/gifts/{mine}/release"' in release[0]
    assert f'hx-target="#gift-{mine}"' in release[0]
    for tag in claim + release:
        assert 'hx-swap="outerHTML"' in tag
        # Keyboard focus survives the swap (G188, codex-M2): one stable id per
        # row across Claim/Release, no busy-disable, single-flight.
        assert "data-busy-keep-enabled" in tag
        assert 'hx-sync="this:drop"' in tag
    assert f'id="gift-action-{free}"' in claim[0]
    assert f'id="gift-action-{mine}"' in release[0]
