"""An editor can find another edition without changing the catalogue."""

import re

import pytest

from app.services import item_write, media_groups


def _item(db, title, authors=None, **fields):
    return item_write.insert_item(db, title=title, authors=authors, **fields)


def test_editor_sees_co_creator_before_the_cut_off_without_linking(editor_client, db):
    source = _item(db, "North Star", "J. Cole, Zoë Day")
    others = [_item(db, f"A Star {i:02}", "J. Cole") for i in range(22)]
    edition = _item(db, "NORTH STAR", "Sam Reed, Zoe Day", media_type="ebook")
    db.commit()

    response = editor_client.get(f"/api/related-media/items/{source}/search", params={"q": "star"})

    assert response.status_code == 200
    ids = re.findall(r'name="other_item_id" value="(\d+)"', response.text)
    assert [int(item_id) for item_id in ids] == [edition, *others[:19]]
    assert response.text.index("NORTH STAR") < response.text.index("A Star 00")
    assert media_groups.related_ids(db, source) == []


def test_multiple_shared_creators_keep_each_result_once_and_ties_stable(db):
    source = _item(db, "Beacon", "Li Wu, Jo Moss - illustrations", subtitle="Home")
    earlier = _item(db, "A Beacon", "Jo Moss")
    different = _item(db, "Beacon", "Li Wu", subtitle="Away")
    partial = _item(db, "Beacon", "Jo Mossley", subtitle="Home")
    ebook = _item(db, "Beacon", "Jo Moss, Li Wu", subtitle="Home", media_type="ebook")
    first = _item(db, "Beacon", "Li Wu", subtitle="Home", media_type="book")
    second = _item(db, "Beacon", "Jo Moss - illustrator", subtitle="Home", media_type="book")

    results = media_groups.search_candidates(db, source, "Beacon")

    assert [row["id"] for row in results] == [first, second, ebook, earlier, different, partial]


@pytest.mark.parametrize(("credit", "other"), [
    (None, None), ("Unknown Artist", "Unknown Artist"), ("Various Artists", "Various Artists"),
    ("Kai Nox - translator", "Kai Nox"), ("Kai Nox", "Kai Nox - narrator"),
    ("J. Cole", "John Cole"),
])
def test_missing_or_incidental_credit_keeps_the_original_order(db, credit, other):
    source = _item(db, "Night", credit)
    earlier = _item(db, "A Night")
    same = _item(db, "Night", other)

    assert [r["id"] for r in media_groups.search_candidates(db, source, "Night")] == [earlier, same]


def test_ranking_stays_inside_the_query_and_the_unlinked_live_catalogue(db):
    source = _item(db, "Port", "Lee Park")
    direct, indirect, trashed, outside, match = [_item(db, "Port", "Lee Park") for _ in range(5)]
    media_groups.link_items(db, source, direct, link_type="related")
    media_groups.link_items(db, direct, indirect, link_type="adaptation")
    for item in (direct, indirect, trashed, match):
        item_write.update_item_fields(db, item, {"series_name": "Voyages"})
    item_write.trash_item(db, trashed)
    earlier = _item(db, "At Sea", "Lee Park", series_name="Voyages")
    before = db.total_changes

    assert [r["id"] for r in media_groups.search_candidates(db, source, "Voyages")] == [match, earlier]
    assert [r["id"] for r in media_groups.search_candidates(db, source, "Lee")] == [outside, match, earlier]
    assert media_groups.search_candidates(db, source, "   ") == []
    assert db.total_changes == before


@pytest.mark.parametrize(("mine", "theirs", "first"), [
    ("A Novel", None, True), (None, "A Novel", True), ("A Novel", "a novel", True),
    ("A Novel", "A Memoir", False),
])
def test_a_subtitle_missing_on_one_side_still_matches(db, mine, theirs, first):
    source = _item(db, "Night", "Lee Park", subtitle=mine)
    earlier = _item(db, "A Night", "Lee Park")
    same = _item(db, "Night", "Lee Park", subtitle=theirs)

    expected = [same, earlier] if first else [earlier, same]
    assert [r["id"] for r in media_groups.search_candidates(db, source, "Night")] == expected
