"""The reader's next volume in a series (#316): the rule, the card and the page."""
import pytest

from app.services.series_list import next_volume
from tests.conftest import _insert_item


def _vol(position, status=None, label=None):
    return {"series_position": position, "series_label": label, "reading_status": status,
            "title": f"V{label or position}"}


def _pick(*items):
    found = next_volume(list(items))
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


def test_the_api_does_not_carry_it(admin_client, db):
    from app.routers.api_v1 import SeriesEntry
    assert "next_volume" not in SeriesEntry.model_fields
