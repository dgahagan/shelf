"""`/settings/version`, and the line in the Settings heading that leads to it."""

import re

import pytest

from app import version
from app.database import get_db, set_setting
from app.version import Build, Release
from tests.test_base_path_render import _escapes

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
