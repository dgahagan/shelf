"""Showing who is being read as (managed readers, design §3 and §5; impl plan T10).

The banner, the account menu's "Reading as" group, the page's
`shelf-reading-as` meta tag, the Users list's managed row and the archive
preview's line, plus the browser half of the reading-as word (triage
codex-R3): csrf.js sends it on every htmx write, the wrapper in app.js on every
write by fetch, and the item edit form's action carries it.

The pages are rendered through the app. The JS halves are pinned by reading
the static files, in the project's style for JS pins. Every seed is committed
before the first request (G48).
"""

import importlib.util
import re
from pathlib import Path

import pytest

from app import household
from app.database import get_db
from tests.conftest import _add_member, _create_reader, _create_user, _insert_item, signed_in

ROOT = Path(__file__).resolve().parent.parent
COOKIE = "shelf_reading_as"

# The CSRF lint's call-site reader, loaded the way tests/test_csrf_lint.py does.
_spec = importlib.util.spec_from_file_location("check_csrf_fetch", ROOT / "scripts/check_csrf_fetch.py")
_check_csrf_fetch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_check_csrf_fetch)


@pytest.fixture
def world(client):
    """Olive, an owner, guards Mia and Zed; Kit is guarded by someone else."""
    owner = _create_user("olive", "password123", "Olive", "admin")
    other = _create_user("otto", "password123", "Otto", "editor")
    with get_db() as db:
        _add_member(db, other["id"], role="member")
        item = _insert_item(db, title="Moon", isbn="9780000000111")
    mia = _create_reader("Mia", guardians=(owner["id"],))
    zed = _create_reader("Zed", guardians=(owner["id"],))
    kit = _create_reader("Kit", guardians=(other["id"],))
    signed_in(client, owner)
    return {"owner": owner, "other": other, "mia": mia, "zed": zed, "kit": kit, "item": item}


def _pages(world):
    return ("/", "/browse", f"/item/{world['item']}")


def _meta(html):
    m = re.search(r'<meta name="shelf-reading-as" content="([^"]*)">', html)
    return m.group(1) if m else None


def _option_ids(html):
    return [int(i) for i in re.findall(r'data-testid="reading-as-option" data-reader-id="(\d+)"', html)]


# --- the banner -----------------------------------------------------------------


def test_the_banner_shows_on_home_browse_and_an_item_page_while_reading_as(client, world):
    client.cookies.set(COOKIE, str(world["mia"]))
    for path in _pages(world):
        html = client.get(path).text
        assert 'data-testid="reading-as-banner"' in html, path
        banner = html[html.index('data-testid="reading-as-banner"'):]
        banner = banner[:banner.index("</form>")]
        assert 'role="status"' in html[html.index('id="reading-as-banner"'):][:200]
        assert "Reading as Mia" in banner
        assert "wrap-anywhere" in banner  # G195
        assert 'data-testid="reading-as-back"' in banner
        assert 'action="/reading-as"' in banner
        assert 'name="reader_id" value=""' in banner


def test_no_banner_on_those_pages_otherwise(client, world):
    for path in _pages(world):
        html = client.get(path).text
        assert 'data-testid="reading-as-banner"' not in html, path
        assert "Reading as Mia" not in html


def test_the_banner_back_to_me_clears_the_cookie(client, world):
    client.cookies.set(COOKIE, str(world["mia"]))
    resp = client.post("/reading-as", data={"reader_id": ""}, follow_redirects=False)
    assert resp.status_code == 303
    assert any(h.startswith(f"{COOKIE}=") and "max-age=0" in h.lower()
               for h in resp.headers.get_list("set-cookie"))


# --- the switcher ---------------------------------------------------------------


def test_the_switcher_lists_exactly_the_readers_you_guard(client, world):
    html = client.get("/").text
    assert 'data-testid="reading-as-switcher"' in html
    assert sorted(_option_ids(html)) == sorted([world["mia"], world["zed"]])
    assert world["kit"] not in _option_ids(html)
    switcher = html[html.index('data-testid="reading-as-switcher"'):]
    assert "Reading as" in switcher[:400]
    assert "max-h-48 overflow-y-auto" in switcher  # codex-R9
    # No Back to me while reading as yourself.
    assert 'data-testid="reading-as-menu-back"' not in html


def test_the_switcher_offers_back_to_me_while_one_is_active(client, world):
    client.cookies.set(COOKIE, str(world["zed"]))
    html = client.get("/").text
    assert 'data-testid="reading-as-menu-back"' in html
    assert sorted(_option_ids(html)) == sorted([world["mia"], world["zed"]])
    active = re.search(r'data-reader-id="%d"\s+aria-current="true"' % world["zed"], html)
    assert active, "the active reader is marked"


def test_the_switcher_is_absent_for_a_person_who_guards_no_one(client, world):
    loner = _create_user("lena", "password123", "Lena", "admin")
    signed_in(client, loner)
    html = client.get("/").text
    assert 'data-testid="reading-as-switcher"' not in html
    assert 'data-testid="reading-as-option"' not in html


def test_the_switcher_lists_only_the_active_librarys_readers(client, world):
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second Shelf')")
        _add_member(db, world["owner"]["id"], household_id=2, role="owner")
    ana = _create_reader("Ana", household_id=2, guardians=(world["owner"]["id"],))
    assert _option_ids(client.get("/").text).count(ana) == 0
    client.cookies.set("shelf_library", "2")
    assert _option_ids(client.get("/").text) == [ana]


def test_each_switcher_option_posts_its_reader_to_reading_as(client, world):
    html = client.get("/").text
    for rid in (world["mia"], world["zed"]):
        form = re.search(r'<form method="POST" action="/reading-as" data-any-owner>\s*'
                         r'<input type="hidden" name="reader_id" value="%d">' % rid, html)
        assert form, rid


# --- the meta tag ---------------------------------------------------------------


def test_the_meta_tag_carries_the_readers_id_while_reading_as(client, world):
    client.cookies.set(COOKIE, str(world["mia"]))
    for path in _pages(world):
        assert _meta(client.get(path).text) == str(world["mia"]), path


def test_the_meta_tag_is_empty_otherwise(client, world):
    for path in _pages(world):
        assert _meta(client.get(path).text) == "", path


def test_a_stale_cookie_draws_an_empty_tag(client, world):
    client.cookies.set(COOKIE, str(world["kit"]))  # someone else's reader
    assert _meta(client.get("/").text) == ""


def test_a_signed_out_page_has_no_tag(client):
    resp = client.get("/login")
    assert resp.status_code == 200
    assert _meta(resp.text) is None


# --- the item edit form's word --------------------------------------------------


def test_the_item_edit_form_action_carries_the_word(client, world):
    item = world["item"]
    html = client.get(f"/item/{item}/edit").text
    assert f'action="/api/items/{item}?reading_as=self"' in html
    client.cookies.set(COOKIE, str(world["mia"]))
    html = client.get(f"/item/{item}/edit").text
    assert f'action="/api/items/{item}?reading_as={world["mia"]}"' in html


# --- the Users list -------------------------------------------------------------


USERS = (ROOT / "app/templates/fragments/settings/users.html").read_text()


def _not_managed_branches(src):
    return re.findall(r'<template x-if="!u\.managed">(.*?)</template>', src, re.S)


def test_reset_pw_and_server_admin_live_only_in_the_not_managed_branch():
    branches = _not_managed_branches(USERS)
    inside = "".join(branches)
    assert "resetPassword(" in inside and "Reset password" in inside
    assert "toggleServerAdmin(" in inside
    outside = USERS
    for b in branches:
        outside = outside.replace(b, "")
    assert "resetPassword(" not in outside
    assert "Reset password" not in outside
    assert "toggleServerAdmin(" not in outside
    # Delete stays for every row.
    assert "deleteUser(u.id" in outside


def test_a_managed_row_says_reader_where_the_username_is():
    assert 'x-show="u.managed"' in USERS
    assert "Reader (no sign-in)" in USERS
    assert """x-show="!u.managed" class="text-shelf-muted text-sm ml-1" x-text="'@' + u.username\"""" in USERS
    name = USERS[USERS.index('data-testid="user-row-name"') - 200:USERS.index('data-testid="user-row-name"')]
    assert "wrap-anywhere" in name  # codex-R9


def test_the_users_api_marks_the_reader_managed(client, world):
    rows = {u["id"]: u for u in client.get("/api/users").json()}
    assert rows[world["mia"]]["managed"] is True
    assert rows[world["owner"]["id"]]["managed"] is False


# --- the archive preview --------------------------------------------------------


def test_the_archive_preview_names_the_reader():
    data = (ROOT / "app/templates/fragments/settings/data.html").read_text()
    line = re.search(r'<p [^>]*data-testid="archive-reading-as"[^>]*>.*?</p>', data, re.S)
    assert line, "the archive preview has a reading-as line"
    assert 'x-show="readingAs"' in line.group(0)
    assert 'x-text="readingAs"' in line.group(0)
    assert "wrap-anywhere" in line.group(0)  # codex-R9
    assert "reading history" in line.group(0)
    js = (ROOT / "static/js/components-settings.js").read_text()
    assert "self.readingAs = d.reading_as || '';" in js


# --- the word on every write (codex-R3, browser half) ---------------------------


CSRF_JS = (ROOT / "static/js/csrf.js").read_text()


def test_csrf_js_reads_the_word_from_the_meta_tag():
    helper = CSRF_JS[CSRF_JS.index("window.shelfReadingAs = function"):]
    helper = helper[:helper.index("};")]
    assert "meta[name=\"shelf-reading-as\"]" in helper
    assert "if (!meta) return null;" in helper
    assert "|| 'self'" in helper


def test_the_htmx_hook_sets_the_header_on_every_write():
    hook = CSRF_JS[CSRF_JS.index("addEventListener('htmx:configRequest'"):]
    hook = hook[:hook.index("\n});")]
    assert "['POST', 'PUT', 'PATCH', 'DELETE']" in hook
    assert "window.shelfReadingAs()" in hook
    assert "evt.detail.headers['X-Shelf-Reading-As'] = word" in hook


def test_with_reading_as_adds_the_header_only_when_the_page_knows_its_person():
    helper = CSRF_JS[CSRF_JS.index("window.withReadingAs = function"):]
    helper = helper[:helper.index("};")]
    assert "if (word) out['X-Shelf-Reading-As'] = word;" in helper


def test_both_senders_name_the_pages_owner_when_the_page_has_one():
    """From the tag in the head, and never from the body, where a fragment
    loaded later could name somebody else (G293)."""
    reader = CSRF_JS[CSRF_JS.index("window.shelfPageOwner = function"):]
    reader = reader[:reader.index("};")]
    assert """document.head.querySelector('meta[name="shelf-page-owner"]')""" in reader
    assert "data-scan-owner" not in reader and "document.querySelector" not in reader
    helper = CSRF_JS[CSRF_JS.index("window.withReadingAs = function"):]
    assert "if (owner) out['X-Shelf-Page-Owner'] = owner;" in helper[:helper.index("};")]
    hook = CSRF_JS[CSRF_JS.index("addEventListener('htmx:configRequest'"):]
    assert "evt.detail.headers['X-Shelf-Page-Owner'] = owner" in hook[:hook.index("\n});")]


def test_the_fetch_wrapper_covers_every_write():
    """What it hands on is in tests/e2e/test_page_owner.py. This pins its list of
    methods, which is the one the htmx hook and the server use."""
    from app.main import _CSRF_METHODS
    app_js = (ROOT / "static/js/app.js").read_text()
    wrapper = app_js[app_js.index("    var send = window.fetch;"):]
    wrapper = wrapper[:wrapper.index("\n})();")]
    [methods] = re.findall(r"\[('POST'[^]]*)\]\.indexOf\(", wrapper)
    assert set(re.findall(r"'(\w+)'", methods)) == set(_CSRF_METHODS)
    assert "window.withReadingAs(" in wrapper


# (file, the fetch's URL text) — the raw fetches that write personal state and name
# the page's person themselves, besides the wrapper.
FETCH_SITES = [
    ("static/js/browse.js", "shelfUrl('/api/items/bulk-update')"),
    ("static/js/scan.js", "shelfUrl('/api/scan')"),
    ("static/js/shelf-fill.js", "scanPath"),
    ("static/js/components-settings.js", "shelfUrl('/api/import/csv')"),
    ("static/js/components-settings.js", "shelfUrl('/api/import/archive/plan')"),
    ("static/js/components-settings.js", "shelfUrl('/api/import/archive/apply')"),
    ("static/js/components-item.js", "shelfUrl('/api/hardcover/add-to-shelf')"),
]


def _fetch_calls(src, url):
    """The text of each `fetch(<url>, …)` call, to its balanced close paren."""
    _call_site = _check_csrf_fetch._call_site
    out = []
    for m in re.finditer(r"\bfetch\s*\(\s*" + re.escape(url), src):
        out.append(_call_site(src, src.index("(", m.start())))
    return out


@pytest.mark.parametrize("path,url", FETCH_SITES)
def test_each_personal_write_fetch_sends_the_word(path, url):
    calls = _fetch_calls((ROOT / path).read_text(), url)
    assert calls, f"{url} not found in {path}"
    for call in calls:
        assert "headers: window.withReadingAs({" in call, call[:200]
        assert "'X-CSRF-Token': window.csrfToken()" in call


def test_add_to_shelf_sends_the_word_from_all_three_callers():
    src = (ROOT / "static/js/components-item.js").read_text()
    assert len(_fetch_calls(src, "shelfUrl('/api/hardcover/add-to-shelf')")) == 3


# --- the stale tab (finding 4, triage R5) ---------------------------------------


def test_the_stale_tab_check_reloads_once_per_pair():
    js = (ROOT / "static/js/app.js").read_text()
    block = js[js.index("var KEY = 'shelf-reading-as-reloaded';"):]
    block = block[:block.index("})();")]
    # First match of the cookie, as csrf.js reads csrf_token (G163).
    assert "document.cookie.split('; ').find(" in block
    assert "r.startsWith('shelf_reading_as=')" in block
    assert "meta[name=\"shelf-reading-as\"]" in block
    assert "var pair = tag + '|' + cookie;" in block
    assert "if (sessionStorage.getItem(KEY) === pair) return;" in block
    assert block.index("sessionStorage.setItem(KEY, pair)") < block.index("location.reload()")
    assert "addEventListener('pageshow', checkReadingAs)" in block
    assert "addEventListener('visibilitychange'" in block
