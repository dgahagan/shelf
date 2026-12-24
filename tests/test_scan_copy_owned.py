"""An unowned duplicate offers no "+ Another copy", and the route refuses it too."""

import pytest

from tests.conftest import _insert_item
from tests.test_duplicate_card import FAMILIES, WITH_MODES, _drive

ADD_COPY = 'data-testid="scan-add-copy"'
# The three duplicate-card labels are exclusive: the state picks exactly one.
OWNED_LABEL = "Already in collection"
WISHLIST_LABEL = "On your wishlist"
UNOWNED_LABEL = "In your collection, not marked owned"
LABELS = (OWNED_LABEL, WISHLIST_LABEL, UNOWNED_LABEL)


def _labels(text):
    return [label for label in LABELS if label in text]


@pytest.mark.parametrize("family", FAMILIES)
def test_an_owned_duplicate_offers_another_copy(family, editor_client, db, monkeypatch):
    seed, post, _log, uses_mp = FAMILIES[family]
    seed(db)
    db.commit()

    resp = _drive(editor_client, post, "add", uses_mp, monkeypatch)

    assert resp.context["status"] == "duplicate"
    assert ADD_COPY in resp.text
    assert _labels(resp.text) == [OWNED_LABEL]


@pytest.mark.parametrize("family", WITH_MODES)
def test_a_wishlisted_duplicate_offers_no_copy(family, editor_client, db, monkeypatch):
    seed, post, _log, uses_mp = FAMILIES[family]
    seed(db, owned=0, wishlisted=True)
    db.commit()

    resp = _drive(editor_client, post, "wishlist", uses_mp, monkeypatch)

    assert resp.context["status"] == "duplicate"
    assert ADD_COPY not in resp.text
    assert _labels(resp.text) == [WISHLIST_LABEL]


def test_an_unowned_unwishlisted_duplicate_says_so(editor_client, db):
    seed, post, _log, _mp = FAMILIES["isbn-scan"]
    seed(db, owned=0, wishlisted=False)
    db.commit()

    resp = post(editor_client, "wishlist")

    assert resp.context["status"] == "duplicate"
    assert ADD_COPY not in resp.text
    assert _labels(resp.text) == [UNOWNED_LABEL]


def test_the_route_refuses_an_unowned_item(editor_client, db):
    item_id = _insert_item(db, title="Wish", isbn="9780441013593", owned=0, wishlisted=True)
    db.commit()

    resp = editor_client.post(f"/api/items/{item_id}/scan-copy", data={"code": "9780441013593"})

    assert resp.status_code == 200
    assert 'data-scan-status="error"' in resp.text
    assert "not owned yet" in resp.text
    assert db.execute("SELECT COUNT(*) FROM copies_live WHERE item_id = ?", (item_id,)).fetchone()[0] == 0


def _post(client, item_id):
    return client.post(f"/api/items/{item_id}/scan-copy", data={"code": "9780441013593"})


def test_another_copy_after_the_only_copy_left_adds_one_copy(editor_client, db):
    from app.services import item_copies
    item_id = _insert_item(db, title="Parted", isbn="9780441013593", owned=1)
    only = item_copies.insert_copy(db, {"item_id": item_id, "copy_number": 1, "is_primary": 1})
    item_copies.depart_copy(db, only, on="2026-12-20", reason="donated", note=None)
    db.commit()

    resp = _post(editor_client, item_id)

    assert resp.context["status"] == "copy_added"
    assert db.execute("SELECT COUNT(*) FROM copies_live WHERE item_id = ?", (item_id,)).fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM item_copies WHERE item_id = ?", (item_id,)).fetchone()[0] == 2


def test_another_copy_on_an_owned_item_that_never_had_one_adds_two(editor_client, db):
    item_id = _insert_item(db, title="Never", isbn="9780441013593", owned=1)
    db.commit()

    _post(editor_client, item_id)

    assert db.execute("SELECT COUNT(*) FROM copies_live WHERE item_id = ?", (item_id,)).fetchone()[0] == 2
