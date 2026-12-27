"""User-facing coverage for Shelf's collection Home page."""

import json
import re

import pytest

from app import version
from app.database import get_db, set_setting
from app.services import update_check
from tests.conftest import _create_reader, _create_user, _insert_item, signed_in
from tests.test_update_check import BROKEN_ANSWERS


def test_root_renders_home_instead_of_redirecting_to_browse(admin_client):
    response = admin_client.get("/", follow_redirects=False)
    assert response.status_code == 200
    assert "<h1" in response.text
    assert ">Home<" in response.text
    assert 'data-testid="home-summary"' in response.text


def test_home_links_to_browse_without_replacing_it(admin_client):
    html = admin_client.get("/").text
    assert 'href="/browse"' in html
    assert "Browse collection" in html
    assert admin_client.get("/browse").status_code == 200


def test_home_renders_summary_and_recent_items(admin_client, db):
    first = _insert_item(db, title="Older Item", media_type="book", owned=1)
    second = _insert_item(db, title="Newest Item", media_type="dvd", owned=0, wishlisted=True)
    db.execute(
        "UPDATE items SET created_at = '2026-01-01 00:00:00' WHERE id = ?",
        (first,),
    )
    db.execute(
        "UPDATE items SET created_at = '2026-01-02 00:00:00' WHERE id = ?",
        (second,),
    )
    db.commit()

    html = admin_client.get("/").text
    assert "Newest Item" in html
    assert "Older Item" in html
    assert 'data-testid="home-recent-items"' in html
    assert 'data-testid="home-media-types"' in html
    assert "Wishlist" in html


def test_viewer_home_does_not_offer_scan_action(viewer_client):
    html = viewer_client.get("/").text
    assert "Browse collection" in html
    assert "Statistics" in html
    assert "Scan item" not in html


def test_unauthenticated_root_still_uses_existing_login_redirect(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code in (302, 303, 307)
    assert response.headers["location"] in ("/login", "/setup")


def _mark(db, user, item_id, status):
    db.execute(
        "INSERT INTO user_item_state (user_id, item_id, reading_status) VALUES (?, ?, ?)",
        (user["id"], item_id, status),
    )
    db.commit()


def test_reading_strips_absent_when_nothing_is_marked(admin_client, db):
    _insert_item(db, title="Plain Item", media_type="book", owned=1, isbn="9780000000001")
    db.commit()
    html = admin_client.get("/").text
    assert 'data-testid="home-in-progress"' not in html
    assert 'data-testid="home-up-next"' not in html
    assert 'data-testid="home-want-to"' not in html
    assert 'data-testid="home-recent-items"' in html


def test_reading_strips_list_own_items_with_see_all_links(admin_client, admin_user, db):
    reading = _insert_item(db, title="Mid Book", media_type="book", owned=1, isbn="9780000000002")
    wanted = _insert_item(db, title="Queued Book", media_type="book", owned=1, isbn="9780000000003")
    _insert_item(db, title="Unmarked Book", media_type="book", owned=1, isbn="9780000000004")
    _mark(db, admin_user, reading, "reading")
    _mark(db, admin_user, wanted, "want_to_read")

    html = admin_client.get("/").text
    in_progress = html.split('data-testid="home-in-progress"')[1].split("</section>")[0]
    up_next = html.split('data-testid="home-want-to"')[1].split("</section>")[0]
    assert "Mid Book" in in_progress and "Queued Book" not in in_progress
    assert "Queued Book" in up_next and "Mid Book" not in up_next
    assert "Unmarked Book" not in in_progress + up_next
    assert 'href="/browse?reading_status=reading"' in html
    assert 'href="/browse?reading_status=want_to_read"' in html
    assert 'data-testid="home-recent-items"' in html
    assert "Unmarked Book" in html.split('data-testid="home-recent-items"')[1]


def test_in_progress_dvd_caption_reads_watching(admin_client, admin_user, db):
    dvd = _insert_item(db, title="Film Night", media_type="dvd", owned=1)
    _mark(db, admin_user, dvd, "reading")
    html = admin_client.get("/").text
    in_progress = html.split('data-testid="home-in-progress"')[1].split("</section>")[0]
    assert "Watching" in in_progress


def test_browse_reading_status_filter_narrows_to_marked_items(admin_client, admin_user, db):
    reading = _insert_item(db, title="Mid Book", media_type="book", owned=1, isbn="9780000000005")
    _insert_item(db, title="Idle Book", media_type="book", owned=1, isbn="9780000000006")
    _mark(db, admin_user, reading, "reading")
    html = admin_client.get("/browse?reading_status=reading").text
    assert "Mid Book" in html
    assert "Idle Book" not in html


# --- the reading goal row ---------------------------------------------------------

def _goal_put(user, value, year, household_id=1):
    from app.database import get_db
    with get_db() as db:
        db.execute("INSERT INTO user_settings (user_id, key, value) VALUES (?, ?, ?)",
                   (user["id"], f"reading_goal.{household_id}.{year}", value))


def _goal_year():
    from app.routers import pages
    return pages._today().year


def test_home_shows_the_goal_row_above_in_progress(admin_client, admin_user, db):
    book = _insert_item(db, title="Mid Book", media_type="book", owned=1, isbn="9780000000011")
    _mark(db, admin_user, book, "reading")
    _insert_item(db, title="Done", media_type="book", isbn=None, reading_status="read",
                 date_finished=f"{_goal_year()}-01-02")
    db.commit()
    _goal_put(admin_user, "3", _goal_year())
    html = admin_client.get("/").text
    assert 'data-testid="home-reading-goal"' in html
    row = html.split('data-testid="home-reading-goal"')[1].split("</a>")[0]
    assert f"1 of 3 books in {_goal_year()}" in row
    assert "Goal reached" not in row
    assert html.index('data-testid="home-reading-goal"') < html.index('data-testid="home-in-progress"')


def test_home_row_says_goal_reached(admin_client, admin_user, db):
    _insert_item(db, title="Done", media_type="book", isbn=None, reading_status="read",
                 date_finished=f"{_goal_year()}-01-02")
    db.commit()
    _goal_put(admin_user, "1", _goal_year())
    assert "Goal reached" in admin_client.get("/").text


def test_home_row_is_absent_with_no_goal(admin_client):
    assert 'data-testid="home-reading-goal"' not in admin_client.get("/").text


def test_home_row_is_absent_for_last_years_goal(admin_client, admin_user):
    _goal_put(admin_user, "30", _goal_year() - 1)
    assert 'data-testid="home-reading-goal"' not in admin_client.get("/").text


def test_home_row_is_absent_for_another_members_goal(admin_client, admin_user, viewer_user):
    from tests.conftest import signed_in
    _goal_put(admin_user, "30", _goal_year())
    signed_in(admin_client, viewer_user)
    assert 'data-testid="home-reading-goal"' not in admin_client.get("/").text


def test_home_row_is_absent_with_statistics_off(admin_client, admin_user):
    from app.database import get_db
    from app.features import set_feature_enabled
    _goal_put(admin_user, "30", _goal_year())
    assert 'data-testid="home-reading-goal"' in admin_client.get("/").text
    with get_db() as db:
        set_feature_enabled(db, "stats", False)
    assert 'data-testid="home-reading-goal"' not in admin_client.get("/").text


def test_guide_card_shows_to_a_server_admin_with_an_empty_library(admin_client):
    html = admin_client.get("/").text
    assert 'data-testid="home-guide-card"' in html
    assert 'href="/settings/guide"' in html


def test_guide_card_shows_to_a_server_admin_who_is_only_a_viewer(server_admin_viewer_client):
    assert 'data-testid="home-guide-card"' in server_admin_viewer_client.get("/").text


def test_guide_card_is_absent_for_an_editor(editor_client):
    assert 'data-testid="home-guide-card"' not in editor_client.get("/").text


def test_guide_card_is_absent_for_a_viewer(viewer_client):
    assert 'data-testid="home-guide-card"' not in viewer_client.get("/").text


def test_guide_card_is_absent_for_an_owner_who_is_not_a_server_admin(owner_only_client):
    assert 'data-testid="home-guide-card"' not in owner_only_client.get("/").text


def test_guide_card_goes_when_the_library_holds_an_item(admin_client, db):
    _insert_item(db, title="First Item", media_type="book", owned=1)
    db.commit()
    assert 'data-testid="home-guide-card"' not in admin_client.get("/").text


# --- A newer version of Shelf ---

CARD = 'data-testid="home-update-card"'


def _found(number="999.0.0"):
    """The check is on, and GitHub's last answer was this version."""
    with get_db() as db:
        set_setting(db, "update_check", "1")
        set_setting(db, "update_check_answer", json.dumps({"version": number, "notes": "- New"}))


@pytest.mark.parametrize("fixture", ["admin_client", "server_admin_viewer_client"])
def test_the_update_card_shows_to_a_server_admin(request, fixture):
    client = request.getfixturevalue(fixture)
    assert CARD not in client.get("/").text
    _found()
    html = client.get("/").text
    card = html.split(CARD)[1].split("</form>")[0]
    assert f"Shelf 999.0.0 is available. You run {version.current().number}." in card
    assert 'href="/settings/version#updates"' in card and "What is new" in card
    assert 'href="https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md"' in card
    # An empty library shows both cards, this one first.
    assert html.index("<h1") < html.index(CARD) < html.index('data-testid="home-guide-card"')


@pytest.fixture
def notices(monkeypatch):
    """Every call of `home_notice`, which still answers."""
    calls = []
    real = update_check.home_notice

    def recorded(*args):
        calls.append(args)
        return real(*args)

    monkeypatch.setattr(update_check, "home_notice", recorded)
    return calls


@pytest.mark.parametrize("fixture", ["owner_only_client", "editor_client", "viewer_client"])
def test_nobody_else_sees_the_update_card(request, fixture, notices):
    client = request.getfixturevalue(fixture)
    _found()
    assert CARD not in client.get("/").text
    assert notices == []


def test_the_update_card_is_away_while_reading_as_someone(admin_client, admin_user, notices):
    reader = _create_reader("Mia", guardians=(admin_user["id"],))
    _found()
    admin_client.cookies.set("shelf_reading_as", str(reader))
    assert CARD not in admin_client.get("/").text
    assert notices == []
    admin_client.cookies.delete("shelf_reading_as")
    assert CARD in admin_client.get("/").text
    assert len(notices) == 1


def test_dismissing_the_update_card(admin_client, admin_user):
    second = _create_user("second", "password123", "Second", "admin")
    _found()
    form = re.search(r'<form method="post" action="(/settings/version/dismiss)">\s*'
                     r'<input type="hidden" name="(\w+)" value="([^"]*)">', admin_client.get("/").text)
    resp = admin_client.post(form[1], data={form[2]: form[3]}, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/"
    assert CARD not in admin_client.get("/").text
    assert 'data-testid="updates-notice"' in admin_client.get("/settings/version").text
    signed_in(admin_client, second)
    assert CARD in admin_client.get("/").text

    signed_in(admin_client, admin_user)
    _found("999.0.1")
    assert CARD in admin_client.get("/").text


def test_a_version_found_by_hand_waits_for_the_daily_check(admin_client, update_check_calls):
    """A press leaves its answer and no switch row."""
    _found()
    with get_db() as db:
        db.execute("DELETE FROM settings WHERE key = 'update_check'")
    html = admin_client.get("/").text
    assert 'data-testid="home-summary"' in html and CARD not in html
    with get_db() as db:
        update_check.set_enabled(db, True)
    assert CARD in admin_client.get("/").text
    assert update_check_calls == []


@pytest.mark.parametrize("value", BROKEN_ANSWERS)
def test_a_broken_stored_answer_leaves_home_whole(admin_client, value):
    with get_db() as db:
        set_setting(db, "update_check", "1")
        set_setting(db, "update_check_answer", value)
    resp = admin_client.get("/")
    assert resp.status_code == 200 and CARD not in resp.text
