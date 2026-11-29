"""Every page that shows a series number shows it as typed (#206).

The number used to be formatted by one inline expression copied into eight
templates; it now goes through the `series_number` filter. These tests pin
both halves: no template carries its own copy, and each rendered page shows
the typed label — or the number, when a provider has made the label stale.
"""

from pathlib import Path

from tests.conftest import _insert_item

TEMPLATES = Path(__file__).resolve().parent.parent / "app" / "templates"

# Constructed, so this file does not itself contain the forbidden text (G53).
_FORBIDDEN = "series_position" + "|int if"


def test_no_template_formats_the_series_number_itself():
    offenders = [
        f"{path.relative_to(TEMPLATES)}:{n}"
        for path in TEMPLATES.rglob("*.html")
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if _FORBIDDEN in line
    ]
    assert offenders == []


def _seed(db, title, position, label, **kw):
    item_id = _insert_item(db, title=title, isbn=None, series_name="Saga",
                           series_position=position, **kw)
    db.execute("UPDATE items SET series_label = ? WHERE id = ?", (label, item_id))
    return item_id


def _location(db):
    return db.execute(
        "INSERT INTO locations (name, label) VALUES ('Shelf 1', 'Shelf 1')"
    ).lastrowid


def _place(db, item_id, location_id):
    db.execute(
        "INSERT INTO item_copies (item_id, copy_number, location_id, is_primary) "
        "VALUES (?, 1, ?, 1)",
        (item_id, location_id),
    )


class TestTypedLabelRenders:
    def test_item_detail(self, admin_client, db):
        item_id = _seed(db, "Tenth", 3.1, "3.10")
        db.execute("COMMIT")
        body = admin_client.get(f"/item/{item_id}").text
        assert "#3.10" in body

    def test_browse_list_row(self, admin_client, db):
        _seed(db, "Tenth", 3.1, "3.10")
        db.execute("COMMIT")
        body = admin_client.get("/api/search?view=list&page=1").text
        assert "#3.10" in body

    def test_series_page(self, admin_client, db):
        _seed(db, "Tenth", 3.1, "3.10")
        db.execute("COMMIT")
        body = admin_client.get("/series").text
        assert "#3.10" in body

    def test_share_page(self, admin_client, client, db):
        _seed(db, "Tenth", 3.1, "3.10", owned=1)
        db.execute("COMMIT")
        resp = admin_client.post("/api/share", data={"scope": "collection", "label": "L"},
                                 follow_redirects=False)
        assert resp.status_code == 303
        token = db.execute(
            "SELECT token FROM share_links ORDER BY id DESC LIMIT 1"
        ).fetchone()["token"]
        client.cookies.clear()
        body = client.get(f"/share/{token}").text
        assert "#3.10" in body

    def test_location_arrange_page(self, admin_client, db):
        location_id = _location(db)
        _place(db, _seed(db, "Tenth", 3.1, "3.10"), location_id)
        db.execute("COMMIT")
        body = admin_client.get(f"/locations/{location_id}/arrange").text
        assert "#3.10" in body


def test_a_stale_label_shows_the_number(admin_client, db):
    """A provider overwrote the number; the old label no longer matches."""
    item_id = _seed(db, "Overwritten", 12.0, "44a")
    db.execute("COMMIT")
    body = admin_client.get(f"/item/{item_id}").text
    assert "#12" in body
    assert "#44a" not in body
