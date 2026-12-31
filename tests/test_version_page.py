"""`/settings/version`, and the line in the Settings heading that leads to it."""

import json
import re
import time

import pytest
from fastapi.testclient import TestClient

from app import version
from app.database import get_db, set_setting
from app.services import update_check
from app.version import Build, Release
from tests.conftest import _create_reader
from tests.test_base_path_render import _escapes
from tests.test_update_check import BROKEN_ANSWERS

PAGE = "/settings/version"

NOTES = "Intro.\n\n### Added\n\n- One <script>alert(1)</script>\n  - Under one\n- Two\n\nBetween.\n\n- Three"


@pytest.fixture
def running(monkeypatch):
    """Makes this copy of Shelf the given version, with seven in its changelog."""
    def set_build(number="1.7.0", is_release=True, previous=None):
        releases = tuple(Release(f"1.{n}.0", f"2026-01-0{n}", NOTES) for n in range(7, 0, -1))
        build = Build(number, is_release, releases if number else ())
        monkeypatch.setattr(version, "_build", build)
        if previous:
            with get_db() as db:
                set_setting(db, "app_version", number)
                set_setting(db, "app_version_previous", previous)
    return set_build


def _get(client, path=PAGE):
    resp = client.get(path)
    assert resp.status_code == 200
    return resp.text


def _text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html)).strip()


def _line(client):
    """The version line in the Settings heading."""
    found = re.findall(r'<p [^>]*data-testid="settings-version".*?</p>', _get(client, "/settings"), re.S)
    assert len(found) == 1
    return found[0]


def _now(page):
    return _text(page.split('data-testid="version-now">')[1].split("</div>")[0])


# --- The page ---


def test_the_page_shows_the_changelog_this_copy_ships_with(admin_client):
    page = _get(admin_client)
    top = version.current().releases[0]
    assert f'data-testid="release-{top.number}" open>' in page
    assert page.count('data-testid="release-') == 5


def test_a_release(admin_client, running):
    running()
    page = _get(admin_client)
    assert _now(page) == "Shelf 1.7.0"
    assert re.findall(r'data-testid="release-([\d.]+)"', page) == [f"1.{n}.0" for n in (7, 6, 5, 4, 3)]
    assert re.findall(r'data-testid="release-([\d.]+)" open>', page) == ["1.7.0"]
    assert "2026-01-07" in page
    assert 'href="https://github.com/dgahagan/shelf/releases/tag/v1.7.0"' in page
    assert 'href="https://github.com/dgahagan/shelf/releases"' in page


def test_a_source_build(admin_client, running):
    running(is_release=False)
    assert _now(_get(admin_client)) == (
        "Shelf 1.7.0, built from source This copy may hold changes newer than this version."
    )


def test_an_unknown_version(admin_client, running):
    running(number=None)
    page = _get(admin_client)
    assert _now(page) == "Version unknown"
    assert 'data-testid="release-' not in page
    assert 'href="https://github.com/dgahagan/shelf/releases"' in page


def test_an_unreadable_changelog_still_answers(admin_client, monkeypatch, tmp_path):
    monkeypatch.setattr(version, "CHANGELOG_PATH", tmp_path / "none.md")
    assert _now(_get(admin_client)) == "Version unknown"
    assert _text(_line(admin_client)) == "Version unknown · What changed"


def test_after_an_update_the_newer_versions_are_marked(admin_client, running):
    running(previous="1.5.0")
    page = _get(admin_client)
    assert _now(page) == "Shelf 1.7.0 Updated from 1.5.0"
    summaries = [_text(s) for s in re.findall(r"<summary class=\"py-3.*?</summary>", page, re.S)]
    assert [s.endswith("New") for s in summaries] == [True, True, False, False, False]


def test_without_an_update_nothing_is_marked(admin_client, running):
    running()
    page = _get(admin_client)
    assert "Updated from" not in page
    assert not re.search(r">New</span></summary>", page)


def test_the_notes_are_text_in_english_and_never_markup(admin_client, running):
    running()
    page = _get(admin_client)
    assert "<script>alert(1)" not in page
    notes = page.split('<div lang="en"')[1].split("</div>")[0]
    assert "One &lt;script&gt;alert(1)&lt;/script&gt;" in notes
    # One list for the items that follow each other, a second after the text.
    tags = re.findall(r"<(/?ul|li|p|h2)\b", notes)
    assert tags == ["p", "h2", "ul", "li", "li", "li", "/ul", "p", "ul", "li", "/ul"]


# --- The way in ---


@pytest.mark.parametrize("fixture", ["admin_client", "server_admin_viewer_client"])
def test_the_settings_heading_links_the_page(request, running, fixture):
    client = request.getfixturevalue(fixture)
    running()
    line = _line(client)
    assert _text(line) == "Shelf 1.7.0 · What changed"
    assert f'<a href="{PAGE}"' in line
    assert _now(_get(client)) == "Shelf 1.7.0"


def test_the_settings_heading_names_a_source_build(admin_client, running):
    running(is_release=False)
    assert _text(_line(admin_client)) == "Shelf 1.7.0, built from source · What changed"


def test_an_owner_who_is_not_a_server_admin_gets_no_line(owner_only_client, running):
    running()
    page = _get(owner_only_client, "/settings")
    assert "settings-version" not in page and PAGE not in page and "1.7.0" not in page


@pytest.mark.parametrize("fixture", ["owner_only_client", "editor_client", "viewer_client"])
def test_nobody_else_may_open_it(request, fixture):
    resp = request.getfixturevalue(fixture).get(PAGE, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/browse"


def test_a_signed_out_visitor_is_sent_to_sign_in(client, admin_user):
    resp = client.get(PAGE, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/login"


def test_every_address_carries_the_base_path(admin_client, with_base_path):
    page = _get(admin_client)
    assert _escapes(page) == []
    assert f'<a href="{with_base_path}/settings"' in page
    assert f'<a href="{with_base_path}{PAGE}"' in _line(admin_client)


# --- The update check ---

TRIED = "Last tried 2023-11-14 22:13 UTC."
UPDATES, CHECK, DISMISS = (f"{PAGE}/{word}" for word in ("updates", "check", "dismiss"))


def _answer(number, notes="- New"):
    return json.dumps({"version": number, "notes": notes})


def _store(**rows):
    """`tried="5"` stores `update_check_tried`; the switch is on unless `on=False`."""
    if rows.pop("on", True):
        rows[""] = "1"
    with get_db() as db:
        for key, value in rows.items():
            set_setting(db, f"update_check_{key}".rstrip("_"), value)


def _rows():
    with get_db() as db:
        rows = db.execute(
            "SELECT key, value FROM settings WHERE key LIKE 'update_check%' "
            "UNION ALL SELECT key, value FROM user_settings"
        ).fetchall()
    return {r["key"]: r["value"] for r in rows}


def _part(page, testid):
    """The text of one element of the section, or None when it is not there."""
    found = re.search(rf'<(\w+) [^>]*data-testid="{testid}"[^>]*>(.*?)</\1>', page, re.S)
    return found and _text(found[2])


def _form(page, action):
    """What a browser would send for the form with this action."""
    form = re.search(rf'<form method="post" action="{action}".*?</form>', page, re.S)[0]
    fields = {}
    for tag in re.findall(r"<input[^>]*>", form):
        attrs = dict(re.findall(r'(\w+)="([^"]*)"', tag))
        if attrs["type"] != "checkbox" or re.search(r"\bchecked\b", tag):
            fields[attrs["name"]] = attrs["value"]
    return fields


def _sent(client, path, **data):
    """Posts as a browser does; the address it is sent to."""
    resp = client.post(path, data=data, follow_redirects=False)
    assert resp.status_code == 303
    return resp.headers["location"]


def test_the_check_is_off_and_says_what_it_would_send(admin_client, running):
    running()
    page = _get(admin_client)
    assert _form(page, UPDATES) == {}
    assert ("Once a day Shelf asks GitHub for the newest version. GitHub sees this server's address "
            "and the time, and nothing about your library.") in page
    assert _part(page, "updates-once") == (
        "Check now asks GitHub once. It does not turn the daily check on. GitHub sees this server's "
        "address and the time, and nothing about your library.")
    button = re.search(r'<button [^>]*data-testid="updates-check-now"[^>]*>', page)[0]
    assert 'aria-describedby="updates-once"' in button
    # With the space: the test id ends in the same text.
    assert page.count(' id="updates-once"') == 1
    assert page.index('<p id="updates-once"') < page.index(button)
    for testid in ("updates-state", "updates-wait", "updates-notice"):
        assert testid not in page


def test_check_now_asks_once_while_off(admin_client, running, monkeypatch):
    calls = []

    async def answers():
        calls.append(True)
        return 200, json.dumps([{"tag_name": "v9.0.0", "draft": False, "prerelease": False, "body": "- New"}]).encode()

    monkeypatch.setattr(update_check, "_ask", answers)
    running()
    assert _sent(admin_client, CHECK) == f"{PAGE}#updates"
    assert _sent(admin_client, CHECK) == f"{PAGE}?wait=1#updates"
    assert len(calls) == 1
    rows = _rows()
    assert "update_check" not in rows and rows["update_check_result"] == "ok"
    page = _get(admin_client)
    assert "Shelf 9.0.0 is available. You run 1.7.0." in page.split('data-testid="updates-notice"')[1]
    assert _form(page, UPDATES) == {}  # the box is still not ticked


def test_the_switch_saves_what_the_form_sends(admin_client, running):
    running()
    assert _sent(admin_client, UPDATES, updates="1") == f"{PAGE}#updates"
    page = _get(admin_client)
    assert _form(page, UPDATES) == {"updates": "1"}
    assert "updates-check-now" in page
    _sent(admin_client, UPDATES, **_form(page, UPDATES))
    assert _rows() == {"update_check": "1"}
    _sent(admin_client, UPDATES)  # the box unticked: a browser sends nothing for it
    assert _rows() == {} and _form(_get(admin_client), UPDATES) == {}


@pytest.mark.parametrize("value", ["0", "on", "true", "11"])
def test_only_the_boxs_own_value_turns_it_on(admin_client, value):
    _sent(admin_client, UPDATES, updates=value)
    assert _rows() == {}


@pytest.mark.parametrize("rows, number, text", [
    ({}, "1.7.0", "Shelf has not asked yet. The first check runs within a few minutes."),
    ({"tried": "1700000000"}, "1.7.0", TRIED),
    ({"tried": "1700000000", "result": "unreachable"}, "1.7.0", f"{TRIED} GitHub could not be reached."),
    ({"tried": "1700000000", "result": "unusable"}, "1.7.0",
     f"{TRIED} GitHub gave no answer that Shelf can use."),
    ({"tried": "1700000000", "result": "ok", "answer": _answer("1.7.0")}, "1.7.0",
     f"{TRIED} There is no newer version."),
    ({"tried": "1700000000", "result": "ok", "answer": _answer("1.8.0")}, "1.7.0", TRIED),
    ({"tried": "1700000000", "result": "ok", "answer": _answer("1.8.0")}, None,
     f"{TRIED} The newest version is 1.8.0."),
], ids=["never", "open", "unreachable", "unusable", "nothing newer", "newer", "unknown version"])
@pytest.mark.parametrize("on", [True, False])
def test_the_state(admin_client, running, rows, number, text, on):
    running(number=number)
    _store(on=on, **rows)
    page = _get(admin_client)
    # While off there is nothing to say until Shelf has asked once.
    assert _part(page, "updates-state") == (text if on or rows else None)
    assert "updates-check-now" in page
    assert ("updates-once" in page) == (not on)
    assert ("updates-notice" in page) == (number is not None and "1.8.0" in str(rows))


@pytest.mark.parametrize("on", [True, False])
def test_pressing_twice_says_to_wait(admin_client, on, update_check_calls):
    _store(on=on)
    assert _sent(admin_client, CHECK) == f"{PAGE}#updates"
    refused = _sent(admin_client, CHECK)
    assert refused == f"{PAGE}?wait=1#updates"
    assert len(update_check_calls) == 1
    assert _part(_get(admin_client, refused), "updates-wait") == (
        "Shelf asked GitHub less than a minute ago. Wait a minute, then try again.")
    assert "updates-wait" not in _get(admin_client)


@pytest.mark.parametrize("on, wait", [
    (False, ""), (False, "2"), (True, ""), (True, "2"), (True, "<script>alert(2)</script>"),
])
def test_other_words_in_the_address_show_nothing(admin_client, on, wait):
    _store(on=on)
    page = _get(admin_client, f"{PAGE}?wait={wait}")
    assert "updates-wait" not in page and "alert(2)" not in page


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("result", ["ok", "unreachable", "unusable"])
def test_a_newer_version(admin_client, running, result, on):
    """It stays while a later attempt fails."""
    running()
    _store(on=on, tried=str(time.time()), result=result, answer=_answer("1.10.0", NOTES))
    page = _get(admin_client)
    notice = page.split('data-testid="updates-notice"')[1].split("</section>")[0]
    assert "Shelf 1.10.0 is available. You run 1.7.0." in notice
    links = re.findall(r'<a href="([^"]+)" target="_blank" rel="noopener"[^>]*>([^<]+)</a>', notice)
    assert links == [
        ("https://github.com/dgahagan/shelf/releases/tag/v1.10.0", "Version 1.10.0 on GitHub"),
        ("https://github.com/dgahagan/shelf/blob/main/docs/upgrading-and-backups.md", "How to update"),
        ("https://github.com/dgahagan/shelf/blob/main/CHANGELOG.md", "All changes on GitHub"),
    ]
    assert "<script>alert(1)" not in page
    notes = notice.split('<div lang="en"')[1].split("</div>")[0]
    assert "One &lt;script&gt;alert(1)&lt;/script&gt;" in notes
    assert re.findall(r"<(/?ul|li|p|h2)\b", notes) == [
        "p", "h2", "ul", "li", "li", "li", "/ul", "p", "ul", "li", "/ul"]


def _full(reaches="1.7.0", at=1600000000.0):
    return json.dumps({"version": "1.10.0", "notes": "- Newest", "reaches": reaches, "at": at, "earlier": [
        {"version": "1.9.0", "notes": NOTES}, {"version": "1.8.0", "notes": ""}]})


def test_the_notes_of_every_version_since_the_running_one(admin_client, running):
    running()
    _store(tried="1700000000", result="ok", answer=_full())
    page = _get(admin_client)
    assert re.findall(r'data-testid="newer-([\d.]+)"( open)?>', page) == [
        ("1.10.0", " open"), ("1.9.0", ""), ("1.8.0", "")]
    middle, last = page.split('data-testid="newer-1.9.0">')[1].split("</section>")[0].split('data-testid="newer-1.8.0">')
    assert "<script>alert(1)" not in page
    assert "One &lt;script&gt;alert(1)&lt;/script&gt;" in middle.split('<div lang="en"')[1]
    assert 'href="https://github.com/dgahagan/shelf/releases/tag/v1.9.0"' in middle
    assert "This version has no notes." in last
    assert "updates-gap" not in page and "updates-found" not in page


def test_a_gap_in_the_notes_is_named(admin_client, running):
    running()
    _store(tried="1700000000", result="ok", answer=_full(reaches="1.8.0"))
    page = _get(admin_client)
    assert _part(page, "updates-gap") == (
        "There may be more versions between 1.7.0 and 1.8.0. Shelf does not have their notes. All changes on GitHub")
    assert 'href="https://github.com/dgahagan/shelf/blob/main/CHANGELOG.md"' in page


@pytest.mark.parametrize("answer, line", [
    (_full(), "Shelf found it at the check of 2020-09-13 12:26 UTC."),
    (_answer("1.10.0"), "Shelf found it at an earlier check."),
])
@pytest.mark.parametrize("result", ["unreachable", "unusable"])
def test_a_check_that_failed_does_not_date_the_older_notice(admin_client, running, answer, line, result):
    running()
    _store(tried="1700000000", result=result, answer=answer)
    assert _part(_get(admin_client), "updates-found") == line


@pytest.mark.parametrize("on", [True, False])
def test_the_page_says_that_saving_as_off_forgets_the_version(admin_client, running, on):
    running()
    _store(on=on, tried="1700000000", result="ok", answer=_full())
    page = _get(admin_client)
    assert _part(page, "updates-forget") == (
        "If you save with the box not ticked, Shelf forgets the newer version it found.")
    assert 'aria-describedby="updates-forget"' in re.search(r'<button [^>]*data-testid="updates-save"[^>]*>', page)[0]
    _sent(admin_client, UPDATES)
    page = _get(admin_client)
    assert "updates-forget" not in page and "updates-notice" not in page


def test_a_second_press_before_the_answer(admin_client, running):
    running()
    _store(on=False, tried=str(time.time()))
    page = _get(admin_client, _sent(admin_client, CHECK))
    assert _part(page, "updates-state").endswith("UTC. GitHub has not answered yet.")
    assert _part(page, "updates-wait") == (
        "Shelf is already asking GitHub. Reload this page in a few seconds to see the answer.")
    # The reload after the answer came does not ask to wait.
    _store(on=False, tried=str(time.time()), result="ok")
    assert "updates-wait" not in _get(admin_client, f"{PAGE}?wait=open#updates")


def test_save_after_a_check_does_not_say_that_github_is_silent(admin_client, running):
    running()
    _store(on=False, tried=str(time.time()), result="ok")
    _sent(admin_client, UPDATES)
    assert "GitHub has not answered yet" not in _get(admin_client)
    assert "already asking" not in _get(admin_client, _sent(admin_client, CHECK))


# --- The bell's "Shelf was updated to" ---

SEEN = f"{PAGE}/seen"


def _posts_seen(page):
    return f'hx-post="{SEEN}" hx-trigger="load"' in page


def test_the_open_page_takes_the_update_off_the_bell(admin_client, running):
    running(previous="1.5.0")
    page = _get(admin_client)
    assert _posts_seen(page) and '<section id="releases"' in page
    assert _rows() == {}  # the GET wrote nothing
    answer = admin_client.post(SEEN)
    assert (answer.status_code, answer.headers["HX-Trigger"]) == (204, "bell-quiet")
    assert _rows() == {"update_notes_seen": "1.7.0"}
    assert not _posts_seen(_get(admin_client))


def test_the_dot_stays_while_something_else_is_new(admin_client, running):
    running(previous="1.5.0")
    _store(tried="5", result="ok", answer=json.dumps({"version": "1.9.0", "notes": ""}))
    answer = admin_client.post(SEEN)
    assert answer.status_code == 204 and "HX-Trigger" not in answer.headers


@pytest.mark.parametrize("number, previous", [("1.7.0", None), ("1.7.0", "1.8.0"), (None, None)])
def test_without_an_update_the_page_sends_nothing(admin_client, running, number, previous):
    running(number=number, previous=previous)
    assert not _posts_seen(_get(admin_client))
    assert admin_client.post(SEEN).status_code == 204
    assert _rows() == {}


@pytest.mark.parametrize("fixture", ["owner_only_client", "editor_client", "viewer_client"])
def test_nobody_else_may_send_it(request, running, fixture):
    client = request.getfixturevalue(fixture)
    running(previous="1.5.0")
    assert _sent(client, SEEN) == "/browse"
    assert _rows() == {}


def test_while_reading_as_someone_the_notice_stays(admin_client, admin_user, running):
    running(previous="1.5.0")
    reader = _create_reader("Mia", guardians=(admin_user["id"],))
    admin_client.cookies.set("shelf_reading_as", str(reader))
    assert not _posts_seen(_get(admin_client))
    assert admin_client.post(SEEN).status_code == 403
    assert _rows() == {}


def test_the_notice_is_sent_under_the_base_path(admin_client, with_base_path, running):
    running(previous="1.5.0")
    assert f'hx-post="{with_base_path}{SEEN}"' in _get(admin_client)


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("value", BROKEN_ANSWERS)
def test_a_broken_stored_answer_leaves_the_page_whole(admin_client, value, on):
    _store(on=on, tried="1700000000", result="ok", answer=value)
    page = _get(admin_client)
    assert _part(page, "updates-state") == TRIED
    assert "updates-notice" not in page
    assert page.count('data-testid="release-') == 5


def test_dismissing_saves_for_the_signed_in_person(admin_client, admin_user, running):
    running()
    _store(answer=_answer("1.8.0"))
    assert _sent(admin_client, DISMISS, version="1.8.0") == "/"
    assert _rows()["update_check_dismissed"] == "1.8.0"
    assert "updates-notice" in _get(admin_client)


@pytest.mark.parametrize("data", [{}, {"version": ""}, {"version": "1.9.0"}, {"version": "<b>"}])
def test_dismissing_anything_else_changes_nothing(admin_client, data):
    _store(answer=_answer("1.8.0"))
    before = _rows()
    assert _sent(admin_client, DISMISS, **data) == "/"
    assert _rows() == before


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("fixture", ["owner_only_client", "editor_client", "viewer_client"])
def test_nobody_else_may_use_the_check(request, fixture, on, update_check_calls):
    client = request.getfixturevalue(fixture)
    _store(on=on, answer=_answer("999.0.0"))
    before = _rows()
    sent = [_sent(client, path, **data)
            for path, data in ((UPDATES, {}), (CHECK, {}), (DISMISS, {"version": "999.0.0"}))]
    assert update_check_calls == []
    assert _rows() == before and sent == ["/browse"] * 3


def test_the_check_under_a_base_path(admin_client, with_base_path, running):
    from app.base_path import BasePathHeadersMiddleware

    running()
    _store(answer=_answer("1.8.0"))
    page = _get(admin_client)
    assert _escapes(page) == []
    assert _form(page, f"{with_base_path}{UPDATES}") == {"updates": "1"}
    prefixed = TestClient(
        BasePathHeadersMiddleware(admin_client.app, base_path=with_base_path),
        base_url="https://testserver", cookies=admin_client.cookies, headers=admin_client.headers,
    )
    assert _sent(prefixed, DISMISS, version="1.8.0") == f"{with_base_path}/"
    assert _sent(prefixed, CHECK) == f"{with_base_path}{PAGE}#updates"
    assert _sent(prefixed, CHECK) == f"{with_base_path}{PAGE}?wait=1#updates"
    assert _sent(prefixed, UPDATES) == f"{with_base_path}{PAGE}#updates"
