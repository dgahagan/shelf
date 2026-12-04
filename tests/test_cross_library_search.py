"""Other libraries' matches on Browse (`/browse`, `/api/search`).

Both routes render `fragments/other_libraries.html` through
`cross_library.browse_context`. Libraries are seeded on an unscoped committed
connection (G48); the session user is a member of library 1 and, per test, of
others. Only real media types are used (G140).
"""

import re

import pytest

from app import household
from app.database import get_db
from app.services import api_tokens, cross_library
from tests.conftest import _add_member, _insert_item

ROUTES = ["/browse", "/api/search"]
MARK = 'data-testid="other-libraries"'


def _lib(hid, name, user_id=None, role="member"):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (?, ?)", (hid, name))
        if user_id:
            _add_member(db, user_id, household_id=hid, role=role)


def _put(hid, title, **kw):
    with household.household_scope(None), get_db() as db:
        _insert_item(db, title=title, household_id=hid, **kw)


def _section(html):
    assert MARK in html, "section missing"
    start = html.rindex("<section", 0, html.index(MARK))
    return html[start:html.index("</section>", start) + len("</section>")]


def _without_section(html):
    """The active library's own response: the response minus the section."""
    sec = _section(html)
    return html.replace(sec, "")


def _grid(html):
    """The item-grid region: the page's toggle gains `checked` with the
    parameter, so the comparison is scoped to what the grid swap carries."""
    if 'id="item-grid"' not in html:
        return html
    start = html.index('id="item-grid"')
    end = html.find("<noscript>", start)
    return html[start:] if end < 0 else html[start:end]


@pytest.fixture
def user(admin_user):
    return admin_user


@pytest.fixture
def two(admin_client, user):
    _lib(2, "Second", user["id"])
    _put(2, "Zebra Remote", isbn="9782000000001", authors="Zed Author")
    _put(1, "Zebra Home", isbn="9781000000001")
    return admin_client


@pytest.mark.parametrize("route", ROUTES)
def test_member_library_hit_renders_group(two, route):
    html = two.get(f"{route}?q=zebra&all_libraries=1").text
    sec = _section(html)
    assert "Zebra Remote" in sec and "Zed Author" in sec
    assert "Second" in sec and "Zebra Home" not in sec
    assert 'action="/api/libraries/2/switch"' in sec
    assert 'data-testid="other-library-switch"' in sec


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("role", ["owner", "member", "viewer"])
def test_private_trashed_and_wishlist_never_show(admin_client, user, route, role):
    _lib(2, "Second", user["id"], role=role)
    _put(2, "Zebra Public", isbn="9782000000001")
    _put(2, "Zebra Private", isbn="9782000000002", visibility="private")
    _put(2, "Zebra Trashed", isbn="9782000000003", deleted_at="2026-01-01 00:00:00")
    _put(2, "Zebra Wish", isbn="9782000000004", owned=0, wishlisted=True)
    sec = _section(admin_client.get(f"{route}?q=zebra&all_libraries=1").text)
    assert "Zebra Public" in sec
    for t in ("Private", "Trashed", "Wish"):
        assert f"Zebra {t}" not in sec


@pytest.mark.parametrize("route", ROUTES)
def test_only_member_libraries_and_a_left_library_vanishes(admin_client, user, route):
    _lib(2, "Second", user["id"])
    _lib(3, "Third", user["id"])
    _lib(4, "Fourth")  # the admin is a server admin but not a member
    for hid in (2, 3, 4):
        _put(hid, f"Zebra L{hid}", isbn=f"978200000{hid}001")
    sec = _section(admin_client.get(f"{route}?q=zebra&all_libraries=1").text)
    assert "Zebra L2" in sec and "Zebra L3" in sec
    assert "Zebra L4" not in sec and "Fourth" not in sec
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE household_id = 3 AND user_id = ?",
                   (user["id"],))
    sec = _section(admin_client.get(f"{route}?q=zebra&all_libraries=1").text)
    assert "Zebra L2" in sec and "Zebra L3" not in sec and "Third" not in sec


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("extra", ["&library=3", "&household_id=3", "&all_libraries=3"])
def test_query_string_cannot_pick_a_library(admin_client, user, route, extra):
    _lib(2, "Second", user["id"])
    _lib(3, "Third")
    _put(3, "Zebra Three", isbn="9782000000003")
    _put(2, "Zebra Two", isbn="9782000000002")
    base = f"{route}?q=zebra"
    html = admin_client.get(base + "&all_libraries=1" + extra if "all_libraries=3" not in extra
                            else base + extra).text
    assert "Zebra Three" not in html and "Third" not in html
    # not vacuous: the parameter suppresses no legitimate group
    if "all_libraries=3" not in extra:  # that value turns the section off, by design
        assert "Zebra Two" in _section(html)


@pytest.mark.parametrize("route", ROUTES)
def test_all_libraries_other_value_is_off(two, route):
    html = two.get(f"{route}?q=zebra&all_libraries=2").text
    assert MARK not in html and "Zebra Remote" not in html


@pytest.mark.parametrize("route", ROUTES)
def test_minimal_fields(two, route):
    with household.household_scope(None), get_db() as db:
        item_id = _insert_item(db, title="Zebra Secret", isbn="9782000000009", household_id=2,
                               notes="hidden-note-text", cover_path="covers/x.jpg")
        db.execute("INSERT INTO locations (name, household_id) VALUES ('VaultRoom', 2)")
        db.execute("INSERT INTO tags (name, household_id) VALUES ('hiddentag', 2)")
    sec = _section(two.get(f"{route}?q=zebra&all_libraries=1").text)
    assert "Zebra Secret" in sec  # an empty slice cannot pass
    for bad in ("/item/", "/covers/", "VaultRoom", "hiddentag", "hidden-note-text",
                f'"{item_id}"', f"/{item_id}"):
        assert bad not in sec


@pytest.mark.parametrize("route", ROUTES)
def test_legacy_media_type_falls_back_to_raw_value(two, route):
    with household.household_scope(None), get_db() as db:
        i = _insert_item(db, title="Zebra Legacy", isbn="9782000000008", household_id=2)
        db.execute("UPDATE items SET media_type = 'laserdisc' WHERE id = ?", (i,))
    sec = _section(two.get(f"{route}?q=zebra&all_libraries=1").text)
    assert "laserdisc" in sec


@pytest.mark.parametrize("route", ROUTES)
def test_cap_and_more_line(admin_client, user, route):
    _lib(2, "Second", user["id"])
    for n in range(7):
        _put(2, f"Zebra {n}", isbn=f"97820000000{n}{n}")
    sec = _section(admin_client.get(f"{route}?q=zebra&all_libraries=1").text)
    assert sec.count('data-testid="other-library-row"') == 5
    assert "and 2 more in Second" in sec
    assert 'action="/api/libraries/2/switch"' in sec


def test_parity_between_routes(two):
    a = _section(two.get("/browse?q=zebra&all_libraries=1").text)
    b = _section(two.get("/api/search?q=zebra&all_libraries=1").text)
    assert " ".join(a.split()) == " ".join(b.split())


@pytest.mark.parametrize("route", ROUTES)
def test_active_library_response_unchanged_outside_the_section(two, route):
    off = _grid(two.get(f"{route}?q=zebra").text)
    on = _without_section(_grid(two.get(f"{route}?q=zebra&all_libraries=1").text))
    assert MARK not in off
    assert "".join(on.split()) == "".join(off.split())
    assert "Zebra Home" in on


@pytest.mark.parametrize("route", ROUTES)
def test_no_hit_anywhere_says_so(admin_client, user, route):
    _lib(2, "Second", user["id"])
    sec = _section(admin_client.get(f"{route}?q=nothingmatches&all_libraries=1").text)
    assert "No matches in your other libraries." in sec


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("qs", ["q=&all_libraries=1", "q=%20%20&all_libraries=1", "q=zebra"])
def test_no_section_without_q_or_parameter(two, route, qs):
    assert MARK not in two.get(f"{route}?{qs}").text


def test_no_section_on_page_two(two, monkeypatch):
    calls = []
    real = cross_library.search
    monkeypatch.setattr(cross_library, "search", lambda *a, **k: calls.append(a) or real(*a, **k))
    assert MARK in two.get("/api/search?q=zebra&all_libraries=1").text
    assert len(calls) == 1  # positive control: the spy sees a page-1 search
    assert MARK not in two.get("/api/search?q=zebra&all_libraries=1&page=2").text
    assert len(calls) == 1  # page two discards the query rather than searching


@pytest.mark.parametrize("route", ROUTES)
def test_the_capped_q_reaches_the_search(two, monkeypatch, route):
    """R8b: both routes pass `values["q"]` (cut to 200), never the raw string."""
    seen = []
    monkeypatch.setattr(cross_library, "search", lambda user, q: seen.append(q) or [])
    two.get(f"{route}?q={'z' * 300}&all_libraries=1")
    assert [len(q) for q in seen] == [200]


@pytest.mark.parametrize("route", ROUTES)
def test_single_library_user_gets_no_section(admin_client, route):
    _put(1, "Zebra Home", isbn="9781000000001")
    assert MARK not in admin_client.get(f"{route}?q=zebra&all_libraries=1").text


def test_token_reads_its_own_library_only(client, two, user):
    with get_db() as db:
        token = api_tokens.create(db, user["id"], "script", household_id=1)["token"]
    client.cookies.clear()
    h = {"Authorization": f"Bearer {token}"}
    r = client.get("/api/v1/items?q=zebra", headers=h)
    assert r.status_code == 200
    assert "Zebra Home" in r.text and "Zebra Remote" not in r.text
    # v1 refuses a parameter it does not know; the rider is not widened into it.
    r = client.get("/api/v1/items?q=zebra&all_libraries=1", headers=h)
    assert r.status_code == 422
    assert r.json()["error"] == "invalid_parameter"
    assert r.json()["parameter"] == "all_libraries"
    assert "Zebra Remote" not in r.text


def _toggles(html):
    return re.findall(r'<input[^>]*name="all_libraries"[^>]*>', html)


def test_toggle_is_one_unchecked_element_for_a_two_library_user(two):
    found = _toggles(two.get("/browse").text)
    assert len(found) == 1
    assert "checked" not in found[0]
    assert 'data-testid="all-libraries-toggle"' in found[0]


def test_toggle_is_checked_with_the_parameter(two):
    found = _toggles(two.get("/browse?q=zebra&all_libraries=1").text)
    assert len(found) == 1 and "checked" in found[0]


@pytest.mark.parametrize("qs", ["", "?all_libraries=1"])
def test_one_library_user_has_no_toggle(admin_client, qs):
    assert _toggles(admin_client.get("/browse" + qs).text) == []


def test_no_js_page_carries_no_all_libraries_parameter(two):
    html = two.get("/browse?q=zebra&all_libraries=1").text
    noscript = html[html.index("<noscript>"):html.index("</noscript>")]
    assert "all_libraries" not in noscript


def test_toggle_hx_include_rides_on_other_controls_not_itself(two):
    html = two.get("/browse").text
    own = _toggles(html)[0]
    assert "[name='all_libraries']" not in own
    q = re.search(r'<input type="search" name="q"[^>]*>', html, re.S).group(0)
    assert "[name='all_libraries']" in q
