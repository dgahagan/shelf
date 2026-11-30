"""Covers are served only to the household that owns them (Households 1a, T13).

`/covers/{name}` replaces the StaticFiles mount: `<id>.jpg` is served when
the item is this household's and its stored `cover_path` names that file.
"""

import os

import pytest

from app import household
from app.auth import create_token
from app.database import get_db
from tests.conftest import _create_user

JPEG = b"\xff\xd8\xff\xe0" + b"\x02" * 3000


def _with_cover(hid, upc, *, trashed=False):
    from app.services import covers

    with household.household_scope(None), get_db() as db:
        item = db.execute(
            "INSERT INTO items (title, upc, household_id) VALUES ('Covered', ?, ?) RETURNING id",
            (upc, hid),
        ).fetchone()[0]
        path = covers.store_cover(f"{item}.jpg", JPEG)
        db.execute("UPDATE items SET cover_path = ? WHERE id = ?", (path, item))
        if trashed:
            db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (item,))
    return item


@pytest.fixture
def h2():
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")


@pytest.fixture
def h2_client(client, h2):
    user = _create_user("second", "password123", "Second", "admin")
    with get_db() as db:
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (user["id"],))
    client.cookies.set("access_token", create_token(
        user["id"], user["username"], user["role"], user["display_name"]))
    return client


def test_another_households_cover_is_a_404(h2_client):
    theirs = _with_cover(1, "000000000201")
    mine = _with_cover(2, "000000000202")
    assert h2_client.get(f"/covers/{theirs}.jpg").status_code == 404
    assert h2_client.get(f"/covers/{mine}.jpg").status_code == 200
    assert h2_client.get(f"/api/v1/items/{theirs}/cover").status_code == 404


def test_a_trashed_cover_is_served_to_its_own_household_only(admin_client, h2):
    mine = _with_cover(1, "000000000203", trashed=True)
    theirs = _with_cover(2, "000000000204", trashed=True)
    assert admin_client.get(f"/covers/{mine}.jpg").status_code == 200
    assert admin_client.get(f"/covers/{theirs}.jpg").status_code == 404


def test_another_households_share_link_does_not_reach_this_cover(admin_client, h2):
    theirs = _with_cover(1, "000000000205")
    with household.household_scope(None), get_db() as db:
        db.execute(
            "INSERT INTO share_links (token, scope, household_id) VALUES ('h2-token', 'collection', 2)")
    admin_client.cookies.clear()
    assert admin_client.get(f"/share/h2-token/cover/{theirs}").status_code == 404


@pytest.mark.parametrize("path", [
    "/covers/1.png", "/covers/..%2Fshelf.db", "/covers/%2e%2e%2f1.jpg",
    "/covers/abc.jpg", "/covers/1.jpg/extra",
])
def test_bad_names_are_404(admin_client, path):
    _with_cover(1, "000000000206")
    assert admin_client.get(path).status_code == 404


def test_head_answers_200_with_no_body(admin_client):
    item = _with_cover(1, "000000000207")
    resp = admin_client.head(f"/covers/{item}.jpg")
    assert resp.status_code == 200
    assert resp.content == b""


def test_a_file_whose_row_has_no_cover_path_is_404(admin_client):
    from app.services import covers

    item = _with_cover(1, "000000000208")
    with household.household_scope(None), get_db() as db:
        db.execute("UPDATE items SET cover_path = NULL WHERE id = ?", (item,))
    assert (covers.COVERS_DIR / f"{item}.jpg").is_file()
    assert admin_client.get(f"/covers/{item}.jpg").status_code == 404


def test_a_symlink_out_of_the_directory_is_404(admin_client, tmp_path):
    from app.services import covers

    item = _with_cover(1, "000000000209")
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(JPEG)
    target = covers.COVERS_DIR / f"{item}.jpg"
    target.unlink()
    os.symlink(outside, target)
    assert admin_client.get(f"/covers/{item}.jpg").status_code == 404


def test_a_preview_is_served_to_any_session(admin_client):
    from app.services import covers

    covers.store_cover("preview_9780441172719.jpg", JPEG)
    assert admin_client.get("/covers/preview_9780441172719.jpg").status_code == 200
