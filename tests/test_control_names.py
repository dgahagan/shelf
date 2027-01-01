"""Names a screen reader needs, in the HTML the server sends.

The browser half (roles, states, focus, speech) is tests/e2e/test_announce_browse.py.
"""
import re
from html.parser import HTMLParser

import pytest

from app import browse_columns, browse_filters
from tests.conftest import _insert_item


class _Controls(HTMLParser):
    """Every select and input, with whether it stands in a <label> or has one."""

    def __init__(self, html):
        super().__init__()
        self.found, self.label_for, self._labels = [], set(), 0
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "label":
            self._labels += 1
            self.label_for.add(attrs.get("for"))
        elif tag in ("select", "input") and attrs.get("type") != "hidden":
            self.found.append((attrs, self._labels > 0))

    def handle_endtag(self, tag):
        if tag == "label":
            self._labels -= 1

    def nameless(self):
        return [a for a, inside in self.found
                if not (inside or a.get("aria-label") or a.get("id") in self.label_for)]


#: One value for each filter, so that every control is on the page.
_ALL = {"q": "x", "media_type_filter": "book", "source_filter": "test", "romm_platform": "1",
        "location_filter": "none", "include_sublocations": "1", "sort": "title_asc", "reading_status": "read",
        "rating": "3", "owned": "1", "lent_out": "1", "borrowed": "1", "tag": "x", "author_filter": "1", "language": "en",
        "players": "2", "play_time": "short", "pieces": "none", "disc_format": "dvd", "digitization": "todo"}


@pytest.mark.parametrize("path", ["/browse", "/api/search"])
def test_every_browse_filter_has_a_name(admin_client, db, path):
    _insert_item(db, title="Named Filter Book", isbn="9781710008203", source="test")
    db.commit()
    assert set(_ALL) | {browse_filters.MULTI_TYPE_FILTER, "view"} == set(browse_filters.FILTER_NAMES), (
        "A new filter: give it a value in _ALL")
    page = _Controls(admin_client.get(path, params=_ALL).text)
    assert page.nameless() == []
    names = {a.get("name"): a.get("aria-label") for a, _ in page.found if not str(a.get("id")).startswith("nojs")}
    assert names["owned"] == "Owned" and names["media_type_filter"] == "Type"
    assert names["location_filter"] == "Location" and names["players"] == "Players"
    if path == "/browse":
        assert names["q"] == "Search" and names["sort"] == "Sort" and names["lent_out"] == "Lent Out"


def test_a_filter_or_column_cannot_be_declared_without_a_name():
    with pytest.raises(ValueError, match="needs a prefix or a label"):
        browse_filters.BrowseFilter("nameless")
    with pytest.raises(ValueError, match="needs a label or a spoken name"):
        browse_columns.BrowseColumn("nameless", "")


def _tag(html, name):
    return re.search(rf'<(?:input|button)[^>]*\b(?:name|data-testid)="{name}"[^>]*>', html, re.S).group(0)


def _setup(client, **form):
    return client.post("/setup", data={"username": "ann", "password": "long-enough", "password_confirm": "long-enough",
                                       "profile": "standard", **form})


@pytest.mark.parametrize("form, bad", [
    ({"password": "short"}, "password"),
    ({"password_confirm": "something-else"}, "password_confirm"),
    ({"username": "a"}, "username"),
    ({"library_name": "x" * 101}, "library_name")])
def test_a_refused_setup_names_its_reason_and_its_field(client, form, bad):
    resp = _setup(client, **form)
    assert 'role="alert" id="form-error"' in resp.text and "<main" in resp.text
    # The focus lands in the first field.
    first = _tag(resp.text, "username")
    assert "autofocus" in first and 'aria-describedby="form-error"' in first
    for name in ("username", "password", "password_confirm", "library_name"):
        assert ('aria-invalid="true"' in _tag(resp.text, name)) == (name == bad), name
    assert 'aria-describedby="form-error"' in _tag(resp.text, bad)


def test_a_fresh_form_has_no_error(client):
    html = client.get("/setup").text
    assert "form-error" not in html and "aria-invalid" not in html


def test_a_sign_in_that_must_wait_is_described_and_not_invalid(client, admin_user, monkeypatch):
    from app.routers import auth_routes
    monkeypatch.setattr(auth_routes, "rate_limited", lambda request: 9)
    html = client.post("/login", data={"username": "a", "password": "b"}).text
    assert 'aria-describedby="form-error"' in _tag(html, "username")
    assert "aria-invalid" not in html
