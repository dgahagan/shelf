"""`GET /journal` (reading life, part 3b, T8; plan R8): the reader's entries
across every item, 30 to a page, newest first.

Entries are written through `journal.create` under the reader's scope, with a
read seeded straight into `user_reads`. Every request follows rendered links
(G144), never a hand-typed offset URL.
"""

import re
from datetime import date, timedelta

import pytest

from app import household
from app.database import get_db
from app.services import journal
from tests.conftest import _create_user, _insert_item, signed_in
from tests.test_features_gate import _set, assert_disabled_page, off

START = date(2026, 1, 1)


@pytest.fixture
def owner(client):
    user = _create_user("owner", "password123", "Owner", "admin")
    signed_in(client, user)
    return user


@pytest.fixture
def book(owner, db):
    item_id = _insert_item(db, title="Paged Volume", isbn="9780000000401", owned=1,
                           page_count=300)
    db.commit()  # G48
    return item_id


def _read(user_id, item_id):
    with get_db() as db:
        return db.execute(
            "INSERT INTO user_reads (user_id, item_id, started_at) VALUES (?, ?, '2026-01-01') "
            "RETURNING id", (user_id, item_id)).fetchone()[0]


def _entry(user_id, read_id, entered_on, *, kind="note", body=None, progress=None,
           unit=None, quote_ref=None):
    fields = {"entered_on": entered_on, "progress": progress, "progress_unit": unit,
              "kind": kind, "body": body, "quote_ref": quote_ref}
    with household.household_scope(1), household.user_scope(user_id), get_db() as db:
        return journal.create(db, user_id, read_id, fields)


def _rows(html):
    return re.findall(r'data-testid="journal-row-body"[^>]*>([^<]*)<', html)


def _dates(html):
    return re.findall(r'data-testid="journal-row-date">([^<]*)<', html)


def _href(html, testid):
    m = re.search(r'<a href="([^"]*)" data-testid="%s"' % testid, html)
    return m.group(1).replace("&amp;", "&") if m else None


def _day(n):
    return (START + timedelta(days=n)).isoformat()


def _fill(owner, book, count, **fields):
    read_id = _read(owner["id"], book)
    for n in range(count):
        _entry(owner["id"], read_id, _day(n), body=f"entry {n}", **fields)
    return read_id


class TestOrderAndFilters:
    def test_newest_first_by_the_entry_date_not_the_write_order(self, client, owner, book):
        read_id = _read(owner["id"], book)
        _entry(owner["id"], read_id, "2026-03-01", body="middle")
        _entry(owner["id"], read_id, "2026-05-01", body="newest")
        _entry(owner["id"], read_id, "2026-01-15", body="backdated, written last")
        html = client.get("/journal").text
        assert _rows(html) == ["newest", "middle", "backdated, written last"]
        assert _dates(html) == ["2026-05-01", "2026-03-01", "2026-01-15"]

    def test_kind_filters_list_only_entries_with_text_of_that_kind(self, client, owner, book):
        read_id = _read(owner["id"], book)
        _entry(owner["id"], read_id, "2026-02-01", body="a plain note")
        _entry(owner["id"], read_id, "2026-02-02", kind="quote", body="a quoted line",
               quote_ref="p. 4")
        _entry(owner["id"], read_id, "2026-02-03", progress=120, unit="page")
        everything = client.get("/journal").text
        assert len(_dates(everything)) == 3
        assert "p. 120 of 300" in everything
        assert _rows(client.get("/journal?kind=note").text) == ["a plain note"]
        quotes = client.get("/journal?kind=quote").text
        assert _rows(quotes) == ["a quoted line"]
        assert "— p. 4" in quotes
        assert len(_dates(client.get("/journal?kind=note").text)) == 1

    def test_filter_links_mark_the_active_one(self, client, owner, book):
        _fill(owner, book, 1)
        html = client.get("/journal?kind=quote").text
        current = re.findall(r'data-testid="journal-filter-(\w+)"\s+aria-current="page"', html)
        assert current == ["quote"]
        html = client.get("/journal").text
        assert re.findall(r'data-testid="journal-filter-(\w+)"\s+aria-current="page"', html) == ["all"]

    def test_empty_state(self, client, owner):
        html = client.get("/journal").text
        assert "No entries yet. Add one from an item you are reading." in html
        assert 'data-testid="journal-next"' not in html

    def test_a_cover_box_declares_its_shape(self, client, owner, book):
        _fill(owner, book, 1)
        assert 'data-cover-shape="portrait"' in client.get("/journal").text


class TestPaging:
    def test_sixty_one_entries_walk_by_the_rendered_links_and_keep_the_kind(
            self, client, owner, book):
        _fill(owner, book, 61)
        first = client.get("/journal?kind=note").text
        assert len(_dates(first)) == 30
        assert _href(first, "journal-prev") is None
        nxt = _href(first, "journal-next")
        assert "kind=note" in nxt and "page=2" in nxt
        second = client.get(nxt).text
        assert len(_dates(second)) == 30
        assert _dates(second)[0] == _day(30)
        third_link = _href(second, "journal-next")
        assert "kind=note" in third_link
        third = client.get(third_link).text
        assert _dates(third) == [_day(0)]
        assert _href(third, "journal-next") is None
        back = _href(third, "journal-prev")
        assert "kind=note" in back and "page=2" in back
        again = client.get(back).text
        assert _dates(again) == _dates(second)
        # Page 2 is page 1's Next, and its Previous is the bare first page.
        assert _href(again, "journal-prev") == "/journal?kind=note"

    def test_exactly_thirty_entries_show_no_next(self, client, owner, book):
        _fill(owner, book, 30)
        html = client.get("/journal").text
        assert len(_dates(html)) == 30
        assert _href(html, "journal-next") is None
        assert _href(html, "journal-prev") is None

    def test_thirty_one_entries_show_next(self, client, owner, book):
        _fill(owner, book, 31)
        assert _href(client.get("/journal").text, "journal-next") is not None

    @pytest.mark.parametrize("raw", ["0", "-3", "abc", "", "99", "1e3", "٣",
                                     pytest.param("9" * 4301, id="4301-nines"),
                                     pytest.param("0" * 4301, id="4301-zeros")])
    def test_a_bad_or_out_of_range_page_reads_as_the_first(self, client, owner, book, raw):
        _fill(owner, book, 31)
        html = client.get("/journal", params={"page": raw}).text
        assert _dates(html)[0] == _day(30)
        assert len(_dates(html)) == 30
        assert _href(html, "journal-prev") is None
        assert _href(html, "journal-next") is not None


    def test_leading_zeros_name_the_same_page(self, client, owner, book):
        """codex-D3: the digit bound counts significant digits only."""
        _fill(owner, book, 31)
        html = client.get("/journal", params={"page": "0" * 20 + "2"}).text
        assert len(_dates(html)) == 1
        assert _href(html, "journal-prev") is not None


class TestTrashAndFeature:
    def test_a_trashed_items_entries_do_not_list_and_return_on_restore(
            self, client, owner, book):
        _fill(owner, book, 2)
        assert len(_dates(client.get("/journal").text)) == 2
        with get_db() as db:
            db.execute("UPDATE items SET deleted_at = datetime('now') WHERE id = ?", (book,))
        html = client.get("/journal").text
        assert _dates(html) == []
        assert "No entries yet" in html
        with get_db() as db:
            db.execute("UPDATE items SET deleted_at = NULL WHERE id = ?", (book,))
        assert len(_dates(client.get("/journal").text)) == 2

    def test_the_feature_off_refuses_the_page_and_drops_the_tab(self, client, owner, book):
        _fill(owner, book, 1)
        assert 'data-nav-tab="journal"' in client.get("/browse").text
        off("journal")
        resp = client.get("/journal")
        assert_disabled_page(resp, "Reading journal", enable_form=True)
        assert "entry 0" not in resp.text
        assert 'data-nav-tab="journal"' not in client.get("/browse").text
        _set("journal", True)
        assert _rows(client.get("/journal").text) == ["entry 0"]

    def test_an_anonymous_visitor_is_sent_to_sign_in(self, client, owner):
        client.cookies.clear()
        resp = client.get("/journal", follow_redirects=False)
        assert resp.status_code in (302, 303, 307, 401)
