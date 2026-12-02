"""Adjust print geometry without changing the copy selection or writing data."""

from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from tests.test_labels_page import _assign, _bare_copies, _href, _labels


class LayoutForm(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.attrs = None
        self.fields = {}
        self.options = []
        self.active = False
        self.select = None
        self.feed(text)
        assert self.attrs is not None, "sheet must expose its native layout form"

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form" and attrs.get("id") == "labels-sheet-layout":
            self.active = True
            self.attrs = attrs
        if not self.active:
            return
        if tag == "input" and "name" in attrs:
            assert attrs["name"] not in self.fields
            self.fields[attrs["name"]] = attrs.get("value", "")
        if tag == "select":
            self.select = attrs["name"]
        if tag == "option" and self.select:
            self.options.append(attrs)
            if "selected" in attrs:
                self.fields[self.select] = attrs["value"]

    def handle_endtag(self, tag):
        if tag == "form":
            self.active = False
        if tag == "select":
            self.select = None


@pytest.mark.parametrize("query,selector", [
    ({}, {"scope": "all"}),
    ({"item_id": "999", "scope": "all", "from": "SHF-000001"}, {"item_id": "999"}),
    ({"from": "SHF-000003", "to": "SHF-000008", "scope": "all"},
     {"from": "SHF-000003", "to": "SHF-000008"}),
    ({"scope": "location", "location_id": "999"}, {"scope": "location", "location_id": "999"}),
])
def test_form_carries_only_the_normalized_selector(editor_client, query, selector):
    response = editor_client.get("/labels/sheet", params=query)
    assert response.status_code == 200
    form = LayoutForm(response.text)
    assert form.attrs["method"].lower() == "get"
    assert form.attrs["action"] == "/labels/sheet"
    assert not any(name.startswith("hx-") for name in form.attrs)
    assert form.fields == {**selector, "preset": "avery5160", "start": "1"}


def test_assignment_range_survives_layout_round_trip_without_javascript(editor_client, db):
    _bare_copies(db, 3)
    assigned = _assign(editor_client)
    _bare_copies(db, 2, title="Not in this assignment")
    _assign(editor_client)
    url = _href(assigned.text, "labels-assigned-sheet")
    first = editor_client.get(url)
    before = list(db.execute("SELECT * FROM item_copies ORDER BY id"))
    form = LayoutForm(first.text)
    assert form.fields["from"] == "SHF-000001" and form.fields["to"] == "SHF-000003"
    fields = {**form.fields, "preset": "averyl7160", "start": "5"}
    changed = editor_client.get(form.attrs["action"], params=fields)
    assert _labels(changed.text) == _labels(first.text) == [f"SHF-{n:06d}" for n in range(1, 4)]
    assert "size: A4" in changed.text
    assert changed.text.count("data-label-blank") == 4
    assert LayoutForm(changed.text).fields == fields
    assert [tuple(r) for r in db.execute("SELECT * FROM item_copies ORDER BY id")] == [tuple(r) for r in before]


def test_continuation_offset_and_first_chunk_start_rule_survive(editor_client, db):
    _bare_copies(db, 301)
    first = editor_client.get(_href(_assign(editor_client).text, "labels-assigned-sheet") + "&start=3")
    url = _href(first.text, "labels-sheet-next")
    assert parse_qs(urlsplit(url).query)["offset"] == ["300"]
    second = editor_client.get(url)
    form = LayoutForm(second.text)
    assert form.fields["offset"] == "300"
    fields = {**form.fields, "preset": "averyl7160", "start": "7"}
    changed = editor_client.get(form.attrs["action"] + "?" + urlencode(fields))
    assert _labels(changed.text) == ["SHF-000301"]
    assert "data-label-blank" not in changed.text
    assert LayoutForm(changed.text).fields == fields
    back = editor_client.get(_href(changed.text, "labels-sheet-prev"))
    assert len(_labels(back.text)) == 300
    assert back.text.count("data-label-blank") == 6


def test_form_escapes_range_and_uses_prefixed_action(editor_client, with_base_path):
    value = 'SHF-000001"><script>bad()</script>'
    response = editor_client.get("/labels/sheet", params={"from": value, "to": "SHF-000003"})
    assert response.status_code == 200
    form = LayoutForm(response.text)
    assert form.attrs["action"] == with_base_path + "/labels/sheet"
    assert form.fields["from"] == value
    assert "<script>bad()</script>" not in response.text


@pytest.mark.parametrize("preset,start,normalized", [("bogus", "99", "30"), ("averyl7160", "99", "21")])
def test_form_exposes_server_normalized_stock_and_start(editor_client, preset, start, normalized):
    form = LayoutForm(editor_client.get("/labels/sheet", params={"preset": preset, "start": start}).text)
    assert form.fields["preset"] == ("avery5160" if preset == "bogus" else preset)
    assert form.fields["start"] == normalized
    assert {o["value"]: o["data-per-sheet"] for o in form.options} == {"avery5160": "30", "averyl7160": "21"}


def test_other_library_cannot_enter_layout_selection(two_households):
    from tests.conftest import H1_MARKERS

    response = two_households["client"].get("/labels/sheet", params={"item_id": two_households["h1"]["item"]})
    assert response.status_code == 200
    assert _labels(response.text) == []
    assert not any(marker in response.text for marker in H1_MARKERS)
    assert LayoutForm(response.text).fields["item_id"] == str(two_households["h1"]["item"])
