"""The book-language list on every item surface (issue #169): edit, manual
add, bulk edit, detail, list view, Browse filter, and the Settings list that
stays the 16 search languages."""
import re

import pytest

from app.services.national import SEARCH_LANGS, book_lang_options
from tests.conftest import _insert_item
from tests.test_item_edit_asin import _rendered_form

FIVE = [
    ("ca", "Catalan"),
    ("ga", "Irish"),
    ("oc", "Occitan"),
    ("zh-Hant", "Chinese (Traditional)"),
    ("zh-Hans", "Chinese (Simplified)"),
]


def _stored(db, item_id):
    return db.execute("SELECT language FROM items WHERE id = ?", (item_id,)).fetchone()["language"]


def _options(html, select_id=None, select_name=None):
    """(value, text, selected) of each <option> in the first matching <select>."""
    if select_id:
        m = re.search(rf'<select[^>]*id="{select_id}".*?</select>', html, re.S)
    else:
        m = re.search(rf'<select[^>]*name="{select_name}".*?</select>', html, re.S)
    assert m, (select_id, select_name)
    return [
        (re.search(r'value="([^"]*)"', o).group(1), t.strip(), bool(re.search(r"\bselected\b", o)))
        for o, t in re.findall(r"<option([^>]*)>(.*?)</option>", m.group(0), re.S)
    ]


@pytest.mark.parametrize("code,name", FIVE)
def test_edit_saves_and_detail_names_each(admin_client, db, code, name):
    item_id = _insert_item(db, title="Edit Lang", isbn="9780000001001")
    db.commit()
    _, form = _rendered_form(admin_client, item_id)
    form["language"] = code
    assert admin_client.post(f"/api/items/{item_id}", data=form).status_code in (200, 303)
    assert _stored(db, item_id) == code
    assert f"</span> {name}</div>" in admin_client.get(f"/item/{item_id}").text


@pytest.mark.parametrize("code,name", FIVE)
def test_manual_add_saves_and_detail_names_each(admin_client, db, code, name):
    opts = _options(admin_client.get("/scan").text, select_name="language")
    assert [(v, t) for v, t, _ in opts] == [("", "Language (unknown)"), *book_lang_options()]
    assert code in [v for v, _, _ in opts]
    posted = next(v for v, _, _ in opts if v == code)
    resp = admin_client.post("/api/items/manual", data={"title": "Manual Lang", "language": posted})
    assert resp.status_code == 200
    row = db.execute("SELECT id, language FROM items WHERE title = 'Manual Lang'").fetchone()
    assert row["language"] == code
    assert f"</span> {name}</div>" in admin_client.get(f"/item/{row['id']}").text


@pytest.mark.parametrize("code,name", FIVE)
def test_bulk_edit_saves_and_detail_names_each(admin_client, db, code, name):
    item_id = _insert_item(db, title="Bulk Lang", isbn="9780000001002")
    db.commit()
    r = admin_client.post("/api/items/bulk-update", json={"item_ids": [item_id], "updates": {"language": code}})
    assert r.json()["ok"] is True
    assert _stored(db, item_id) == code
    assert f"</span> {name}</div>" in admin_client.get(f"/item/{item_id}").text


def test_out_of_list_value_survives_an_unrelated_edit(admin_client, db):
    item_id = _insert_item(db, title="Klingon Book", isbn="9780000001003", language="klingon")
    db.commit()
    html, form = _rendered_form(admin_client, item_id)
    assert form["language"] == "klingon"
    opts = _options(html, select_id="language")
    assert ("klingon", "klingon", True) in opts
    form["title"] = "Klingon Book, Revised"
    assert admin_client.post(f"/api/items/{item_id}", data=form).status_code in (200, 303)
    assert _stored(db, item_id) == "klingon"
    assert db.execute("SELECT title FROM items WHERE id = ?", (item_id,)).fetchone()["title"] == "Klingon Book, Revised"


def _list_cell(html, item_id):
    """Text of the language cell in the list-view row of `item_id`."""
    row = re.search(rf'<tr[^>]*data-item-id="{item_id}".*?</tr>', html, re.S)
    assert row, item_id
    cell = re.search(r'<td[^>]*data-col="language"[^>]*>(.*?)</td>', row.group(0), re.S)
    assert cell, item_id
    return cell.group(1).strip()


def _set_locale(client, locale):
    assert client.post("/api/account/language", data={"language": locale}).status_code in (200, 204, 303)


@pytest.mark.parametrize("locale,name", [("de", "Katalanisch"), ("it", "Catalano"), ("zh_Hans", "加泰罗尼亚语")])
def test_every_surface_names_catalan_in_the_users_language(admin_client, db, locale, name):
    item_id = _insert_item(db, title="Katalog", isbn="9780000001004", language="ca")
    db.commit()
    _set_locale(admin_client, locale)
    assert name in admin_client.get(f"/item/{item_id}").text
    assert name in admin_client.get(f"/item/{item_id}/edit").text
    browse = admin_client.get("/browse").text
    assert name in browse
    assert _list_cell(admin_client.get("/browse?view=list").text, item_id) == name
    if locale == "de":
        # filter, bulk select, edit select, list cell, detail
        assert (">" + name + "<") in browse
        assert (">" + name + "<") in re.search(r'id="bulk-language-select".*?</select>', browse, re.S).group(0)
        assert (">" + name + "<") in re.search(r'id="language-filter".*?</select>', browse, re.S).group(0)
        assert (">" + name + "<") in re.search(r'id="language".*?</select>', admin_client.get(f"/item/{item_id}/edit").text, re.S).group(0)


def test_edit_select_is_in_german_order_after_unbekannt(admin_client, db):
    item_id = _insert_item(db, title="Ordnung", isbn="9780000001005")
    db.commit()
    _set_locale(admin_client, "de")
    opts = _options(admin_client.get(f"/item/{item_id}/edit").text, select_id="language")
    assert opts[0] == ("", "Unbekannt", False)
    names = [t for _, t, _ in opts[1:]]
    assert len(names) > 16
    assert names == sorted(names, key=lambda n: n.casefold())
    # German order differs from English order: Deutsch sits near D, not G.
    assert names.index("Deutsch") < names.index("Englisch") < names.index("Katalanisch")


def test_filter_lists_zh_variants_separately_and_filters_each(admin_client, db):
    ids = {
        code: _insert_item(db, title=f"Book {code}", isbn=f"978000000200{i}", language=code)
        for i, code in enumerate(["zh", "zh-Hant", "zh-Hans"])
    }
    db.commit()
    opts = _options(admin_client.get("/browse").text, select_id="language-filter")
    values = [v for v, _, _ in opts]
    for code in ids:
        assert code in values
    page = admin_client.get("/browse", params={"language": "zh-Hant"}).text
    assert "Book zh-Hant" in page
    assert "Book zh-Hans" not in page
    assert "Book zh " not in page and ">Book zh<" not in page


def test_stored_three_letter_code_is_named_and_keeps_its_filter_value(admin_client, db):
    item_id = _insert_item(db, title="Gaeilge", isbn="9780000001006", language="gle")
    db.commit()
    assert "</span> Irish</div>" in admin_client.get(f"/item/{item_id}").text
    listing = admin_client.get("/browse?view=list").text
    assert _list_cell(listing, item_id) == "Irish"
    opts = _options(admin_client.get("/browse").text, select_id="language-filter")
    assert ("gle", "Irish", False) in opts


def test_settings_search_language_select_still_offers_sixteen(admin_client):
    codes = [v for v, _, _ in _options(admin_client.get("/settings").text, select_id="metadata_search_lang")]
    assert len(codes) == 16
    assert codes == list(SEARCH_LANGS)
