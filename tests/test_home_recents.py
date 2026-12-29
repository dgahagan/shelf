"""Home's native links and the extra Recently added cards in the same response."""

import re

import pytest

from tests.conftest import _insert_item


def _check_row(client, ids, prefix=""):
    response = client.get("/")
    assert response.status_code == 200
    assert [row["id"] for row in response.context["recent_items"]] == ids[:24]
    section = response.text.split("<section data-recent-shelf", 1)[1].split("</section>", 1)[0]
    assert f'href="{prefix}/browse?sort=newest"' in section and "See more" in section
    if not ids:
        assert "No items yet." in section and "Start scanning" in section
        assert "home-recent-row" not in section and "home-recents.js" not in section
        return section

    native, extra = section.split(f'<template data-recent-total="{min(24, len(ids))}">')
    assert 'id="home-recent-row"' in native and 'data-testid="home-recent-items"' in native
    assert "hidden data-recent-controls" in native and native.count('aria-controls="home-recent-row"') == 2
    assert f'src="{prefix}/static/js/home-recents.js" defer' in extra
    for part, expected in ((native, ids[:8]), (extra.split("</template>")[0], ids[8:24])):
        assert re.findall(r'data-recent-item="(\d+)"', part) == [str(n) for n in expected]
        assert re.findall(r'href="([^"]*/item/\d+)"', part) == [f"{prefix}/item/{n}" for n in expected]
    return section


@pytest.mark.parametrize("count", [0, 1, 8, 9, 24, 25])
def test_recent_additions_keep_timestamp_then_id_order(admin_client, db, count):
    ids = [_insert_item(db, title=f"Addition {n}", isbn=None,
                        created_at="2026-04-02" if n == 0 else "2026-04-01") for n in range(count)]
    db.commit()
    _check_row(admin_client, ids[:1] + ids[:0:-1])


def test_hidden_items_neither_take_places_nor_enter_the_template(viewer_client, db):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    ids = [_insert_item(db, title=f"Public {n}", isbn=None, created_at="2026-04-01") for n in range(25)]
    for title, fields in [("Private", {"visibility": "private"}), ("Elsewhere", {"household_id": 2}),
                          ("Discarded", {"deleted_at": "2026-04-04"})]:
        _insert_item(db, title=f"Hidden {title}", authors=f"Secret {title}", isbn=None,
                     created_at="2026-04-03", **fields)
    db.commit()
    section = _check_row(viewer_client, ids[::-1])
    assert "Hidden " not in section and "Secret " not in section and "Public 0" not in section


def test_ninth_card_uses_the_same_mounted_links_art_and_caption(admin_client, db, with_base_path):
    ninth = _insert_item(db, title="Side A </template>", authors="Side B", isbn=None, media_type="vinyl",
                         wishlisted=True, owned=0, cover_path="covers/record.jpg", created_at="2026-04-01")
    ids = [_insert_item(db, title=f"Current {n}", isbn=None, created_at="2026-04-02") for n in range(8)]
    db.commit()
    section = _check_row(admin_client, ids[::-1] + [ninth], with_base_path)
    extra = section.split("<template ", 1)[1].split("</template>", 1)[0]
    assert f'src="{with_base_path}/covers/record.jpg"' in extra and 'loading="lazy"' in extra
    assert 'data-cover-shape="square"' in extra and "Wishlist" in extra
    assert "Side A &lt;/template&gt;" in extra and "Side B · Vinyl" in extra


def test_the_reading_strips_still_stop_at_eight(viewer_client, db):
    for status in ("reading", "want_to_read"):
        for n in range(10):
            _insert_item(db, title=f"{status} {n}", isbn=None, reading_status=status)
    db.commit()
    response = viewer_client.get("/")
    assert response.status_code == 200 and len(response.context["recent_items"]) == 20
    assert len(response.context["in_progress_items"]) == len(response.context["want_to_items"]) == 8
