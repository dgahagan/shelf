"""The private-item read rule, pinned across every surface (row 14d, impl plan T6).

T2 to T5 pin the rule where it is written: the views, the reads that bypass
them, the syncs, the allowlist tags. This file is the matrix on the other
side: one `household` and one `private` item, then each *context* (owner,
member, viewer, an owner's API token, a share link, a background connection)
against each *surface* a person can reach, asserting presence or absence.

Three kinds of check, so a surface cannot pass by being empty:

- a control: an owner and a member see the private item on every surface the
  list names, so "absent for the viewer" is not "absent everywhere";
- the blind contexts see the household item but never the private one;
- walks over the route table, so a surface the hand list forgot is still
  caught (triage claude-R4): no leak on any parameterless GET; a private book,
  record, magazine issue and shelved copy each answer as a missing id on every
  GET keyed by `item_id` and `copy_id`; a shared location and publication
  leave their private contents out. `containers` seeds a private item behind
  each of those features, and a keyed GET neither walk can fill must be named
  in `UNWALKED` with a reason, or a test fails (diff review claude-DR3).

`/item/{id}` answers a redirect to /browse on a miss, not a 404 (triage
codex-R3/gemini-R2). The private item gets that same answer. 404 is asserted
only where the handler gives it: `/api/v1/items/{id}`, `/covers/{name}`, the
share cover.

One `TestClient` (G173): users are created first, and each test switches
identity with `signed_in`. Seeds commit before the first request (G48).
"""

import re

import pytest
import respx

from app import household
from app.database import get_db, set_setting
from app.features import set_feature_enabled
from app.services import api_tokens, covers, item_copies, item_write, tags as tags_svc
from app.services.home_dashboard import dashboard_summary
from app.services import collection_value
from tests.conftest import _create_user, _insert_borrower, _insert_item, _insert_location, signed_in
from tests.test_household_isolation import INSTANCE_WIDE, NOT_WALKED, PUBLIC, QUERY, _routes

JPEG = b"\xff\xd8\xff\xe0" + b"\x01" * 3000

#: Text only the private item carries: its title and its author.
HIDDEN = "Vesperine"
#: Text only the household item carries.
SHOWN = "Lanternlight"
#: When both were added. Fixed, because the default is UTC now and the wrap-up
#: picks its month from the local date: on a month-end evening they differ.
ADDED = "2026-06-15 12:00:00"

SEERS = ("owner", "member")
BLIND = ("viewer", "token")


# --- the seed -----------------------------------------------------------------


def _author(db, item_id, name):
    author_id = db.execute(
        "INSERT INTO authors (name, name_key) VALUES (?, ?) "
        "ON CONFLICT(name_key) DO UPDATE SET name = name RETURNING id",
        (name, name.lower()),
    ).fetchone()[0]
    db.execute("INSERT INTO item_authors (item_id, author_id, position) VALUES (?, ?, 1)",
               (item_id, author_id))


def _tag(db, name, *item_ids):
    tag_id = db.execute("INSERT INTO tags (name) VALUES (?)", (name,)).lastrowid
    for item_id in item_ids:
        db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item_id, tag_id))


@pytest.fixture
def world(client, db):
    people = {
        "owner": _create_user("owner", "password123", "Owner", "admin"),
        "member": _create_user("member", "password123", "Member", "editor"),
        "viewer": _create_user("viewer", "password123", "Viewer", "viewer"),
    }
    set_feature_enabled(db, "valuation", True)
    shown = _insert_item(db, title=f"{SHOWN} Atlas", isbn="9780000000101", owned=1,
                         authors=f"Ada {SHOWN}", series_name="Brightwater", series_position=1,
                         estimated_value=10.0, created_at=ADDED)
    hidden = _insert_item(db, title=f"{HIDDEN} Cipher", isbn="9780000000202", owned=1,
                          visibility="private", authors=f"Quill {HIDDEN}",
                          series_name="Brightwater", series_position=2, estimated_value=5000.0,
                          hardcover_book_id=777, created_at=ADDED,
                          id=4242)  # a number no other text on a page repeats
    trashed = _insert_item(db, title="Trashed Private", isbn="9780000000303", visibility="private", id=4343,
                           deleted_at="2026-12-01T00:00:00")
    _author(db, shown, f"Ada {SHOWN}")
    _author(db, hidden, f"Quill {HIDDEN}")
    _tag(db, "Sundry", shown, hidden)
    _tag(db, "Hushed", hidden)
    covers.set_item_cover(db, hidden, covers.store_cover(f"{hidden}.jpg", JPEG), touch=False)
    db.execute("INSERT INTO item_copies (item_id, copy_number, is_primary) VALUES (?, 1, 1)", (hidden,))
    borrower = _insert_borrower(db, name="Some Borrower")
    db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (hidden, borrower))
    db.execute("INSERT INTO item_links (item_a_id, item_b_id, link_type) VALUES (?, ?, 'format')",
               (shown, hidden))
    # A release only the private item holds: it reads as unheld to a viewer.
    watch = db.execute("INSERT INTO release_watches (series_name) VALUES ('Brightwater')").lastrowid
    db.execute("INSERT INTO upcoming_releases (watch_id, hc_book_id, title, authors, series_position) "
               "VALUES (?, 777, 'Brightwater Book Two', 'A. Writer', 2)", (watch,))
    created = api_tokens.create(db, people["owner"]["id"], "script", household_id=1)
    db.commit()
    return {"people": people, "shown": shown, "hidden": hidden, "trashed": trashed,
            "bearer": {"Authorization": f"Bearer {created['token']}"}}


def _as(client, world, who):
    """Switch `client` to `who`: a signed-in cookie, or a bare bearer token."""
    client.cookies.delete("access_token")  # keep the pre-seeded CSRF cookie
    if who == "token":
        return {**world["bearer"]}
    signed_in(client, world["people"][who])
    return {}


# --- the hand list ------------------------------------------------------------

#: (path, who shows the household item too). Every surface here carries the
#: private item for an owner and a member; `shown` says the household item is
#: present for a viewer as well (a search for the private item's title finds
#: nothing to show).
SURFACES = [
    ("/", True),
    ("/browse", True),
    ("/browse?view=list", True),
    ("/browse?tag=Sundry", True),
    ("/browse?q=Vesper", False),
    ("/api/search", True),
    ("/api/search?view=list", True),
    ("/api/search?q=Vesper", False),
    ("/api/search?q=Quil", False),
    ("/api/search?tag=Sundry", True),
    ("/api/items/suggest?q=Vesper", False),
    ("/series", True),
    ("/series/Brightwater", True),
    ("/stats", True),
    ("/stats/wrapup?period=2026-06", True),
    ("/api/store/data", True),
    ("/api/export/csv", True),
]

V1_SURFACES = [
    ("/api/v1/items", True),
    ("/api/v1/series", True),
    ("/api/v1/loans", False),
]


def _get(client, path, headers):
    return client.get(path, headers=headers, follow_redirects=False)


#: A bearer token reads only /api/v1, so the other surfaces are not its.
_CASES = [(who, path, shown) for path, shown in SURFACES + V1_SURFACES
          for who in SEERS + BLIND if who != "token" or path.startswith("/api/v1/")]


@pytest.mark.parametrize("who,path,shown", _CASES, ids=[f"{w}-{p}" for w, p, _ in _CASES])
def test_the_surface_shows_the_private_item_only_to_those_who_may_see_it(client, world, who, path, shown):
    headers = _as(client, world, who)
    resp = _get(client, path, headers)
    if who == "viewer" and path.startswith("/api/items/suggest"):
        assert resp.status_code == 403  # editor-gated: refused, not filtered
        assert HIDDEN not in resp.text
        return
    assert resp.status_code == 200, resp.status_code
    if who in SEERS:
        assert HIDDEN in resp.text, "control: the surface must carry the private item for its seers"
    else:
        assert HIDDEN not in resp.text
        if shown:
            assert SHOWN in resp.text


# --- counts and totals --------------------------------------------------------


@pytest.mark.parametrize("who,items,value", [("owner", 2, 5010.0), ("member", 2, 5010.0),
                                             ("viewer", 1, 10.0), ("token", 1, 10.0)])
def test_the_v1_stats_count_and_total_leave_the_private_item_out(client, world, who, items, value):
    body = _get(client, "/api/v1/stats", _as(client, world, who)).json()
    assert body["items"]["total"] == items
    assert body["items"]["owned"] == items
    assert body["value"]["total"] == value


@pytest.mark.parametrize("who,count,owned", [("owner", 2, 2), ("viewer", 1, 1), ("token", 1, 1)])
def test_the_series_count_leaves_the_private_item_out(client, world, who, count, owned):
    series = _get(client, "/api/v1/series", _as(client, world, who)).json()["series"]
    assert [(s["item_count"], s["owned_count"], s["owned_positions"]) for s in series] == [
        (count, owned, [1.0, 2.0][:count])]


def test_the_stats_page_total_leaves_the_private_item_out(client, world):
    _as(client, world, "owner")
    assert "5,010" in client.get("/stats").text
    _as(client, world, "viewer")
    page = client.get("/stats").text
    assert "5,010" not in page and "5,000" not in page


def test_the_loan_list_leaves_out_a_loan_on_the_private_item(client, world):
    loans = _get(client, "/api/v1/loans", _as(client, world, "owner")).json()
    assert loans["total"] == 1
    for who in BLIND:
        assert _get(client, "/api/v1/loans", _as(client, world, who)).json()["total"] == 0


@pytest.mark.parametrize("who", SEERS + BLIND)
def test_upcoming_reads_as_if_the_private_item_did_not_exist(client, world, who):
    """The release the private item holds is held for a seer and unheld for a
    viewer: the viewer sees a release it appears not to own."""
    for path in ("/upcoming", "/api/v1/upcoming"):
        if who == "token" and path == "/upcoming":
            continue
        resp = _get(client, path, _as(client, world, who))
        assert resp.status_code == 200
        assert HIDDEN not in resp.text
        assert ("Brightwater Book Two" in resp.text) is (who in BLIND), (path, who)


# --- the item page and its panels ---------------------------------------------


def _item_page(client, item_id):
    return client.get(f"/item/{item_id}", follow_redirects=False)


@pytest.mark.parametrize("who", SEERS)
def test_a_seer_opens_the_private_item_page(client, world, who):
    _as(client, world, who)
    resp = _item_page(client, world["hidden"])
    assert resp.status_code == 200 and HIDDEN in resp.text


def test_a_viewers_private_item_page_answers_as_a_trashed_and_a_missing_one(client, world):
    """The handler answers a miss with a redirect to /browse; the private item
    gets that answer, so it cannot be told from an id that does not exist."""
    _as(client, world, "viewer")
    answers = {name: _item_page(client, item_id) for name, item_id in
               (("private", world["hidden"]), ("trashed", world["trashed"]), ("missing", 999999))}
    assert {(r.status_code, r.headers.get("location")) for r in answers.values()} == {(307, "/browse")}
    assert {r.text for r in answers.values()} == {answers["missing"].text}
    assert _item_page(client, world["shown"]).status_code == 200


def test_the_related_panel_leaves_the_private_item_out(client, world):
    shown_panel = f"/api/related-media/items/{world['shown']}/panel"
    page = f"/item/{world['shown']}"
    for who in SEERS:
        _as(client, world, who)
        assert HIDDEN in client.get(shown_panel).text
        assert f"/item/{world['hidden']}" in client.get(page).text
    _as(client, world, "viewer")
    assert HIDDEN not in client.get(shown_panel).text
    viewer_page = client.get(page).text
    assert SHOWN in viewer_page and HIDDEN not in viewer_page
    assert f"/item/{world['hidden']}" not in viewer_page
    own = client.get(f"/api/related-media/items/{world['hidden']}/panel")
    miss = client.get("/api/related-media/items/999999/panel")
    assert (own.status_code, own.text) == (miss.status_code, miss.text) and own.status_code == 404


def test_the_panel_drawn_with_the_page_names_only_what_the_reader_may_see(client, world, db):
    """The item page draws the panel itself, so the page is a surface of it."""
    binned = _insert_item(db, title="Binned Lantern", isbn="9780000000404", deleted_at="2026-12-01T00:00:00")
    db.executemany("INSERT INTO item_links (item_a_id, item_b_id, link_type) VALUES (?, ?, 'related')",
                   [(world["shown"], world["trashed"]), (world["shown"], binned)])
    db.commit()

    def panel(who):
        _as(client, world, who)
        html = _item_page(client, world["shown"]).text
        assert "Trashed Private" not in html and "Binned Lantern" not in html
        [found] = re.findall(r'<section id="related-media-panel".*?</section>', html, re.S)
        return found
    for who in SEERS:
        assert HIDDEN in panel(who), who
    seen = panel("viewer")
    assert HIDDEN not in seen and str(world["hidden"]) not in seen and "No related media linked yet." in seen


def test_an_edition_row_of_the_private_item_shows_only_to_its_seers(client, world, db):
    place = _insert_location(db, "Wainscot Nook")
    item_write.update_item_fields(db, world["hidden"], {"location_id": place, "abs_id": "li_hushed"})
    set_setting(db, "abs_url", "https://abs.example.test")
    db.commit()
    page = f"/item/{world['shown']}"
    row_facts = (HIDDEN, "Wainscot Nook", "Some Borrower", "li_hushed", f"/item/{world['hidden']}")
    for who in SEERS:
        _as(client, world, who)
        html = client.get(page).text
        block = html[html.index('id="also-available-as"'):]
        assert html.count('data-testid="edition-row"') == 2
        for fact in row_facts:
            assert fact in block, (who, fact)
    _as(client, world, "viewer")
    html = client.get(page).text
    assert SHOWN in html
    for fact in row_facts:
        assert fact not in html, fact
    # Its one other edition is hidden, so the shown item has no list at all.
    assert re.search(r'<div id="also-available-as">\s*</div>', html)


# --- 404 where the handler gives it -------------------------------------------


@pytest.mark.parametrize("who", BLIND)
def test_the_api_item_and_its_cover_answer_404_as_a_missing_one_does(client, world, who):
    headers = _as(client, world, who)
    for suffix in ("", "/cover"):
        own = _get(client, f"/api/v1/items/{world['hidden']}{suffix}", headers)
        miss = _get(client, f"/api/v1/items/999999{suffix}", headers)
        assert own.status_code == miss.status_code == 404
        assert HIDDEN not in own.text


@pytest.mark.parametrize("who", SEERS)
def test_a_seer_reads_the_private_api_item(client, world, who):
    resp = _get(client, f"/api/v1/items/{world['hidden']}", _as(client, world, who))
    assert resp.status_code == 200 and HIDDEN in resp.text


@pytest.mark.parametrize("who,status", [("owner", 200), ("member", 200), ("viewer", 404)])
def test_the_cover_file_is_refused_to_a_viewer(client, world, who, status):
    _as(client, world, who)
    assert client.get(f"/covers/{world['hidden']}.jpg").status_code == status


def test_the_share_page_and_its_cover_omit_the_private_item(client, world):
    _as(client, world, "owner")
    assert client.post("/api/share", data={"scope": "collection", "label": "L"},
                       follow_redirects=False).status_code == 303
    with get_db() as db:
        token = db.execute("SELECT token FROM share_links ORDER BY id DESC LIMIT 1").fetchone()[0]
    client.cookies.delete("access_token")
    page = client.get(f"/share/{token}")
    assert page.status_code == 200 and SHOWN in page.text and HIDDEN not in page.text
    own = client.get(f"/share/{token}/cover/{world['hidden']}")
    assert own.status_code == 404
    assert own.content == client.get(f"/share/{token}/cover/999999").content


# --- services, read on a connection of each kind -------------------------------


def _ctx(world, name):
    """A connection scope for library 1, as `name` would open it."""
    user = world["people"].get(name)
    return _Scoped(user["id"] if user else None, public=name == "token")


class _Scoped:
    def __init__(self, user_id, public):
        self.user_id, self.public = user_id, public

    def __enter__(self):
        self._stack = [household.household_scope(1), household.user_scope(self.user_id)]
        if self.public:
            self._stack.append(household.public_scope())
        for cm in self._stack:
            cm.__enter__()
        return self

    def __exit__(self, *exc):
        for cm in reversed(self._stack):
            cm.__exit__(*exc)


@pytest.mark.parametrize("who,total,value", [("owner", 2, 5010.0), ("member", 2, 5010.0),
                                             ("viewer", 1, 10.0), ("token", 1, 10.0),
                                             ("background", 2, 5010.0)])
def test_totals_and_tag_counts_by_connection(world, who, total, value):
    """`background` opens with no user in scope: it reads as the library."""
    with _ctx(world, who), get_db() as db:
        assert dashboard_summary(db)["total_count"] == total
        assert collection_value.owned_total(db) == value
        counts = {t["name"]: t["count"] for t in tags_svc.get_all_tags(db)}
        # Every viewer route that lists copies checks the item through
        # `items_live` first, so `copies_live`'s own predicate is reached
        # only here, by reading the private item's copies directly.
        copies = item_copies.copies_for_item(db, world["hidden"])
    assert len(copies) == total - 1
    # A tag name stays listed (an accepted residual); its count does not.
    assert counts == {"Sundry": total, "Hushed": total - 1}


# --- the walks ----------------------------------------------------------------


def _skip(path):
    return path in INSTANCE_WIDE | PUBLIC | NOT_WALKED


def _walk(client, headers, only=None):
    """Every parameterless GET once, network mocked off. {path: response}."""
    seen = {}
    with respx.mock(assert_all_called=False) as mock:
        mock.route().respond(503)
        for method, path in _routes():
            if method != "GET" or "{" in path or _skip(path):
                continue
            if only and not path.startswith(only):
                continue
            seen[path] = client.get(path + QUERY.get(path, ""), headers=headers,
                                    follow_redirects=False)
    return seen


@pytest.mark.parametrize("who", BLIND)
def test_no_parameterless_get_shows_the_private_item_to_a_blind_context(client, containers, who):
    world = containers
    only = "/api/v1/" if who == "token" else None
    owner = _walk(client, _as(client, world, "owner"), only)
    leaks = {p for p, r in owner.items() if HIDDEN in r.text}
    # The control: the walk reaches many surfaces that do carry the item.
    assert len(leaks) >= (3 if only else 10), sorted(leaks)
    if not only:
        # The feature surfaces `containers` seeds a private item behind (DR3).
        assert {"/music", "/api/checkouts/overdue"} <= leaks, sorted(leaks)
    blind = _walk(client, _as(client, world, who), only)
    shown = {p for p, r in blind.items() if HIDDEN in r.text}
    assert not shown, sorted(shown)


#: Path parameters the id walk fills from the seed. A GET keyed by anything
#: else must be named in UNWALKED with a reason (diff review claude-DR3).
ITEM_PARAMS = {"item_id", "copy_id"}
CONTAINER_PARAMS = {"location_id", "publication_id"}
#: Viewer-reachable GETs with a path parameter neither walk below fills.
UNWALKED = {
    "/covers/{name}": "a file name, not an id: test_the_cover_file_is_refused_to_a_viewer",
    "/api/items/{item_id}/contents/{article_id}/edit": "editor-gated; reads the item only through items_live",
    "/audits/{audit_id}": "editor-gated; an owner and a member see private items anyway",
    "/api/shelf-fill/sessions/{session_id}/panel": "editor-gated; rows name an item only through items_live",
    "/series/{name:path}": "a series name, not an id: walked by hand as /series/Brightwater in SURFACES",
}

#: Container-keyed GETs that show numbers and no titles, so the shared-container
#: walk has no title to look for. `test_a_counts_only_page_...` covers them.
COUNTS_ONLY = {
    "/location/{location_id}": "counts of items and copies; the titles are on Browse, which it links to",
    "/location/{location_id}/labels": "names of places for printed labels, and no items",
}


def _params(path):
    return {p.split(":")[0] for p in re.findall(r"\{([^}]+)\}", path)}


def _keyed_routes():
    for method, path in _routes():
        if method == "GET" and "{" in path and not _skip(path):
            yield path


@pytest.fixture
def containers(world, db):
    """`world`, plus one private item behind each feature whose surfaces the
    walks would otherwise reach with nothing private behind them: a vinyl
    record with its release and an overdue loan, a magazine issue in a
    publication, and a second copy of the private book on a shelf it shares
    with the household item."""
    shelf = db.execute("INSERT INTO locations (name, label) VALUES ('Common Shelf', 'CS') "
                       "RETURNING id").fetchone()[0]
    db.execute("INSERT INTO item_copies (item_id, copy_number, is_primary, location_id) "
               "VALUES (?, 1, 1, ?)", (world["shown"], shelf))
    copy = db.execute("INSERT INTO item_copies (id, item_id, copy_number, is_primary, location_id) "
                      "VALUES (4444, ?, 2, 0, ?) RETURNING id", (world["hidden"], shelf)).fetchone()[0]
    record = _insert_item(db, title=f"{HIDDEN} Nocturnes", isbn=None, upc="000000004646",
                          media_type="vinyl", visibility="private", id=4646)
    db.execute("INSERT INTO music_releases (item_id, artist_credit, catalog_number) VALUES (?, ?, ?)",
               (record, f"Quill {HIDDEN}", "VSP-1"))
    # An overdue loan on the private record, for the overdue list.
    db.execute("INSERT INTO checkouts (item_id, borrower_id, due_date) VALUES (?, ?, date('now', '-60 days'))",
               (record, _insert_borrower(db, name="Late Borrower")))
    publication = db.execute("INSERT INTO periodical_publications (title) VALUES ('Gazette') "
                             "RETURNING id").fetchone()[0]
    issues = {}
    for name, text, extra in (("shown", SHOWN, {}), ("hidden", HIDDEN, {"visibility": "private", "id": 4747})):
        issues[name] = _insert_item(db, title=f"{text} Gazette", isbn=None, media_type="magazine", **extra)
        db.execute("INSERT INTO periodical_issues (item_id, publication_id) VALUES (?, ?)",
                   (issues[name], publication))
    db.commit()
    return {**world, "copy": copy, "record": record, "issue": issues["hidden"],
            "location_id": shelf, "publication_id": publication}


def _normalise(resp, *ids):
    location, text = resp.headers.get("location") or "", resp.text
    for i in ids:
        location, text = location.replace(str(i), "N"), text.replace(str(i), "N")
    return resp.status_code, location, text


def test_every_keyed_get_is_walked_or_named(containers):
    """The header's claim, checked: no viewer GET with a path parameter is
    left out of the walks unless UNWALKED says why."""
    unfilled = {p for p in _keyed_routes()
                if not _params(p) <= ITEM_PARAMS and not _params(p) <= CONTAINER_PARAMS}
    assert unfilled == set(UNWALKED), sorted(unfilled ^ set(UNWALKED))


def test_a_private_id_answers_as_a_missing_one_on_every_id_keyed_get(client, containers):
    world = containers
    _as(client, world, "viewer")
    problems = []
    walked = 0
    with respx.mock(assert_all_called=False) as mock:
        mock.route().respond(503)
        for template in _keyed_routes():
            if not _params(template) <= ITEM_PARAMS:
                continue
            # The private book (with its shelved copy), the private record and
            # the private issue, each against an id that does not exist.
            for item_id in (world["hidden"], world["record"], world["issue"]):
                private = (item_id, world["copy"])
                missing = (999999, 999998)
                answers = {}
                for name, (iid, cid) in (("private", private), ("missing", missing)):
                    path = template.replace("{item_id}", str(iid)).replace("{copy_id}", str(cid))
                    answers[name] = client.get(path, follow_redirects=False)
                walked += 1
                if HIDDEN in answers["private"].text:
                    problems.append(f"{template} [{item_id}]: shows the private item")
                if _normalise(answers["private"], *private) != _normalise(answers["missing"], *missing):
                    problems.append(f"{template} [{item_id}]: private {answers['private'].status_code} "
                                    f"vs missing {answers['missing'].status_code}")
    assert walked > 30, walked
    assert not problems, "\n".join(problems)


def test_a_shared_container_leaves_its_private_contents_out(client, containers):
    """A location or publication is not private; what it holds may be. The
    owner's page carries the private item (the control); a blind one does not."""
    world = containers
    routes = [p for p in _keyed_routes() if _params(p) and _params(p) <= CONTAINER_PARAMS
              and p not in COUNTS_ONLY]
    assert routes, "the walk found no container-keyed GET"
    with respx.mock(assert_all_called=False) as mock:
        mock.route().respond(503)
        for template in routes:
            path = template
            for param in _params(template):
                path = path.replace("{" + param + "}", str(world[param]))
            owner = client.get(path, headers=_as(client, world, "owner"), follow_redirects=False)
            assert HIDDEN in owner.text, f"{path}: the owner's page must carry the private item"
            viewer = client.get(path, headers=_as(client, world, "viewer"), follow_redirects=False)
            assert HIDDEN not in viewer.text, f"{path}: shows the private item to a viewer"
            assert SHOWN in viewer.text, f"{path}: the viewer's page must carry the household item"


def test_a_counts_only_page_names_no_item_and_counts_for_its_reader(client, containers):
    """The other half of the walk above: no title for anyone, and on the
    location page a number that leaves the private item out for a viewer."""
    world = containers
    with get_db() as db:  # without it the label sheet prints nothing
        set_setting(db, "public_address", "https://shelf.example")
    assert set(COUNTS_ONLY) <= set(_keyed_routes()), "COUNTS_ONLY names a route that is gone"
    for template in COUNTS_ONLY:
        path = template
        for param in _params(template):
            path = path.replace("{" + param + "}", str(world[param]))
        for who, items in (("owner", "2 items"), ("viewer", "1 item")):
            resp = client.get(path, headers=_as(client, world, who), follow_redirects=False)
            if template == "/location/{location_id}/labels" and who == "viewer":
                assert resp.status_code in (303, 403)  # printing is for members
                continue
            assert resp.status_code == 200, (path, who)
            if template == "/location/{location_id}/labels":
                assert f'data-label="{world["location_id"]}"' in resp.text
            assert HIDDEN not in resp.text and SHOWN not in resp.text, (path, who)
            if template == "/location/{location_id}":
                here = re.search(r'data-testid="location-here"[^>]*>(.*?)</a>', resp.text, re.S)
                assert here.group(1).strip().startswith(items + ","), (who, here.group(1))
