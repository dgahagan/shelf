"""The contents of a magazine or journal: the page, the changes, the search (#312)."""

import json
import re
import threading

import pytest

from app import household
from app.database import get_db
from app.services import browse_query, item_contents, item_write, word_search
from app.services.archive import build_archive, merge_archive, plan_archive, read_archive
from tests.conftest import _create_user, _insert_item, signed_in
from tests.test_archive import _wipe_library, _write_zip
from tests.test_features_gate import off

JOURNAL = "Journal of Early Christian Studies — Vol. 12 No. 2"
ARTICLES = [("The Theology of St. Cyril of Alexandria", "John Behr", "145-172"),
            ("Christology in the Fifth Century", "Susan Wesel", "173-198"),
            ("Réviews", None, None)]


def _put(db, item_id, articles=ARTICLES):
    db.commit()  # G48
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        item_contents.add(conn, item_id, [item_contents.article(*a) for a in articles])


def _rows(item_id):
    with get_db() as conn:
        return item_contents.of_item(conn, item_id)


def _stored(item_id):
    return [(r["title"], r["authors"], r["pages"]) for r in _rows(item_id)]


@pytest.fixture
def issue(db):
    item_id = _insert_item(db, title=JOURNAL, media_type="magazine", isbn=None)
    _put(db, item_id)
    return item_id


@pytest.fixture
def empty(db):
    item_id = _insert_item(db, title="Plain magazine", media_type="magazine", isbn=None)
    db.commit()
    return item_id


def _url(item_id, *rest):
    return "/".join([f"/api/items/{item_id}/contents", *map(str, rest)])


# --- the page -------------------------------------------------------------------


def test_the_page_shows_them_in_order_to_a_viewer(viewer_client, issue):
    page = viewer_client.get(f"/item/{issue}").text
    section = page[page.index('id="item-contents"'):page.index("</section>", page.index('id="item-contents"'))]
    places = [section.index(t) for t in ("St. Cyril", "John Behr", "145-172", "Christology", "Réviews")]
    assert places == sorted(places)
    assert "<button" not in section and "<form" not in section
    assert "item-contents.js" not in page


@pytest.mark.parametrize("media_type, shown", [("magazine", True), ("book", False)])
def test_only_a_magazine_is_offered_them(editor_client, db, media_type, shown):
    item_id = _insert_item(db, title="X", media_type=media_type, isbn=None)
    db.commit()
    assert ("Add contents" in editor_client.get(f"/item/{item_id}").text) is shown
    assert editor_client.get(_url(item_id) + "?edit=1").status_code == (200 if shown else 404)
    assert editor_client.post(_url(item_id), data={"title": "T"}).status_code == (200 if shown else 404)
    assert len(_rows(item_id)) == (1 if shown else 0)


def test_an_empty_list_is_no_section_for_a_viewer(viewer_client, empty):
    assert 'id="item-contents"' not in viewer_client.get(f"/item/{empty}").text


def test_they_stay_when_the_type_changes_and_without_the_magazine_switch(editor_client, db, issue):
    with get_db() as conn:
        item_write.update_item_fields(conn, issue, {"media_type": "book"})
    off("periodicals")
    assert "John Behr" in editor_client.get(f"/item/{issue}").text
    assert editor_client.post(_url(issue), data={"title": "One more"}).status_code == 200
    assert len(_rows(issue)) == 4


def test_a_viewer_can_change_nothing(viewer_client, issue):
    row = _rows(issue)[0]
    for method, path in (("GET", ""), ("GET", f"/{row['id']}/edit"), ("GET", "/list"), ("POST", ""), ("POST", "/read"),
                         ("POST", "/paste"), ("POST", f"/{row['id']}"), ("POST", f"/{row['id']}/move"),
                         ("DELETE", f"?was={item_contents.list_stamp(_rows(issue))}"),
                         ("DELETE", f"/{row['id']}?was={row['stamp']}")):
        resp = viewer_client.request(method, _url(issue) + path,
                                     data={"title": "x", "was": row["stamp"], "use-0": "1", "title-0": "x", "text": "x"}
                                     if method == "POST" else None)
        assert resp.status_code == 403, (method, path)
    assert len(_rows(issue)) == 3


def test_text_is_escaped(editor_client, empty):
    evil = '<img src=x onerror=alert(1)>"\''
    for resp in (editor_client.post(_url(empty), data={"title": evil, "authors": evil, "pages": evil}),
                 editor_client.get(f"/item/{empty}"), editor_client.get(_url(empty, _rows(empty)[0]["id"], "edit")),
                 editor_client.get("/browse", params={"q": "onerror"}),
                 editor_client.post(_url(empty, "read"), data={"text": evil})):
        assert resp.status_code == 200
        assert "&lt;img src=x" in resp.text and "<img src=x" not in resp.text


# --- adding -----------------------------------------------------------------------


def test_an_added_article_goes_to_the_end(editor_client, issue):
    resp = editor_client.post(_url(issue), data={"title": "  Books\n received ", "authors": "", "pages": " S12 "})
    assert resp.headers["HX-Trigger"] == "contents-added"
    assert _stored(issue) == [*ARTICLES, ("Books received", None, "S12")]


def test_an_article_sent_again_without_an_answer_is_stored_once(editor_client, issue):
    before = max(r["id"] for r in _rows(issue))
    new = {"title": "Reviews of books", "authors": "Eve"}
    for seen in ({}, {"seen": before}, {"seen": before}):
        resp = editor_client.post(_url(issue), data=new | seen)
        assert resp.headers["HX-Trigger"] == "contents-added" and "Reviews of books" in resp.text
    assert len(_rows(issue)) == 4
    # An equal one that was there before, or another author, is no answer to it.
    editor_client.post(_url(issue), data=new | {"seen": max(r["id"] for r in _rows(issue))})
    editor_client.post(_url(issue), data={**new, "authors": "Bob", "seen": before})
    assert len(_rows(issue)) == 6


def test_a_correction_of_an_article_whose_answer_was_lost_takes_its_place(editor_client, issue):
    def send(title, seen, *tried):
        return editor_client.post(_url(issue), data={
            "title": title, "authors": "Eve", "seen": seen,
            "tried": json.dumps([{"title": t, "authors": "Eve", "pages": ""} for t in tried])})

    before = max(r["id"] for r in _rows(issue))
    send("Reveiws", -1)
    stored = max(r["id"] for r in _rows(issue))
    resp = send("Reviews", before, "Reveiws")
    assert resp.headers["HX-Trigger"] == "contents-added"
    assert "It was saved already, and is now: Reviews" in resp.text
    # That answer was lost too: whichever of the texts is stored is found.
    send("Reviews of books", before, "Reviews", "Reveiws")
    assert [(r["id"], r["title"]) for r in _rows(issue)][-1] == (stored, "Reviews of books")
    assert len(_rows(issue)) == 4
    # Nothing came after `seen`, or it was never stored: a new one.
    assert "Added: Other" in send("Other", stored, "Reviews of books").text
    send("Third", before, "Never stored")
    assert [r["title"] for r in _rows(issue)][-3:] == ["Reviews of books", "Other", "Third"]


@pytest.mark.parametrize("tried", ["", "{", "[" * 100000, "3", "null", "[1, null, {}, [], \"x\"]",
                                   '[{"title": "", "authors": "", "pages": ""}]', '[{"title": {"a": 1}}]'])
def test_a_broken_list_of_earlier_texts_is_ignored(editor_client, issue, tried):
    resp = editor_client.post(_url(issue), data={"title": "New", "seen": 0, "tried": tried})
    assert resp.status_code == 200 and _stored(issue)[-1] == ("New", None, None)


@pytest.mark.parametrize("fields, words", [
    ({"title": " \t "}, "needs a title"),
    ({"title": "x" * 501}, "The title is longer than 500"),
    ({"title": "x", "authors": "x" * 501}, "The author is longer than 500"),
    ({"title": "x", "pages": "x" * 61}, "The pages are longer than 60"),
])
def test_a_refusal_goes_to_the_form_and_stores_nothing(editor_client, issue, fields, words):
    row = _rows(issue)[0]
    for path, extra in (("", {}), (f"/{row['id']}", {"was": row["stamp"]})):
        resp = editor_client.post(_url(issue) + path, data={**fields, **extra})
        assert resp.status_code == 200 and words in resp.text
        assert resp.headers["HX-Retarget"] == "find [data-contents-message]"
        assert "contents-added" not in resp.headers.get("HX-Trigger", "")
    assert _stored(issue) == ARTICLES


def test_the_limit_of_one_item(editor_client, empty, monkeypatch):
    monkeypatch.setattr(item_contents, "MAX_ARTICLES", 2)
    for title in "ab":
        editor_client.post(_url(empty), data={"title": title})
    assert "up to 2 articles" in editor_client.post(_url(empty), data={"title": "c"}).text
    resp = editor_client.post(_url(empty, "paste"), data={"use-0": "1", "title-0": "c"})
    assert "up to 2 articles" in resp.text
    assert "room for 0 more" in editor_client.post(_url(empty, "read"), data={"text": "c"}).text
    assert len(_rows(empty)) == 2


# --- pasting ------------------------------------------------------------------------


def _fields(html):
    return dict(re.findall(r'<input type="text" name="([a-z]+-\d+)" value="([^"]*)"', html))


def test_a_paste_is_shown_first_and_then_added(editor_client, issue):
    text = "1. The theology of St. Cyril of Alexandria - John Behr (pp. 145-172)\n4. A new one - Eve (pp. 1-2)"
    preview = editor_client.post(_url(issue, "read"), data={"text": text, "order": "title"}).text
    assert _stored(issue) == ARTICLES, "reading writes nothing"
    fields = _fields(preview)
    assert fields["title-1"] == "A new one" and fields["authors-1"] == "Eve" and fields["pages-1"] == "1-2"
    # The one that is here already starts without its check mark.
    assert re.findall(r'name="use-(\d)" value="1"( checked)?', preview) == [("0", ""), ("1", " checked")]
    resp = editor_client.post(_url(issue, "paste"), data={**fields, "use-1": "1", "authors-1": "Eve B."})
    assert 'id="contents-paste"' in resp.text and 'hx-swap-oob="true"' in resp.text
    assert _stored(issue) == [*ARTICLES, ("A new one", "Eve B.", "1-2")]


def test_a_paste_is_added_whole_or_not_at_all(editor_client, issue):
    resp = editor_client.post(_url(issue, "paste"), data={
        "use-0": "1", "title-0": "Good", "use-1": "1", "title-1": " ", "title-2": "Not checked"})
    assert "Article 2: An article needs a title." in resp.text
    assert "No article is selected" in editor_client.post(_url(issue, "paste"), data={"title-0": "Good"}).text
    assert _stored(issue) == ARTICLES


def _preview(client, item_id, text):
    """Read `text`, and what the page would send back for it unchanged."""
    html = client.post(_url(item_id, "read"), data={"text": text}).text
    fields = dict(re.findall(r'<input type="text" name="([a-z]+-\d+)" value="([^"]*)"', html))
    fields |= {name: "1" for name in re.findall(r'<input type="checkbox" name="(use-\d+)" value="1" checked', html)}
    return html, fields | {name: "1" for name in re.findall(r'<input type="hidden" name="(here-\d+)" value="1"', html)}


def test_as_many_articles_as_an_issue_can_have_are_pasted_at_once(editor_client, empty):
    """With text that is as big as it can be in a request."""
    count = item_contents.MAX_ARTICLES
    _html, fields = _preview(editor_client, empty, "\n".join(f"T{n} - A{n} (pp. {n})" for n in range(1, count + 1)))
    assert len(fields) == 4 * count
    big = {name: value if name.startswith("use") else value.ljust(60 if name.startswith("pages") else 500, "題")
           for name, value in fields.items()}
    resp = editor_client.post(_url(empty, "paste"), data=big)
    assert "500 articles added" in resp.text and len(_rows(empty)) == count
    assert len(_rows(empty)[-1]["title"]) == 500
    # All of them are here already, so each sends one field more.
    editor_client.delete(f"{_url(empty)}?was={item_contents.list_stamp(_rows(empty))}")
    resp = editor_client.post(_url(empty, "paste"), data=fields | {f"here-{n}": "1" for n in range(count)})
    assert "500 articles added" in resp.text
    resp = editor_client.post(_url(empty, "paste"), data={f"x{n}": "1" for n in range(4000)})
    assert "up to 500 articles" in resp.text


def test_the_longest_text_fits_in_a_request(editor_client, empty):
    line = "題" * 1999 + "\n"
    assert "100 articles found" in editor_client.post(_url(empty, "read"), data={"text": line * 100}).text


def test_a_heading_row_is_left_out_and_the_preview_says_so(editor_client, empty):
    html, _fields = _preview(editor_client, empty, "No.\tTitle\tAuthor\tPages\n1\tCyril\tJohn Behr\t1-2")
    assert "1 article found" in html and "headings of a table" in html
    assert "headings of a table" not in _preview(editor_client, empty, "Cyril\tJohn Behr\t1-2")[0]


def test_the_preview_says_that_pages_in_front_are_a_guess(editor_client, empty):
    html, _fields = _preview(editor_client, empty, "3 Ways\n10 Best\n25 Recipes")
    assert "took the numbers" in html and html.count("<fieldset data-front") == 3
    assert "took the numbers" not in _preview(editor_client, empty, "Ways\nBest\nRecipes")[0]


def test_the_preview_counts_what_is_here_already(editor_client, issue):
    here = "\n".join(f"{a[0]} - {a[1]}" if a[1] else a[0] for a in ARTICLES[:2])
    html, fields = _preview(editor_client, issue, f"{here}\nNew one")
    assert "2 of them are already in the contents" in html
    # A person who checks one of them again has seen that, and is not asked.
    resp = editor_client.post(_url(issue, "paste"), data=fields | {"use-0": "1"})
    assert "2 articles added" in resp.text and len(_rows(issue)) == 5


def test_two_people_who_paste_the_same_list_are_told(editor_client, empty):
    _html, fields = _preview(editor_client, empty, "One - A\nTwo - B\nThree")
    assert "3 articles added" in editor_client.post(_url(empty, "paste"), data=fields).text
    fields |= {"title-2": "Four"}
    resp = editor_client.post(_url(empty, "paste"), data=fields)
    assert "2 of these articles are in the contents by now" in resp.text and len(_rows(empty)) == 3
    assert 'name="skip"' in resp.text
    again = re.search(r'name="again" value="(\w+)"', resp.text)[1]
    # Somebody changes the list once more: another question.
    editor_client.post(_url(empty), data={"title": "Four"})
    resp = editor_client.post(_url(empty, "paste"), data=fields | {"again": again})
    assert "3 of these articles are" in resp.text and 'name="skip"' not in resp.text and len(_rows(empty)) == 4
    fields |= {"title-2": "Five"}
    resp = editor_client.post(_url(empty, "paste"), data=fields | {"skip": "1", "again": again})
    assert "1 article added" in resp.text and _stored(empty)[-1][0] == "Five" and len(_rows(empty)) == 5
    again = item_contents.list_stamp(_rows(empty))
    assert "3 articles added" in editor_client.post(_url(empty, "paste"), data=fields | {"again": again}).text


def test_a_refusal_names_its_field(editor_client, issue):
    row = _rows(issue)[0]
    for resp, field in (
        (editor_client.post(_url(issue), data={"title": " "}), "title"),
        (editor_client.post(_url(issue), data={"title": "x", "pages": "1" * 61}), "pages"),
        (_change(editor_client, issue, row, number="0"), "number"),
        (editor_client.post(_url(issue, "paste"), data={"use-3": "1", "title-3": ""}), "title-3"),
        (editor_client.post(_url(issue, "paste"), data={}), "use-0"),
        (editor_client.post(_url(issue, "read"), data={"text": " "}), "text"),
    ):
        assert f'data-contents-refused="{field}"' in resp.text


def test_a_text_that_cannot_be_read_says_so(editor_client, issue):
    resp = editor_client.post(_url(issue, "read"), data={"text": "x" * 2001})
    assert resp.status_code == 200 and 'role="alert"' in resp.text and "One line is longer" in resp.text


# --- changing, moving, deleting -------------------------------------------------------


def _change(client, issue, row, **fields):
    return client.post(_url(issue, row["id"]), data={
        "title": row["title"], "authors": row["authors"] or "", "pages": row["pages"] or "",
        "was": row["stamp"], "number": row["number"], "was_number": row["number"], **fields})


def test_a_change_is_stored_and_found(editor_client, issue):
    _change(editor_client, issue, _rows(issue)[2], title="Book notes", authors="Ed.")
    assert _stored(issue)[2] == ("Book notes", "Ed.", None)
    assert _found("book notes") == [issue] and _found("reviews") == []


def test_the_form_opens_alone(editor_client, issue):
    """No other control may take away what is typed in it."""
    page = editor_client.get(_url(issue, _rows(issue)[1]["id"], "edit")).text
    assert page.count("<form") == 1 and 'value="Christology in the Fifth Century"' in page
    assert "contents-up-" not in page and "contents-delete-" not in page and "Delete all" not in page


def test_a_change_over_a_newer_one_shows_both_and_loses_neither(editor_client, issue):
    old = _rows(issue)[0]
    _change(editor_client, issue, old, pages="1-9")
    resp = _change(editor_client, issue, old, title="Mine", number="3")
    assert _stored(issue)[0] == (*ARTICLES[0][:2], "1-9"), "the newer text stands"
    assert 'role="alert"' in resp.text and "1-9" in resp.text and 'value="Mine"' in resp.text
    # What the form now carries saves over the other, knowingly.
    was = re.search(r'name="was" value="(\w+)"', resp.text)[1]
    assert was == _rows(issue)[0]["stamp"]
    _change(editor_client, issue, old, title="Mine", was=was)
    assert _stored(issue)[0][0] == "Mine"


def test_a_change_to_a_deleted_article_can_be_added_again(editor_client, issue):
    old = _rows(issue)[0]
    editor_client.delete(f"{_url(issue, old['id'])}?was={old['stamp']}")
    resp = _change(editor_client, issue, old, title="Mine")
    assert _stored(issue) == ARTICLES[1:]
    form = resp.text[resp.text.index("<form"):resp.text.index("</form>")]
    assert f'hx-post="{_url(issue)}"' in form and 'value="Mine"' in form


@pytest.mark.parametrize("to, order", [("up", "bac"), ("down", "acb")])
def test_a_button_moves_one_place(editor_client, empty, db, to, order):
    _put(db, empty, [(t,) for t in "abc"])
    editor_client.post(_url(empty, _rows(empty)[1]["id"], "move"), data={"to": to})
    assert "".join(r["title"] for r in _rows(empty)) == order


def test_at_the_end_the_focus_goes_to_the_other_button(editor_client, issue):
    second = _rows(issue)[1]["id"]
    resp = editor_client.post(_url(issue, second, "move"), data={"to": "up"})
    assert json.loads(resp.headers["HX-Trigger-After-Settle"])["shelfFocus"]["id"] == f"contents-down-{second}"
    resp = editor_client.post(_url(issue, second, "move"), data={"to": "up"})  # it is first already
    assert resp.status_code == 200 and _rows(issue)[0]["id"] == second


def test_the_number_moves_only_when_it_was_changed(editor_client, empty, db):
    _put(db, empty, [(t,) for t in "abcd"])
    old = _rows(empty)[3]
    _change(editor_client, empty, old, number="1")
    assert "".join(r["title"] for r in _rows(empty)) == "dabc"
    # Somebody else moved it meanwhile: a form that did not touch the number leaves it.
    _change(editor_client, empty, old, title="D")
    assert "".join(r["title"] for r in _rows(empty)) == "Dabc"
    _change(editor_client, empty, _rows(empty)[0], number="99")
    assert "".join(r["title"] for r in _rows(empty)) == "abcD"
    for bad in ("0", "-1", "x", "1.5", "9" * 30):
        assert "whole number" in _change(editor_client, empty, _rows(empty)[0], number=bad).text


def test_a_deletion_of_a_newer_text_is_refused(editor_client, issue):
    old = _rows(issue)[0]
    _change(editor_client, issue, old, pages="1-9")
    resp = editor_client.delete(f"{_url(issue, old['id'])}?was={old['stamp']}")
    assert "was not deleted" in resp.text and len(_rows(issue)) == 3
    resp = editor_client.delete(f"{_url(issue, old['id'])}?was={_rows(issue)[0]['stamp']}")
    assert _stored(issue) == ARTICLES[1:]
    # Gone already is what was asked for.
    assert editor_client.delete(f"{_url(issue, old['id'])}?was={old['stamp']}").status_code == 200


def test_delete_all_deletes_only_the_list_that_was_seen(editor_client, issue):
    seen = item_contents.list_stamp(_rows(issue))
    editor_client.post(_url(issue), data={"title": "New"})
    assert "nothing was deleted" in editor_client.delete(f"{_url(issue)}?was={seen}").text
    assert len(_rows(issue)) == 4
    editor_client.delete(f"{_url(issue)}?was={item_contents.list_stamp(_rows(issue))}")
    assert _rows(issue) == []


def test_an_id_is_never_used_again(editor_client, empty):
    """A form left open must not reach another article."""
    editor_client.post(_url(empty), data={"title": "First"})
    old = _rows(empty)[0]
    editor_client.delete(f"{_url(empty, old['id'])}?was={old['stamp']}")
    editor_client.post(_url(empty), data={"title": "First"})
    assert _rows(empty)[0]["id"] != old["id"]


def test_an_article_is_reached_only_through_its_own_item(editor_client, issue, empty):
    row = _rows(issue)[0]
    editor_client.delete(f"{_url(empty, row['id'])}?was={row['stamp']}")
    _change(editor_client, empty, row, title="Mine")
    editor_client.post(_url(empty, row["id"], "move"), data={"to": "down"})
    assert _stored(issue) == ARTICLES


def test_two_additions_at_once_both_stay(editor_client, empty):
    def one(title):
        with household.household_scope(1), get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            item_contents.add(conn, empty, [item_contents.article(title)])
    threads = [threading.Thread(target=one, args=(t,)) for t in "abcdef"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(r["title"] for r in _rows(empty)) == list("abcdef")
    with get_db() as conn:
        assert len({r[0] for r in conn.execute("SELECT position FROM item_contents_live")}) == 6


# --- the search ------------------------------------------------------------------------


def _found(q, **values):
    with get_db() as conn:
        conn.execute("BEGIN")
        filters = browse_query.read_browse_values({"q": q, **values})
        return [r["id"] for r in browse_query.page(conn, filters, page=1, per_page=50).rows]


@pytest.mark.parametrize("q", [
    "Cyril", "cyril theology", "behr", "BEHR cyril", "Wesel, Susan", "reviews", "eology of st",
    "early christian behr",          # the journal and the author of one article
    "the theology",                  # a small word beside one main word
])
def test_an_issue_is_found_by_an_article(issue, empty, q):
    assert _found(q) == [issue]


@pytest.mark.parametrize("q", [
    "behr wesel",                    # two articles of one issue
    "145-172",                       # pages are not searched
    "yril theology", "zzz", "?!", "&",
])
def test_what_an_article_does_not_match(issue, q):
    assert _found(q) == []


def test_an_item_of_that_name_ranks_before_an_article(db, issue):
    book = _insert_item(db, title="Christology", isbn=None)
    db.commit()
    assert _found("christology") == [book, issue]


def test_the_counts_agree_with_the_results(editor_client, db, issue):
    _insert_item(db, title="A book by Behr", isbn=None)
    db.commit()
    page = editor_client.get("/api/search", params={"q": "behr"}).text
    assert re.search(r"Magazine[^<]*\(1\)", page) and re.search(r">\s*Book[^<]*\(1\)", page)
    assert _found("behr", media_type_filter="magazine") == [issue]


@pytest.mark.parametrize("path", ["/browse", "/api/search", "/browse?view=list", "/api/search?view=list"])
def test_the_result_says_which_article(viewer_client, issue, path):
    page = viewer_client.get(path, params={"q": "behr", "view": "list" if "list" in path else "grid"}).text
    shown = re.findall(r"<div[^>]*data-content-matches>.*?</div>", page, re.S)
    assert shown and all("The Theology of St. Cyril" in s and "145-172" in s and "Wesel" not in s for s in shown)
    assert "data-content-matches" not in viewer_client.get(path.split("?")[0]).text


def test_a_result_names_three_articles_and_counts_the_others(viewer_client, db, empty):
    _put(db, empty, [(f"Shelving part {n}",) for n in range(5)])
    page = viewer_client.get("/api/search", params={"q": "shelving"}).text
    assert "part 2" in page and "part 3" not in page and "and 2 more" in page


def test_the_rule_and_the_shown_article_are_the_same(issue):
    for q in ("cyril", "early christian behr", "eology of st", "reviews"):
        with get_db() as conn:
            assert list(item_contents.matches(conn, _found(q), q)) == [issue], q


def test_the_api_does_not_search_them(admin_client, db, issue):
    """/api/v1 stays as it was: its answer has no field that names the article."""
    from app.services import api_tokens
    created = api_tokens.create(db, db.execute("SELECT id FROM users").fetchone()[0], "s", household_id=1)
    db.commit()
    headers = {"Authorization": f"Bearer {created['token']}"}
    assert admin_client.get("/api/v1/items", params={"q": "behr"}, headers=headers).json()["total"] == 0
    assert admin_client.get("/api/v1/items", params={"q": "christian"}, headers=headers).json()["total"] == 1


@pytest.mark.parametrize("text, folded", [
    ("L'Été & Łódź\nJ. R. R. Tolkien", " l ete and lodz jrr tolkien "),
    ("Straße, naïve C++ #1", " strasse naive c++ 1 "),
    ("進撃の巨人", " 進撃の巨人 "),
])
def test_the_stored_text_is_what_fold_gives_today(text, folded):
    """`item_contents.search_text` stores the answer of `word_search.fold`. If this
    fails because `fold` was changed, add a migration that folds the stored rows
    again, and only then change the words here."""
    assert word_search.fold(text) == folded


# --- private items, Trash, other libraries --------------------------------------------


def test_the_contents_of_a_private_issue_are_private(client, db, issue):
    owner = _create_user("owner", "password123", "Owner", "admin")
    viewer = _create_user("viewer", "password123", "Viewer", "viewer")
    with get_db() as conn:
        item_write.update_item_fields(conn, issue, {"visibility": "private"})
    for user, hits in ((owner, 1), (viewer, 0)):
        signed_in(client, user)
        assert ("St. Cyril" in client.get("/api/search?q=behr").text) is bool(hits)
        page = client.get(f"/item/{issue}", follow_redirects=False)
        assert (page.status_code == 200 and "John Behr" in page.text) is bool(hits)


def test_a_share_page_shows_none(admin_client, client, issue):
    admin_client.post("/api/share", data={"scope": "collection"})
    with get_db() as conn:
        token = conn.execute("SELECT token FROM share_links_live").fetchone()[0]
    page = client.get(f"/share/{token}").text
    assert "Early Christian" in page and "Behr" not in page


def test_trash_hides_them_and_a_restore_brings_them_back(admin_client, issue):
    admin_client.delete(f"/api/items/{issue}")
    assert _found("behr") == []
    assert admin_client.post(_url(issue), data={"title": "x"}).status_code == 404
    with get_db() as conn:
        item_write.restore_item(conn, issue)
    assert _found("behr") == [issue] and _stored(issue) == ARTICLES


def test_a_purge_takes_them_along(admin_client, issue):
    from app.services import trash
    admin_client.delete(f"/api/items/{issue}")
    with get_db() as conn:
        trash.purge_item(conn, issue)
        assert conn.execute("SELECT COUNT(*) FROM item_contents_live").fetchone()[0] == 0


def test_another_library_does_not_find_them(db, issue):
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Other')")
    with household.household_scope(2):
        assert _found("behr") == [] and _rows(issue) == []


# --- merging two magazines ---------------------------------------------------------------


def _merge(client, keep, gone):
    body = client.post("/api/items/merge", json={"keep_id": keep, "merge_ids": [gone]}).json()
    assert body == {"ok": True, "merged": 1}


def test_a_merge_loses_no_article(admin_client, db, issue):
    other = _insert_item(db, title="Same", media_type="magazine", isbn=None)
    # One word for word the same, one with other pages, one new.
    _put(db, other, [ARTICLES[0], (*ARTICLES[1][:2], "173-199"), ("Third",)])
    _merge(admin_client, issue, other)
    assert _stored(issue) == [*ARTICLES, (*ARTICLES[1][:2], "173-199"), ("Third", None, None)]


@pytest.mark.parametrize("media_type", ["magazine", "book"])
def test_a_merge_gives_them_to_an_item_without(admin_client, db, issue, media_type, monkeypatch):
    monkeypatch.setattr(item_contents, "MAX_ARTICLES", 2)  # no limit for a merge
    keep = _insert_item(db, title="Kept", media_type=media_type, isbn=None)
    db.commit()
    _merge(admin_client, keep, issue)
    assert _stored(keep) == ARTICLES
    assert "John Behr" in admin_client.get(f"/item/{keep}").text


# --- the archive ------------------------------------------------------------------------------


def _import(db, path, mode="skip"):
    with read_archive(path) as reader:
        report = merge_archive(db, reader, mode=mode)
    db.commit()
    return report


def test_a_round_trip_carries_them(admin_user, db, issue):
    trashed = _insert_item(db, title="Thrown away", media_type="magazine", isbn=None)
    _put(db, trashed, [("Hidden",)])
    with get_db() as conn:
        item_write.trash_item(conn, trashed)
    _insert_item(db, title="Nothing in it", media_type="magazine", isbn=None)
    db.commit()
    path = build_archive(db)
    with read_archive(path) as reader:
        assert ["contents" in i for i in reader.library["items"]] == [True, True, False]
    _wipe_library(db)
    db.commit()
    report = _import(db, path)
    assert report["errors"] == [], report
    got = {r["title"]: [tuple(c)[1:] for c in db.execute(
        "SELECT position, title, authors, pages FROM item_contents_live WHERE item_id = ? ORDER BY position",
        (r["id"],))] for r in db.execute("SELECT id, title FROM items").fetchall()}
    assert got == {JOURNAL: ARTICLES, "Thrown away": [("Hidden", None, None)], "Nothing in it": []}
    assert _found("cyril behr") != []


def _archive(tmp_path, **item):
    return _write_zip(tmp_path / "a.zip", [], library=json.dumps({"items": [
        {"id": 1, "title": "Kept", "media_type": "magazine", "owned": True, "upc": "012345678905", **item}]}))


def test_an_update_fills_only_an_empty_list(admin_user, db, tmp_path):
    item_id = _insert_item(db, title="Kept", media_type="magazine", isbn=None, upc="012345678905")
    db.commit()
    path = _archive(tmp_path, contents=[{"title": "One", "authors": "A", "pages": "1"}])
    assert _import(db, path, "skip")["skipped"] == 1 and _stored(item_id) == []
    assert _import(db, path, "update")["errors"] == [] and _stored(item_id) == [("One", "A", "1")]
    path = _archive(tmp_path, contents=[{"title": "Two"}])
    _import(db, path, "update")
    assert _stored(item_id) == [("One", "A", "1")]


@pytest.mark.parametrize("contents", [None, []])
def test_an_older_archive_has_none(admin_user, db, tmp_path, contents):
    path = _archive(tmp_path) if contents is None else _archive(tmp_path, contents=contents)
    report = _import(db, path)
    assert report["errors"] == [] and report["imported"] == 1
    assert db.execute("SELECT COUNT(*) FROM item_contents_live").fetchone()[0] == 0


@pytest.mark.parametrize("contents", [
    "text", [1], [{"authors": "no title"}], [{"title": " "}], [{"title": 3}], [{"title": "x" * 501}]])
@pytest.mark.parametrize("known", [False, True])
def test_a_bad_list_refuses_the_record_before_a_write(admin_user, db, tmp_path, contents, known):
    if known:
        _insert_item(db, title="Kept", media_type="magazine", isbn=None, upc="012345678905", publisher="Old")
        db.commit()
    path = _archive(tmp_path, contents=contents, publisher="New", location="Attic")
    with read_archive(path) as reader:
        assert plan_archive(db, reader, mode="update")["summary"]["errors"]
    report = _import(db, path, "update")
    assert len(report["errors"]) == 1, report
    assert [r[0] for r in db.execute("SELECT publisher FROM items")] == (["Old"] if known else [])
    assert db.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 0
