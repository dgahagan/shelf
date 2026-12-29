"""The saved-searches routes and their fragment.

Every refusal is a 200 with the sentence in the panel (G145), so each case
reads the body. Every seed is committed before the first request (G48).
"""

import re
from html import unescape
from urllib.parse import parse_qsl, urlencode

import pytest

from app import browse_filters, household
from app.database import get_db
from app.services import saved_searches
from tests.conftest import _add_member, _insert_item, signed_in

LIBRARY_CHANGED = "The active library has changed. Reload Browse to manage its saved searches."
GONE = "That saved search no longer exists."
REPEATED = {"media_types_filter"}
AUTOFOCUS = re.compile(r"<[^>]*\sautofocus(?![-\w])[^>]*>")


def _stored():
    with household.household_scope(None), household.user_scope(None), get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT id, household_id, user_id, name, query FROM saved_searches ORDER BY id")]


def _seed(user, name, query="q=moon&sort=newest", household_id=1):
    with household.household_scope(None), household.user_scope(None), get_db() as db:
        return db.execute(
            "INSERT INTO saved_searches (household_id, user_id, name, query) "
            "VALUES (?, ?, ?, ?) RETURNING id", (household_id, user["id"], name, query)).fetchone()[0]


def _save(client, name="Moon", filters=(("q", "moon"),), household_id="1"):
    data = {"household_id": household_id, "name": name}
    # A repeated field is a list, which is how a multiple select posts.
    for key, value in filters:
        data[key] = [*data[key], value] if key in data else value if key not in REPEATED else [value]
    return client.post("/api/saved-searches", data=data)


def _rename(client, search_id, name, household_id="1"):
    return client.post(f"/api/saved-searches/{search_id}/rename",
                       data={"household_id": household_id, "name": name})


def _delete(client, search_id, household_id="1"):
    return client.delete(f"/api/saved-searches/{search_id}", params={"household_id": household_id})


def _focused(html):
    """The one element asking for focus; it fails when there is not exactly one."""
    found = AUTOFOCUS.findall(html)
    assert len(found) == 1, found
    return found[0]


def _alert(html):
    match = re.search(r'<p role="alert"[^>]*>(.*?)</p>', html, re.S)
    return unescape(" ".join(match.group(1).split())) if match else None


@pytest.fixture
def readers(client, admin_user, editor_user, viewer_user):
    return {"owner": admin_user, "member": editor_user, "viewer": viewer_user}


# --- who may write -----------------------------------------------------------

@pytest.mark.parametrize("role", ["owner", "member", "viewer"])
def test_every_role_saves_renames_and_deletes(client, readers, role):
    signed_in(client, readers[role])
    resp = _save(client)
    assert resp.status_code == 200 and "Moon" in resp.text
    assert "Search saved" in resp.headers["HX-Trigger"]
    [(search_id, hid, user_id, name, query)] = _stored()
    assert (hid, user_id, name) == (1, readers[role]["id"], "Moon")
    assert query == "q=moon&sort=newest"
    resp = _rename(client, search_id, "Sun")
    assert "Search renamed" in resp.headers["HX-Trigger"]
    assert [r[3] for r in _stored()] == ["Sun"]
    resp = _delete(client, search_id)
    assert "Search deleted" in resp.headers["HX-Trigger"]
    assert _stored() == []


def test_an_anonymous_request_is_sent_to_the_login_page(client, admin_user):
    for resp in (
        client.post("/api/saved-searches", data={"name": "x"}, follow_redirects=False),
        client.post("/api/saved-searches/1/rename", data={"name": "x"}, follow_redirects=False),
        client.delete("/api/saved-searches/1", follow_redirects=False),
    ):
        assert resp.status_code == 303
        assert resp.headers["location"].startswith("/login")
    assert _stored() == []


# --- what a saved link opens -------------------------------------------------

def _grid(html):
    # Each card names its item twice; the order is the grid's.
    return list(dict.fromkeys(re.findall(r'data-item-id="(\d+)"', html)))


def _selected(html):
    return re.findall(r"<option\b[^>]*\bselected\b[^>]*>", html)


def _link(html, search_id):
    tag = rf'<a href="([^"]*)"[^>]*data-testid="saved-search-link-{search_id}"'
    return unescape(re.search(tag, html, re.S).group(1))


CASES = {
    "text with every awkward character": (
        [("q", 'a+b & c#d %e "f"'), ("sort", "best")], {"book": 'a+b & c#d %e "f" one', "plain": "other"}),
    "several types as repeated fields": (
        [("media_types_filter", "book"), ("media_types_filter", "dvd")],
        {"book": "A book", "dvd": "A disc", "game": "A game"}),
    "one type and a sort": (
        [("media_type_filter", "dvd"), ("sort", "author")], {"book": "A book", "dvd": "A disc"}),
}


@pytest.mark.parametrize("filters, titles", CASES.values(), ids=CASES.keys())
def test_a_saved_link_opens_what_it_was_saved_from(admin_client, db, filters, titles):
    for kind, title in titles.items():
        _insert_item(db, title=title, isbn=None, media_type=kind if kind in ("dvd", "game") else "book",
                     upc="0123456789" + str(len(title)) if kind in ("dvd", "game") else None)
    db.commit()
    live = admin_client.get("/browse?" + urlencode(filters))
    assert live.status_code == 200 and _grid(live.text)
    # Mirrors the page's `hx-include`: the controls themselves, as pairs.
    saved = _save(admin_client, "Mine", filters=filters)
    [(search_id, *_)] = _stored()
    link = _link(saved.text, search_id)
    assert link.startswith("/browse?") and dict(parse_qsl(link.split("?", 1)[1]))["sort"]
    opened = admin_client.get(link)
    assert opened.status_code == 200
    assert _grid(opened.text) == _grid(live.text)
    assert _selected(opened.text) == _selected(live.text)
    typed = dict(filters).get("q")
    if typed:
        assert typed in unescape(opened.text)


def test_a_new_matching_item_shows_when_the_link_is_opened_again(admin_client, db):
    _insert_item(db, title="Moon one", isbn="9780000000026")
    db.commit()
    resp = _save(admin_client, "Moon")
    [(search_id, *_)] = _stored()
    link = _link(resp.text, search_id)
    html = admin_client.get(link).text
    assert "Moon one" in html and len(_grid(html)) == 1
    _insert_item(db, title="Moon two", isbn="9780000000033")
    _insert_item(db, title="Sun", isbn="9780000000040")
    db.commit()
    html = admin_client.get(link).text
    # The third book does not match, so a link that filters nothing fails here.
    assert "Moon one" in html and "Moon two" in html and len(_grid(html)) == 2


def test_two_readers_with_different_ratings_get_their_own_items(client, admin_user, viewer_user, db):
    mine = _insert_item(db, title="Rated by one", isbn="9780000000026", rating=10, state_user=admin_user["id"])
    theirs = _insert_item(db, title="Rated by two", isbn="9780000000033", rating=10,
                          state_user=viewer_user["id"])
    db.commit()
    seen = {}
    for who in (admin_user, viewer_user):
        signed_in(client, who)
        resp = _save(client, "Top", filters=(("rating", "5"),))
        [row] = [r for r in _stored() if r[2] == who["id"]]
        seen[who["id"]] = _grid(client.get(_link(resp.text, row[0])).text)
    assert seen[admin_user["id"]] == [str(mine)]
    assert seen[viewer_user["id"]] == [str(theirs)]


# --- refusals ----------------------------------------------------------------

def _long_filters():
    return (("q", "€" * 200), ("tag", "€" * 40))


SAVE_REFUSALS = {
    "an empty name": dict(name="   ", sentence="Enter a name."),
    "a long name": dict(name="n" * 61, sentence="Use 60 characters or fewer."),
    "nothing to save": dict(name="Nothing", filters=(), sentence="Choose a filter or a sort order first."),
    "a long query": dict(name="Long", filters=_long_filters(), sentence="This search is too long to save."),
    "conflicting types": dict(
        name="Mixed", filters=(("media_type_filter", "book"), ("media_types_filter", "dvd")),
        sentence="Choose distinct known media types, without combining single and multiple type filters."),
    "a taken name": dict(name="MOON", sentence="You already have a saved search with that name."),
}


@pytest.mark.parametrize("case", SAVE_REFUSALS.values(), ids=SAVE_REFUSALS.keys())
def test_a_refused_save_says_why_keeps_the_text_and_writes_nothing(admin_client, admin_user, case):
    _seed(admin_user, "Moon")
    before = _stored()
    resp = _save(admin_client, case["name"], filters=case.get("filters", (("q", "moon"),)))
    assert resp.status_code == 200
    assert _alert(resp.text) == case["sentence"]
    assert "HX-Trigger" not in resp.headers
    assert _stored() == before
    focused = _focused(resp.text)
    assert 'id="saved-search-name"' in focused
    assert f'value="{case["name"]}"' in resp.text


def test_a_full_panel_refuses_the_next_save(admin_client, admin_user):
    for n in range(saved_searches.MAX_PER_LIBRARY):
        _seed(admin_user, f"Search {n}")
    resp = _save(admin_client, "One more")
    assert _alert(resp.text) == "You have 50 saved searches here. Delete one first."
    assert len(_stored()) == saved_searches.MAX_PER_LIBRARY
    assert 'id="saved-search-name"' in _focused(resp.text)


RENAME_REFUSALS = {
    "an empty name": ("  ", "Enter a name."),
    "a long name": ("n" * 61, "Use 60 characters or fewer."),
    "a taken name": ("other", "You already have a saved search with that name."),
}


@pytest.mark.parametrize("typed, sentence", RENAME_REFUSALS.values(), ids=RENAME_REFUSALS.keys())
def test_a_refused_rename_keeps_the_text_and_opens_that_rows_field(admin_client, admin_user, typed, sentence):
    first = _seed(admin_user, "Moon")
    _seed(admin_user, "Other")
    before = _stored()
    resp = _rename(admin_client, first, typed)
    assert resp.status_code == 200
    assert _alert(resp.text) == sentence
    assert _stored() == before
    assert f'data-testid="saved-search-rename-input-{first}"' in _focused(resp.text)
    assert f'value="{typed}"' in resp.text
    assert re.search(r"<details class=\"text-sm\" open>", resp.text)


def test_a_name_with_markup_renders_escaped(admin_client):
    resp = _save(admin_client, "<b>bold</b>")
    assert "&lt;b&gt;bold&lt;/b&gt;" in resp.text
    assert "<b>bold</b>" not in resp.text


# --- another reader, another library, a deleted row --------------------------

def test_a_row_that_is_not_yours_answers_as_a_missing_one(client, admin_user, viewer_user):
    theirs = _seed(viewer_user, "Theirs")
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, admin_user["id"], household_id=2, role="owner")
    elsewhere = _seed(admin_user, "Elsewhere", household_id=2)
    gone = _seed(admin_user, "Soon gone")
    signed_in(client, admin_user)
    assert _delete(client, gone).status_code == 200
    before = _stored()
    answers = []
    for target in (theirs, elsewhere, gone, 999999):
        for call in (lambda t: _rename(client, t, "Hijacked"), lambda t: _delete(client, t)):
            resp = call(target)
            answers.append((resp.status_code, _alert(resp.text), "HX-Trigger" in resp.headers))
            assert 'id="saved-searches-heading"' in _focused(resp.text)
    assert set(answers) == {(200, GONE, False)}
    assert _stored() == before


# --- the library the panel was drawn for -------------------------------------

@pytest.fixture
def switched(client, admin_user):
    """A reader of two libraries, working in library 2 from a panel drawn for 1."""
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, admin_user["id"], household_id=2, role="owner")
    mine = _seed(admin_user, "Library one", household_id=1)
    signed_in(client, admin_user)
    assert client.post("/api/libraries/2/switch", follow_redirects=False).status_code == 303
    return mine


def _only_a_reload(resp):
    assert resp.status_code == 200
    assert _alert(resp.text) == LIBRARY_CHANGED
    assert "<form" not in resp.text and "<input" not in resp.text
    assert 'href="/browse?sort=newest"' in _focused(resp.text)


def test_a_save_from_another_library_writes_nothing(client, switched):
    before = _stored()
    _only_a_reload(_save(client, "Carried over", household_id="1"))
    _only_a_reload(_save(client, "No library", household_id=""))
    assert _stored() == before


def test_a_rename_after_a_switch_writes_nothing_and_offers_no_save(client, switched):
    before = _stored()
    _only_a_reload(_rename(client, switched, "Renamed", household_id="1"))
    _only_a_reload(_rename(client, switched, "Renamed", household_id=""))
    assert _stored() == before


def test_a_delete_after_a_switch_writes_nothing_and_offers_no_save(client, switched):
    before = _stored()
    _only_a_reload(_delete(client, switched, household_id="1"))
    _only_a_reload(client.delete(f"/api/saved-searches/{switched}"))
    assert _stored() == before


# --- a reader removed from the library during the request ----------------------

WRITES = {
    "save": lambda client, mine: _save(client, "After removal"),
    "rename": lambda client, mine: _rename(client, mine, "Renamed"),
    "delete": lambda client, mine: _delete(client, mine),
}


@pytest.mark.parametrize("second_library", [True, False], ids=["second library", "no other library"])
@pytest.mark.parametrize("write", WRITES.values(), ids=WRITES.keys())
def test_a_removed_reader_writes_nothing(
        client, admin_user, viewer_user, removed_member, write, second_library):
    if second_library:
        with household.household_scope(None), get_db() as db:
            db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
            _add_member(db, viewer_user["id"], household_id=2, role="owner")
    mine = _seed(viewer_user, "Mine")
    before = _stored()
    signed_in(client, viewer_user)
    removed_member(viewer_user)
    resp = write(client, mine)
    assert _stored() == before
    _only_a_reload(resp)
    assert "HX-Trigger" not in resp.headers


@pytest.mark.parametrize("write", WRITES.values(), ids=WRITES.keys())
def test_a_deleted_reader_gets_the_expired_session_answer(
        client, admin_user, viewer_user, ghost_user, write):
    """`admin_user` stays, or an instance with no user left answers with setup."""
    mine = _seed(viewer_user, "Mine")
    signed_in(client, viewer_user)
    ghost_user(viewer_user)
    resp = write(client, mine)
    assert resp.status_code == 401
    assert resp.text == "Unauthorized"
    assert _stored() == []


# --- where focus goes ---------------------------------------------------------

def test_focus_follows_the_outcome(admin_client, admin_user):
    saved = _save(admin_client)
    [(search_id, *_)] = _stored()
    assert f'data-testid="saved-search-link-{search_id}"' in _focused(saved.text)
    renamed = _rename(admin_client, search_id, "Sun")
    assert f'data-testid="saved-search-link-{search_id}"' in _focused(renamed.text)
    deleted = _delete(admin_client, search_id)
    assert 'id="saved-searches-heading"' in _focused(deleted.text)
    assert 'id="saved-searches-heading"' in _focused(_delete(admin_client, search_id).text)
    assert 'id="saved-searches-heading"' in _focused(_rename(admin_client, search_id, "x").text)


def test_every_control_replaces_the_panel_and_syncs_on_it(admin_client, admin_user):
    _seed(admin_user, "Moon")
    html = _save(admin_client, "   ").text
    for kind in ("hx-post", "hx-delete"):
        assert html.count(kind) >= 1
    controls = len(re.findall(r"\bhx-(?:post|delete)=", html))
    assert controls == html.count('hx-target="#saved-searches"') == html.count('hx-swap="innerHTML"')
    assert controls == html.count('hx-sync="#saved-searches:drop"')
    assert 'maxlength="60"' in html and "hx-confirm=" in html


def test_the_save_form_sends_the_page_filters_and_its_library(admin_client):
    html = _save(admin_client, "   ").text
    assert 'name="household_id" value="1"' in html
    sent = re.findall(r"\[name='([^']+)'\]", re.search(r'hx-include="([^"]*)"', html).group(1))
    assert sent == [f.name for f in browse_filters.FILTERS]


def test_a_refusal_is_worded_beside_the_field_it_is_about(admin_client, admin_user):
    """The panel scrolls, so a sentence above a long list would be out of sight."""
    _seed(admin_user, "Moon")
    other = _seed(admin_user, "Sun")
    for html, form in (
        (_save(admin_client, "moon").text, "saved-searches-form"),
        (_rename(admin_client, other, "moon").text, f"saved-search-rename-form-{other}"),
    ):
        assert html.count(' id="saved-searches-notice"') == 1
        assert 'id="saved-searches-notice"' in re.search(
            rf'data-testid="{form}".*?</form>', html, re.S).group(0)
        assert 'aria-describedby="saved-searches-notice"' in _focused(html)
