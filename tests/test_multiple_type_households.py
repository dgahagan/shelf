"""Multiple-type reads keep the native active-library and token boundaries.

Both libraries contain otherwise-matching live rows and the same ISBN/tag name.
Rows, facets and labels therefore cannot pass isolation checks by matching nothing.
"""

import re

import pytest

from app import household
from app.database import get_db
from app.services import api_tokens, browse_counts, browse_query, item_write
from tests.conftest import _add_member, _create_user, _write_state, signed_in


@pytest.fixture(params=["owner", "member", "viewer"])
def scoped_catalogue(client, request):
    role = request.param
    gate_role = household.MEMBER_TO_GATE[role]
    user = _create_user("multireader", "password123", "Multi Reader", gate_role)
    with get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second library')")
        db.execute("UPDATE users SET is_server_admin = 0 WHERE id = ?", (user["id"],))
        _add_member(db, user["id"], household_id=2, role=role)

    libraries = {}
    for hid in (1, 2):
        marker = f"PRIVATE-L{hid}"
        with household.household_scope(hid), get_db() as db:
            loc = db.execute(
                "INSERT INTO locations (name, household_id) VALUES (?, ?) RETURNING id",
                (marker + "-Shelf", hid),
            ).fetchone()[0]
            shared_tag = db.execute(
                "INSERT INTO tags (name, household_id) VALUES ('Shared multi tag', ?) RETURNING id",
                (hid,),
            ).fetchone()[0]
            private_tag = db.execute(
                "INSERT INTO tags (name, household_id) VALUES (?, ?) RETURNING id",
                (marker + "-Tag", hid),
            ).fetchone()[0]
            borrower = db.execute(
                "INSERT INTO borrowers (name, household_id) VALUES (?, ?) RETURNING id",
                (marker + "-Borrower", hid),
            ).fetchone()[0]
            ids = {}
            for kind in ("book", "dvd", "video_game", "cd"):
                ids[kind] = item_write.insert_item(
                    db, title=f"Scoped match {marker} {kind}", media_type=kind,
                    isbn="9780000000026" if kind == "book" else None,
                    authors=marker + "-Creator", source=f"library_{hid}",
                    location_id=loc, language="eng",
                )
                # Reading status is per user since Households 2b.
                _write_state(db, user["id"], ids[kind], {"reading_status": "read"})
                db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)",
                           (ids[kind], shared_tag))
            db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)",
                       (ids["book"], private_tag))
            db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)",
                       (ids["book"], borrower))
            platform = marker + "-Platform"
            # Two holdings on one game must not inflate rows or facet counts.
            for suffix in ("a", "b"):
                db.execute(
                    "INSERT INTO romm_records (romm_id, item_id, platform_id) VALUES (?, ?, ?)",
                    (f"{hid}-{suffix}", ids["video_game"], platform),
                )
            trashed = item_write.insert_item(
                db, title=f"Scoped match {marker} trashed", media_type="book",
                source=f"library_{hid}", location_id=loc,
            )
            assert item_write.trash_item(db, trashed)
            author = db.execute("SELECT id FROM authors WHERE name = ?",
                                (marker + "-Creator",)).fetchone()[0]
            libraries[hid] = {
                "ids": ids, "location": loc, "author": author,
                "platform": platform, "marker": marker, "trashed": trashed,
            }
    signed_in(client, user)
    return {"client": client, "user": user, "libraries": libraries}


def _html_ids(text):
    return list(dict.fromkeys(int(value) for value in re.findall(r'\bdata-item-id="(\d+)"', text)))


def _switch(client, hid):
    response = client.post(f"/api/libraries/{hid}/switch", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/"


@pytest.mark.parametrize("active", [1, 2, None], ids=["first", "second", "unscoped"])
def test_multi_type_rows_and_every_facet_are_scoped_and_read_only(scoped_catalogue, active):
    values = browse_query.read_values({
        "media_types_filter": "book,dvd,video_game", "q": "Scoped match", "sort": "title_asc",
    })
    with household.household_scope(active), household.user_scope(scoped_catalogue["user"]["id"]), \
            get_db() as db:
        before = db.total_changes
        page = browse_query.page(db, values, page=1, per_page=50)
        counts = browse_counts.filter_counts(db, values, page.total)
        assert db.total_changes == before
    if active is None:
        assert page.total == 0 and page.rows == [] and page.tags_by_item == {}
        for key in ("type_counts", "source_counts", "location_counts",
                    "romm_platform_counts", "romm_platform_labels"):
            assert counts[key] == {}
        assert counts["reading_status_counts"] == {"unread": 0}
        assert counts["locations"] == [] and counts["type_total"] == 0
        return

    own = scoped_catalogue["libraries"][active]
    expected = {own["ids"][kind] for kind in ("book", "dvd", "video_game")}
    assert {row["id"] for row in page.rows} == expected and page.total == 3
    assert counts["filtered_total"] == 3
    assert counts["type_counts"] == {kind: 1 for kind in ("book", "dvd", "video_game", "cd")}
    assert counts["type_total"] == 4
    assert counts["source_counts"] == {f"library_{active}": 3}
    assert counts["location_counts"] == {own["location"]: 3}
    assert [row["id"] for row in counts["locations"]] == [own["location"]]
    assert counts["reading_status_counts"] == {"read": 3, "unread": 0}
    assert counts["romm_platform_counts"] == {own["platform"]: 1}
    assert set(counts["romm_platform_labels"]) == {own["platform"]}
    assert counts["owned_count"] == 3 and counts["wishlist_count"] == counts["neither_count"] == 0
    assert counts["no_location_count"] == 0
    assert counts["player_counts"] == counts["play_time_counts"] == {}
    assert not counts["has_player_filter"] and not counts["has_play_time_filter"]
    book = next(row for row in page.rows if row["id"] == own["ids"]["book"])
    assert book["location_name"] == own["marker"] + "-Shelf"
    assert book["lent_to"] == own["marker"] + "-Borrower"
    assert set(page.tags_by_item[book["id"]]) == {
        "Shared multi tag", own["marker"] + "-Tag",
    }


@pytest.mark.parametrize("active", [1, 2])
@pytest.mark.parametrize("path", ["/browse", "/api/search", "/api/v1/items"])
def test_three_readers_follow_the_library_switch_with_matching_foreign_rows(scoped_catalogue, active, path):
    client = scoped_catalogue["client"]
    _switch(client, active)
    own = scoped_catalogue["libraries"][active]
    foreign = scoped_catalogue["libraries"][3 - active]
    response = client.get(path, params={
        "media_types_filter": "book,dvd", "q": "Scoped match", "sort": "title_asc",
        "tag": "Shared multi tag", "language": "eng",
    })
    assert response.status_code == 200
    assert own["marker"] in response.text and foreign["marker"] not in response.text
    expected = [own["ids"][kind] for kind in ("book", "dvd")]
    if path == "/api/v1/items":
        body = response.json()
        assert [row["id"] for row in body["items"]] == expected
        assert body["total"] == 2 and body["has_more"] is False
    else:
        assert _html_ids(response.text) == expected
        assert re.search(r'id="collection-count"[^>]*>\s*\(2\)', response.text)
        assert response.text.count('id="multi-type-filter"') == 1


@pytest.mark.parametrize("name", ["location_filter", "author_filter", "romm_platform", "source_filter", "tag"])
@pytest.mark.parametrize("path", ["/browse", "/api/search", "/api/v1/items"])
def test_foreign_filter_values_cannot_broaden_the_selected_union(scoped_catalogue, name, path):
    client = scoped_catalogue["client"]
    _switch(client, 1)
    foreign = scoped_catalogue["libraries"][2]
    value = {
        "location_filter": str(foreign["location"]), "author_filter": str(foreign["author"]),
        "romm_platform": foreign["platform"], "source_filter": "library_2",
        "tag": foreign["marker"] + "-Tag",
    }[name]
    response = client.get(path, params={
        "media_types_filter": "book,dvd,video_game", "q": "Scoped match", name: value,
    })
    assert response.status_code == 200
    if path == "/api/v1/items":
        assert response.json()["items"] == [] and response.json()["total"] == 0
    else:
        assert _html_ids(response.text) == []
        # The submitted value may be echoed; no foreign title or loan may be.
        assert "Scoped match " + foreign["marker"] not in response.text
        assert foreign["marker"] + "-Borrower" not in response.text
        assert re.search(r'id="collection-count"[^>]*>\s*\(0\)', response.text)


@pytest.mark.parametrize("token_library", [1, 2])
def test_multi_type_api_uses_the_tokens_library_not_the_browser_hint(scoped_catalogue, token_library):
    with get_db() as db:
        created = api_tokens.create(db, scoped_catalogue["user"]["id"], "multi types",
                                    household_id=token_library)
    client = scoped_catalogue["client"]
    client.cookies.clear()
    client.cookies.set(household.LIBRARY_COOKIE, str(3 - token_library))
    response = client.get("/api/v1/items", params={
        "media_types_filter": "book,dvd", "q": "Scoped match", "sort": "title_asc",
    }, headers={"Authorization": f"Bearer {created['token']}"})
    assert response.status_code == 200
    body = response.json()
    own = scoped_catalogue["libraries"][token_library]
    foreign = scoped_catalogue["libraries"][3 - token_library]
    assert [row["id"] for row in body["items"]] == [own["ids"][kind] for kind in ("book", "dvd")]
    assert body["total"] == 2 and body["has_more"] is False
    assert own["marker"] in response.text and foreign["marker"] not in response.text


def test_multi_type_pagination_after_switch_counts_only_the_active_library(scoped_catalogue, monkeypatch):
    from app.routers import pages

    monkeypatch.setattr(pages, "DEFAULT_PAGE_SIZE", 1)
    client = scoped_catalogue["client"]
    for active in (2, 1):
        _switch(client, active)
        own = scoped_catalogue["libraries"][active]
        params = {"media_types_filter": "book,dvd", "q": "Scoped match", "sort": "title_asc"}
        initial = client.get("/browse", params=params)
        assert initial.status_code == 200 and _html_ids(initial.text) == [own["ids"]["book"]]
        assert "media_types_filter=book%2Cdvd" in initial.text
        fragment = client.get("/api/search", params={**params, "page": 2, "per_page": 1})
        assert fragment.status_code == 200 and _html_ids(fragment.text) == [own["ids"]["dvd"]]
        first = client.get("/api/v1/items", params={**params, "page": 1, "per_page": 1}).json()
        second = client.get("/api/v1/items", params={**params, "page": 2, "per_page": 1}).json()
        assert first["total"] == second["total"] == 2
        assert first["has_more"] is True and second["has_more"] is False
        assert [row["id"] for row in first["items"] + second["items"]] == [
            own["ids"]["book"], own["ids"]["dvd"],
        ]
