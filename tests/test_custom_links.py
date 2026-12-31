"""Custom links: the address rules, the Settings card and the item page line."""
import html
import json
import re

import pytest

from app.database import get_db, get_setting, set_setting
from app.services import custom_links
from app.services.custom_links import CustomLink
from tests.conftest import _insert_item

URL = "/api/settings/custom-links"
ISBN13 = "9781250145260"
LIBRARY = "https://library.example/search?q={title}"


def _stored():
    with get_db() as db:
        return get_setting(db, custom_links.SETTING)


def _save(*links):
    with get_db() as db:
        set_setting(db, custom_links.SETTING, custom_links.dump([CustomLink(*link) for link in links]))


def _form(*links):
    form = {}
    for n in range(1, custom_links.MAX_LINKS + 1):
        name, url = links[n - 1] if n <= len(links) else ("", "")
        form[f"custom_link_name_{n}"], form[f"custom_link_url_{n}"] = name, url
    return form


def _rendered(client):
    """The card's fields, exactly as a browser would submit them (G36)."""
    page = client.get("/settings").text
    start = page.index('data-testid="custom-links-block"')
    block = page[start:page.index("</form>", start)]
    return {re.search(r'name="([^"]*)"', tag).group(1): html.unescape(re.search(r'value="([^"]*)"', tag).group(1))
            for tag in re.findall(r"<input[^>]*>", block, re.S)}


def _item(db, **kw):
    item_id = _insert_item(db, **kw)
    db.commit()
    return item_id


def _links(client, item_id):
    """(name, address) of each link on the item page; None when the line is absent."""
    page = client.get(f"/item/{item_id}").text
    assert "data-item-metadata" in page
    if 'data-testid="custom-links"' not in page:
        return None
    start = page.index('data-testid="custom-links"')
    line = page[start:page.index("</p>", start)]
    return [(html.unescape(name), html.unescape(url))
            for url, name in re.findall(r'<a href="([^"]*)"[^>]*>([^<]*)</a>', line)]


class TestAddress:
    @pytest.mark.parametrize("url", [
        LIBRARY,
        "http://192.168.1.5:8080/find/{isbn}",
        "http://[::1]:8080/{title}",
        "HTTPS://library.example/{title}",
        "https://library.example?q={title}&by={author}#results",
        "/search?q={title}",
        "/{title}",
        "https://library.example/new",
    ])
    def test_accepted(self, url):
        assert custom_links.problem("Library", url) is None

    @pytest.mark.parametrize("url", [
        "javascript:alert(1)", "data:text/html,{title}", "ftp://library.example/{title}",
        "library.example/{title}", "https:///search?q={title}", "https:library.example",
        "//library.example/{title}", "/\\library.example/{title}", "https:\\\\library.example",
        "/\t/library.example/{title}", "https://library.example/a b", "https://library.example/\u200b{title}",
        "https://user:pass@library.example/{title}", "https://library.example:port/{title}",
        "https://{title}/", "https://{title}.example/", "https://library.example:{isbn}/",
    ])
    def test_refused(self, url):
        assert "must start with http:// or https://" in custom_links.problem("Library", url)

    @pytest.mark.parametrize("url", ["/{query}", "/{Title}", "/{}", "/{title", "/title}", "/{{title}}"])
    def test_braces_hold_a_known_placeholder_only(self, url):
        assert "can only use {title}, {author}, {isbn} and {barcode}" in custom_links.problem("Library", url)

    def test_both_parts_are_needed_and_both_have_a_limit(self):
        assert "both a name and an address" in custom_links.problem("", LIBRARY)
        assert "both a name and an address" in custom_links.problem("Library", "")
        assert "up to 40 characters" in custom_links.problem("x" * 41, LIBRARY)
        assert "up to 500 characters" in custom_links.problem("Library", "/" + "x" * 500)
        assert custom_links.problem("x" * 40, "/" + "x" * 499) is None


class TestBuild:
    def test_every_value_is_encoded(self):
        built = custom_links.build(
            [CustomLink("A", "https://a.example/{title}?by={author}")],
            {"title": "A/B & C?#%", "author": "Zoë {isbn}", "isbn": "1"})
        assert built == [CustomLink("A", "https://a.example/A%2FB%20%26%20C%3F%23%25?by=Zo%C3%AB%20%7Bisbn%7D")]

    def test_a_link_missing_one_of_its_values_is_left_out(self):
        links = [CustomLink("Both", "/{title}/{isbn}"), CustomLink("Title", "/{title}"), CustomLink("Plain", "/new")]
        built = custom_links.build(links, {"title": "Dune", "author": "", "isbn": ""})
        assert [link.name for link in built] == ["Title", "Plain"]

    @pytest.mark.parametrize("stored", ["", "not json", "{}", "7", "null", '["x", 3, null]', '[{"name": "A"}]',
                                        '[{"name": 1, "url": 2}]'])
    def test_a_damaged_setting_reads_as_no_links(self, db, stored):
        db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (custom_links.SETTING, stored))
        assert custom_links.configured(db) == []

    def test_a_bad_stored_link_is_dropped_and_the_good_one_stays(self, db):
        db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (custom_links.SETTING, json.dumps(
            [{"name": "Bad", "url": "javascript:alert(1)"}, {"name": "Good", "url": LIBRARY}])))
        assert custom_links.configured(db) == [CustomLink("Good", LIBRARY)]


class TestCard:
    def test_nothing_is_saved_at_first(self, admin_client):
        assert _rendered(admin_client) == _form()

    def test_saved_links_round_trip_and_clearing_a_row_removes_it(self, admin_client):
        both = [("Library & more", LIBRARY), ("Shop", "/shop?isbn={isbn}")]
        resp = admin_client.post(URL, data=_form(*both), follow_redirects=False)
        assert resp.status_code == 303
        assert _rendered(admin_client) == _form(*both)

        form = _rendered(admin_client)
        form["custom_link_name_1"] = form["custom_link_url_1"] = " "
        admin_client.post(URL, data=form)
        assert _rendered(admin_client) == _form(both[1])

    def test_a_refusal_names_the_row_and_keeps_what_was_saved(self, admin_client):
        admin_client.post(URL, data=_form(("Library", LIBRARY)))
        before = _stored()
        resp = admin_client.post(URL, data=_form(("New", "/new"), ("Bad", "ftp://x.example")))
        assert resp.json()["ok"] is False
        assert resp.json()["message"].startswith("Link 2: The address must start with")
        assert _stored() == before

    def test_an_editor_is_refused(self, editor_client):
        assert editor_client.post(URL, data=_form(("Library", LIBRARY)), follow_redirects=False).status_code == 403
        assert not _stored()


class TestItemPage:
    def test_no_line_until_a_link_is_saved(self, admin_client, db):
        assert _links(admin_client, _item(db, title="Dune")) is None

    def test_links_show_on_any_item_owned_or_not_to_a_viewer_too(self, viewer_client, db):
        _save(("Library", LIBRARY), ("Shop", "/shop?isbn={isbn}"))
        book = _item(db, title="Dune & Co", isbn=ISBN13)
        film = _item(db, title="Heat", isbn=None, media_type="dvd", owned=0)
        assert _links(viewer_client, book) == [
            ("Library", "https://library.example/search?q=Dune%20%26%20Co"), ("Shop", f"/shop?isbn={ISBN13}")]
        assert _links(viewer_client, film) == [("Library", "https://library.example/search?q=Heat")]

    def test_the_line_is_absent_when_no_link_can_be_filled_in(self, admin_client, db):
        admin_client.post(URL, data=_form(("Shop", "/shop?isbn={isbn}")))
        assert _links(admin_client, _item(db, title="Dune", isbn=None)) is None

    @pytest.mark.parametrize("codes, filled", [
        ({"isbn": None, "upc": "5051892007191"}, "5051892007191"),
        ({"isbn": None, "upc": "0085391163725"}, "085391163725"),   # as printed on the box
        ({"isbn": ISBN13, "upc": "5051892007191"}, "5051892007191"),
        ({"isbn": ISBN13}, ISBN13),
        ({"isbn": None}, None),
    ])
    def test_barcode_is_the_items_own_or_its_isbn(self, admin_client, db, codes, filled):
        admin_client.post(URL, data=_form(("Shop", "/s?q={barcode}")))
        expected = [("Shop", f"/s?q={filled}")] if filled else None
        assert _links(admin_client, _item(db, title="Thing", **codes)) == expected

    def test_a_title_cannot_leave_the_attribute(self, admin_client, db):
        admin_client.post(URL, data=_form(("<b>Library</b>", "/s?q={title}&x=\"'")))
        item = _item(db, title='"><script>x</script>')
        assert _links(admin_client, item) == [
            ("<b>Library</b>", "/s?q=%22%3E%3Cscript%3Ex%3C%2Fscript%3E&x=\"'")]

    @pytest.mark.parametrize("authors,first", [
        ([(1, "Ann Artist", "illustrator"), (2, "Will Writer", None), (3, "Other", None)], "Will%20Writer"),
        ([(1, "Ann Artist", "illustrator")], "Ann%20Artist"),
        ([], "Stored%20Text"),
    ])
    def test_author_is_the_first_one_without_a_role(self, db, authors, first):
        db.execute("INSERT INTO settings (key, value) VALUES (?, ?)",
                   (custom_links.SETTING, custom_links.dump([CustomLink("A", "/{author}")])))
        item = {"title": "T", "isbn": None, "upc": None, "authors": "Stored Text"}
        assert custom_links.for_item(db, item, authors) == [CustomLink("A", f"/{first}")]
