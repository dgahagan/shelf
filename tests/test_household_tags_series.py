"""Tags, series and release watches behind the household scope (Households 1a, T10; decisions 4, 14).

`tags`, `series_meta` and `release_watches` carry `household_id`; `item_tags`
and `upcoming_releases` do not and are reached through their parents. Tag
and series names are unique per household (Households 1b), so a name another
household owns is simply this household's own row, never shared and never a 500.
"""

from datetime import date
from unittest.mock import AsyncMock, patch

import pytest

from app import household
from app.database import get_db
from app.services import provider_result, release_radar, series_list, tags as tags_svc
from tests.conftest import _create_user, _insert_item


@pytest.fixture
def h2(db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.commit()
    return 2


@pytest.fixture
def h2_client(client, h2):
    from app.auth import create_token

    user = _create_user("second", "password123", "Second", "admin")
    with get_db() as db:
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (user["id"],))
    client.cookies.set("access_token", create_token(
        user["id"], user["username"], user["role"], user["display_name"]))
    return client


def _raw(sql, params=()):
    with household.household_scope(None), get_db() as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


def _tag(db, hid, name):
    return db.execute(
        "INSERT INTO tags (name, household_id) VALUES (?, ?)", (name, hid)).lastrowid


def _tagged(db, hid, title, isbn, tag_id, series=None):
    item = _insert_item(db, title=title, isbn=isbn, household_id=hid, series_name=series)
    db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item, tag_id))
    return item


@pytest.fixture
def world(db, h2):
    """Per household: a tag, a tagged item, a series with meta, a watch and an announcement."""
    w = {}
    for hid, word in ((1, "One"), (2, "Two")):
        tag = _tag(db, hid, f"tag-{word}")
        item = _tagged(db, hid, f"Book {word}", f"97800000001{hid}"[:13] + "", tag, series=f"Saga {word}")
        db.execute("INSERT INTO series_meta (name, description, household_id) VALUES (?, ?, ?)",
                   (f"Saga {word}", f"desc {word}", hid))
        watch = db.execute(
            "INSERT INTO release_watches (series_name, household_id) VALUES (?, ?)",
            (f"Saga {word}", hid)).lastrowid
        up = db.execute(
            "INSERT INTO upcoming_releases (watch_id, hc_book_id, title, release_date) "
            "VALUES (?, ?, ?, date('now', '+5 days'))", (watch, 100 + hid, f"Next {word}")).lastrowid
        w[hid] = {"tag": tag, "item": item, "watch": watch, "up": up, "series": f"Saga {word}"}
    db.commit()
    return w


# --- reads -------------------------------------------------------------------

def test_tag_lists_and_pickers_show_only_the_scoped_household(world):
    with household.household_scope(2), get_db() as db:
        assert [r["name"] for r in tags_svc.get_all_tags(db)] == ["tag-Two"]
        assert [r["name"] for r in tags_svc.get_all_tags(db, media_type="book")] == ["tag-Two"]
        assert [r["name"] for r in tags_svc.list_tags_with_counts(db)] == ["tag-Two"]
        names = [r["name"] for r in tags_svc.suggestion_payload(db) if not r["starter"]]
        assert names == ["tag-Two"]
        assert [r["name"] for r in tags_svc.get_item_tags(db, world[2]["item"])] == ["tag-Two"]
        assert tags_svc.tags_for_items(db, [world[1]["item"], world[2]["item"]]) == {
            world[2]["item"]: ["tag-Two"]}


def test_browse_tag_filter_and_counts_are_the_scoped_households(world, h2_client):
    html = h2_client.get("/browse").text
    assert "tag-Two (1)" in html and "tag-One" not in html
    # Filtering by the other household's tag name finds nothing; its own finds its item.
    assert "Book One" not in h2_client.get("/api/search?tag=tag-One").text
    assert "Book Two" in h2_client.get("/api/search?tag=tag-Two").text


def test_series_page_detail_and_api_show_only_the_scoped_household(world, h2_client):
    with household.household_scope(2), get_db() as db:
        entries = series_list.series_list(db)
    assert [e["name"] for e in entries] == ["Saga Two"]
    assert entries[0].get("description") == "desc Two"
    page = h2_client.get("/series").text
    assert "Saga Two" in page and "Saga One" not in page
    body = h2_client.get("/api/v1/series").json()
    assert [s["name"] for s in body["series"]] == ["Saga Two"]


def test_release_watches_and_upcoming_show_only_the_scoped_household(world, h2_client):
    with household.household_scope(2), get_db() as db:
        assert [r["series_name"] for r in release_radar.select_watches(db, 10)] == ["Saga Two"]
        assert [r["title"] for r in release_radar.visible_rows(db)] == ["Next Two"]
    body = h2_client.get("/api/v1/upcoming").json()
    assert [u["title"] for u in body["upcoming"]] == ["Next Two"]
    page = h2_client.get("/upcoming").text
    assert "Next Two" in page and "Next One" not in page


# --- series writes -----------------------------------------------------------

def test_a_series_upsert_for_a_name_another_household_owns_changes_nothing(world, h2):
    """Households 1b: the name is unique per household, so household 2's
    upserts write its own row; household 1's is byte-identical."""
    from app.routers import series as series_router

    before = _raw("SELECT * FROM series_meta WHERE household_id = 1 ORDER BY name")
    with household.household_scope(2), get_db() as db:
        series_router._upsert_series_description(db, "Saga One", "hijacked", "manual")
        series_router._upsert_series_complete(db, "Saga One", 1)
        series_router._upsert_series_check_row(db, "Saga One", 9, 9, None)
    assert _raw("SELECT * FROM series_meta WHERE household_id = 1 ORDER BY name") == before
    assert _raw("SELECT description, complete FROM series_meta WHERE household_id = 2 AND name = 'Saga One'") == [
        ("hijacked", 1)]


def test_series_meta_gc_and_clear_are_scoped(world, h2_client, db):
    # Household 1's synopsis row survives household 2 clearing the same name.
    before = _raw("SELECT * FROM series_meta WHERE name = 'Saga One'")
    resp = h2_client.post("/api/series/Saga One/description", data={"description": ""})
    assert resp.status_code == 200
    with household.household_scope(2), get_db() as conn:
        from app.database import gc_orphaned_series_meta
        gc_orphaned_series_meta(conn, "Saga One")
    assert _raw("SELECT * FROM series_meta WHERE name = 'Saga One'") == before


def test_rename_and_remove_all_leave_the_other_households_items_alone(db, h2, h2_client):
    one = _insert_item(db, title="One's", isbn="9780000000111", household_id=1, series_name="Shared")
    two = _insert_item(db, title="Two's", isbn="9780000000128", household_id=2, series_name="Shared")
    db.execute("INSERT INTO series_meta (name, description, household_id) VALUES ('Shared', 'mine', 2)")
    db.execute("INSERT INTO release_watches (series_name, household_id) VALUES ('Shared', 1)")
    db.commit()
    snap = lambda: (_raw("SELECT * FROM items WHERE id = ?", (one,)),
                    _raw("SELECT * FROM release_watches"))
    before = snap()

    assert h2_client.post("/api/series/Shared/rename", data={"new_name": "Renamed"}).json()["ok"]
    assert snap() == before
    assert _raw("SELECT series_name FROM items WHERE id = ?", (two,)) == [("Renamed",)]

    h2_client.post("/api/series/Renamed/remove-all")
    h2_client.post("/api/series/Shared/watch", data={"watch": "0"})
    assert snap() == before


def test_watch_and_unwatch_follow_the_household(db, h2, h2_client):
    _insert_item(db, title="Two's", isbn="9780000000128", household_id=2, series_name="Mine")
    db.execute("INSERT INTO release_watches (series_name, household_id) VALUES ('Theirs', 1)")
    db.commit()
    h2_client.post("/api/series/Mine/watch", data={"watch": "1"})
    h2_client.post("/api/series/Theirs/watch", data={"watch": "0"})
    assert _raw("SELECT series_name, household_id FROM release_watches ORDER BY id") == [
        ("Theirs", 1), ("Mine", 2)]


# --- release radar -----------------------------------------------------------

async def test_the_radar_pass_reads_and_writes_only_the_scoped_households_watches(world, h2):
    seen = []

    async def fake(name, token, today=None):
        seen.append(name)
        return provider_result.found("hardcover", [])

    before_one = _raw("SELECT * FROM release_watches WHERE household_id = 1")
    with household.household_scope(2), patch(
            "app.services.hardcover.get_series_upcoming", new=AsyncMock(side_effect=fake)):
        summary = await release_radar.run_pass(
            "tok", cap=10, targets=[], today=date.today())
    assert seen == ["Saga Two"] and summary["checked"] == 1
    assert _raw("SELECT * FROM release_watches WHERE household_id = 1") == before_one
    assert _raw("SELECT checked_at FROM release_watches WHERE household_id = 2")[0][0] is not None


def test_prune_and_dismiss_leave_the_other_households_announcements(db, world, h2_client, h2):
    old = db.execute(
        "INSERT INTO upcoming_releases (watch_id, hc_book_id, title, release_date) "
        "VALUES (?, 900, 'Old One', date('now', '-400 days'))", (world[1]["watch"],)).lastrowid
    db.execute(
        "INSERT INTO upcoming_releases (watch_id, hc_book_id, title, release_date) "
        "VALUES (?, 901, 'Old Two', date('now', '-400 days'))", (world[2]["watch"],))
    db.commit()
    before = _raw("SELECT * FROM upcoming_releases WHERE watch_id = ? ORDER BY id", (world[1]["watch"],))

    with household.household_scope(2), get_db() as conn:
        assert release_radar.prune(conn, date.today()) == 1
    assert _raw("SELECT * FROM upcoming_releases WHERE watch_id = ? ORDER BY id",
                (world[1]["watch"],)) == before

    resp = h2_client.post(f"/api/upcoming/{world[1]['up']}/dismiss")
    assert resp.status_code == 404
    resp = h2_client.post(f"/api/upcoming/{old}/dismiss")
    assert resp.status_code == 404
    assert _raw("SELECT * FROM upcoming_releases WHERE watch_id = ? ORDER BY id",
                (world[1]["watch"],)) == before
    assert h2_client.post(f"/api/upcoming/{world[2]['up']}/dismiss").status_code == 200


# --- tag writes --------------------------------------------------------------

def test_renaming_or_deleting_another_households_tag_changes_nothing(world, h2_client):
    before = _raw("SELECT * FROM tags ORDER BY id")
    tid = world[1]["tag"]
    r = h2_client.post(f"/api/tags/{tid}/update", data={"name": "mine now", "media_type": ""},
                       follow_redirects=False)
    assert r.headers["location"] == "/settings?tag_error=missing"
    r = h2_client.post(f"/api/tags/{tid}/delete", follow_redirects=False)
    assert r.headers["location"] == "/settings?tag_error=missing"
    assert _raw("SELECT * FROM tags ORDER BY id") == before
    assert _raw("SELECT COUNT(*) FROM item_tags WHERE tag_id = ?", (tid,)) == [(1,)]


def test_delete_tag_checks_the_row_before_it_deletes_associations(world, h2):
    before = _raw("SELECT * FROM item_tags ORDER BY item_id")
    with household.household_scope(2), get_db() as db:
        with pytest.raises(tags_svc.TagNotFound):
            tags_svc.delete_tag(db, world[1]["tag"])
    assert _raw("SELECT * FROM item_tags ORDER BY item_id") == before


def test_a_tag_id_from_another_household_cannot_be_garbage_collected(world, h2):
    with household.household_scope(2), get_db() as db:
        db.execute("DELETE FROM item_tags WHERE item_id = ?", (world[1]["item"],))
        tags_svc.gc_orphans(db, [world[1]["tag"]])
    assert _raw("SELECT id FROM tags WHERE id = ?", (world[1]["tag"],)) == [(world[1]["tag"],)]


def test_a_new_tag_is_stamped_with_the_scoped_household(h2):
    with household.household_scope(2), get_db() as db:
        tid = tags_svc.get_or_create_tag(db, "fresh")
    assert _raw("SELECT household_id FROM tags WHERE id = ?", (tid,)) == [(2,)]


def _tag_state():
    return (_raw("SELECT * FROM tags WHERE household_id = 1 ORDER BY id"),
            _raw("SELECT * FROM item_tags WHERE tag_id IN (SELECT id FROM tags WHERE household_id = 1) "
                 "ORDER BY item_id, tag_id"))


def _own_tag(name, item):
    """Household 2's tag row for `name`, and whether `item` carries it."""
    rows = _raw("SELECT id FROM tags WHERE household_id = 2 AND name = ? COLLATE NOCASE", (name,))
    assert len(rows) == 1
    return _raw("SELECT 1 FROM item_tags WHERE item_id = ? AND tag_id = ?", (item, rows[0][0])) == [(1,)]


def test_a_name_another_household_owns_becomes_its_own_row(world, h2):
    with household.household_scope(2), get_db() as db:
        own = tags_svc.get_or_create_tag(db, "TAG-ONE")
        assert db.execute("SELECT household_id FROM tags WHERE id = ?", (own,)).fetchone()[0] == 2
        assert tags_svc.get_or_create_tag(db, "tag-one") == own
        tags_svc.attach_tags(db, world[2]["item"], ["fine", "tag-One"])
        assert db.execute("SELECT 1 FROM tags_live WHERE name = 'fine'").fetchone() is not None
    assert _own_tag("tag-one", world[2]["item"])


def test_the_chip_route_accepts_a_name_another_household_owns(world, h2_client):
    before = _tag_state()
    r = h2_client.post(f"/api/items/{world[2]['item']}/tags", data={"name": "tag-one"})
    assert r.status_code == 200
    assert _own_tag("tag-one", world[2]["item"])
    assert _tag_state() == before


def test_the_bulk_route_accepts_a_name_another_household_owns(world, h2_client):
    before = _tag_state()
    r = h2_client.post("/api/items/bulk-tags", json={
        "item_ids": [world[2]["item"]], "add": ["brand-new", "Tag-One"], "remove": ["tag-Two"]})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert _own_tag("tag-one", world[2]["item"])
    assert _own_tag("brand-new", world[2]["item"])
    assert _tag_state() == before


def test_the_bulk_route_cannot_remove_the_other_households_tag(world, h2_client):
    before = _raw("SELECT * FROM item_tags ORDER BY item_id, tag_id")
    r = h2_client.post("/api/items/bulk-tags", json={
        "item_ids": [world[2]["item"]], "remove": ["tag-One"]})
    assert r.status_code == 200
    assert _raw("SELECT * FROM item_tags ORDER BY item_id, tag_id") == before


def test_default_tags_naming_another_households_tag_file_under_its_own(world, h2):
    from app.services import item_write

    before = _tag_state()
    with household.household_scope(2), get_db() as db:
        with tags_svc.default_tags("tag-One"):
            item = item_write.insert_item(db, title="Filed", isbn="9780306406157", media_type="book")
        assert db.execute("SELECT 1 FROM items_live WHERE title = 'Filed'").fetchone() is not None
    assert _own_tag("tag-one", int(item))
    assert _tag_state() == before


def test_a_csv_row_with_a_tag_another_household_owns_imports(world, h2_client):
    before = _tag_state()
    csv = "title,authors,isbn,tags\nCsv Book,A,9780306406157,tag-One\n"
    r = h2_client.post("/api/import/csv", files={"file": ("a.csv", csv, "text/csv")})
    assert r.status_code < 500
    rows = _raw("SELECT id FROM items WHERE title = 'Csv Book' AND household_id = 2")
    assert len(rows) == 1
    assert _own_tag("tag-one", rows[0][0])
    assert _tag_state() == before


def test_a_board_game_add_with_a_tag_another_household_owns_files(world, h2_client, monkeypatch):
    from app.routers import items_board_games
    from app.services import bgg, covers, provider_result

    async def _lookup_game(bgg_id, token, client, **kwargs):
        return provider_result.found("bgg", {"title": "Zed", "bgg_id": bgg_id, "categories": ["Adventure"]})

    async def _no_cover(item_id, url, client):
        return None

    monkeypatch.setattr(bgg, "lookup_game", _lookup_game)
    monkeypatch.setattr(covers, "_download_to_item", _no_cover)
    monkeypatch.setattr(items_board_games, "_credentials", lambda: ("secret", None))
    with get_db() as db:
        _tag(db, 1, "Adventure")
    before = _tag_state()
    r = h2_client.post("/api/board-games/add", data={"bgg_id": 77})
    assert r.status_code == 200
    rows = _raw("SELECT id FROM items WHERE title = 'Zed' AND household_id = 2")
    assert len(rows) == 1
    assert _own_tag("Adventure", rows[0][0])
    assert _tag_state() == before


def test_the_kids_retire_creates_one_tag_per_household(db, h2):
    from app.database import _retire_kids_book

    a = _insert_item(db, title="K1", isbn="9780000000611", media_type="kids_book", household_id=1)
    b = _insert_item(db, title="K2", isbn="9780000000628", media_type="kids_book", household_id=2)
    db.commit()
    with household.household_scope(None), get_db() as conn:
        _retire_kids_book(conn)
    rows = _raw("SELECT household_id, media_type FROM tags WHERE name = 'Kids' ORDER BY household_id")
    assert rows == [(1, None), (2, None)]  # one per household (Households 1b)
    assert _raw("SELECT media_type FROM items WHERE id IN (?, ?) ORDER BY id", (a, b)) == [
        ("book",), ("book",)]


def test_the_series_page_answers_only_for_the_scoped_households_series(world, h2_client):
    """GET /series/{name} reads through the scoped views: household 1's series
    is not a series here, household 2's own is."""
    assert h2_client.get(f"/series/{world[1]['series']}").status_code == 404
    resp = h2_client.get(f"/series/{world[2]['series']}")
    assert resp.status_code == 200
    assert "Book Two" in resp.text and "Book One" not in resp.text
