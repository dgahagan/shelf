"""The Gift ideas page (gift wishlists, T5).

`GET /gifts` serves the active library's wishlist to a viewer whose owner
allowed them to see gift ideas. Anyone else gets the same 404 an unknown path
gets, byte for byte, whether the feature is on or off (decision 11, codex-R7).
Claims are read only through `wishlist_claims_live`.

Seeds commit before any request (G48). One `TestClient` serves every session
here and is re-signed between them (G173). Each seed for library 2 names it
(G200). English assertions run with `SHELF_I18N=off` (G166).
"""

import re

import pytest

from app import household
from app.database import get_db
from app.features import set_feature_enabled
from tests.conftest import _add_member, _create_user, _insert_item, signed_in

UNKNOWN = "/gifts-no-such-page"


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


def _claim(db, item_id, user_id, household_id=1):
    db.execute(
        "INSERT INTO wishlist_claims (household_id, item_id, claimed_by) VALUES (?, ?, ?)",
        (household_id, item_id, user_id),
    )


def _gifts_off():
    with get_db() as db:
        set_feature_enabled(db, "gifts", False)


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


def _rows(html):
    import re
    return re.findall(r'<li id="gift-(\d+)" data-testid="gift-row"', html)


def _state(html, item_id):
    import re
    m = re.search(
        rf'<li id="gift-{item_id}".*?data-testid="gift-state"\s+data-state="(\w+)">\s*(.*?)\s*</span>',
        html, re.S,
    )
    assert m, f"no state badge for item {item_id}"
    return m.group(1), m.group(2)


# --- 1. what the page lists ---------------------------------------------------

def test_a_flagged_viewer_sees_the_visible_wishlist_only(client, gifter, db):
    wanted = _insert_item(db, title="Wanted Book", isbn="9780000000101", owned=0, wishlisted=True)
    owned = _insert_item(db, title="Owned Book", isbn="9780000000102")
    private = _insert_item(db, title="Private Wish", isbn="9780000000103", owned=0,
                           wishlisted=True, visibility="private")
    trashed = _insert_item(db, title="Trashed Wish", isbn="9780000000104", owned=0, wishlisted=True)
    db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (trashed,))
    db.commit()

    resp = signed_in(client, gifter).get("/gifts")

    assert resp.status_code == 200
    assert _rows(resp.text) == [str(wanted)]
    for hidden in (owned, private, trashed):
        assert f'id="gift-{hidden}"' not in resp.text
    assert "Private Wish" not in resp.text and "Trashed Wish" not in resp.text
    assert "Gift ideas" in resp.text


def test_an_empty_wishlist_says_so(client, gifter, db):
    resp = signed_in(client, gifter).get("/gifts")
    assert resp.status_code == 200
    assert 'data-testid="gift-empty"' in resp.text
    assert "Nothing on the wishlist right now." in resp.text


# --- 2. everyone else gets an unknown path's 404 ---------------------------------

@pytest.mark.parametrize("who", ["owner", "member", "viewer"])
def test_a_non_gifter_gets_exactly_an_unknown_paths_404(client, owner, db, who):
    _insert_item(db, title="Wanted Book", isbn="9780000000101", owned=0, wishlisted=True)
    db.commit()
    user = {
        "owner": owner,
        "member": _create_user("mem1", "password123", "Member One", "editor"),
        "viewer": _create_user("view1", "password123", "Viewer One", "viewer"),
    }[who]
    signed_in(client, user)

    got, unknown = client.get("/gifts"), client.get(UNKNOWN)

    assert got.status_code == unknown.status_code == 404
    assert got.content == unknown.content == b'{"detail":"Not Found"}'
    assert "hx-trigger" not in {k.lower() for k in got.headers}


def test_a_stray_flag_on_an_owner_row_opens_nothing(client, owner):
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE household_members SET can_see_wishlist = 1 WHERE user_id = ?", (owner["id"],))
        db.commit()
    signed_in(client, owner)
    got, unknown = client.get("/gifts"), client.get(UNKNOWN)
    # Status first: a 200 carrying the 404's body is the leak (codex-M4).
    assert got.status_code == unknown.status_code == 404
    assert got.content == unknown.content


# --- 3. the feature gate --------------------------------------------------------

def test_with_gifts_off_a_flagged_viewer_gets_the_feature_refusal(client, gifter):
    _gifts_off()
    resp = signed_in(client, gifter).get("/gifts")
    assert resp.status_code == 200
    assert 'data-testid="feature-disabled"' in resp.text
    assert "Gift ideas is turned off on this Shelf." in resp.text
    assert 'data-testid="gifts-page"' not in resp.text


@pytest.mark.parametrize("who", ["owner", "viewer"])
def test_with_gifts_off_a_non_gifter_still_gets_the_unknown_paths_404(client, owner, who):
    """codex-R7: the gifter check runs before the feature gate, so the feature
    being off never tells a non-gifter that the page exists."""
    _gifts_off()
    user = owner if who == "owner" else _create_user("view1", "password123", "Viewer One", "viewer")
    signed_in(client, user)

    got, unknown = client.get("/gifts"), client.get(UNKNOWN)

    assert got.status_code == unknown.status_code == 404
    assert got.content == unknown.content


def test_the_gifter_check_is_declared_between_role_and_feature():
    from app.main import app
    from app.routers.gifts import require_gifter

    route = next(r for r in app.routes if getattr(r, "path", None) == "/gifts")
    calls = [d.call for d in route.dependant.dependencies]
    role = next(i for i, c in enumerate(calls) if hasattr(c, "gate"))
    feature = next(i for i, c in enumerate(calls) if getattr(c, "feature_key", None) == "gifts")
    assert role < calls.index(require_gifter) < feature


# --- 4. claim states --------------------------------------------------------------

def test_each_row_shows_its_claim_state(client, gifter, other_gifter, db):
    mine = _insert_item(db, title="A Mine", isbn="9780000000201", owned=0, wishlisted=True)
    theirs = _insert_item(db, title="B Theirs", isbn="9780000000202", owned=0, wishlisted=True)
    free = _insert_item(db, title="C Free", isbn="9780000000203", owned=0, wishlisted=True)
    _claim(db, mine, gifter["id"])
    _claim(db, theirs, other_gifter["id"])
    db.commit()

    html = signed_in(client, gifter).get("/gifts").text

    assert _rows(html) == [str(mine), str(theirs), str(free)]
    assert _state(html, mine) == ("mine", "Claimed by you")
    assert _state(html, theirs) == ("other", "Claimed by Bea Gifter")
    assert _state(html, free) == ("unclaimed", "Unclaimed")


def test_a_claimer_with_no_display_name_shows_their_username(client, gifter, other_gifter, db):
    item = _insert_item(db, title="Wanted", isbn="9780000000204", owned=0, wishlisted=True)
    _claim(db, item, other_gifter["id"])
    db.execute("UPDATE users SET display_name = '' WHERE id = ?", (other_gifter["id"],))
    db.commit()

    html = signed_in(client, gifter).get("/gifts").text

    assert _state(html, item) == ("other", "Claimed by gift2")


# --- 5. another library's claims ------------------------------------------------

def test_another_librarys_claim_never_shows(client, gifter, db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _add_member(db, gifter["id"], household_id=2, role="viewer")
    db.execute("UPDATE household_members SET can_see_wishlist = 1 WHERE household_id = 2")
    here = _insert_item(db, title="Here", isbn="9780000000301", owned=0, wishlisted=True)
    there = _insert_item(db, title="Over There", isbn="9780000000302", owned=0,
                         wishlisted=True, household_id=2)
    _claim(db, there, gifter["id"], household_id=2)
    # A claim row filed under library 2 that names a library-1 item: the
    # view's own household predicate keeps it off library 1's page.
    _claim(db, here, gifter["id"], household_id=2)
    db.commit()

    html = signed_in(client, gifter).get("/gifts").text

    assert _rows(html) == [str(here)]
    assert "Over There" not in html
    assert _state(html, here) == ("unclaimed", "Unclaimed")


# --- 6. caching -----------------------------------------------------------------

def test_the_page_is_not_cached(client, gifter):
    resp = signed_in(client, gifter).get("/gifts")
    assert resp.headers["cache-control"] == "no-store"


# --- the nav entry, rendered -------------------------------------------------------

def test_the_nav_links_gift_ideas_for_a_gifter_only(client, owner, gifter):
    assert 'data-nav-tab="gifts"' in signed_in(client, gifter).get("/browse").text
    assert 'data-nav-tab="gifts"' not in signed_in(client, owner).get("/browse").text


# --- 7. claims whose item left the wishlist (T7) ---------------------------------

def _gone_ids(html):
    import re
    return re.findall(r'<li id="gift-(\d+)" data-testid="gift-gone-row"', html)


def _claimed(db, title, isbn, user, **kw):
    item = _insert_item(db, title=title, isbn=isbn, owned=0, wishlisted=True, **kw)
    _claim(db, item, user["id"])
    db.commit()
    return item


def test_an_owned_claim_leaves_the_list_and_shows_in_the_gone_group(client, gifter, db):
    from app.services.item_write import update_item_fields
    item = _claimed(db, "Now Owned", "9780000000201", gifter)
    with get_db() as d2:
        update_item_fields(d2, item, {"owned": 1})
        d2.commit()

    html = signed_in(client, gifter).get("/gifts").text

    assert _rows(html) == []
    assert _gone_ids(html) == [str(item)]
    assert 'data-testid="gift-gone"' in html
    assert "Now Owned" in html
    assert f'href="/item/{item}"' in html or f"/item/{item}" in html


def test_a_removed_claim_shows_in_the_gone_group(client, gifter, db):
    from app.services import lists
    item = _claimed(db, "Taken Off", "9780000000202", gifter)
    with get_db() as d2:
        lists.set_membership(d2, "wishlist", [item], False)
        d2.commit()

    html = signed_in(client, gifter).get("/gifts").text

    assert _rows(html) == []
    assert _gone_ids(html) == [str(item)]
    assert "Taken Off" in html


def test_a_private_claim_shows_without_its_title(client, gifter, db):
    from app.services.item_write import update_item_fields
    item = _claimed(db, "SECRET TITLE", "9780000000203", gifter)
    with get_db() as d2:
        update_item_fields(d2, item, {"visibility": "private"})
        d2.commit()

    html = signed_in(client, gifter).get("/gifts").text

    assert _gone_ids(html) == [str(item)]
    assert "An item you claimed is no longer on the wishlist." in html
    assert "SECRET TITLE" not in html
    assert f"/item/{item}" not in html


def test_a_trashed_claim_shows_without_its_title(client, gifter, db):
    from app.services.item_write import trash_item
    item = _claimed(db, "TRASHED TITLE", "9780000000204", gifter)
    with get_db() as d2:
        trash_item(d2, item)
        d2.commit()

    html = signed_in(client, gifter).get("/gifts").text

    assert _gone_ids(html) == [str(item)]
    assert "An item you claimed is no longer on the wishlist." in html
    assert "TRASHED TITLE" not in html
    assert f"/item/{item}" not in html


def test_another_gifters_gone_claim_does_not_show_in_my_group(client, gifter, other_gifter, db):
    from app.services import lists
    item = _claimed(db, "Bea's Gone", "9780000000205", other_gifter)
    with get_db() as d2:
        lists.set_membership(d2, "wishlist", [item], False)
        d2.commit()

    html = signed_in(client, gifter).get("/gifts").text

    assert _gone_ids(html) == []
    assert 'data-testid="gift-gone"' not in html
    assert "Bea's Gone" not in html


def _gone_release(client, gifter, item):
    return signed_in(client, gifter).post(
        f"/api/gifts/{item}/release", data={"source": "gone"},
        headers={"HX-Request": "true"}, follow_redirects=False)


def test_release_from_the_gone_group_deletes_the_claim_and_answers_both_sections(client, gifter, db):
    from app.services import lists
    item = _claimed(db, "Let Go", "9780000000206", gifter)
    with get_db() as d2:
        lists.set_membership(d2, "wishlist", [item], False)
        d2.commit()

    resp = _gone_release(client, gifter, item)

    assert resp.status_code == 200
    assert resp.text.count('hx-swap-oob="true"') == 2
    assert 'id="gift-live-section"' in resp.text and 'id="gift-gone-section"' in resp.text
    assert 'data-testid="gift-empty"' in resp.text  # the wishlist is empty
    assert f'id="gift-{item}"' not in resp.text
    with household.household_scope(None), get_db() as d3:
        assert d3.execute("SELECT COUNT(*) FROM wishlist_claims").fetchone()[0] == 0


def test_gone_release_of_an_item_back_on_the_wishlist_lands_in_the_live_section(client, gifter, db):
    from app.services import lists
    item = _claimed(db, "Came Back", "9780000000220", gifter)
    with get_db() as d2:
        lists.set_membership(d2, "wishlist", [item], False)
        d2.commit()
    with get_db() as d2:
        lists.set_membership(d2, "wishlist", [item], True)
        d2.commit()

    resp = _gone_release(client, gifter, item)

    assert resp.status_code == 200
    live, gone = resp.text.split('id="gift-gone-section"')
    assert f'id="gift-{item}"' in live
    assert 'data-testid="gift-claim"' in live
    assert 'data-testid="gift-empty"' not in live
    assert f'id="gift-{item}"' not in gone
    assert "gift-gone-row" not in gone


def test_a_refused_gone_release_still_renders_both_sections_and_toasts(client, gifter, other_gifter, db):
    from app.services import lists
    item = _claimed(db, "Not Mine", "9780000000221", other_gifter)
    with get_db() as d2:
        lists.set_membership(d2, "wishlist", [item], False)
        d2.commit()

    resp = _gone_release(client, gifter, item)

    assert resp.status_code == 200
    assert resp.text.count('hx-swap-oob="true"') == 2
    assert "You can only release your own claim." in resp.headers["HX-Trigger"]


def test_the_gone_release_button_sends_source_and_swaps_nothing(client, gifter, db):
    from app.services import lists
    item = _claimed(db, "Wired", "9780000000222", gifter)
    with get_db() as d2:
        lists.set_membership(d2, "wishlist", [item], False)
        d2.commit()

    html = signed_in(client, gifter).get("/gifts").text

    tag = [t for t in re.findall(r"<button\b[^>]*>", html, re.S) if 'data-testid="gift-release"' in t][0]
    assert """hx-vals='{"source": "gone"}'""" in tag
    assert 'hx-swap="none"' in tag
    assert "hx-target" not in tag


def test_both_lists_read_one_snapshot(client, gifter, db, monkeypatch):
    """An item taken off the wishlist between the page's two reads lands in
    one list, never both: the route reads them in one transaction (codex-B2).
    The removal commits on a second connection right after `wishlist` runs."""
    from app.services import gifts, lists
    item = _claimed(db, "Mid Read", "9780000000210", gifter)
    real = gifts.wishlist

    def wishlist_then_remove(conn):
        out = real(conn)
        with get_db() as d2:
            lists.set_membership(d2, "wishlist", [item], False)
            d2.commit()
        return out

    monkeypatch.setattr(gifts, "wishlist", wishlist_then_remove)

    html = signed_in(client, gifter).get("/gifts").text

    assert _rows(html) == [str(item)]
    assert _gone_ids(html) == []
    assert html.count(f'id="gift-{item}"') == 1
