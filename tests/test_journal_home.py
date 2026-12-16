"""The reading journal on Home (reading life, part 3b, T9; plan R9):
each In-progress card's progress line, its Update button, the strip's one
dialog, and `POST /api/journal/entries` with `view=home`.

Reads are seeded straight into `user_reads` and reading state into
`user_item_state`; entries go through `journal.create` under the reader's
scope. One `TestClient` (G173): every user is created first, and each test
switches identity with `signed_in`.
"""

import json
import re
from html.parser import HTMLParser

import pytest

from app import household
from app.database import get_db
from app.services import journal
from tests.conftest import _create_user, _insert_item, _write_state, signed_in
from tests.test_features_gate import _set, off


@pytest.fixture
def people(client):
    return {
        "reader": _create_user("reader", "password123", "Reader", "viewer"),
        "other": _create_user("other", "password123", "Other", "viewer"),
    }


@pytest.fixture
def books(people, db):
    """Four items the reader is reading, one per progress state, plus one
    only the other member reads."""
    ids = {
        "none": _insert_item(db, title="Unstarted Pages", isbn="9780000000111", owned=1,
                             page_count=200),
        "page": _insert_item(db, title="Paged Volume", isbn="9780000000222", owned=1,
                             page_count=340),
        "minute": _insert_item(db, title="Long Listen", isbn="9780000000333", owned=1,
                               media_type="audiobook", duration_mins=600),
        "percent": _insert_item(db, title="Measureless", isbn="9780000000444", owned=1),
        "theirs": _insert_item(db, title="Their Book", isbn="9780000000555", owned=1,
                               page_count=100),
    }
    for key in ("none", "page", "minute", "percent"):
        _write_state(db, people["reader"]["id"], ids[key], {"reading_status": "reading"})
    _write_state(db, people["other"]["id"], ids["theirs"], {"reading_status": "reading"})
    db.commit()  # G48
    return ids


def _read(user, item_id, outcome=None, started="2026-11-01", ended=None):
    with get_db() as db:
        return db.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
            "VALUES (?, ?, ?, ?, ?) RETURNING id",
            (user["id"], item_id, started, ended, outcome)).fetchone()[0]


def _entry(user, read_id, entered_on, *, progress=None, unit=None, body=None):
    fields = {"entered_on": entered_on, "progress": progress, "progress_unit": unit,
              "kind": "note", "body": body, "quote_ref": None}
    with household.household_scope(1), household.user_scope(user["id"]), get_db() as db:
        return journal.create(db, user["id"], read_id, fields)


def _entries():
    with get_db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT read_id, progress, progress_unit, body FROM reading_entries ORDER BY id")]


def _line(html, item_id):
    """The text of one card's progress line."""
    m = re.search(r'<p id="home-progress-%d"[^>]*>(.*?)</p>' % item_id, html, re.S)
    assert m, f"no progress line for item {item_id}"
    return m.group(1).strip()


def _post(client, item_id, **fields):
    data = {"item_id": str(item_id), "view": "home", "kind": "note",
            "progress": "", "progress_unit": "", "body": ""}
    data.update(fields)
    return client.post("/api/journal/entries", data=data)


def test_each_card_shows_the_latest_progress_of_its_open_read(client, people, books):
    reader = people["reader"]
    page_read = _read(reader, books["page"])
    _entry(reader, page_read, "2026-11-02", progress=300, unit="page")
    _entry(reader, page_read, "2026-11-10", progress=120, unit="page")   # latest by date
    _entry(reader, page_read, "2026-11-12", body="a thought, no progress")  # ignored
    # A newer entry on a closed read of the same item never counts.
    closed = _read(reader, books["page"], outcome="finished", started="2025-01-01",
                   ended="2025-02-01")
    _entry(reader, closed, "2026-11-20", progress=339, unit="page")
    _entry(reader, _read(reader, books["minute"]), "2026-11-05", progress=312, unit="minute")
    _entry(reader, _read(reader, books["percent"]), "2026-11-05", progress=42, unit="percent")
    _read(reader, books["none"])

    html = signed_in(client, reader).get("/").text
    assert _line(html, books["none"]) == "No progress yet"
    assert _line(html, books["page"]) == "p. 120 of 340 · 35%"
    assert _line(html, books["minute"]) == "312 min of 600 · 52%"
    assert _line(html, books["percent"]) == "42%"
    assert html.count('data-testid="home-progress-update"') == 4
    assert 'data-testid="journal-update-dialog"' in html
    assert 'x-data="journalUpdate"' in html


def test_a_home_save_lands_on_the_open_read_and_answers_the_line_out_of_band(
        client, people, books):
    reader = people["reader"]
    closed = _read(reader, books["page"], outcome="finished", started="2025-01-01",
                   ended="2025-02-01")
    open_read = _read(reader, books["page"])
    resp = _post(signed_in(client, reader), books["page"], progress="150",
                 progress_unit="page", body="Halfway, nearly")

    assert resp.status_code == 200
    assert _entries() == [(open_read, 150, "page", "Halfway, nearly")]
    assert closed != open_read
    # The body is the out-of-band line alone: the error slot swaps to empty.
    body = resp.text.strip()
    assert body.startswith(f'<p id="home-progress-{books["page"]}"')
    assert 'hx-swap-oob="outerHTML"' in body
    assert _line(body, books["page"]) == "p. 150 of 340 · 44%"
    trigger = json.loads(resp.headers["HX-Trigger"])
    # The event names the saved item, so a late save closes only its own
    # dialog, never one reopened for another card (codex-D4).
    assert trigger["journal-saved"] == {"itemId": str(books["page"])}
    assert trigger["showToast"]["message"] == "Entry saved"


def test_a_note_alone_saves_and_keeps_the_last_progress(client, people, books):
    reader = people["reader"]
    read = _read(reader, books["percent"])
    _entry(reader, read, "2026-11-01", progress=10, unit="percent")
    resp = _post(signed_in(client, reader), books["percent"], body="Only words")
    assert resp.status_code == 200
    assert _line(resp.text, books["percent"]) == "10%"
    assert "journal-saved" in resp.headers["HX-Trigger"]
    assert _entries()[-1] == (read, None, None, "Only words")


def test_a_refused_home_update_answers_200_into_the_error_slot(client, people, books):
    reader = people["reader"]
    _read(reader, books["page"])
    resp = _post(signed_in(client, reader), books["page"], body="x" * 5001)

    # G145: a 4xx body never swaps, so the refusal must be a 200 with the sentence.
    assert resp.status_code == 200
    assert "hx-swap-oob" not in resp.text
    assert "home-progress" not in resp.text
    assert "HX-Trigger" not in resp.headers
    assert "5000" in resp.text
    assert _entries() == []


def test_a_home_update_with_no_read_is_refused_into_the_slot(client, people, books):
    resp = _post(signed_in(client, people["reader"]), books["none"],
                 progress="5", progress_unit="page")
    assert resp.status_code == 200
    assert "Start it first" in resp.text
    assert "hx-swap-oob" not in resp.text
    assert _entries() == []


def test_another_members_item_and_progress_never_show(client, people, books):
    reader, other = people["reader"], people["other"]
    # Both read "Paged Volume"; only the other member has journalled it.
    _write_state_for(other, books["page"])
    _read(reader, books["page"])
    _entry(other, _read(other, books["page"]), "2026-11-05", progress=77, unit="page")
    _entry(other, _read(other, books["theirs"]), "2026-11-05", progress=9, unit="page")

    html = signed_in(client, reader).get("/").text
    assert _line(html, books["page"]) == "No progress yet"
    assert "p. 77" not in html
    assert f'id="home-progress-{books["theirs"]}"' not in html
    # The control: the other member sees their own.
    html = signed_in(client, other).get("/").text
    assert _line(html, books["page"]) == "p. 77 of 340 · 23%"
    assert _line(html, books["theirs"]) == "p. 9 of 100 · 9%"


def _write_state_for(user, item_id):
    with get_db() as db:
        _write_state(db, user["id"], item_id, {"reading_status": "reading"})


def test_turning_the_journal_off_and_on_across_every_surface(client, people, books):
    reader = people["reader"]
    read = _read(reader, books["page"])
    _entry(reader, read, "2026-11-05", progress=60, unit="page")
    signed_in(client, reader)

    off("journal")
    home = client.get("/").text
    assert 'data-testid="home-in-progress"' in home   # the strip itself stays
    for absent in ('home-progress-', 'data-testid="home-progress-update"',
                   'data-testid="journal-update-dialog"', "journalUpdate",
                   'href="/journal"'):
        assert absent not in home, absent
    assert 'data-testid="journal-section"' not in client.get(f"/item/{books['page']}").text
    assert _post(client, books["page"], progress="70", progress_unit="page").status_code != 200
    assert _entries() == [(read, 60, "page", None)]

    _set("journal", True)
    home = client.get("/").text
    assert _line(home, books["page"]) == "p. 60 of 340 · 18%"
    assert 'data-testid="journal-update-dialog"' in home
    assert 'href="/journal"' in home
    assert 'data-testid="journal-section"' in client.get(f"/item/{books['page']}").text
    assert _post(client, books["page"], progress="70", progress_unit="page").status_code == 200


class _ButtonInLink(HTMLParser):
    """Records each `<button>` opened while an `<a>` is open."""

    def __init__(self):
        super().__init__()
        self.depth = 0
        self.buttons = 0
        self.nested = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.depth += 1
        elif tag == "button":
            self.buttons += 1
            if self.depth:
                self.nested.append(dict(attrs).get("data-testid"))

    def handle_endtag(self, tag):
        if tag == "a" and self.depth:
            self.depth -= 1


def test_the_update_button_sits_after_the_card_link_never_inside_it(client, people, books):
    _read(people["reader"], books["page"])
    html = signed_in(client, people["reader"]).get("/").text
    strip = html.split('data-testid="home-in-progress"')[1].split("</section>")[0]
    parser = _ButtonInLink()
    parser.feed(strip)
    assert strip.count('data-testid="home-progress-update"') == 4   # not vacuous (G31)
    assert parser.buttons >= 4
    assert parser.nested == [], f"buttons inside a card's <a>: {parser.nested}"


def test_the_dialog_form_is_wired_to_its_own_error_slot(client, people, books):
    html = signed_in(client, people["reader"]).get("/").text
    form = re.search(r"<form\b[^>]*data-testid=\"journal-update-form\"[^>]*>", html, re.S).group(0)
    assert 'hx-post="/api/journal/entries"' in form
    assert 'hx-target="#journal-update-error"' in form
    assert 'hx-swap="innerHTML"' in form
    assert '<input type="hidden" name="view" value="home">' in html
    assert 'id="journal-update-error"' in html
    # G90: a unit the item lacks is disabled, not only hidden.
    assert '<option value="page" :disabled="noPage">' in html
    assert '<option value="minute" :disabled="noMinute">' in html
    # G116: a real submit button.
    assert 'type="submit" data-testid="journal-update-save"' in html
    # Each button names the units its item offers.
    assert (f'data-item-id="{books["minute"]}" data-units="minute,percent"') in html
    assert (f'data-item-id="{books["page"]}" data-units="page,percent"') in html


def test_the_dialog_places_focus_after_a_refusal(client, people, books):
    """The strip hears htmx's second, kebab-case event on window, which is the
    one that runs after Save is enabled again, and the form names both places
    focus can go."""
    html = signed_in(client, people["reader"]).get("/").text
    section = re.search(r"<section\b[^>]*x-data=\"journalUpdate\"[^>]*>", html).group(0)
    assert '@htmx:after-request.window="refused($event)"' in section
    # These two tie a reply to the dialog opening that sent it.
    assert '@htmx:before-request="sending($event)"' in section
    assert '@htmx:before-swap="replied($event)"' in section
    form = re.search(r"<form\b[^>]*data-testid=\"journal-update-form\".*?</form>", html, re.S).group(0)
    progress = re.search(r"<input\b[^>]*data-testid=\"journal-update-progress\"[^>]*>", form).group(0)
    save = re.search(r"<button\b[^>]*data-testid=\"journal-update-save\"[^>]*>", form).group(0)
    assert 'x-ref="progress"' in progress
    assert 'x-ref="save"' in save


def test_a_page_past_the_items_size_shows_without_of_n(client, people, books):
    reader = people["reader"]
    read = _read(reader, books["page"])
    _entry(reader, read, "2026-11-10", progress=500, unit="page")   # item has 340
    html = signed_in(client, reader).get("/").text
    assert _line(html, books["page"]) == "p. 500 · 100%"
