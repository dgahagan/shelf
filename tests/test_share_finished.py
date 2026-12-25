"""Sharing what you have finished: `finished_by_live` and its account switch.

The rule is in the view: a name shows only for a person who turned sharing on
in this library, only while their status for the item is Read, and only to the
library's owners and members.
"""

import asyncio
import re
import sqlite3
from contextlib import nullcontext
from html import unescape
from unittest.mock import AsyncMock

import pytest

import app.database as database
from app import household
from app.database import MIGRATIONS, SCHEMA, _run_migrations, get_db
from app.services import hardcover as hc
from app.services import invites, membership
from app.services.item_write import update_item_fields
from tests.conftest import (_add_member, _create_reader, _create_user, _insert_item,
                            bootstrap_sql_before, replay_entry, signed_in)

URL = "/api/account/share-finished/"


def _mark(user_id, item_id, *statuses, household_id=1):
    """Give one person these statuses in turn, through the write funnel, so
    that their status and their history agree. Commit the item first."""
    with household.household_scope(household_id), household.user_scope(user_id), get_db() as db:
        for status in statuses:
            update_item_fields(db, item_id, {"reading_status": status})


def _share(user_id, household_id=1, on=True):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        membership.set_share_finished(db, household_id, user_id, on)


@pytest.fixture
def world():
    """Library 1: an owner, a member and a viewer have finished `book`, the
    owner twice; `other` was abandoned by the member and is open for the
    viewer. Library 2 holds the same three people's second book."""
    ids = {name: _create_user(name, "password123", name.title(), role)["id"]
           for name, role in (("owner", "admin"), ("member", "editor"), ("viewer", "viewer"))}
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, ids["owner"], household_id=2, role="viewer")
        _add_member(db, ids["member"], household_id=2, role="owner")
        ids["book"] = _insert_item(db, title="Book", isbn="9780000000101", household_id=1)
        ids["other"] = _insert_item(db, title="Other", isbn="9780000000102", household_id=1)
        ids["second"] = _insert_item(db, title="Second", isbn="9780000000103", household_id=2)
    _mark(ids["owner"], ids["book"], "read", "reading", "read")
    _mark(ids["member"], ids["book"], "read")
    _mark(ids["viewer"], ids["book"], "read")
    _mark(ids["member"], ids["other"], "dnf")
    _mark(ids["viewer"], ids["other"], "reading")
    for name in ("owner", "member"):
        _mark(ids[name], ids["second"], "read", household_id=2)
    return ids


def _names(world, item, reader, household_id=1, public=False):
    with household.household_scope(household_id), \
            household.user_scope(world[reader] if reader else None), \
            (household.public_scope() if public else nullcontext()), get_db() as db:
        return membership.finished_by(db, world[item])


def test_nobody_is_named_until_they_turn_it_on(world):
    assert _names(world, "book", "owner") == []
    _share(world["member"])
    assert _names(world, "book", "owner") == ["Member"]
    _share(world["owner"])
    _share(world["viewer"])
    # The owner finished it twice and is named once.
    with get_db() as db:
        assert db.execute(
            "SELECT COUNT(*) FROM user_reads WHERE user_id = ? AND item_id = ? "
            "AND outcome = 'finished'", (world["owner"], world["book"])).fetchone()[0] == 2
    assert _names(world, "book", "member") == ["Member", "Owner", "Viewer"]


def test_turning_it_off_hides_it_at_once(world):
    _share(world["member"])
    _share(world["member"], on=False)
    assert _names(world, "book", "owner") == []


def test_only_finished_items_are_shared(world):
    for name in ("owner", "member", "viewer"):
        _share(world[name])
    assert _names(world, "other", "owner") == []


def test_viewers_public_pages_and_strangers_read_nothing(world):
    _share(world["member"])
    assert _names(world, "book", "viewer") == []
    assert _names(world, "book", None) == []
    assert _names(world, "book", "owner", public=True) == []
    assert _names(world, "book", None, public=True) == []
    assert _names(world, "book", "owner", household_id=None) == []


def test_the_role_alone_keeps_a_viewer_out(world):
    """`sees_private` is 0 for a viewer and would hide a missing role test, so
    force it open here: the role must be enough by itself (G108)."""
    _share(world["member"])
    for reader, expected in (("viewer", []), ("member", ["Member"])):
        with household.household_scope(1), household.user_scope(world[reader]), get_db() as db:
            db.execute("UPDATE temp._scope SET sees_private = 1")
            assert membership.finished_by(db, world["book"]) == expected


def test_it_covers_one_library_only(world):
    _share(world["owner"], household_id=1)
    assert _names(world, "second", "member", household_id=2) == []
    _share(world["owner"], household_id=2)
    assert _names(world, "second", "member", household_id=2) == ["Owner"]
    # Library 2's item is not named from library 1.
    assert _names(world, "second", "member", household_id=1) == []


def test_a_trashed_item_and_a_member_who_left_show_nothing(world):
    _share(world["member"])
    _share(world["viewer"])
    with household.household_scope(None), get_db() as db:
        membership_rows = "DELETE FROM household_members WHERE user_id = ? AND household_id = 1"
        db.execute(membership_rows, (world["viewer"],))
    assert _names(world, "book", "owner") == ["Member"]
    with household.household_scope(1), get_db() as db:
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (world["book"],))
    assert _names(world, "book", "owner") == []


def test_the_switch_and_the_item_page(admin_client, admin_user, db):
    item = _insert_item(db, title="Shared Book", isbn="9780000000104")
    db.commit()
    _mark(admin_user["id"], item, "read")
    assert "finished-by" not in admin_client.get(f"/item/{item}").text
    page = admin_client.get("/account").text
    assert 'data-testid="share-finished-1"' in page

    assert admin_client.post(f"{URL}1", data={"on": "1"}).json()["ok"]
    assert 'data-testid="finished-by"' in admin_client.get(f"/item/{item}").text
    assert admin_client.post(f"{URL}1").json()["ok"]
    assert "finished-by" not in admin_client.get(f"/item/{item}").text


def test_the_switch_reaches_the_callers_own_membership_only(viewer_client, viewer_user, admin_user, db):
    """Another person's id in the request changes nothing."""
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.commit()
    assert viewer_client.post(f"{URL}2", data={"on": "1"}).json()["ok"] is False
    assert viewer_client.post(
        f"{URL}1", data={"on": "1", "user_id": admin_user["id"]}).json()["ok"]
    with get_db() as conn:
        assert membership.share_finished_in(conn, viewer_user["id"]) == {1}
        assert membership.share_finished_in(conn, admin_user["id"]) == set()


def test_reading_as_a_reader_keeps_the_signed_in_persons_view(world):
    """While a guardian reads as a managed reader the scope user is the child.
    Who may see the names still follows the guardian's own role."""
    child = _create_user("child", "password123", "Child", "viewer")["id"]
    _share(world["member"])
    for guardian, expected in (("owner", ["Member"]), ("viewer", [])):
        with household.household_scope(1), \
                household.acting_scope(child, world[guardian]), get_db() as db:
            assert membership.finished_by(db, world["book"]) == expected


# -- The writer -----------------------------------------------------------------


def _flags():
    with get_db() as db:
        return {tuple(r) for r in db.execute(
            "SELECT household_id, user_id FROM household_members WHERE share_finished = 1")}


def test_the_writer_needs_the_callers_transaction(world):
    with get_db() as db, pytest.raises(RuntimeError):
        membership.set_share_finished(db, 1, world["member"], True)
    assert _flags() == set()


def test_a_stranger_and_a_managed_reader_are_refused(world):
    child = _create_reader("Mia", guardians=(world["owner"],))
    for user_id, library in ((child, 1), (world["viewer"], 2), (99999, 1)):
        with pytest.raises(membership.NotAMember):
            _share(user_id, household_id=library)
    assert _flags() == set()


@pytest.mark.parametrize("value", ["", "0", "true", "on", "yes", "1 ", "11"])
def test_only_1_turns_it_on(admin_client, admin_user, value):
    assert admin_client.post(f"{URL}1", data={"on": "1"}).json()["ok"]
    assert _flags() == {(1, admin_user["id"])}
    assert admin_client.post(f"{URL}1", data={"on": value}).json()["ok"]
    assert _flags() == set()


def test_each_reply_names_its_library(admin_client, admin_user, db):
    """Turning one library off must not say that nobody can see."""
    db.execute("INSERT INTO households (id, name) VALUES (2, '100% Ours')")
    db.execute("UPDATE households SET name = 'Home' WHERE id = 1")
    _add_member(db, admin_user["id"], household_id=2, role="viewer")
    db.commit()
    for library, name in ((1, "Home"), (2, "100% Ours")):
        assert admin_client.post(f"{URL}{library}", data={"on": "1"}).json() == {
            "ok": True,
            "message": f"Owners and members of {name} can now see what you have finished."}
    assert admin_client.post(f"{URL}1").json() == {
        "ok": True, "message": "Your name no longer shows in Home."}
    assert _flags() == {(2, admin_user["id"])}
    foreign = admin_client.post(f"{URL}3", data={"on": "1"})
    assert foreign.status_code == 200
    assert foreign.json() == {"ok": False, "message": "You are not in that library"}


def test_a_reader_given_a_sign_in_starts_with_sharing_off(admin_client, admin_user):
    child = _create_reader("Mia", guardians=(admin_user["id"],))
    resp = admin_client.post(f"/api/library/readers/{child}/promote",
                             data={"username": "mia", "password": "a-good-password"},
                             headers={"HX-Request": "true"})
    assert resp.status_code == 200
    assert _flags() == set()
    _share(child)  # a person of their own now, so the switch is theirs
    assert _flags() == {(1, child)}


def _places(html, *testids):
    """Where each stands in the page. Every one must be there exactly once."""
    marks = [f'data-testid="{t}"' if "=" not in t else t for t in testids]
    assert [html.count(m) for m in marks] == [1] * len(marks)
    return [html.index(m) for m in marks]


def test_the_line_stands_between_the_status_and_up_next(admin_client, admin_user, db):
    book = _insert_item(db, title="Shared Book", isbn="9780000000105")
    # Somebody else finished the CD, so it has no status section for this reader.
    cd = _insert_item(db, title="Shared CD", media_type="cd")
    db.commit()
    member = _create_user("member", "password123", "Mina Member", "editor")["id"]
    _mark(admin_user["id"], book, "read")
    _mark(member, cd, "read")
    _share(member)
    assert admin_client.post(f"{URL}1", data={"on": "1"}).json()["ok"]
    html = admin_client.get(f"/item/{book}").text
    status, line, up_next = _places(html, 'id="reading-status-section"', "finished-by", '<div id="up-next-control"')
    assert status < line < up_next
    html = admin_client.get(f"/item/{cd}").text
    assert 'id="reading-status-section"' not in html
    up_next, line = _places(html, '<div id="up-next-control"', "finished-by")
    assert up_next < line


def test_the_switch_text_stands_around_the_boxes(admin_client, db):
    """Three pieces, with the boxes after the second. The link names the
    active library, because Browse shows no other."""
    db.execute("UPDATE households SET name = '<b>A</b>' WHERE id = 1")
    db.commit()
    for language, pieces, link in (
            ("en", ("Tick a library to show your name", "If you used Shelf before version 0.103.0",
                    "Your name also appears on items"), "Show my finished items in <b>A</b>"),
            ("de", ("Hake eine Bibliothek an", "Wenn du Shelf schon vor Version 0.103.0",
                    "Dein Name erscheint auch"), "Meine beendeten Einträge in „<b>A</b>“ zeigen")):
        assert admin_client.post("/api/account/language", data={"language": language}).json()["ok"]
        html = admin_client.get("/account").text
        section = html[html.index('data-testid="account-section-share-finished"'):]
        section = section[:section.index("</section>")]
        first, second, third = (section.index(p) for p in pieces)
        check, box = _places(section, "share-finished-check", "share-finished-1")
        assert first < second < check < box < third
        found = re.search(r'<a href="([^"]*)"[^>]*share-finished-check[^>]*>([^<]*)</a>', section)
        assert unescape(found[1]) == "/browse?reading_status=read" and unescape(found[2]) == link
        assert "<b>" not in section


# -- The name follows the status ----------------------------------------------


def _set_status(client, item_id, status):
    r = client.post(f"/api/items/{item_id}/reading-status", data={"status": status})
    assert r.status_code == 200


def _line(client, item_id):
    """The text of the item page's Finished by line, or None."""
    page = client.get(f"/item/{item_id}")
    assert page.status_code == 200
    found = re.search(r'data-testid="finished-by">([^<]*)<', page.text)
    return found and found.group(1)


@pytest.mark.parametrize("media_type", ["book", "dvd", "video_game"])
@pytest.mark.parametrize("after", ["want_to_read", "reading", "paused", "dnf", ""])
def test_a_status_other_than_read_takes_the_name_away(admin_client, db, after, media_type):
    """Each one is reached from Read, so a finished read stays in the history."""
    item = _insert_item(db, title="Tapped", isbn=None, media_type=media_type)
    db.commit()
    assert admin_client.post(f"{URL}1", data={"on": "1"}).json()["ok"]
    assert _line(admin_client, item) is None
    _set_status(admin_client, item, "read")
    assert _line(admin_client, item) == "Finished by Admin User"
    _set_status(admin_client, item, after)
    assert db.execute("SELECT COUNT(*) FROM user_reads WHERE item_id = ? "
                      "AND outcome = 'finished'", (item,)).fetchone()[0] == 1
    assert _line(admin_client, item) is None
    # Finished again: named again.
    _set_status(admin_client, item, "read")
    assert _line(admin_client, item) == "Finished by Admin User"


def test_a_finish_from_before_the_switch_is_named(admin_client, db):
    item = _insert_item(db, title="Old Finish", isbn=None)
    db.commit()
    _set_status(admin_client, item, "read")
    assert _line(admin_client, item) is None
    assert admin_client.post(f"{URL}1", data={"on": "1"}).json()["ok"]
    assert _line(admin_client, item) == "Finished by Admin User"


def test_a_finish_from_the_hardcover_sync_is_named(world, monkeypatch):
    with get_db() as db:
        item = _insert_item(db, title="Synced", isbn=None, hardcover_book_id=7)
    _share(world["member"])
    monkeypatch.setattr(hc, "get_user_id", AsyncMock(return_value=1))
    monkeypatch.setattr(hc, "get_user_books", AsyncMock(return_value=[{
        "hardcover_book_id": 7, "reading_status": "read", "rating": None,
        "reads": [{"id": 1, "started_at": None, "finished_at": "2020-03-02", "precision": None}]}]))
    with household.household_scope(1), household.user_scope(world["member"]):
        assert asyncio.run(hc.sync_reading_statuses("token"))["updated"] == 1
    assert _names({**world, "synced": item}, "synced", "owner") == ["Member"]


def test_two_people_with_one_name_are_both_named(world):
    with get_db() as db:
        db.execute("UPDATE users SET display_name = 'Sam' WHERE id IN (?, ?)",
                   (world["owner"], world["member"]))
    _share(world["owner"])
    _share(world["member"])
    assert _names(world, "book", "owner") == ["Sam", "Sam"]


def test_the_link_to_check_your_items_is_away_while_reading_as_somebody(client, db):
    """The switch shares the adult's items, and Browse would show the reader's."""
    adult = _create_user("adult", "password123", "Adult", "admin")["id"]
    child = _create_reader("Child", 1, [adult])
    page = _as(client, adult).get("/account").text
    assert 'data-testid="share-finished-check"' in page
    page = _as(client, adult, reading_as=child).get("/account").text
    assert "share-finished-check" not in page and 'data-testid="share-finished-1"' in page
    assert 'data-testid="share-finished-check"' in _as(client, adult).get("/account").text


# -- Who sees a name, on the item page itself ----------------------------------

HX = {"HX-Request": "true"}


def _as(client, user_id, library=1, reading_as=None):
    """Sign this person in on the shared client (G173), in that library."""
    for cookie in ("access_token", "shelf_library", "shelf_reading_as"):
        client.cookies.delete(cookie)
    with get_db() as db:
        user = dict(db.execute("SELECT id, username, role, display_name FROM users WHERE id = ?",
                               (user_id,)).fetchone())
    if library != 1:
        client.cookies.set("shelf_library", str(library))
    if reading_as:
        client.cookies.set("shelf_reading_as", str(reading_as))
    return signed_in(client, user)


def _refused(client, item_id):
    """The page is not there for this person: a redirect to Browse."""
    page = client.get(f"/item/{item_id}", follow_redirects=False)
    return page.status_code in (302, 303, 307) and page.headers["location"] == "/browse"


def _ok(resp, status=200):
    assert resp.status_code == status, resp.text
    return resp


def test_the_item_page_names_people_to_owners_and_members_only(client, world):
    for name in ("owner", "member", "viewer"):
        _share(world[name])
    everyone = "Finished by Member, Owner, Viewer"
    assert _line(_as(client, world["owner"]), world["book"]) == everyone
    assert _line(_as(client, world["member"]), world["book"]) == everyone
    assert _line(_as(client, world["viewer"]), world["book"]) is None


def test_a_guardian_sees_what_their_own_role_allows(client, world):
    _share(world["member"])
    child = _create_reader("Mia", guardians=(world["owner"], world["viewer"]))
    # The reader finished it too, and is never named.
    _mark(child, world["book"], "read")
    assert _line(_as(client, world["owner"], reading_as=child), world["book"]) == "Finished by Member"
    assert _line(_as(client, world["viewer"], reading_as=child), world["book"]) is None


def test_a_changed_role_counts_from_the_next_request(client, world):
    _share(world["owner"])
    role = f"/api/library/members/{world['member']}/role"
    assert _line(_as(client, world["member"]), world["book"]) == "Finished by Owner"
    _ok(_as(client, world["owner"]).post(role, data={"role": "viewer"}, headers=HX))
    assert _line(_as(client, world["member"]), world["book"]) is None
    _ok(_as(client, world["owner"]).post(role, data={"role": "member"}, headers=HX))
    assert _line(_as(client, world["member"]), world["book"]) == "Finished by Owner"


def test_a_new_member_sees_past_finishes(client, world):
    _share(world["member"])
    late = _create_user("late", "password123", "Late", "editor")["id"]
    assert _line(_as(client, late), world["book"]) == "Finished by Member"


def _invite(world, role="member"):
    with household.household_scope(None), get_db() as db:
        return invites.create(db, 1, role, created_by=world["owner"])["token"]


def test_opting_out_or_leaving_takes_the_name_away_and_joining_again_starts_off(client, world):
    _share(world["owner"])
    _ok(_as(client, world["member"]).post(f"{URL}1", data={"on": "1"}))
    assert _line(_as(client, world["owner"]), world["book"]) == "Finished by Member, Owner"
    _ok(_as(client, world["member"]).post(f"{URL}1"))
    assert _line(_as(client, world["owner"]), world["book"]) == "Finished by Owner"

    _ok(_as(client, world["member"]).post(f"{URL}1", data={"on": "1"}))
    _ok(client.post("/api/libraries/1/leave", follow_redirects=False), 303)
    assert _line(_as(client, world["owner"]), world["book"]) == "Finished by Owner"
    token = _invite(world)
    _ok(_as(client, world["member"], library=2).post(f"/join/{token}", follow_redirects=False), 303)
    # Back in the library, and the status is still Read: sharing is off.
    assert _line(_as(client, world["member"]), world["book"]) == "Finished by Owner"
    assert _flags() == {(1, world["owner"])}


def test_a_removed_and_a_deleted_person_are_not_named(client, world):
    for name in ("owner", "member", "viewer"):
        _share(world[name])
    owner = _as(client, world["owner"])
    _ok(owner.post(f"/api/library/members/{world['viewer']}/remove", headers=HX))
    assert _line(owner, world["book"]) == "Finished by Member, Owner"
    # The member is the only owner of library 2; give it another first.
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE household_members SET role = 'owner' WHERE household_id = 2 AND user_id = ?",
                   (world["owner"],))
    _ok(owner.delete(f"/api/users/{world['member']}", headers=HX))
    assert _line(owner, world["book"]) == "Finished by Owner"


def test_each_library_is_its_own_on_the_item_page(client, world):
    """The owner shares in library 1 and not in 2; the member the other way round."""
    _share(world["owner"], household_id=1)
    _share(world["member"], household_id=2)
    assert _line(_as(client, world["member"], library=2), world["second"]) == "Finished by Member"
    assert _line(_as(client, world["member"], library=1), world["book"]) == "Finished by Owner"
    # An owner of another library only.
    stranger = _create_user("stranger", "password123", "Stranger", "viewer")["id"]
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (stranger,))
        _add_member(db, stranger, household_id=2, role="owner")
    assert _line(_as(client, stranger, library=2), world["second"]) == "Finished by Member"
    assert _refused(_as(client, stranger, library=2), world["book"])


def test_a_server_admin_outside_the_library_sees_nothing(client, world):
    _share(world["member"])
    with household.household_scope(None), get_db() as db:
        admin = _create_user("root", "password123", "Root", "admin")["id"]
        db.execute("DELETE FROM household_members WHERE user_id = ?", (admin,))
        _add_member(db, admin, household_id=2, role="owner")
    assert _refused(_as(client, admin, library=1), world["book"])
    assert _refused(_as(client, admin, library=2), world["book"])


def test_a_trashed_and_a_private_item(client, world):
    _share(world["member"])
    with household.household_scope(1), get_db() as db:
        db.execute("UPDATE items SET visibility = 'private' WHERE id = ?", (world["book"],))
    assert _line(_as(client, world["owner"]), world["book"]) == "Finished by Member"
    assert _refused(_as(client, world["viewer"]), world["book"])
    with household.household_scope(1), get_db() as db:
        db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (world["book"],))
    assert _refused(_as(client, world["owner"]), world["book"])


# -- Migration 146 -------------------------------------------------------------


@pytest.fixture
def legacy(tmp_path):
    """A database at version 145 with one membership (G98)."""
    conn = sqlite3.connect(str(tmp_path / "legacy.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for version, description, sql in MIGRATIONS:
        if version > 145:
            continue
        try:
            replay_entry(conn, sql)
        except sqlite3.OperationalError:
            pass
        conn.execute("INSERT INTO schema_version (version, description) VALUES (?, ?)",
                     (version, description))
    conn.executescript(bootstrap_sql_before(145))
    conn.execute("INSERT OR IGNORE INTO households (id, name) VALUES (1, 'Home')")
    conn.execute("INSERT INTO users (id, username, password, display_name, role)"
                 " VALUES (1, 'old', 'x', 'Old', 'viewer')")
    conn.execute("INSERT INTO household_members (household_id, user_id, role)"
                 " VALUES (1, 1, 'member')")
    conn.commit()
    yield conn
    conn.close()


def _member_columns(conn):
    return [tuple(r) for r in conn.execute("PRAGMA table_info(household_members)")]


@pytest.mark.parametrize("bootstrap_held_back", [False, True])
def test_an_upgraded_database_matches_a_fresh_one(legacy, db, monkeypatch, bootstrap_held_back):
    """Held back, only the numbered entry can add the column."""
    assert [v for v, d, _ in MIGRATIONS if v == 146] == [146]
    assert "share_finished" not in [c[1] for c in _member_columns(legacy)]
    if bootstrap_held_back:
        monkeypatch.setattr(database, "MIGRATION_TABLES", bootstrap_sql_before(145))
    _run_migrations(legacy)
    assert _member_columns(legacy) == _member_columns(db)
    # cid 0, name 1, type 2, notnull 3, dflt_value 4, pk 5: the last column.
    assert _member_columns(db)[-1][1:] == ("share_finished", "INTEGER", 1, "0", 0)
    assert [tuple(r) for r in legacy.execute(
        "SELECT role, share_finished FROM household_members")] == [("member", 0)]


def test_the_upgrade_gives_every_table_the_columns_of_a_fresh_database(legacy, db):
    """The whole schema, not only the table this release changes."""
    _run_migrations(legacy)

    def shape(conn):
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {t: [tuple(r)[1:] for r in conn.execute(f"PRAGMA table_info({t})")] for t in tables}
    assert shape(legacy) == shape(db)
