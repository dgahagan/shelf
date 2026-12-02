"""A continuation explains start without dropping its successful form value."""

from html.parser import HTMLParser

import pytest

from tests.test_label_sheet_layout import LayoutForm
from tests.test_labels_page import _assign, _bare_copies, _href, _labels

HINT = "Start at label only affects the first sheet of the run. This continuation starts on a fresh sheet."


class SheetParts(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = {}
        self.hint_text = ""
        self.in_hint = False
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("id"):
            assert attrs["id"] not in self.tags
            self.tags[attrs["id"]] = attrs
        if attrs.get("id") == "labels-sheet-start-hint":
            self.in_hint = True

    def handle_data(self, text):
        if self.in_hint:
            self.hint_text += text

    def handle_endtag(self, tag):
        if tag == "p":
            self.in_hint = False


@pytest.mark.parametrize("offset", [0, 300, 600])
@pytest.mark.parametrize("preset", ["avery5160", "averyl7160"])
@pytest.mark.parametrize("selector", [
    {"scope": "all"},
    {"item_id": "999999999"},
    {"scope": "location", "location_id": "999999999"},
    {"from": "SHF-000001", "to": "SHF-000301"},
])
def test_hint_is_continuation_only_and_start_stays_submitted(editor_client, offset, preset, selector):
    response = editor_client.get("/labels/sheet", params={
        **selector, "offset": offset, "preset": preset, "start": "7",
    })
    assert response.status_code == 200
    parts = SheetParts(response.text)
    start = parts.tags["labels-sheet-start"]
    assert start["name"] == "start" and start["value"] == "7"
    assert "disabled" not in start and "readonly" not in start
    expected = {**selector, "preset": preset, "start": "7"}
    if offset:
        expected["offset"] = str(offset)
        assert start["aria-describedby"] == "labels-sheet-start-hint"
        assert parts.hint_text.strip() == HINT
        assert parts.tags["labels-sheet-start-hint"]["data-testid"] == "labels-sheet-start-hint"
    else:
        assert "aria-describedby" not in start
        assert "labels-sheet-start-hint" not in parts.tags
        assert HINT not in response.text
    assert LayoutForm(response.text).fields == expected


def test_continuation_hint_preserves_selection_and_previous_first_sheet(editor_client, db):
    _bare_copies(db, 301)
    first = editor_client.get(_href(_assign(editor_client).text, "labels-assigned-sheet") + "&start=3")
    before_items = [tuple(r) for r in db.execute("SELECT * FROM items ORDER BY id")]
    before_copies = [tuple(r) for r in db.execute("SELECT * FROM item_copies ORDER BY id")]
    assert HINT not in first.text and first.text.count("data-label-blank") == 2
    second = editor_client.get(_href(first.text, "labels-sheet-next"))
    assert SheetParts(second.text).hint_text.strip() == HINT
    form = LayoutForm(second.text)
    changed = editor_client.get(form.attrs["action"], params={
        **form.fields, "preset": "averyl7160", "start": "7",
    })
    assert SheetParts(changed.text).hint_text.strip() == HINT
    assert LayoutForm(changed.text).fields == {**form.fields, "preset": "averyl7160", "start": "7"}
    assert _labels(changed.text) == ["SHF-000301"]
    assert "data-label-blank" not in changed.text
    back = editor_client.get(_href(changed.text, "labels-sheet-prev"))
    assert HINT not in back.text
    assert _labels(back.text) == [f"SHF-{n:06d}" for n in range(1, 301)]
    assert back.text.count("data-label-blank") == 6
    assert [tuple(r) for r in db.execute("SELECT * FROM items ORDER BY id")] == before_items
    assert [tuple(r) for r in db.execute("SELECT * FROM item_copies ORDER BY id")] == before_copies


def test_hint_and_layout_keep_the_installation_prefix(editor_client, with_base_path):
    response = editor_client.get("/labels/sheet", params={"item_id": "999999999", "offset": "300", "start": "7"})
    assert response.status_code == 200
    assert LayoutForm(response.text).attrs["action"] == with_base_path + "/labels/sheet"
    assert SheetParts(response.text).hint_text.strip() == HINT


def test_hint_does_not_bypass_viewer_gate(viewer_client):
    response = viewer_client.get("/labels/sheet?offset=300&start=7", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/browse"
    assert 'id="labels-sheet-layout"' not in response.text
    assert HINT not in response.text
    response = viewer_client.get("/labels/sheet?offset=300&start=7", headers={"HX-Request": "true"})
    assert response.status_code == 403
    assert response.headers["HX-Redirect"] == "/login"
    assert 'id="labels-sheet-layout"' not in response.text
    assert HINT not in response.text


def test_hint_does_not_bypass_collector_gate(editor_client):
    from tests.test_features_gate import off

    off("collector")
    response = editor_client.get("/labels/sheet?offset=300&start=7")
    assert response.status_code == 200
    assert 'data-testid="feature-disabled"' in response.text
    assert HINT not in response.text
