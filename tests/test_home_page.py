"""User-facing coverage for Shelf's collection Home page."""

from tests.conftest import _insert_item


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
    assert 'data-testid="home-recent-items"' in html


def test_reading_strips_list_own_items_with_see_all_links(admin_client, admin_user, db):
    reading = _insert_item(db, title="Mid Book", media_type="book", owned=1, isbn="9780000000002")
    wanted = _insert_item(db, title="Queued Book", media_type="book", owned=1, isbn="9780000000003")
    _insert_item(db, title="Unmarked Book", media_type="book", owned=1, isbn="9780000000004")
    _mark(db, admin_user, reading, "reading")
    _mark(db, admin_user, wanted, "want_to_read")

    html = admin_client.get("/").text
    in_progress = html.split('data-testid="home-in-progress"')[1].split("</section>")[0]
    up_next = html.split('data-testid="home-up-next"')[1].split("</section>")[0]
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
