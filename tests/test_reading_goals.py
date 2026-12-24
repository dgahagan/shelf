"""The yearly reading goal on Stats: the service, the route and the card.

The route's year comes from `app.routers.reading_goals._today`, the page's
from `app.routers.pages._today`; `pinned` sets both, so no test can straddle
a real New Year.
"""
import json
import re
import sqlite3
from datetime import date
from html import unescape

import pytest

from app import household
from app.database import get_db
from app.features import set_feature_enabled
from app.routers import pages
from app.routers import reading_goals as route
from app.services import reading_goals
from tests.conftest import (_add_member, _create_reader, _insert_item, has_bare_attribute,
                            signed_in)

YEAR = 2026
BAD_INPUTS = ["", "0", "-5", "2.5", "10000", "abc", "٣", "9" * 5000, '"><script>x</script>']
LIBRARY_CHANGED = "The active library has changed. Reload Stats to manage its reading goal."
YEAR_CHANGED = "The year has changed, so nothing was saved. Set your goal for"


@pytest.fixture(autouse=True)
def pinned(monkeypatch):
    def pin(day):
        monkeypatch.setattr(pages, "_today", lambda: day)
        monkeypatch.setattr(route, "_today", lambda: day)
    pin(date(YEAR, 6, 15))
    return pin


def _post(client, **fields):
    data = {"household_id": "1", "year": str(YEAR), "goal": ""}
    data.update(fields)
    return client.post("/api/stats/reading-goal", data=data)


def _stored():
    """Every stored goal as `{(user_id, key): value}`, in every library."""
    with get_db() as db:
        return {(r[0], r[1]): r[2] for r in db.execute(
            "SELECT user_id, key, value FROM user_settings WHERE key LIKE 'reading_goal.%'")}


def _put(user, value, household_id=1, year=YEAR):
    with get_db() as db:
        db.execute("INSERT INTO user_settings (user_id, key, value) VALUES (?, ?, ?)",
                   (user["id"], f"reading_goal.{household_id}.{year}", value))


def _card(user, year=YEAR, household_id=1):
    with household.household_scope(household_id), household.user_scope(user["id"]), get_db() as db:
        return reading_goals.card(db, year)


def _finish(db, n, **kw):
    for _ in range(n):
        _insert_item(db, title="Finished", isbn=None, reading_status="read",
                     date_finished=f"{YEAR}-02-01", **kw)
    db.commit()


def _section(html):
    """The card alone, from a page or from the route's answer."""
    assert html.count('<section id="reading-goal"') == 1
    return html.split('<section id="reading-goal"', 1)[1].split("</section>", 1)[0]


def _tag(html, marker):
    """The opening tag that holds `marker`."""
    m = re.search(r"<[a-z]+\b[^>]*%s[^>]*>" % re.escape(marker), html, re.S)
    assert m, f"no element with {marker}"
    return m.group(0)


def _field(html):
    return _tag(html, 'id="reading-goal-input"')


def _hidden(html, form):
    """The hidden fields of the form with this testid, as the page rendered them."""
    body = html.split(f'data-testid="{form}"', 1)[1].split("</form>", 1)[0]
    return dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', body))


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])["showToast"]


def _second_library(user):
    """Library 2, with `user` a member of it as well."""
    with household.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, user["id"], household_id=2, role="owner")


def _switch(client, library_id):
    assert client.post(f"/api/libraries/{library_id}/switch", follow_redirects=False).status_code == 303


# --- parse ------------------------------------------------------------------------

@pytest.mark.parametrize("raw, goal", [("1", 1), (" 30 ", 30), ("0012", 12), ("9999", 9999)])
def test_parse_accepts_whole_numbers_in_range(raw, goal):
    assert reading_goals.parse(raw) == goal


@pytest.mark.parametrize("raw", BAD_INPUTS)
def test_parse_refuses_everything_else(raw):
    assert reading_goals.parse(raw) is None


# --- set, change, clear --------------------------------------------------------------

def test_a_viewer_sets_changes_and_clears_a_goal(viewer_client, viewer_user):
    key = (viewer_user["id"], f"reading_goal.1.{YEAR}")
    page = _section(viewer_client.get("/stats").text)
    assert f"Set how many books you want to finish in {YEAR}." in page
    assert "Set goal" in page
    assert "reading-goal-clear" not in page.replace("reading-goal-clear-form", "")

    resp = _post(viewer_client, goal="30")
    assert resp.status_code == 200
    assert _stored() == {key: "30"}
    assert _toast(resp) == {"message": "Goal saved", "type": "success"}
    assert f"0 of 30 books in {YEAR}" in _section(resp.text)
    assert 'value="30"' in _field(resp.text)

    assert f"0 of 12 books in {YEAR}" in _post(viewer_client, goal="12").text
    assert _stored() == {key: "12"}
    assert f"0 of 12 books in {YEAR}" in _section(viewer_client.get("/stats").text)

    resp = _post(viewer_client, clear="1")
    assert _stored() == {}
    assert _toast(resp) == {"message": "Goal cleared", "type": "success"}
    assert f"Set how many books you want to finish in {YEAR}." in _section(resp.text)


def test_only_the_cleared_card_takes_focus(admin_client):
    """Clear removes its own button; every other swap keeps the pressed one (G188)."""
    assert not has_bare_attribute(_section(admin_client.get("/stats").text), "autofocus")
    saved = _post(admin_client, goal="30").text
    assert not has_bare_attribute(saved, "autofocus")
    assert not has_bare_attribute(_section(admin_client.get("/stats").text), "autofocus")
    for button in ("reading-goal-save", "reading-goal-clear"):
        tag = _tag(saved, f'id="{button}"')
        assert 'type="submit"' in tag and "data-busy-keep-enabled" in tag
    cleared = _post(admin_client, clear="1").text
    assert has_bare_attribute(_field(cleared), "autofocus")
    assert 'id="reading-goal-save"' in cleared


def test_both_forms_replace_the_card(admin_client):
    html = _post(admin_client, goal="30").text
    for form in ("reading-goal-form", "reading-goal-clear-form"):
        tag = _tag(html, f'data-testid="{form}"')
        assert 'hx-post="/api/stats/reading-goal"' in tag
        assert 'hx-target="#reading-goal"' in tag and 'hx-swap="outerHTML"' in tag


def test_one_book_is_singular(admin_client):
    assert f"0 of 1 book in {YEAR}" in _post(admin_client, goal="1").text


# --- whose goal it is ------------------------------------------------------------------

def test_another_member_sees_no_goal(client, admin_user, viewer_user):
    signed_in(client, admin_user)
    _post(client, goal="30")
    signed_in(client, viewer_user)
    assert "Set goal" in _section(client.get("/stats").text)
    _post(client, clear="1")
    assert _stored() == {(admin_user["id"], f"reading_goal.1.{YEAR}"): "30"}


def test_another_library_sees_no_goal(admin_client, admin_user):
    _second_library(admin_user)
    _post(admin_client, goal="30")
    _switch(admin_client, 2)
    assert "Set goal" in _section(admin_client.get("/stats").text)
    _post(admin_client, household_id="2", goal="5")
    assert _stored() == {(admin_user["id"], f"reading_goal.1.{YEAR}"): "30",
                         (admin_user["id"], f"reading_goal.2.{YEAR}"): "5"}


def test_last_years_goal_is_kept_and_not_shown(admin_client, admin_user):
    _put(admin_user, "40", year=YEAR - 1)
    assert "Set goal" in _section(admin_client.get("/stats").text)
    _post(admin_client, goal="30")
    _post(admin_client, clear="1")
    assert _stored() == {(admin_user["id"], f"reading_goal.1.{YEAR - 1}"): "40"}


# --- refusals ----------------------------------------------------------------------------

@pytest.mark.parametrize("raw", BAD_INPUTS)
def test_bad_input_keeps_the_old_goal_and_what_was_typed(admin_client, raw):
    _post(admin_client, goal="30")
    before = _stored()
    resp = _post(admin_client, goal=raw)
    assert resp.status_code == 200
    assert "HX-Trigger" not in resp.headers
    assert _stored() == before
    error = resp.text.split('data-testid="reading-goal-error">', 1)[1].split("<", 1)[0]
    assert error == "Enter a whole number from 1 to 9999"
    field = _field(resp.text)
    assert unescape(re.search(r'value="([^"]*)"', field).group(1)) == raw
    assert 'aria-invalid="true"' in field and 'aria-describedby="reading-goal-error"' in field
    assert "<script>" not in resp.text
    assert f"0 of 30 books in {YEAR}" in resp.text


@pytest.mark.parametrize("fields", [{"goal": "50"}, {"clear": "1"}])
def test_a_card_from_last_year_writes_nothing(admin_client, admin_user, pinned, fields):
    _post(admin_client, goal="30")
    before = _stored()
    pinned(date(YEAR + 1, 1, 1))
    resp = _post(admin_client, **fields)
    assert resp.status_code == 200
    assert _stored() == before
    assert "HX-Trigger" not in resp.headers
    assert f"{YEAR_CHANGED} {YEAR + 1}." in resp.text
    assert _hidden(resp.text, "reading-goal-form") == {"household_id": "1", "year": str(YEAR + 1)}
    # Clear's button is not in the new year's card, so the field takes focus.
    assert has_bare_attribute(_field(resp.text), "autofocus") is ("clear" in fields)


@pytest.mark.parametrize("form, typed, new_year", [
    ("reading-goal-form", {"goal": "50"}, False),
    ("reading-goal-clear-form", {}, False),
    ("reading-goal-form", {"goal": "50"}, True),
    ("reading-goal-clear-form", {}, True),
])
def test_a_card_from_another_library_writes_nothing(admin_client, admin_user, pinned, form, typed, new_year):
    """codex-R1: the active library is one cookie for every tab. The library
    is checked before the year, so a card stale on both gets that answer."""
    _second_library(admin_user)
    _put(admin_user, "30")
    _put(admin_user, "7", household_id=2)
    before = _stored()
    fields = _hidden(admin_client.get("/stats").text, form)
    assert fields["household_id"] == "1"
    _switch(admin_client, 2)
    if new_year:
        pinned(date(YEAR + 1, 1, 1))
    resp = admin_client.post("/api/stats/reading-goal", data={**fields, **typed})
    assert resp.status_code == 200
    assert _stored() == before
    assert "HX-Trigger" not in resp.headers
    assert LIBRARY_CHANGED in resp.text
    assert YEAR_CHANGED not in resp.text
    assert "<form" not in resp.text
    link = _tag(resp.text, 'data-testid="reading-goal-reload"')
    assert 'href="/stats"' in link and has_bare_attribute(link, "autofocus")


def test_a_post_without_a_library_writes_nothing(admin_client):
    resp = admin_client.post("/api/stats/reading-goal", data={"year": str(YEAR), "goal": "30"})
    assert resp.status_code == 200
    assert LIBRARY_CHANGED in resp.text
    assert _stored() == {}


def test_statistics_off_refuses_the_route_and_keeps_the_goal(admin_client):
    _post(admin_client, goal="30")
    before = _stored()
    with get_db() as db:
        set_feature_enabled(db, "stats", False)
    assert _post(admin_client, goal="50").status_code == 403
    assert _post(admin_client, clear="1").status_code == 403
    assert _stored() == before


def test_a_deleted_reader_gets_the_expired_session_answer(client, admin_user, viewer_user, ghost_user):
    """`admin_user` stays, or an instance with no user left answers with setup."""
    signed_in(client, viewer_user)
    ghost_user(viewer_user)
    resp = _post(client, goal="30")
    assert resp.status_code == 401
    assert resp.text == "Unauthorized"
    assert _stored() == {}


@pytest.mark.parametrize("second_library", [True, False], ids=["second library", "no other library"])
@pytest.mark.parametrize("fields", [{"goal": "50"}, {"clear": "1"}], ids=["save", "clear"])
def test_a_removed_reader_writes_nothing(
        client, admin_user, viewer_user, removed_member, fields, second_library):
    """Removed from the library after sign-in is checked, before the write."""
    if second_library:
        _second_library(viewer_user)
    _put(viewer_user, "30")
    before = _stored()
    signed_in(client, viewer_user)
    removed_member(viewer_user)
    resp = _post(client, **fields)
    assert _stored() == before
    assert resp.status_code == 200
    assert "HX-Trigger" not in resp.headers
    assert LIBRARY_CHANGED in resp.text
    assert "<form" not in resp.text
    assert has_bare_attribute(_tag(resp.text, 'data-testid="reading-goal-reload"'), "autofocus")


def test_the_card_renders_after_the_write_lock_is_released(admin_client, monkeypatch):
    """A log made while rendering writes on its own connection, so it must not
    meet this route's lock (codex-R2, G3). The probe takes the lock itself."""
    templates = admin_client.app.state.templates
    real, free = templates.TemplateResponse, []

    def probe(*args, **kwargs):
        with get_db() as db:
            db.execute("PRAGMA busy_timeout = 0")
            try:
                db.execute("BEGIN IMMEDIATE")
                free.append(True)
            except sqlite3.OperationalError:
                free.append(False)
        return real(*args, **kwargs)

    monkeypatch.setattr(templates, "TemplateResponse", probe)
    _post(admin_client, goal="30")
    _post(admin_client, goal="abc")
    _post_shared(admin_client, count="1")
    assert free == [True, True, True]


@pytest.mark.parametrize("fields", [{"clear": "1"}, {"goal": "45"}], ids=["clear", "save"])
def test_a_request_that_waits_for_the_lock_across_new_year_writes_nothing(
        admin_client, admin_user, monkeypatch, pinned, fields):
    """The year turns while the request waits for the write lock: the route's
    first step under the lock is the reader check, so the probe turns it there."""
    _put(admin_user, "30")
    real = route.live_user.require_live_user

    def new_year(*args):
        pinned(date(YEAR + 1, 1, 1))
        return real(*args)

    monkeypatch.setattr(route.live_user, "require_live_user", new_year)
    resp = _post(admin_client, **fields)
    assert YEAR_CHANGED in unescape(resp.text)
    assert _stored() == {(admin_user["id"], f"reading_goal.1.{YEAR}"): "30"}


# --- progress ------------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["", "lots", "0", "-3", "12.5", "99999", "٣"])
def test_a_corrupt_stored_value_reads_as_no_goal(admin_client, admin_user, value):
    _put(admin_user, value)
    assert _card(admin_user)["goal"] is None
    assert "Set goal" in _section(admin_client.get("/stats").text)


def test_percent_is_rounded_down_and_capped_and_the_count_is_not(admin_client, admin_user, db):
    _finish(db, 2)
    _post(admin_client, goal="3")
    card = _card(admin_user)
    assert (card["count"], card["percent"], card["reached"]) == (2, 66, False)
    page = _section(admin_client.get("/stats").text)
    assert "width: 66%" in page and "Goal reached" not in page

    _finish(db, 3)
    card = _card(admin_user)
    assert (card["count"], card["percent"], card["reached"]) == (5, 100, True)
    page = _section(admin_client.get("/stats").text)
    assert f"5 of 3 books in {YEAR}" in page
    assert "width: 100%" in page and "Goal reached" in page
    bar = _tag(page, 'role="progressbar"')
    assert 'aria-valuemin="0"' in bar and 'aria-valuemax="3"' in bar and 'aria-valuenow="3"' in bar
    assert f'aria-valuetext="5 of 3 books in {YEAR}"' in bar and "aria-label=" in bar


def test_an_exact_hit_is_reached(admin_client, admin_user, db):
    _finish(db, 2)
    _post(admin_client, goal="2")
    card = _card(admin_user)
    assert (card["percent"], card["reached"]) == (100, True)


def test_the_goals_count_equals_the_years_bar(admin_client, admin_user, db):
    _finish(db, 2)
    _finish(db, 1, media_type="audiobook")
    _finish(db, 4, media_type="dvd")
    _post(admin_client, goal="30")
    html = admin_client.get("/stats").text
    assert f"3 of 30 books in {YEAR}" in _section(html)
    chart = html.split('data-testid="chart-read"', 1)[1].split("</svg>", 1)[0]
    assert f"<title>{YEAR}: 3</title>" in chart


# --- Count books read together ------------------------------------------------------------------

def _post_shared(client, **fields):
    data = {"household_id": "1"}
    data.update(fields)
    return client.post("/api/stats/count-shared-reads", data=data)


def _choices():
    """Every stored choice as `{user_id: value}`."""
    with get_db() as db:
        return {r[0]: r[1] for r in db.execute(
            "SELECT user_id, value FROM user_settings WHERE key = 'count_shared_reads'")}


def _read(db, user_id, shared):
    """One book the user finished this year, alone or together."""
    item = _insert_item(db, title="Goodnight", isbn=None, state_user=user_id)
    db.execute("INSERT INTO user_reads (user_id, item_id, ended_at, outcome, shared) "
               "VALUES (?, ?, ?, 'finished', ?)", (user_id, item, f"{YEAR}-02-01", shared))
    db.commit()


def _box(html):
    return _tag(html, 'data-testid="reading-goal-shared"')


def _counts_shown(client):
    """The goal's card, the year's bar and Home, each as it reads now."""
    stats = client.get("/stats").text
    home = client.get("/").text
    return (
        re.search(r"(\d+) of 30 books", _section(stats)).group(1),
        re.search(rf"<title>{YEAR}: (\d+)</title>",
                  stats.split('data-testid="chart-read"', 1)[1].split("</svg>", 1)[0]).group(1),
        re.search(r"(\d+) of 30 books",
                  home.split('data-testid="home-reading-goal-progress">', 1)[1]).group(1),
    )


def test_the_box_is_absent_without_a_shared_read(admin_client, admin_user, db):
    _read(db, admin_user["id"], shared=0)
    page = _section(admin_client.get("/stats").text)
    assert "count-shared-reads" not in page and "Count books read together" not in page


def test_the_box_starts_unticked_for_an_adult(admin_client, admin_user, db):
    _read(db, admin_user["id"], shared=1)
    page = _section(admin_client.get("/stats").text)
    assert "Count books read together" in page
    assert not has_bare_attribute(_box(page), "checked")


def test_the_box_starts_ticked_for_a_managed_reader(client, admin_user, db):
    reader = _create_reader("Mia", guardians=(admin_user["id"],))
    _read(db, reader, shared=1)
    signed_in(client, admin_user)
    client.cookies.set("shelf_reading_as", str(reader))
    assert has_bare_attribute(_box(_section(client.get("/stats").text)), "checked")


def test_the_box_form_replaces_the_card_and_the_newest_choice_wins(admin_client, admin_user, db):
    """G54 and G261."""
    _read(db, admin_user["id"], shared=1)
    for html in (admin_client.get("/stats").text, _post(admin_client, goal="30").text):
        tag = _tag(html, 'data-testid="reading-goal-shared-form"')
        assert 'hx-post="/api/stats/count-shared-reads"' in tag
        assert 'hx-target="#reading-goal"' in tag and 'hx-swap="outerHTML"' in tag
        assert 'hx-trigger="change"' in tag
        assert 'hx-sync="#reading-goal:replace"' in tag
        assert _hidden(html, "reading-goal-shared-form") == {"household_id": "1"}


def test_the_switch_moves_the_goal_the_years_bar_and_home_together(viewer_client, viewer_user, db):
    _read(db, viewer_user["id"], shared=0)
    _read(db, viewer_user["id"], shared=1)
    _post(viewer_client, goal="30")
    assert _counts_shown(viewer_client) == ("1", "1", "1")

    for _ in range(2):  # turning it on twice stores the same value
        resp = _post_shared(viewer_client, count="1")
        assert resp.status_code == 200
        assert _choices() == {viewer_user["id"]: "1"}
        assert has_bare_attribute(_box(resp.text), "checked")
        assert f"2 of 30 books in {YEAR}" in _section(resp.text)
    assert _counts_shown(viewer_client) == ("2", "2", "2")

    resp = _post_shared(viewer_client)  # an unticked box posts nothing
    assert _choices() == {viewer_user["id"]: "0"}
    assert not has_bare_attribute(_box(resp.text), "checked")
    assert _counts_shown(viewer_client) == ("1", "1", "1")


def test_saving_the_choice_reloads_the_page(admin_client, admin_user, db):
    """The toast travels with the reload: a `showToast` would die with it (G267)."""
    _read(db, admin_user["id"], shared=1)
    resp = _post_shared(admin_client, count="1")
    assert json.loads(resp.headers["HX-Trigger"]) == {"shelfReloadWithToast": {
        "target": "body", "message": "Setting saved", "type": "success",
        "focus": "reading-goal-shared"}}
    assert 'id="reading-goal-shared"' in resp.text


@pytest.mark.parametrize("fields", [{"household_id": "2"}, {"household_id": ""}],
                         ids=["another library", "no library"])
def test_a_choice_from_another_library_writes_nothing(admin_client, admin_user, db, fields):
    """G226: the card was drawn for a library that is not the active one."""
    _second_library(admin_user)
    _read(db, admin_user["id"], shared=1)
    resp = _post_shared(admin_client, count="1", **fields)
    assert resp.status_code == 200
    assert _choices() == {}
    assert "HX-Trigger" not in resp.headers
    assert LIBRARY_CHANGED in resp.text and "<form" not in resp.text


def test_a_deleted_reader_stores_no_choice(client, admin_user, viewer_user, ghost_user):
    signed_in(client, viewer_user)
    ghost_user(viewer_user)
    assert _post_shared(client, count="1").status_code == 401
    assert _choices() == {}


def test_statistics_off_refuses_the_choice(admin_client):
    with get_db() as db:
        set_feature_enabled(db, "stats", False)
    assert _post_shared(admin_client, count="1").status_code == 403
    assert _choices() == {}
