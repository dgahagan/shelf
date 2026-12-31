"""The Duplicates page and its dismiss API (app/routers/duplicates.py).

Admin only, Collector tools. The client is `fetch`, so refusals answer 200
with `{"ok": false, "message": …}` and nothing is written.
"""

import re

import pytest

from app.services import duplicates, item_copies, item_write
from tests.conftest import _insert_item
from tests.test_audits_routes import _first_endpoint
from tests.test_features_gate import NAV, assert_disabled_page, off


def _book(db, title, **kw):
    kw.setdefault("isbn", None)
    return _insert_item(db, title=title, **kw)


def _dismissals(db):
    return db.execute(
        "SELECT item_a_id, item_b_id FROM duplicate_dismissals ORDER BY 1, 2"
    ).fetchall()


def _dismiss(client, ids, method="POST"):
    return client.request(method, "/api/duplicates/dismiss", json={"item_ids": ids})


class TestPage:
    def test_page_loads_its_script_and_has_no_inline_script(self, admin_client):
        html = admin_client.get("/duplicates").text
        assert html.count('<script src="/static/js/duplicates.js" defer></script>') == 1
        # A JSON data block (the i18n catalog) is not executable, so CSP allows it.
        assert not re.findall(r"<script(?![^>]*\b(?:src=|type=\"application/json\"))[^>]*>", html)

    @staticmethod
    def _group_html(admin_client, db, n):
        ids = [_book(db, "Same Title") for _ in range(n)]
        db.commit()
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == n
        html = admin_client.get("/duplicates").text
        start = html.index(f'data-member-ids="{",".join(map(str, ids))}"')
        return ids, html[start:html.index("</article>", start)]

    def test_group_at_the_dismissal_cap_can_be_dismissed(self, admin_client, db):
        ids, group = self._group_html(admin_client, db, duplicates.MAX_IDS)
        for i in ids:
            assert f'data-dup-member="{i}"' in group
        assert 'data-dup-action="dismiss"' in group
        assert 'data-dup-action="merge"' in group
        assert "data-dup-dismiss-capped" not in group

    def test_group_past_the_dismissal_cap_says_so_instead(self, admin_client, db):
        ids, group = self._group_html(admin_client, db, duplicates.MAX_IDS + 1)
        for i in ids:
            assert f'data-dup-member="{i}"' in group
        assert 'data-dup-action="merge"' in group
        assert "data-dup-link" in group
        assert 'data-dup-action="dismiss"' not in group
        assert (f"Groups larger than {duplicates.MAX_IDS} records can be merged "
                "but not dismissed.") in group

    @pytest.mark.parametrize("n, words", [(2, "I own both of these"), (3, "I own all of these")])
    def test_the_box_is_there_empty_until_each_record_has_a_copy(self, admin_client, db, n, words):
        ids, group = self._group_html(admin_client, db, n)
        (box,) = re.findall(r"<input[^>]*data-dup-own-each[^>]*>", group)
        assert "checked" not in box
        assert words in group
        for i in ids:
            item_copies.add_copy(db, i)
        db.commit()
        html = admin_client.get("/duplicates").text
        assert "data-dup-group " in html
        assert "data-dup-own-each" not in html

    def test_admin_sees_both_lists(self, admin_client, db):
        a = _insert_item(db, title="Dune", isbn="0441013597")
        b = _insert_item(db, title="Dune", isbn="9780441013593")
        c, d = _book(db, "Hobbit"), _book(db, "The Hobbit")
        db.commit()
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 4

        html = admin_client.get("/duplicates").text
        assert ("Merging keeps every copy on record: two records you own, each with one copy or "
                "only a location, become one record with two copies. Where Shelf cannot tell how many you own, it asks. "
                "The merged-away record cannot be restored.") in html
        ident = html.split('data-dup-list="identifier"')[1].split('data-dup-list="title_author"')[0]
        title = html.split('data-dup-list="title_author"')[1].split('data-dup-list="dismissed"')[0]
        assert f'data-member-ids="{a},{b}"' in ident
        assert f'data-member-ids="{c},{d}"' in title
        assert f'value="{a}" data-dup-keep checked' in ident
        assert f'value="{b}" data-dup-keep checked' not in ident
        assert 'data-dup-empty class="text-sm text-shelf-muted hidden"' in ident
        assert "more groups not shown" not in html

    def test_equal_chinese_titles_are_offered_and_another_is_not(self, admin_client, db):
        a, b = _book(db, "三体"), _book(db, "三体")
        _book(db, "流浪地球")
        db.commit()
        html = admin_client.get("/duplicates").text
        offered = html[html.index('data-dup-list="title_author"'):]
        assert re.findall(r'data-member-ids="([^"]*)"', offered) == [f"{a},{b}"]

    def test_empty_lists_show_nothing_here(self, admin_client):
        html = admin_client.get("/duplicates").text
        assert html.count('data-dup-empty class="text-sm text-shelf-muted"') == 2
        assert "No pairs dismissed." in html

    def test_over_cap_line(self, admin_client, db, monkeypatch):
        real = duplicates.groups
        monkeypatch.setattr(duplicates, "groups", lambda db: real(db, cap=1))
        for t in ("One", "Two"):
            _book(db, t)
            _book(db, t)
        db.commit()
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 4
        html = admin_client.get("/duplicates").text
        assert "1 more groups not shown — merge or dismiss these first" in html

    def test_fill_rows_carry_data_field(self, admin_client, db):
        _book(db, "Twin")
        _book(db, "Twin", publisher="Ace", description="x" * 200)
        db.commit()
        html = admin_client.get("/duplicates").text
        assert 'data-field="publisher">Ace' in html
        assert "x" * 159 + "…" in html and "x" * 161 not in html

    def test_attacker_title_is_escaped(self, admin_client, db):
        evil = "<script>alert(1)</script>"
        a, b = _book(db, evil), _book(db, evil)
        c, d = _book(db, evil + " 2"), _book(db, evil + " 2")
        db.commit()
        assert admin_client.post("/api/duplicates/dismiss",
                                 json={"item_ids": [c, d]}).json()["ok"]
        html = admin_client.get("/duplicates").text
        assert evil not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        dismissed = html.split('data-dup-list="dismissed"')[1]
        assert "&lt;script&gt;alert(1)&lt;/script&gt; 2" in dismissed
        assert f'data-member-ids="{a},{b}"' in html

    def test_families_excluded_and_every_cover_box_is_shaped(self, admin_client, db):
        _book(db, "Vinyl Twin", media_type="vinyl")
        _book(db, "Vinyl Twin", media_type="vinyl")
        _book(db, "Paper Twin", cover_path="covers/1.jpg")
        _book(db, "Paper Twin")
        db.commit()
        html = admin_client.get("/duplicates").text
        assert "Vinyl Twin" not in html and "Paper Twin" in html
        assert html.count("data-dup-member=") == 2
        assert html.count('data-cover-shape="portrait"') == 2


class TestAccess:
    def test_editor_and_viewer_get_the_role_refusal(self, editor_client, viewer_client, db):
        a, b = _book(db, "Twin"), _book(db, "Twin")
        db.commit()
        for c in (editor_client, viewer_client):
            # A page's role refusal is the redirect home, as for /settings.
            page = c.get("/duplicates", follow_redirects=False)
            assert page.status_code == 303 and page.headers["location"] == "/browse"
            assert _dismiss(c, [a, b]).status_code == 403
            assert _dismiss(c, [a, b], "DELETE").status_code == 403
        assert _dismissals(db) == []

    def test_anonymous_is_redirected_to_login(self, client, admin_user):
        for method in ("GET", "POST", "DELETE"):
            path = "/duplicates" if method == "GET" else "/api/duplicates/dismiss"
            resp = client.request(method, path, follow_redirects=False)
            assert resp.status_code == 303, method
            assert resp.headers["location"] == "/login"

    def test_feature_off(self, admin_client, db):
        a, b = _book(db, "Twin"), _book(db, "Twin")
        db.commit()
        off("collector")
        assert_disabled_page(admin_client.get("/duplicates", headers=NAV),
                             "Collector tools", enable_form=True)
        for method in ("POST", "DELETE"):
            resp = _dismiss(admin_client, [a, b], method)
            assert resp.status_code == 403
            assert resp.json()["error"] == "feature_disabled"
        assert _dismissals(db) == []

    def test_csrf_header_is_required(self, admin_client, db):
        a, b = _book(db, "Twin"), _book(db, "Twin")
        db.commit()
        del admin_client.headers["X-CSRF-Token"]
        for method in ("POST", "DELETE"):
            assert _dismiss(admin_client, [a, b], method).status_code == 403
        assert _dismissals(db) == []


class TestDismissAndRestore:
    def test_dismiss_a_group_then_restore_a_pair(self, admin_client, db):
        a, b, c = (_book(db, "Triplet") for _ in range(3))
        db.commit()
        assert _dismiss(admin_client, [c, a, b]).json() == {"ok": True, "pairs": 3}
        assert [tuple(r) for r in _dismissals(db)] == [(a, b), (a, c), (b, c)]
        html = admin_client.get("/duplicates").text
        assert f'data-member-ids="{a},{b},{c}"' not in html
        assert html.count("data-dup-dismissed") == 3
        assert f'data-pair="{a},{b}"' in html

        assert _dismiss(admin_client, [a, b, c]).json() == {"ok": True, "pairs": 3}
        assert len(_dismissals(db)) == 3

        assert _dismiss(admin_client, [b, a], "DELETE").json() == {"ok": True}
        assert len(_dismissals(db)) == 2
        assert f'data-member-ids="{a},{b},{c}"' in admin_client.get("/duplicates").text

    def test_restore_of_a_pair_never_dismissed(self, admin_client, db):
        a, b = _book(db, "Twin"), _book(db, "Twin")
        db.commit()
        assert _dismiss(admin_client, [a, b], "DELETE").json() == {"ok": True}

    @pytest.mark.parametrize("method, body, message", [
        ("POST", {"item_ids": [1]}, "Pick at least two records"),
        ("POST", {"item_ids": list(range(1, duplicates.MAX_IDS + 2))}, "Too many records in one group"),
        ("POST", {"item_ids": [1, "x"]}, "Invalid request"),
        ("POST", {"nothing": True}, "Invalid request"),
        ("POST", [1, 2], "Invalid request"),
        ("DELETE", {"item_ids": [1, 2, 3]}, "Invalid request"),
        ("DELETE", {"item_ids": [1]}, "Pick at least two records"),
    ])
    def test_refusals(self, admin_client, db, method, body, message):
        resp = admin_client.request(method, "/api/duplicates/dismiss", json=body)
        assert resp.status_code == 200
        assert resp.json() == {"ok": False, "message": message}
        assert _dismissals(db) == []

    def test_malformed_json(self, admin_client, db):
        resp = admin_client.post("/api/duplicates/dismiss", content=b"{not json",
                                 headers={"Content-Type": "application/json"})
        assert resp.json() == {"ok": False, "message": "Invalid request"}

    def test_trashed_or_unknown_id_refuses(self, admin_client, db):
        a, b = _book(db, "Twin"), _book(db, "Twin")
        item_write.trash_item(db, b)
        db.commit()
        message = "One of these records no longer exists — reload the page"
        for ids in ([a, b], [a, 999999]):
            assert _dismiss(admin_client, ids).json() == {"ok": False, "message": message}
        assert _dismissals(db) == []


def test_copies_and_rooms_render(admin_client, db):
    from tests.conftest import _insert_location
    hall = _insert_location(db, "Hall")
    a = _book(db, "Twin")
    _book(db, "Twin")
    item_copies.insert_copy(db, {"item_id": a, "copy_number": 1, "location_id": hall})
    db.commit()
    html = admin_client.get("/duplicates").text
    assert "data-dup-copies>1 (Hall)" in html


def test_description_renders_as_plain_text(admin_client, db):
    """Synced descriptions hold HTML; the card shows text, not tags (test-drive Obs 1)."""
    _book(db, "Twin", description="<p><b>Apollo</b> story</p><p>Part two</p>")
    _book(db, "Twin")
    db.commit()
    html = admin_client.get("/duplicates").text
    assert 'data-field="description">Apollo story' in html
    assert "&lt;p&gt;" not in html and "&lt;b&gt;" not in html


def test_disc_format_shows_its_label_for_a_film_only(admin_client, db):
    _insert_item(db, title="Twin Film", isbn=None, media_type="dvd", disc_format="bluray,uhd")
    _insert_item(db, title="Twin Film", isbn=None, media_type="dvd")
    # A pair of books, one holding a dormant value, shows no such row.
    dormant = _book(db, "Twin Book")
    _book(db, "Twin Book")
    db.execute("UPDATE items SET disc_format = 'dvd' WHERE id = ?", (dormant,))
    db.commit()
    html = admin_client.get("/duplicates").text
    assert html.count('data-field="disc_format"') == 1
    assert 'data-field="disc_format">4K UHD + Blu-ray' in html


def _cards(html):
    return html.split("data-dup-member=")[1:]


def test_a_barcode_is_shown_once_with_its_mark(admin_client, db):
    _book(db, "Twin", upc="9780441013593")
    _book(db, "Twin", isbn="9780441013593")
    db.commit()
    first, second = _cards(admin_client.get("/duplicates").text)
    assert first.count('data-field="upc"') == 1 and first.count("9780441013593") == 1
    assert 'data-field="upc">9780441013593 <span data-fill-marker' in first
    assert second.count('data-field="isbn"') == 1 and 'data-field="upc"' not in second


def test_the_plan_attribute_holds_ids_and_field_names_only(admin_client, db):
    import json
    a = _book(db, "Twin", notes="Mine")
    b = _book(db, "Twin", notes="It's <b>theirs</b>", publisher="Ace")
    db.commit()
    first, _ = _cards(admin_client.get("/duplicates").text)
    assert first.startswith(f'"{a}"')
    plan = first.split("data-merge-plan='")[1].split("'")[0]
    assert json.loads(plan) == {str(b): {"copy": ["publisher"], "add": ["notes"]}}


def test_notes_language_and_value_read_as_text(admin_client, db):
    _book(db, "Twin", notes="n" * 200, language="de", manual_value=0)
    _book(db, "Twin")
    db.commit()
    first, second = _cards(admin_client.get("/duplicates").text)
    assert 'data-field="notes">' + "n" * 159 + "…" in first and "n" * 161 not in first
    assert 'data-field="language">German' in first
    assert 'data-field="manual_value">$0.00' in first
    assert "— will be added to the notes" in first
    assert "— will be added to the notes" not in second


@pytest.mark.parametrize("over", [0, 1])
def test_a_group_with_no_plan_says_so(admin_client, db, over):
    for _ in range(duplicates.MAX_PLANNED + over):
        _book(db, "Twin")
    db.commit()
    html = admin_client.get("/duplicates").text
    assert html.count("data-dup-unplanned") == over


def test_digitization_shows_as_one_value_and_both_endings_are_visible(admin_client, db):
    from tests.test_features_gate import off
    lead = "x" * 300
    a = _insert_item(db, title="Twin Film", isbn=None, media_type="dvd",
                     digitization="done", digitization_note=f"{lead} ending-one")
    b = _insert_item(db, title="Twin Film", isbn=None, media_type="dvd", owned=0,
                     digitization_note=f"{lead} ending-two")
    # A book holding a dormant value shows no such row.
    dormant = _book(db, "Twin Book")
    _book(db, "Twin Book")
    db.execute("UPDATE items SET digitization = 'done' WHERE id = ?", (dormant,))
    db.commit()
    off("digitization")
    html = admin_client.get("/duplicates").text
    assert html.count('data-field="digitization"') == 2
    assert "ending-one" in html and "ending-two" in html
    assert "Digitized — " in html and "Not digitized — " in html
    assert a != b


def test_route_order_reaches_each_duplicates_handler(client):
    """G119: nothing included earlier shadows these paths."""
    assert _first_endpoint("GET", "/duplicates") == "app.routers.duplicates.duplicates_page"
    assert _first_endpoint("POST", "/api/duplicates/dismiss") == "app.routers.duplicates.dismiss"
    assert _first_endpoint("DELETE", "/api/duplicates/dismiss") == "app.routers.duplicates.restore"


@pytest.mark.parametrize("method", ["POST", "DELETE"])
@pytest.mark.parametrize("long", [2 ** 63, 10 ** 30], ids=["2**63", "10**30"])
def test_an_id_too_long_for_sqlite_is_refused(admin_client, db, method, long):
    a, b = _book(db, "Twin"), _book(db, "Twin")
    db.commit()
    assert _dismiss(admin_client, [a, b]).json()["ok"]
    r = _dismiss(admin_client, [a, long], method)
    assert (r.status_code, r.json()) == (200, {"ok": False, "message": "Invalid request"})
    assert [tuple(x) for x in _dismissals(db)] == [(a, b)]
