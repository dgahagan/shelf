"""Every signed-in page names the library, person and reader it was drawn for.

`base.html` renders the value into `<meta name="shelf-page-owner">`, from the
template wrapper in `app/main.py`; `static/js/csrf.js` sends it with a write, and
`AuthMiddleware` compares it (`auth.page_owner`). The value can only cause a
refusal: tests/test_reading_as.py holds the check on a write, and this file the
check on a stream and the page check. It also holds what csrf.js relies on in the
templates when it sends a plain form.

Every seed is committed before the first request (G48).
"""

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from app import household
from app.database import get_db
from tests.conftest import _add_member, _create_reader, _create_user, _insert_item, signed_in

OWNER_HEADER = "X-Shelf-Page-Owner"
REFUSED = ("This page is open for another person or library. Nothing was saved. "
           "Reload the page to go on as you are now.")
NOT_STARTED = ("This page is open for another person or library. Nothing was started. "
               "Reload the page to go on as you are now.")
TAG = re.compile(r'<meta name="shelf-page-owner" content="([^"]*)">')

#: Fewer pages than this means the walk no longer finds them.
MIN_PAGES = 30


@pytest.fixture
def world(client):
    """Olive, an owner of libraries 1 and 2, guards Mia in library 1. Each
    library has one book, in a series and in a location."""
    olive = _create_user("olive", "password123", "Olive", "admin")
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second Shelf')")
        _add_member(db, olive["id"], household_id=2, role="owner")
    paths = {}
    for hid, isbn in ((1, "9780000000111"), (2, "9780000000222")):
        with household.household_scope(hid), get_db() as db:
            location = db.execute("INSERT INTO locations (name, label, household_id) VALUES ('Den', 'Den', ?) "
                                  "RETURNING id", (hid,)).fetchone()[0]
            item = _insert_item(db, title="Moon", isbn=isbn, series_name="Orbits",
                                location_id=location, household_id=hid)
        paths[hid] = (f"/item/{item}", "/series/Orbits", f"/location/{location}")
    mia = _create_reader("Mia", guardians=(olive["id"],))
    signed_in(client, olive)
    return {"me": olive["id"], "mia": mia, "paths": paths}


def _act_as(client, world, who):
    """Put the session in one of three states; its library and owner value."""
    if who == "reader":
        client.cookies.set(household.READING_AS_COOKIE, str(world["mia"]))
        return 1, f"1:{world['me']}:{world['mia']}"
    if who == "second library":
        client.cookies.set("shelf_library", "2")
        return 2, f"2:{world['me']}:"
    return 1, f"1:{world['me']}:"


def _parameterless_pages(client):
    """Every GET path without a parameter. No page lives under /api, and some of
    those routes start work or call a provider."""
    return sorted({r.path for r in client.app.routes
                   if "GET" in (getattr(r, "methods", None) or ())
                   and "{" not in r.path and not r.path.startswith("/api/")})


@pytest.mark.parametrize("who", ["self", "reader", "second library"])
def test_every_page_names_the_owner_the_check_accepts(client, world, who):
    hid, own = _act_as(client, world, who)
    pages = {}
    for path in (*_parameterless_pages(client), *world["paths"][hid]):
        resp = client.get(path, follow_redirects=False)
        if "data-top-bar" in resp.text:
            pages[path] = resp.text
    assert len(pages) >= MIN_PAGES, sorted(pages)
    assert {"/", "/browse", "/settings", "/library/sharing", *world["paths"][hid]} <= set(pages)
    assert {path: TAG.findall(html) for path, html in pages.items()} == {path: [own] for path in pages}
    # In the head, the only place csrf.js reads it from.
    assert all(TAG.search(html).start() < html.index("</head>") for html in pages.values())

    # The server takes that value as its own, and no other.
    item = world["paths"][hid][0].rsplit("/", 1)[1]

    def write(owner):
        return client.post(f"/api/items/{item}/reading-status", data={"status": "reading"},
                           headers={OWNER_HEADER: owner}, follow_redirects=False).status_code

    assert write(own) == 200
    assert write(own + "9") == 409


@pytest.mark.parametrize("who", ["self", "second library"])
def test_the_sharing_page_keeps_its_forms_library_beside_the_owner(client, world, who):
    """The Readers card has a context name `drawn_for` of its own, the bare
    library id of its create form (G226). The page's owner must not replace it."""
    hid, own = _act_as(client, world, who)
    html = client.get("/library/sharing").text
    assert TAG.findall(html) == [own]
    form = html[html.index("/api/library/readers"):]
    assert re.search(r'name="household_id" value="([^"]*)"', form).group(1) == str(hid)


@pytest.mark.parametrize("who", ["self", "reader"])
def test_a_base_path_does_not_change_the_value(client, world, with_base_path, who):
    _, own = _act_as(client, world, who)
    html = client.get("/browse").text
    assert f'<meta name="shelf-base" content="{with_base_path}">' in html
    assert TAG.findall(html) == [own]


def test_a_signed_out_page_has_no_tag(client, world):
    client.cookies.delete("access_token")
    resp = client.get("/login")
    assert resp.status_code == 200
    assert "shelf-page-owner" not in resp.text


def test_a_person_without_a_library_still_gets_a_page(client):
    """The wrapper meets a user with no library too, who has no owner value."""
    nora = _create_user("nora", "password123", "Nora", "viewer")
    with household.household_scope(None), get_db() as db:
        db.execute("DELETE FROM household_members WHERE user_id = ?", (nora["id"],))
    signed_in(client, nora)
    resp = client.get("/")
    assert resp.status_code == 403 and "shelf-page-owner" not in resp.text


@pytest.mark.parametrize("household_id, expected", [(3, "3:7:"), (None, "")], ids=["a library", "no library"])
@pytest.mark.parametrize("by_keyword", [False, True], ids=["positional", "keyword"])
def test_a_route_cannot_replace_the_owner(client, by_keyword, household_id, expected):
    """Whichever way the route passes its context to the template wrapper."""
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b"",
                       "app": client.app})
    request.state.user = {"id": 7, "household_id": household_id, "role": "viewer"}
    request.state.reading_as = None
    context = {"page_drawn_for": "9:9:"}
    render = client.app.state.templates.TemplateResponse
    if by_keyword:
        render(request, "reading_as_stale.html", context=context)
    else:
        render(request, "reading_as_stale.html", context)
    assert context["page_drawn_for"] == expected


# --- a stream opened by a page of another owner -------------------------------

STREAMS = [
    "/api/covers/bulk-retry/stream",
    "/api/hardcover/export/stream",
    "/api/hardcover/import/stream",
    "/api/hardcover/series-backfill/stream",
    "/api/kavita/sync/stream",
    "/api/komga/sync/stream",
    "/api/romm/sync/stream",
    "/api/sync/audiobookshelf/stream",
    "/api/synopses/backfill/stream",
    "/api/valuate/stream",
]


def _wrong_owners(world):
    """Owner values that are not Olive's own in library 1."""
    me, mia = world["me"], world["mia"]
    return {"person": f"1:{mia}:", "library": f"2:{me}:", "reader": f"1:{me}:{mia}", "empty": "", "junk": "x"}


def _stream(client, path, **params):
    return client.get(path, params=params, headers={"Accept": "text/event-stream"}, follow_redirects=False)


def _frames(resp):
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    return [json.loads(f.removeprefix("data: ")) for f in resp.text.split("\n\n") if f]


@pytest.fixture
def ran(client, monkeypatch):
    """The streams whose route ran. Each route is replaced behind its own gates,
    so that a test starts no sync and asks no provider."""
    calls = []

    def stand_in(path):
        async def route(**_):
            calls.append(path)
            return PlainTextResponse("ran")
        return route

    for r in client.app.routes:
        if r.path in STREAMS:
            monkeypatch.setattr(r.dependant, "call", stand_in(r.path))
    return calls


def test_the_list_of_streams_is_complete(client):
    assert sorted(r.path for r in client.app.routes if r.path.endswith("/stream")) == STREAMS


@pytest.mark.parametrize("path", STREAMS)
def test_a_stream_from_a_page_of_another_owner_does_not_run(client, world, ran, path):
    for value in _wrong_owners(world).values():
        assert _frames(_stream(client, path, page_owner=value)) == [{"type": "error", "message": NOT_STARTED}]
    assert ran == []


@pytest.mark.parametrize("path", STREAMS)
def test_a_stream_with_its_own_owner_or_none_runs(client, world, ran, path):
    assert _stream(client, path, page_owner=f"1:{world['me']}:").text == "ran"
    assert _stream(client, path).text == "ran"
    assert ran == [path, path]


def test_a_refused_stream_still_clears_a_stale_reading_as_cookie(client, world, ran):
    """The answer is given before the route, and so before the usual clearing."""
    client.cookies.set(household.READING_AS_COOKIE, "abc")
    resp = _stream(client, STREAMS[0], page_owner="9:9:")
    assert _frames(resp)[0]["message"] == NOT_STARTED
    [cookie] = [h for h in resp.headers.get_list("set-cookie") if h.startswith(household.READING_AS_COOKIE)]
    assert "max-age=0" in cookie.lower()


def test_no_other_read_looks_at_the_owner(client, world):
    for path in ("/browse", world["paths"][1][0]):
        resp = client.get(path, params={"page_owner": "9:9:"}, headers={OWNER_HEADER: "9:9:"})
        assert resp.status_code == 200 and "data-top-bar" in resp.text


# --- the page check -----------------------------------------------------------


def _page_check(client, owner=None, **headers):
    if owner is not None:
        headers[OWNER_HEADER] = owner
    return client.post("/api/page-check", headers=headers, follow_redirects=False)


def test_the_page_check_passes_for_a_viewer(client):
    vera = _create_user("vera", "password123", "Vera", "viewer")
    signed_in(client, vera)
    for owner in (f"1:{vera['id']}:", None):
        resp = _page_check(client, owner)
        assert resp.status_code == 204 and resp.content == b""


@pytest.mark.parametrize("who", ["self", "reader", "second library"])
def test_the_page_check_answers_as_a_write_would(client, world, who):
    _, own = _act_as(client, world, who)
    assert _page_check(client, own).status_code == 204
    for owner in {*_wrong_owners(world).values(), f"1:{world['me']}:"} - {own}:
        resp = _page_check(client, owner)
        assert resp.status_code == 409, owner
        assert resp.json() == {"ok": False, "error": REFUSED, "message": REFUSED}


def test_a_signed_out_page_check_leads_to_the_sign_in_page(client, world):
    client.cookies.delete("access_token")
    resp = _page_check(client, f"1:{world['me']}:")
    assert resp.status_code == 303 and resp.headers["location"] == "/login"


def test_a_page_check_needs_the_token(client, world):
    del client.headers["X-CSRF-Token"]
    assert _page_check(client, f"1:{world['me']}:").status_code == 403


def test_a_change_of_the_proxied_person_is_refused(proxied_client):
    """Proxy sign-in changes the person without a change of any cookie."""
    before = _create_user("gwen", "password123", "Gwen", "editor")
    now = _create_user("otto", "password123", "Otto", "editor")
    with get_db() as db:
        item = _insert_item(db, title="Moon", isbn="9780000000111")
    proxied_client.cookies.set("csrf_token", "proxy-csrf")
    signed = {"Remote-User": "otto", "X-CSRF-Token": "proxy-csrf"}

    def write(user):
        return proxied_client.post(f"/api/items/{item}/reading-status", data={"status": "reading"},
                                   headers=signed | {OWNER_HEADER: f"1:{user['id']}:"}, follow_redirects=False)

    def states():
        with household.household_scope(None), household.user_scope(None), get_db() as db:
            return [tuple(r) for r in db.execute("SELECT user_id, reading_status FROM user_item_state")]

    assert write(before).status_code == 409
    assert _page_check(proxied_client, f"1:{before['id']}:", **signed).status_code == 409
    assert states() == []
    assert _page_check(proxied_client, f"1:{now['id']}:", **signed).status_code == 204
    assert write(now).status_code == 200
    assert states() == [(now["id"], "reading")]


# --- plain forms ----------------------------------------------------------------

TEMPLATES = Path(__file__).resolve().parent.parent / "app" / "templates"


def _inlined(source, depth=0):
    """A template's text with its includes in place, and without its Jinja."""
    assert depth < 10
    source = re.sub(r"\{#.*?#\}", "", source, flags=re.S)
    source = re.sub(
        r"""\{%-?\s*include\s+["']([^"']+)["'].*?%\}""",
        lambda m: _inlined((TEMPLATES / m.group(1)).read_text(), depth + 1), source, flags=re.S)
    return re.sub(r"\{\{.*?\}\}", "x", re.sub(r"\{%.*?%\}", " ", source, flags=re.S), flags=re.S)


class _PlainForms(HTMLParser):
    """Every form the browser itself posts, each with its controls: those inside it,
    and those that name it with `form=`."""

    def __init__(self, source):
        super().__init__()
        self.forms, self.current, self.apart = [], None, []
        self.feed(source)
        for control in self.apart:
            for form in self.forms:
                if form["attrs"].get("id") == control[1]["form"]:
                    form["controls"].append(control)
        self.forms = [f for f in self.forms if self._is_plain(f["attrs"])]

    @staticmethod
    def _is_plain(attrs):
        return ((attrs.get("method") or "").lower() == "post"
                and not any(a.startswith(("hx-post", "hx-put", "hx-patch", "hx-delete")) for a in attrs)
                and "@submit.prevent" not in attrs)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.current = {"attrs": attrs, "controls": []}
            self.forms.append(self.current)
        elif tag in ("button", "input", "select", "textarea", "output", "fieldset", "object", "img"):
            if "form" in attrs:
                self.apart.append((tag, attrs))
            elif self.current:
                self.current["controls"].append((tag, attrs))

    def handle_endtag(self, tag):
        if tag == "form":
            self.current = None


def _lost_by_native_submit(form):
    """What the form's own submit() would leave out, or call something else instead of."""
    found = [a for a in ("target",) if a in form["attrs"]]
    for tag, attrs in form["controls"]:
        kind = (attrs.get("type") or ("submit" if tag == "button" else "text")).lower()
        if tag in ("button", "input") and kind in ("submit", "image"):
            found += [a for a in ("name", "target", "formaction", "formmethod", "formtarget", "formenctype",
                                  "formnovalidate") if a in attrs]
        found += [f"a control called {attrs[a]}" for a in ("name", "id")
                  if attrs.get(a) in ("submit", "action", "method")]
    return found


def _plain_forms_of_the_base_layout():
    """{template: its plain forms}. A fragment can be swapped into any page, so only the
    pages with a layout of their own are left out."""
    forms = {}
    for path in sorted(TEMPLATES.rglob("*.html")):
        source = path.read_text()
        if "<html" in source and path.name != "base.html":
            continue
        forms[path.relative_to(TEMPLATES).as_posix()] = _PlainForms(_inlined(source)).forms
    return forms


def test_native_submit_loses_nothing_of_a_plain_form():
    """csrf.js sends a plain form with submit(), which leaves out the pressed button."""
    forms = _plain_forms_of_the_base_layout()
    assert sum(map(len, forms.values())) >= 50
    assert {"borrow_requests.html", "fragments/settings/library.html", "fragments/music_match.html"} <= {
        name for name, found in forms.items() if found}
    lost = {name: found for name, group in forms.items() if (found := [
        (f["attrs"].get("action"), what) for f in group if (what := _lost_by_native_submit(f))])}
    assert lost == {}


@pytest.mark.parametrize("planted, found", [
    ('<form method="post"><button name="go">Go</button></form>', ["name"]),
    ('<form method="POST"><input type="submit" name="go"></form>', ["name"]),
    ('<form method="post"><button type="submit" formaction="/x" formmethod="get">Go</button></form>',
     ["formaction", "formmethod"]),
    ('<form method="post" target="_blank"></form>', ["target"]),
    ('<form method="post"><button formtarget="_blank">Go</button></form>', ["formtarget"]),
    ('<form method="post"><input name="action"><select name="method"></select><p><input id="submit"></p></form>',
     ["a control called action", "a control called method", "a control called submit"]),
    ('<form id="f" method="post"></form><button form="f" name="go">Go</button>', ["name"]),
    # What is allowed: a button that sends nothing, and htmx's own target.
    ('<form method="post"><button type="button" name="b" hx-get="/x" hx-target="#y">Look</button>'
     '<input name="title"></form>', []),
])
def test_the_check_of_plain_forms_sees_a_planted_one(planted, found):
    [form] = _PlainForms(planted).forms
    assert _lost_by_native_submit(form) == found


def test_only_the_ways_out_of_a_page_are_sent_without_asking():
    """Leave library is not one of them."""
    marked = []
    for path in sorted(TEMPLATES.rglob("*.html")):
        source = re.sub(r"\{#.*?#\}", "", path.read_text(), flags=re.S)
        name = path.relative_to(TEMPLATES).as_posix()
        marked += [(name, action) for action in re.findall(
            r'<form method="POST" action="\{\{ base_path \}\}([^"]*)"[^>]* ?data-any-owner\b', source)]
        assert source.count("data-any-owner") == sum(n == name for n, _ in marked), name
    switch, menu = "/api/libraries/{{ lib.id }}/switch", "fragments/account_menu.html"
    assert marked == [
        (menu, switch), (menu, "/reading-as"), (menu, "/reading-as"), (menu, "/logout"),
        ("fragments/other_libraries.html", switch), ("fragments/reading_as_banner.html", "/reading-as"),
        ("libraries.html", switch)]
