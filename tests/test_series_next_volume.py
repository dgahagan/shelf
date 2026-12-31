"""The reader's next volume in a series (#316): the rule, the card and the page."""
import pytest

from app import household
from app.config import STATUS_MEDIA_TYPES
from app.database import get_db
from app.services import item_write, up_next
from app.services.series_list import _KINDS, card_volume, next_volume
from tests.conftest import _insert_item


def _vol(position, status=None, label=None, media_type="book", owned=1, wishlisted=0, title=None):
    return {"series_position": position, "series_label": label, "reading_status": status,
            "media_type": media_type, "owned": owned, "wishlisted": wishlisted,
            "title": title or f"V{label or position}"}


def _pick(*items):
    found = card_volume(list(items))
    return found and (found["item"]["title"], found["current"], found["missing"])


@pytest.mark.parametrize("items, expected", [
    ([], None),
    # Not started: there is nothing to continue.
    ([_vol(1), _vol(2)], None),
    ([_vol(1, "want_to_read")], None),
    ([_vol(1, "read"), _vol(2)], ("V2", False, None)),
    ([_vol(1, "read"), _vol(2, "want_to_read")], ("V2", False, None)),
    # In progress wins over paused, and both over the next unread one.
    ([_vol(1, "read"), _vol(2, "reading"), _vol(3)], ("V2", True, None)),
    ([_vol(1, "paused"), _vol(2, "reading")], ("V2", True, None)),
    ([_vol(1, "paused"), _vol(2)], ("V1", True, None)),
    # An earlier skipped volume is not next; an abandoned one is passed over.
    ([_vol(1), _vol(2, "read"), _vol(3)], ("V3", False, None)),
    ([_vol(1, "read"), _vol(2, "dnf"), _vol(3)], ("V3", False, None)),
    ([_vol(1, "dnf"), _vol(2)], None),
    # A hole right before the next volume is named; an older hole is not.
    ([_vol(1, "read"), _vol(2, "read"), _vol(4)], ("V4", False, 3)),
    ([_vol(1, "read"), _vol(3, "read"), _vol(4)], ("V4", False, None)),
    ([_vol(1, "read"), _vol(1.5), _vol(3)], ("V1.5", False, None)),
    # All read, or nothing left with a number.
    ([_vol(1, "read"), _vol(2, "read")], None),
    ([_vol(1, "read"), _vol(None)], None),
    ([_vol(None, "read"), _vol(1)], None),
    # The same place twice, once read: an audiobook heard is a volume done.
    ([_vol(1, "read"), _vol(1), _vol(2)], ("V2", False, None)),
    ([_vol(1, "read"), _vol(2), _vol(2, "read"), _vol(3)], ("V3", False, None)),
    # The natural order: 3.9 is before 3.10, and 44a before 44b.
    ([_vol(3.9, "read"), _vol(3.1, label="3.10")], ("V3.10", False, None)),
    ([_vol(44, "read", "44a"), _vol(44, None, "44b")], ("V44b", False, None)),
])
def test_next_volume(items, expected):
    assert _pick(*items) == expected


@pytest.mark.parametrize("items, expected", [
    # A paused volume with a finished one past it, or beside it, was left behind.
    ([_vol(1, "paused"), *(_vol(n, "read") for n in (2, 3, 4, 5)), _vol(6)], ("V6", False, None)),
    ([_vol(1, "paused"), *(_vol(n, "read") for n in (2, 3, 4, 5))], None),
    ([_vol(1, "read"), _vol(2, "paused"), _vol(3)], ("V2", True, None)),
    ([_vol(2, "read", media_type="audiobook"), _vol(2, "paused"), _vol(3)], ("V3", False, None)),
    # A volume in progress always wins, and of several the furthest.
    ([_vol(1, "reading"), _vol(2, "read"), _vol(3)], ("V1", True, None)),
    ([_vol(1, "reading"), _vol(2), _vol(3, "reading")], ("V3", True, None)),
    ([_vol(1, "paused"), _vol(2), _vol(3, "paused")], ("V3", True, None)),
    # Each kind has its own numbers and its own progress; books are asked first.
    ([_vol(1, "read"), _vol(2, media_type="dvd", title="Film"), _vol(2, media_type="video_game", title="Game"),
      _vol(3)], ("V3", False, 2)),
    ([_vol(5, "read", media_type="dvd"), _vol(1), _vol(6)], None),
    ([_vol(1, "read"), _vol(1, "read", media_type="dvd"), _vol(2, media_type="dvd", title="Film 2")],
     ("Film 2", False, None)),
    ([_vol(1, "read", media_type="board_game"), _vol(2, media_type="board_game")], ("V2", False, None)),
    # Music and magazines carry no status, so they are never next.
    ([_vol(1, "read"), _vol(2, media_type="cd")], None),
    ([_vol(1, "read"), _vol(2, media_type="magazine")], None),
    # The same number twice: the owned one, then the wishlisted one.
    ([_vol(1, "read"), _vol(2, owned=0, wishlisted=1, title="A wish"),
      _vol(2, media_type="ebook", title="B owned")], ("B owned", False, None)),
    ([_vol(1, "read"), _vol(2, owned=0, title="A neither"), _vol(2, owned=0, wishlisted=1, title="B wish")],
     ("B wish", False, None)),
    # Numbers below 1 are never missing.
    ([_vol(-1, "read"), _vol(2)], ("V2", False, 1)),
])
def test_next_volume_by_kind_and_progress(items, expected):
    assert _pick(*items) == expected


@pytest.mark.parametrize("odd", ["1-3", "inf", "\u0663"])
@pytest.mark.parametrize("status", [None, "read"])
@pytest.mark.parametrize("at", [0, 1, 2], ids=["first", "between", "last"])
def test_a_position_stored_as_text_changes_nothing(odd, status, at):
    items = [_vol(1, "read"), _vol(3)]
    expected = next_volume(items)
    assert expected["missing"] == 2
    assert next_volume(items[:at] + [_vol(odd, status)] + items[at:]) == expected


def test_every_type_with_a_status_is_in_one_kind():
    assert sorted(t for kind in _KINDS for t in kind) == sorted(STATUS_MEDIA_TYPES)


def test_following_is_there_beside_the_current_volume():
    """A list of books to pack needs what comes after the one being read."""
    two, three, ebook = _vol(2, "reading"), _vol(3, owned=0), _vol(3, media_type="ebook")
    assert next_volume([_vol(1, "read"), two, three, ebook, _vol(4)]) == {
        "current": two, "following": [ebook, three], "missing": None, "at": 3}


def test_the_kind_picks_which_items_count():
    films = [_vol(1, "read", media_type="dvd"), _vol(3, media_type="dvd")]
    items = [_vol(1, "reading"), _vol(2), *films]
    assert next_volume(items, kind={"dvd"}) == {
        "current": None, "following": [films[1]], "missing": 2, "at": 3}


def _saga(db, **status):
    ids = [_insert_item(db, title=f"Saga {n}", isbn=f"97890000031{n}0", series_name="Saga",
                        series_position=n, **status.get(f"v{n}", {})) for n in (1, 2, 4)]
    db.commit()
    return ids


def test_card_and_page_show_the_next_volume(admin_client, db):
    ids = _saga(db, v1={"reading_status": "read"}, v2={"reading_status": "read"})
    for path in ("/series", "/series/Saga"):
        page = admin_client.get(path).text
        line = page.split('data-testid="series-next-volume"')[1].split("</p>")[0]
        assert "Next for you:" in line
        assert f'/item/{ids[2]}?from=series' in line and "#4 Saga 4" in line
        assert "#3 is missing" in line
    # One control, so one id: on the page, never on the list.
    assert admin_client.get("/series/Saga").text.count('<div id="up-next-control"') == 1
    assert 'id="up-next-control"' not in admin_client.get("/series").text


@pytest.mark.parametrize("position", ["two", ""])
def test_a_position_that_is_not_a_number_is_never_next(admin_client, db, position):
    """An old row can hold text in the REAL column. It answered 500 on both pages."""
    ids = _saga(db, v1={"reading_status": "read"})[:2]
    db.execute("DELETE FROM items WHERE series_position = 4")
    db.execute("UPDATE items SET series_position = ? WHERE id = ?", (position, ids[1]))
    db.commit()
    stored = db.execute("SELECT typeof(series_position) FROM items_live WHERE id = ?", (ids[1],)).fetchone()[0]
    assert stored == "text"
    for path in ("/series", "/series/Saga"):
        page = admin_client.get(path)
        assert page.status_code == 200, path
        assert "Saga 2" in page.text and "series-next-volume" not in page.text, path


def test_an_unstarted_series_shows_nothing(admin_client, db):
    _saga(db)
    assert "series-next-volume" not in admin_client.get("/series").text
    page = admin_client.get("/series/Saga")
    assert page.status_code == 200 and "series-next-volume" not in page.text


def test_a_volume_in_progress_offers_no_up_next_button(admin_client, db):
    _saga(db, v1={"reading_status": "reading"})
    page = admin_client.get("/series/Saga").text
    assert "You are on:" in page and "#1 Saga 1" in page
    assert "up-next-toggle" not in page


def test_the_line_has_a_block_of_its_own_under_the_header_row(admin_client, db):
    """In the wrapping header row, a long title pushed the actions menu down."""
    _saga(db, v1={"reading_status": "read"})
    for path in ("/series", "/series/Saga"):
        page = admin_client.get(path).text
        assert (page.index('data-testid="series-actions"') < page.index('data-testid="series-next-volume"')
                < page.index('data-testid="rename-input"')), path


def test_a_volume_in_progress_leaves_no_empty_control(admin_client, db):
    """The control's root takes the wrapper's negative margin, and the synopsis
    then lay over the line."""
    ids = _saga(db, v1={"reading_status": "reading"})
    page = admin_client.get("/series/Saga").text
    assert "You are on:" in page
    assert 'id="up-next-control"' not in page and "-mb-3" not in page
    # The same series with a next volume has both, so the names above are right.
    db.execute("UPDATE user_item_state SET reading_status = 'read' WHERE item_id = ?", (ids[0],))
    db.commit()
    page = admin_client.get("/series/Saga").text
    assert 'id="up-next-control"' in page and "-mb-3" in page


def test_a_paused_volume_offers_the_button(admin_client, db):
    ids = _saga(db, v1={"reading_status": "paused"})
    page = admin_client.get("/series/Saga").text
    assert "You are on:" in page
    assert f'hx-post="/api/items/{ids[0]}/up-next"' in page


def test_a_volume_you_do_not_own_says_so(admin_client, db):
    _insert_item(db, title="One", isbn="9789000003110", series_name="Saga", series_position=1, reading_status="read")
    _insert_item(db, title="Two", isbn="9789000003120", series_name="Saga", series_position=2, owned=0)
    db.commit()
    for path in ("/series", "/series/Saga"):
        line = admin_client.get(path).text.split('data-testid="series-next-volume"')[1].split("</p>")[0]
        assert "(Not owned)" in line, path


def test_the_link_and_the_button_carry_the_base_path(admin_client, db, with_base_path):
    ids = _saga(db, v1={"reading_status": "read"})
    page = admin_client.get("/series/Saga").text
    line = page.split('data-testid="series-next-volume"')[1].split("</p>")[0]
    assert f'href="{with_base_path}/item/{ids[1]}?from=series"' in line
    assert f'hx-post="{with_base_path}/api/items/{ids[1]}/up-next"' in page


def test_the_card_carries_the_next_position_only_for_a_next_volume(admin_client, db):
    """`seriesCard` hides the line when an earlier volume is added (codex-R1)."""
    ids = _saga(db, v1={"reading_status": "read"}, v2={"reading_status": "read"})
    for path in ("/series", "/series/Saga"):
        assert 'data-next-position="4.0"' in admin_client.get(path).text, path
    db.execute("UPDATE user_item_state SET reading_status = 'reading' WHERE item_id = ?", (ids[1],))
    db.commit()
    for path in ("/series", "/series/Saga"):
        page = admin_client.get(path).text
        assert "You are on:" in page and "data-next-position" not in page, path


def test_the_card_says_when_the_line_is_not_about_a_book(admin_client, db):
    """`seriesCard` hides a film's line when a book is added: books come first."""
    films = [_insert_item(db, title=f"Film {n}", isbn=None, media_type="dvd", series_name="Saga",
                          series_position=n, **({"reading_status": "read"} if n == 1 else {})) for n in (1, 2)]
    db.commit()
    for path in ("/series", "/series/Saga"):
        assert 'data-next-other="1"' in admin_client.get(path).text, path
    db.execute("UPDATE user_item_state SET reading_status = 'reading' WHERE item_id = ?", (films[0],))
    db.commit()
    for path in ("/series", "/series/Saga"):
        page = admin_client.get(path).text
        assert "You are on:" in page and 'data-next-other="1"' in page, path
    _saga(db, v1={"reading_status": "read"})
    for path in ("/series", "/series/Saga"):
        page = admin_client.get(path).text
        assert "#2 Saga 2" in page and "data-next-other" not in page, path


def test_the_line_and_the_button_describe_one_moment(admin_client, admin_user, db, monkeypatch):
    """G228: a paused, queued volume is resumed elsewhere between the two reads.
    That takes it off the queue, so a mixed answer offered to add a volume that
    is already in progress."""
    ids = _saga(db, v1={"reading_status": "paused"})
    admin_client.post(f"/api/items/{ids[0]}/up-next", data={"queued": "1"})
    real, raced = up_next.control, []

    def control_after_a_rival(conn, item):
        if not raced:
            raced.append(item["reading_status"])
            with household.household_scope(1), household.user_scope(admin_user["id"]), get_db() as rival:
                item_write.update_item_fields(rival, ids[0], {"reading_status": "reading"})
                rival.commit()
        return real(conn, item)

    monkeypatch.setattr(up_next, "control", control_after_a_rival)
    first = admin_client.get("/series/Saga")
    assert raced == ["paused"] and first.status_code == 200
    assert "Remove from Up Next" in first.text
    # The rival did commit: the next answer shows it.
    second = admin_client.get("/series/Saga").text
    assert "You are on:" in second and "up-next-control" not in second


def test_a_wishlisted_next_volume_says_so(admin_client, db):
    _insert_item(db, title="One", isbn="9789000003110", series_name="Saga", series_position=1, reading_status="read")
    _insert_item(db, title="Two", isbn="9789000003120", series_name="Saga", series_position=2, owned=0, wishlisted=True)
    db.commit()
    line = admin_client.get("/series").text.split('data-testid="series-next-volume"')[1].split("</p>")[0]
    assert "(Wishlist)" in line


def test_each_member_sees_their_own(admin_user, viewer_user, viewer_client, db):
    """The status is the reader's own, so another member's reading shows nothing."""
    _saga(db, v1={"reading_status": "read", "state_user": admin_user["id"]})
    assert "series-next-volume" not in viewer_client.get("/series").text
    _insert_item(db, title="Saga 0", isbn="9789000003190", series_name="Saga", series_position=0,
                 reading_status="read", state_user=viewer_user["id"])
    db.commit()
    assert "Saga 1" in viewer_client.get("/series").text.split("series-next-volume")[1].split("</p>")[0]


def test_a_private_volume_reads_as_missing_and_is_never_named(viewer_user, viewer_client, db):
    """A viewer cannot see #2, so for them the series has a hole there."""
    mine = {"state_user": viewer_user["id"], "reading_status": "read"}
    _insert_item(db, title="First", isbn="9789000003110", series_name="Saga", series_position=1, **mine)
    _insert_item(db, title="Hidden Middle", isbn="9789000003120", series_name="Saga", series_position=2,
                 visibility="private")
    third = _insert_item(db, title="Third", isbn="9789000003130", series_name="Saga", series_position=3)
    db.commit()
    for path in ("/series", "/series/Saga"):
        page = viewer_client.get(path).text
        line = page.split('data-testid="series-next-volume"')[1].split("</p>")[0]
        assert "#3 Third" in line and "#2 is missing" in line, path
        assert "Hidden Middle" not in page, path
    # The button is a viewer's to press: the list it fills is their own.
    assert f'hx-post="/api/items/{third}/up-next"' in page
    assert viewer_client.post(f"/api/items/{third}/up-next", data={"queued": "1"}).status_code == 200
    assert [tuple(r) for r in db.execute("SELECT user_id, item_id FROM user_up_next")] == [
        (viewer_user["id"], third)]


def test_the_api_does_not_carry_it(admin_client, db):
    from app.routers.api_v1 import SeriesEntry
    assert "next_volume" not in SeriesEntry.model_fields
