"""The open session on the Shelf Fill page (plan cataloging-sessions T8)."""

import contextlib
import re

import pytest

from app import household
from app.database import get_db
from app.services import fill_sessions as fs
from app.services import locations as location_svc
from tests.conftest import _insert_item


@contextlib.contextmanager
def _conn(user_id=None, hid=1):
    with household.household_scope(hid), household.user_scope(user_id), get_db() as db:
        yield db
        db.commit()


@pytest.fixture
def shelf(db):
    room = location_svc.create_location(db, "Room")
    sid = location_svc.create_location(db, "Shelf 9", parent_id=room)
    db.commit()
    return sid


def _start(user, shelf, name="Evening", **kw):
    with _conn(user["id"]) as db:
        return fs.create_session(db, name=name, location_id=shelf, **kw)


def _root(html):
    return re.search(r'<div class="max-w-3xl[^>]*>', html).group(0)


def test_page_without_a_session_offers_start_and_the_list(editor_client, editor_user, shelf):
    _start(editor_user, shelf, name="Earlier")
    html = editor_client.get("/shelf-fill").text
    assert 'data-testid="fill-session-start"' in html
    assert "Earlier" in html
    assert "data-fill-session=" not in _root(html)
    assert 'id="shelf-fill-results"' in html


def test_start_name_is_prefilled_from_the_seeded_shelf(editor_client, shelf):
    html = editor_client.get(f"/shelf-fill?location={shelf}").text
    assert re.search(r'id="fill-start-name"[^>]*value="Room / Shelf 9 · \d{4}-\d{2}-\d{2}"', html)


def test_page_with_an_open_session_shows_bar_panel_and_seeds(editor_client, editor_user, shelf):
    sid = _start(editor_user, shelf, media_type="book", platform="", tags="Signed")
    html = editor_client.get(f"/shelf-fill?session={sid}").text
    root = _root(html)
    assert f'data-fill-session="{sid}"' in root
    assert f'data-seed-location="{shelf}"' in root
    assert 'data-seed-media-type="book"' in root
    assert 'data-seed-tags="Signed"' in root
    assert 'data-testid="fill-session-bar"' in html
    assert f'hx-get="/api/shelf-fill/sessions/{sid}/panel"' in html
    assert 'data-testid="fill-session-start"' not in html


def test_the_location_param_beats_the_session_shelf(editor_client, editor_user, shelf, db):
    other = location_svc.create_location(db, "Other")
    db.commit()
    sid = _start(editor_user, shelf)
    root = _root(editor_client.get(f"/shelf-fill?session={sid}&location={other}").text)
    assert f'data-seed-location="{other}"' in root


def test_a_deleted_shelf_seeds_an_explicit_empty_location(editor_client, editor_user, shelf, db):
    sid = _start(editor_user, shelf, name="Gone")
    location_svc.delete_location(db, shelf)
    db.commit()
    html = editor_client.get(f"/shelf-fill?session={sid}").text
    root = _root(html)
    assert 'data-seed-location=""' in root
    assert f'data-fill-session="{sid}"' in root
    assert "no longer exists — choose another shelf" in html


def test_an_unknown_session_gives_the_page_and_a_notice(editor_client, shelf):
    for value in ("999", "abc", "-1"):
        resp = editor_client.get(f"/shelf-fill?session={value}")
        assert resp.status_code == 200
        assert 'data-testid="fill-session-unknown"' in resp.text
        assert "data-fill-session=" not in _root(resp.text)


def test_another_librarys_session_is_unknown(editor_client, db):
    with household.household_scope(None), get_db() as c:
        c.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        loc = c.execute("INSERT INTO locations (name, label, household_id) "
                        "VALUES ('Theirs', 'Theirs', 2)").lastrowid
        c.commit()
    with _conn(hid=2) as c:
        sid = fs.create_session(c, name="Their secret", location_id=loc)
    resp = editor_client.get(f"/shelf-fill?session={sid}")
    assert 'data-testid="fill-session-unknown"' in resp.text
    assert "Their secret" not in resp.text


def test_the_session_name_is_escaped(editor_client, editor_user, shelf):
    sid = _start(editor_user, shelf, name='<script>alert(1)</script>"x')
    html = editor_client.get(f"/shelf-fill?session={sid}").text
    assert "<script>alert(1)" not in html
    assert "&lt;script&gt;alert(1)" in html
    assert "wrap-anywhere" in html


def test_no_new_text_field_joins_the_scan_form(editor_client, editor_user, shelf):
    sid = _start(editor_user, shelf)
    html = editor_client.get(f"/shelf-fill?session={sid}").text
    for tag in re.findall(r"<input[^>]*>", html):
        if 'form="shelf-fill-form"' in tag:
            assert re.search(r'id="default-tags"', tag)


def test_the_panel_pages_with_show_more(editor_client, editor_user, shelf):
    sid = _start(editor_user, shelf)
    with _conn(editor_user["id"]) as db:
        session = fs.get_session(db, sid)
        for n in range(fs.PANEL_PAGE + 3):
            item = _insert_item(db, title=f"Book {n:03d}", isbn=f"97800000{n:05d}")
            fs.record(db, session, key=f"key-{n:012d}", barcode=f"B{n}",
                      location_id=shelf, result="added", item_id=item)
    first = editor_client.get(f"/api/shelf-fill/sessions/{sid}/panel").text
    assert "data-fill-more" in first
    assert f"/panel?offset={fs.PANEL_PAGE}" in first
    assert first.count("data-fill-entry=") == fs.PANEL_PAGE
    rest = editor_client.get(f"/api/shelf-fill/sessions/{sid}/panel?offset={fs.PANEL_PAGE}").text
    assert "fill-session-panel" not in rest and rest.count("data-fill-entry=") == 3
    assert "data-fill-more" not in rest



@pytest.mark.parametrize("action", ["finish", "rename", "delete"])
def test_the_session_bar_reloads_the_page_after_its_action(editor_client, editor_user, shelf, action):
    """A bar action reloads the page, so a finished session stops taking scans at once."""
    sid = _start(editor_user, shelf)
    assert '"X-Fill-Bar": "1"' in editor_client.get(f"/shelf-fill?session={sid}").text
    bar = {"X-Fill-Bar": "1"}
    if action == "finish":
        resp = editor_client.post(f"/api/shelf-fill/sessions/{sid}/finish", headers=bar)
        target = f"/shelf-fill?session={sid}"
    elif action == "rename":
        resp = editor_client.post(f"/api/shelf-fill/sessions/{sid}/rename", data={"name": "New"}, headers=bar)
        target = f"/shelf-fill?session={sid}"
    else:
        resp = editor_client.delete(f"/api/shelf-fill/sessions/{sid}", headers=bar)
        target = "/shelf-fill"
    assert resp.status_code == 200
    assert resp.headers.get("HX-Redirect") == target


def test_without_the_bar_header_a_session_action_answers_with_the_list(editor_client, editor_user, shelf):
    sid = _start(editor_user, shelf)
    resp = editor_client.post(f"/api/shelf-fill/sessions/{sid}/finish")
    assert "HX-Redirect" not in resp.headers
    assert 'id="fill-session-list"' in resp.text


def test_the_panel_load_carries_the_counts_once(editor_client, editor_user, shelf):
    """The page's panel slot loads the counts too; a recorded reply targets them OOB."""
    sid = _start(editor_user, shelf)
    html = editor_client.get(f"/api/shelf-fill/sessions/{sid}/panel").text
    assert html.count(' id="fill-session-counts"') == 1
    assert 'id="fill-session-panel"' in html


def test_a_finished_session_offers_no_look_up_again_or_remove(editor_client, editor_user, shelf):
    """A finished session takes no scans: its undecided rows wait for Reopen."""
    sid = _start(editor_user, shelf)
    with _conn(editor_user["id"]) as db:
        session = fs.get_session(db, sid)
        fs.defer(db, session, key="finished-row-key-0001", barcode="012345678905",
                 location_id=shelf, media_type="auto", platform="", tags="")
    open_html = editor_client.get(f"/api/shelf-fill/sessions/{sid}/panel").text
    assert "Look up again" in open_html and "/remove" in open_html
    editor_client.post(f"/api/shelf-fill/sessions/{sid}/finish")
    done_html = editor_client.get(f"/api/shelf-fill/sessions/{sid}/panel").text
    assert "012345678905" in done_html
    assert "Look up again" not in done_html and "/remove" not in done_html


# ── Review fixes (cataloging-sessions diff review) ──────────────────────────

def _defer_one(user, sid, shelf, key="page-defer-key-0001"):
    with _conn(user["id"]) as db:
        fs.defer(db, fs.get_session(db, sid), key=key, barcode="012345678905",
                 location_id=shelf, media_type="auto", platform="", tags="")


def _list_tag(html):
    return re.search(r'<div id="fill-session-list"[^>]*>', html).group(0)


class TestTheViewedSessionsRowReloadsThePage:
    """codex-B1: on a finished session's page, its own row in the list
    reloads the page (as the bar does), so a Reopen takes scans at once."""

    def test_the_list_names_the_session_the_page_shows(self, editor_client, editor_user, shelf):
        sid = _start(editor_user, shelf)
        editor_client.post(f"/api/shelf-fill/sessions/{sid}/finish")
        html = editor_client.get(f"/shelf-fill?session={sid}").text
        assert f'"X-Fill-Viewing": "{sid}"' in _list_tag(html)
        assert "X-Fill-Viewing" not in _list_tag(editor_client.get("/shelf-fill").text)

    @pytest.mark.parametrize("action", ["reopen", "rename", "delete"])
    def test_an_action_on_the_viewed_row_reloads(self, editor_client, editor_user, shelf, action):
        sid = _start(editor_user, shelf)
        editor_client.post(f"/api/shelf-fill/sessions/{sid}/finish")
        viewing = {"X-Fill-Viewing": str(sid)}
        base = f"/api/shelf-fill/sessions/{sid}"
        if action == "reopen":
            resp = editor_client.post(f"{base}/reopen", headers=viewing)
        elif action == "rename":
            resp = editor_client.post(f"{base}/rename", data={"name": "New"}, headers=viewing)
        else:
            resp = editor_client.delete(base, headers=viewing)
        target = "/shelf-fill" if action == "delete" else f"/shelf-fill?session={sid}"
        assert resp.headers.get("HX-Redirect") == target

    def test_another_row_answers_with_the_list_that_still_names_the_viewed_one(
            self, editor_client, editor_user, shelf):
        viewed = _start(editor_user, shelf, name="Viewed")
        other = _start(editor_user, shelf, name="Other")
        resp = editor_client.post(f"/api/shelf-fill/sessions/{other}/finish",
                                  headers={"X-Fill-Viewing": str(viewed)})
        assert "HX-Redirect" not in resp.headers
        assert f'"X-Fill-Viewing": "{viewed}"' in _list_tag(resp.text)


class TestCountsTheUserIsTold:
    """codex-B3: the list's Delete states how many decisions go with it, and a
    finished session's bar says how many are left (Finish's toast cannot
    survive the reload)."""

    def test_list_delete_states_the_count(self, editor_client, editor_user, shelf):
        sid = _start(editor_user, shelf)
        _defer_one(editor_user, sid, shelf)
        html = editor_client.get("/api/shelf-fill/sessions").text
        assert ("Delete this session? 1 scan to decide goes with it. "
                "Items and shelf positions stay as they are.") in html

    def test_a_finished_bar_says_how_many_are_left(self, editor_client, editor_user, shelf):
        sid = _start(editor_user, shelf)
        _defer_one(editor_user, sid, shelf)
        editor_client.post(f"/api/shelf-fill/sessions/{sid}/finish")
        html = editor_client.get(f"/shelf-fill?session={sid}").text
        bar = html[html.index('id="fill-session-bar"'):html.index('id="fill-session-list"')]
        assert "finished" in bar and "1 to decide" in bar


def test_the_list_says_when_each_session_started(editor_client, editor_user, shelf):
    """codex-L1: two sessions of one name tell apart by their start (design § 6)."""
    sid = _start(editor_user, shelf, name="Monday")
    with _conn() as db:
        started = db.execute("SELECT started_at FROM fill_sessions WHERE id = ?",
                             (sid,)).fetchone()[0]
    html = editor_client.get("/api/shelf-fill/sessions").text
    assert f"started {started[:16]}" in html
    assert f'datetime="{started.replace(" ", "T")}Z"' in html


def test_panel_row_text_wraps(editor_client, editor_user, shelf):
    """codex-M1: every free-text child of a panel row may wrap (G43, G195)."""
    sid = _start(editor_user, shelf)
    with _conn(editor_user["id"]) as db:
        session = fs.get_session(db, sid)
        item = _insert_item(db, title="T" * 50, authors="U" * 50, isbn="9780000000019")
        fs.record(db, session, key="page-wrap-key-0001", barcode="", location_id=shelf,
                  result="added", item_id=item)
        fs.defer(db, session, key="page-wrap-key-0002", barcode="9" * 40,
                 location_id=shelf, media_type="auto", platform="", tags="")
    html = editor_client.get(f"/api/shelf-fill/sessions/{sid}/panel").text
    for text in ("T" * 50, "U" * 50, "Room / Shelf 9", "9" * 40):
        tags = re.findall(rf'<(?:a|span)\b[^>]*>[^<]*{re.escape(text)}', html)
        assert tags, text
        for tag in tags:
            assert "min-w-0" in tag and "wrap-anywhere" in tag, tag
