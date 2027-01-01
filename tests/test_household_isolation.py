"""Household isolation across every route (Households 1a, T14).

One walk over `app.routes`, modelled on `tests/test_features.py::_route_census`,
requested as household 2's admin against a database holding one row of every
tenant kind in each household (`two_households`):

- every GET with no path parameter: no household-1 marker in the body;
- every route with a path parameter, for every method, given household 1's
  id of the matching kind, answers exactly what it answers for an id that
  does not exist, and household 1's rows are unchanged;
- a route the walk cannot classify fails, so a route added later must be
  placed here.

Outbound HTTP is refused under respx: nothing a census request triggers may
leave the test.
"""

import re
from pathlib import Path

import pytest
import respx

from app import household
from app.database import get_db
from tests.conftest import H1_MARKERS, _add_member, _create_user, _insert_item, signed_in

H2_MARKERS = tuple(m.replace("MARKH1", "MARKH2") for m in H1_MARKERS)

#: Routes that answer for the instance, not a household: since Households 2a
#: each is gated on the server-admin flag (`require_server_admin()`), pinned
#: in tests/test_gate_census.py's INSTANCE. Not walked.
INSTANCE_WIDE = {
    "/api/libraries", "/api/libraries/{library_id}/owner-invite", "/api/libraries/{library_id}/delete",
    "/api/users", "/api/users/{user_id}/server-admin", "/api/users/{user_id}/password",
    "/api/users/{user_id}", "/api/platforms/{platform_id}/delete",
    "/api/settings/features/{key}", "/api/settings/features/{key}/enable",
    "/api/settings/backup", "/logs", "/api/tokens/all", "/api/tokens/{token_id}",
}
#: Public or framework routes: no session, or no tenant data at all.
PUBLIC = {
    "/health", "/login", "/setup", "/sw.js", "/api/v1/openapi.json",
    "/share/{token}", "/share/{token}/cover/{item_id}",
    # An invite link names its own library through its token (T9).
    "/join/{token}",
}
#: Long-running streams and whole-library exports. Each is scoped by the
#: connection it opens (T4 proves the streams inherit the request's scope;
#: T7 proves the archive; test_household_items proves the CSV export's read).
NOT_WALKED = {
    "/api/synopses/backfill/stream", "/api/covers/bulk-retry/stream",
    "/api/hardcover/series-backfill/stream",
    "/api/sync/audiobookshelf/stream", "/api/valuate/stream",
    "/api/hardcover/export/stream", "/api/hardcover/import/stream",
    # An external TMDb id, not a household row: nothing tenant-scoped to leak.
    "/api/dvds/tv/{tv_id}/seasons",
    "/api/romm/sync/stream", "/api/komga/sync/stream", "/api/kavita/sync/stream",
    "/api/export/archive",
}

#: path parameter -> the `two_households` kind whose id fills it.
PARAM_KIND = {
    "item_id": "item", "copy_id": "copy", "location_id": "location", "tag_id": "tag",
    "borrower_id": "borrower", "checkout_id": "checkout", "audit_id": "audit",
    "release_id": "release", "link_id": "link", "publication_id": "publication",
    "other_item_id": "other_item", "name": "series", "library_id": "library",
    "user_id": "member", "invite_id": "invite", "request_id": "borrow_request",
    "read_id": "read", "entry_id": "entry", "search_id": "search",
    "session_id": "fill_session", "fill_entry_id": "fill_entry",
    "reader_id": "reader", "article_id": "article",
    "loan_id": "borrowing",
}
MISSING = {"series": "NoSuchSeriesAnywhere"}

#: A superset of the form fields the mutating routes read. Extra keys are
#: ignored, and with them a request reaches the handler rather than stopping
#: at validation, which is what the census needs to exercise.
FORM = {
    "title": "Census", "name": "Census", "label": "Census", "status": "read",
    "notes": "x", "description": "x", "new_name": "Census Renamed",
    "media_type": "book", "condition": "", "copy_barcode": "", "isbn": "",
    "url": "http://example.invalid/x.jpg", "tag": "Census", "tags": "Census",
    "due_date": "", "reading_status": "read", "complete": "1", "code": "",
    "role": "member", "queued": "1", "to": "top",
    # The reader routes' promotion fields (managed readers, T9): valid, so a
    # foreign reader is refused for the reader alone.
    "username": "census-promoted", "password": "census-password-1",
    # The trip list's row route: the state that would delete a foreign row.
    "state": "removed",
}

#: A field two routes read with different values.
ROUTE_FORM = {"/api/digitization/items/{item_id}": {"state": "done"}}


def _routes():
    from app.main import app

    for route in app.routes:
        if getattr(route, "endpoint", None) is None:
            continue
        for method in sorted(route.methods or ()):
            if method != "HEAD":
                yield method, route.path


def _fill(path, ids):
    def one(match):
        param = match.group(1).split(":")[0]
        if path.startswith("/covers/"):
            return f"{ids['item']}.jpg" if ids else "999999.jpg"
        kind = PARAM_KIND[param]
        if not ids:
            return MISSING.get(kind, "999999")
        return "MARKH1SERIES" if kind == "series" else str(ids[kind])
    return re.sub(r"\{([^}]+)\}", one, path)


def _h1_snapshot():
    out = {}
    with household.household_scope(None), get_db() as db:
        for table in ("items", "locations", "tags", "borrowers", "series_meta",
                      "release_watches", "audit_sessions", "valuation_history",
                      "scan_log", "share_links", "periodical_publications",
                      "borrow_requests", "saved_searches", "fill_sessions",
                      "fill_entries", "trip_items", "series_tags", "item_contents"):
            out[table] = [tuple(r) for r in db.execute(
                f"SELECT * FROM {table} WHERE household_id = 1 ORDER BY rowid")]
        for child, key in (("item_copies", "item_id"), ("checkouts", "item_id"),
                           ("borrowings", "item_id"),
                           ("item_tags", "item_id"), ("item_tags_removed", "item_id"),
                           ("user_reads", "item_id"),
                           ("user_up_next", "item_id"),
                           ("item_links", "item_a_id")):
            out[child] = [tuple(r) for r in db.execute(
                f"SELECT c.* FROM {child} c JOIN items i ON i.id = c.{key} "
                "WHERE i.household_id = 1 ORDER BY c.rowid")]
        # An entry names a read, never an item: joined through `user_reads`.
        out["reading_entries"] = [tuple(r) for r in db.execute(
            "SELECT e.* FROM reading_entries e JOIN user_reads r ON r.id = e.read_id "
            "JOIN items i ON i.id = r.item_id WHERE i.household_id = 1 ORDER BY e.rowid")]
        # The Sharing routes (T10) write these two; neither is a scoped view.
        for table in ("household_members", "household_invites"):
            out[table] = [tuple(r) for r in db.execute(
                f"SELECT * FROM {table} WHERE household_id = 1 ORDER BY rowid")]
        # The reader routes (managed readers, T9) write these: the guardian
        # rows, and the library's managed users (rename, promote, delete).
        out["reader_guardians"] = [tuple(r) for r in db.execute(
            "SELECT * FROM reader_guardians WHERE household_id = 1 ORDER BY rowid")]
        out["readers"] = [tuple(r) for r in db.execute(
            "SELECT u.* FROM users u JOIN household_members m ON m.user_id = u.id "
            "WHERE m.household_id = 1 AND u.managed = 1 ORDER BY u.id")]
        out["upcoming"] = [tuple(r) for r in db.execute(
            "SELECT u.* FROM upcoming_releases u JOIN release_watches w ON w.id = u.watch_id "
            "WHERE w.household_id = 1 ORDER BY u.id")]
    return out


#: Routes whose handler reads a JSON body, with a body that reaches the guard.
JSON_BODY = {
    "/api/v1/items/{item_id}/lend": {"borrower_id": 1},
    "/api/locations/{location_id}/order": {"copy_ids": []},
    "/api/locations/{location_id}/auto-order": {"sort_key": "title"},
}
#: Parameterless GETs that need a query to reach their handler.
QUERY = {
    "/api/periodicals/assist/search": "?raw_barcode=9771234567003",
    "/api/periodicals/assist/select": "?volume_id=census&raw_barcode=9771234567003",
}


def _form(h2):
    """FORM plus the body ids a handler needs, all household 2's own, so the
    only foreign thing in a census request is the path id."""
    return {**FORM, "borrower_id": str(h2["borrower"]), "watch": "1", "release_id": "census",
            "other_item_id": str(h2["other_item"]), "copy_id": str(h2["copy"]),
            # Add-guardian's person: household 2's own admin (managed readers, T9).
            "user_id": str(h2["member"])}


#: Routes that compare the library the page was drawn for before they look a
#: row up. A census request names the caller's own library there (the form
#: field, or the DELETE's query), or it stops at that check and never reaches
#: the lookup this walk exists to exercise.
LIBRARY_CHECKED = {"/api/saved-searches/{search_id}/rename", "/api/saved-searches/{search_id}"}


def _request(client, method, path, *, template=None, form=None, library=None):
    kwargs = {"follow_redirects": False}
    if method in ("POST", "PUT", "PATCH"):
        if template in JSON_BODY:
            kwargs["json"] = JSON_BODY[template]
        else:
            kwargs["data"] = {**(form or FORM), **ROUTE_FORM.get(template, {})}
            if library is not None and template in LIBRARY_CHECKED:
                kwargs["data"] = {**kwargs["data"], "household_id": str(library)}
    elif library is not None and template in LIBRARY_CHECKED:
        kwargs["params"] = {"household_id": str(library)}
    with respx.mock(assert_all_called=False) as mock:
        mock.route().respond(503)
        return client.request(method, path, **kwargs)


def _leaks(text, markers=H1_MARKERS):
    return [m for m in markers if m in text]


def test_every_marker_the_fixture_seeds_is_in_the_census():
    """codex-M3: a marker `two_households` writes but `H1_MARKERS` omits is
    one no walk can see leak. Read off the fixture's own source."""
    import tests.conftest as fixture_module
    source = Path(fixture_module.__file__).read_text()
    seeded = {f"MARKH1{suffix}" for suffix in re.findall(r"MARK\{tag\}([A-Z]+)", source)}
    assert seeded, "the fixture writes its markers as f\"MARK{tag}...\""
    assert sorted(seeded - set(H1_MARKERS)) == []


def test_every_route_is_classified():
    unknown = []
    for method, path in _routes():
        if path in INSTANCE_WIDE | PUBLIC | NOT_WALKED:
            continue
        for param in re.findall(r"\{([^}:]+)", path):
            if param not in PARAM_KIND and not path.startswith("/covers/"):
                unknown.append(f"{method} {path} ({param})")
    assert not unknown, "unclassified routes:\n" + "\n".join(unknown)


def _walk_parameterless_gets(client, markers):
    problems = []
    for method, path in _routes():
        if method != "GET" or "{" in path or path in INSTANCE_WIDE | PUBLIC | NOT_WALKED:
            continue
        resp = _request(client, method, path + QUERY.get(path, ""))
        if resp.status_code == 422:
            problems.append(f"GET {path} -> 422: the census never reached the handler")
        leaked = _leaks(resp.text, markers)
        if leaked:
            problems.append(f"GET {path} -> {resp.status_code} shows {leaked}")
    return problems


def test_no_parameterless_get_shows_another_household(two_households):
    problems = _walk_parameterless_gets(two_households["client"], H1_MARKERS)
    assert not problems, "\n".join(problems)


def test_a_member_of_both_sees_only_the_active_library(two_households):
    """Two libraries, one person (Households 2a, T6): the switch moves every
    page, and no parameterless GET shows the other library's rows."""
    client = two_households["client"]
    both = _create_user("bothlibs", "password123", "Both Libs", "admin")
    with household.household_scope(None), get_db() as db:
        _add_member(db, both["id"], household_id=2, role="owner")
        # Queued in both libraries, so the walk meets a full /up-next page.
        for position, library in enumerate(("h1", "h2"), start=1):
            db.execute("INSERT INTO user_up_next (user_id, item_id, position) VALUES (?, ?, ?)",
                       (both["id"], two_households[library]["item"], position))
    signed_in(client, both)
    for active, other_markers, own_marker in ((2, H1_MARKERS, "MARKH2ITEM"), (1, H2_MARKERS, "MARKH1ITEM")):
        switched = client.post(f"/api/libraries/{active}/switch", follow_redirects=False)
        assert switched.status_code == 303 and switched.headers["location"] == "/"
        # The walk is not vacuous: the active library's own rows do show.
        assert own_marker in client.get("/browse").text, active
        assert own_marker in client.get("/up-next").text, active
        assert own_marker in client.get("/trip").text, active
        problems = _walk_parameterless_gets(client, other_markers)
        assert not problems, f"active library {active}:\n" + "\n".join(problems)


def test_another_households_id_answers_as_a_missing_one(two_households):
    client, h1 = two_households["client"], two_households["h1"]
    form = _form(two_households["h2"])
    before = _h1_snapshot()
    problems = []
    for method, path in _routes():
        if "{" not in path or path in INSTANCE_WIDE | PUBLIC | NOT_WALKED:
            continue
        own = two_households["h2"]["library"]
        foreign = _request(client, method, _fill(path, h1), template=path, form=form, library=own)
        missing = _request(client, method, _fill(path, None), template=path, form=form, library=own)
        if foreign.status_code == 422:
            problems.append(f"{method} {path}: 422, the census never reached the handler")
        if foreign.status_code != missing.status_code:
            problems.append(f"{method} {path}: foreign {foreign.status_code} vs missing {missing.status_code}")
        if foreign.status_code == 403:
            problems.append(f"{method} {path}: 403 names the row as forbidden")
        # A marker the request itself carried (a series name in the path) is
        # the caller's own input echoed back, not household 1's data.
        sent = str(foreign.request.url)
        leaked = [m for m in _leaks(foreign.text) if m not in sent]
        if leaked:
            problems.append(f"{method} {path} shows {leaked}")
    assert not problems, "\n".join(problems)
    assert _h1_snapshot() == before


def test_an_anonymous_api_request_is_redirected(client, admin_user):
    resp = client.get("/api/items/suggest?q=x", follow_redirects=False)
    assert resp.status_code == 303


# --- body-supplied ids (outside a path census) -------------------------------

def test_body_supplied_ids_from_another_household_change_nothing(two_households):
    client, h1, h2 = two_households["client"], two_households["h1"], two_households["h2"]
    # The seeded items are books, which the digitization route leaves alone
    # anyway; a foreign owned CD is what it would otherwise write.
    with household.household_scope(None), get_db() as db:
        foreign_disc = _insert_item(db, title="Foreign disc", isbn=None, media_type="cd",
                                    owned=1, household_id=1)
        foreign_book = _insert_item(db, title="Foreign book", isbn=None, owned=1, household_id=1)
        db.commit()
    before = _h1_snapshot()
    responses = [
        client.post(f"/api/items/{h2['item']}", data={
            "title": "Mine", "media_type": "book", "location_id": str(h1["location"])},
            follow_redirects=False),
        client.post("/api/items/bulk-update", json={
            "item_ids": [h2["item"]], "updates": {"location_id": h1["location"]}}),
        client.post("/api/items/bulk-update", json={
            "item_ids": [h1["item"], h1["other_item"]], "updates": {"series_name": "Stolen"}}),
        # h2's other_item is not on loan, so the borrower guard is reached.
        client.post(f"/api/items/{h2['other_item']}/checkout", data={"borrower_id": str(h1["borrower"])},
                    follow_redirects=False),
        client.post("/api/locations", data={"name": "Child", "parent_id": str(h1["location"])},
                    follow_redirects=False),
        client.post("/api/items/bulk-tags", json={"item_ids": [h1["item"]], "add": ["Census"], "remove": ["MARKH1TAG"]}),
        client.post(f"/api/items/{h2['item']}/copies/{h1['copy']}", data={"condition": "x"},
                    follow_redirects=False),
        client.post("/api/digitization/bulk", json={"item_ids": [foreign_disc], "state": "done"}),
        client.post("/api/trip/add", data={"item_ids": [str(foreign_book)]}),
        # Its own list is cleared, and library 1's is in the snapshot.
        client.post("/api/trip/clear", data={"household_id": str(h2["library"])}),
    ]
    assert responses[-1].headers["HX-Redirect"] == "/trip"
    for resp in responses:
        assert resp.status_code < 500, (resp.request.url.path, resp.status_code)
        # Each request reached its handler: a 404 route or a 422 body would
        # pass this test without testing anything (diff review M2).
        assert resp.status_code != 422, (resp.request.url.path, resp.text[:200])
        assert '"detail":"Not Found"' not in resp.text, resp.request.url.path
        assert not _leaks(resp.text), resp.request.url.path
    assert _h1_snapshot() == before
    # A loan to another household's borrower lands on this household's item,
    # so household 1's snapshot cannot see it: assert it directly.
    with household.household_scope(None), get_db() as db:
        assert db.execute(
            "SELECT COUNT(*) FROM checkouts WHERE item_id = ? AND borrower_id = ?",
            (h2["other_item"], h1["borrower"]),
        ).fetchone()[0] == 0


def test_a_bulk_digitization_selection_counts_only_its_own_library(two_households):
    """One owned CD per library, both ids sent by library 2's admin: only its own
    is written, and the other is in neither number."""
    client = two_households["client"]
    with household.household_scope(None), get_db() as db:
        discs = {hid: _insert_item(db, title=f"Disc {hid}", isbn=None, media_type="cd",
                                   owned=1, household_id=hid) for hid in (1, 2)}
        db.commit()
    resp = client.post("/api/digitization/bulk",
                       json={"item_ids": [discs[1], discs[2]], "state": "done"})
    body = resp.json()
    assert (body["updated"], body["left"]) == (1, 0), body
    with household.household_scope(None), get_db() as db:
        stored = {hid: db.execute("SELECT digitization FROM items WHERE id = ?",
                                  (discs[hid],)).fetchone()[0] for hid in (1, 2)}
    assert stored == {1: None, 2: "done"}


@pytest.mark.parametrize("path", ["/api/store/data", "/stats", "/stats/wrapup", "/api/valuation/report"])
def test_named_aggregates_show_only_this_household(two_households, path):
    resp = two_households["client"].get(path)
    assert resp.status_code == 200, path
    assert not _leaks(resp.text)
    assert "7010" not in resp.text  # household 1's valuation total


# --- the child-table audit's fixes (triage gemini-R6b) -----------------------

def _pair(db, hid, a_title, b_title):
    ids = [db.execute(
        "INSERT INTO items (title, household_id) VALUES (?, ?) RETURNING id", (t, hid)
    ).fetchone()[0] for t in (a_title, b_title)]
    return sorted(ids)


def test_a_dismissed_pair_in_another_household_is_not_restored(two_households):
    from app.services import duplicates

    with household.household_scope(None), get_db() as db:
        a, b = _pair(db, 1, "Dup A", "Dup B")
        db.execute("INSERT INTO duplicate_dismissals (item_a_id, item_b_id) VALUES (?, ?)", (a, b))
    with household.household_scope(2), get_db() as db:
        duplicates.restore(db, a, b)
    with household.household_scope(None), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM duplicate_dismissals").fetchone()[0] == 1


def test_release_group_siblings_link_only_within_a_household(two_households):
    from app.services import music_catalog

    with household.household_scope(None), get_db() as db:
        theirs = db.execute(
            "INSERT INTO items (title, media_type, household_id) VALUES ('LP', 'vinyl', 1) RETURNING id"
        ).fetchone()[0]
        mine = db.execute(
            "INSERT INTO items (title, media_type, household_id) VALUES ('CD', 'cd', 2) RETURNING id"
        ).fetchone()[0]
        for item, rel in ((theirs, "rel-1"), (mine, "rel-2")):
            db.execute(
                "INSERT INTO music_releases (item_id, musicbrainz_release_id, "
                "musicbrainz_release_group_id) VALUES (?, ?, 'group-1')", (item, rel))
    with household.household_scope(2), get_db() as db:
        music_catalog._link_release_group_siblings(db, mine, "group-1")
    with household.household_scope(None), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM item_links").fetchone()[0] == 0


def test_a_romm_holding_is_seen_and_detached_only_in_its_household(two_households):
    from app.services import romm_records

    h1 = two_households["h1"]
    with household.household_scope(None), get_db() as db:
        db.execute(
            "INSERT INTO romm_records (romm_id, item_id, platform_id) VALUES ('r-1', ?, 'snes')",
            (h1["other_item"],))
    with household.household_scope(2), get_db() as db:
        assert romm_records.records_for_item(db, h1["other_item"]) == []
        romm_records.detach_record(db, "r-1")
    with household.household_scope(1), get_db() as db:
        assert "r-1" in {r["romm_id"] for r in romm_records.records_for_item(db, h1["other_item"])}


def test_a_trashed_issue_in_another_household_is_no_duplicate(two_households):
    from app.services import periodical_records

    h1 = two_households["h1"]
    with household.household_scope(None), get_db() as db:
        issue = db.execute(
            "INSERT INTO items (title, media_type, household_id, deleted_at) "
            "VALUES ('Old issue', 'magazine', 1, datetime('now')) RETURNING id").fetchone()[0]
        db.execute(
            "INSERT INTO periodical_issues (item_id, publication_id, barcode_ean, barcode_supplement) "
            "VALUES (?, ?, '9771234567003', '05')", (issue, h1["publication"]))
    kwargs = {"barcode_ean": "9771234567003", "barcode_supplement": "05"}
    with household.household_scope(2), get_db() as db:
        assert periodical_records.find_duplicate_issue(db, h1["publication"], **kwargs) is None
    with household.household_scope(1), get_db() as db:
        assert periodical_records.find_duplicate_issue(db, h1["publication"], **kwargs) == issue


def test_the_account_page_is_walked_and_shows_no_other_household(two_households):
    """T10: /account is a parameterless GET, so the walk covers it; it renders
    the caller's own profile and no library data."""
    assert ("GET", "/account") in set(_routes())
    assert "/account" not in INSTANCE_WIDE | PUBLIC | NOT_WALKED
    resp = _request(two_households["client"], "GET", "/account")
    assert resp.status_code == 200
    assert not _leaks(resp.text, H1_MARKERS)
