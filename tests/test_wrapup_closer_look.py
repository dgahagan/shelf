"""The closer look on the wrap-up page (app/templates/fragments/wrapup_closer_look.html).

What each fact counts is pinned in tests/test_finishes.py,
tests/test_journal_period.py and tests/test_wrapups.py. These pin the page:
which facts show and in which words, where the section sits, that nothing in it
can reach the image, and that it answers only from what the signed-in reader
may see.

Assertions read testids inside the section, never a bare label (G69). Seeds sit
in 2025, which the route compares only with the pinned date.
"""

import html as html_lib
import re
from datetime import date

import pytest

from app import household
from app.database import get_db
from app.features import set_feature_enabled
from app.services import finishes, reading_goals, wrapups
from tests.conftest import _add_member, _insert_item, signed_in

TODAY = date(2026, 9, 15)
URL = "/stats/wrapup"
FACTS = ["closer-goal", "closer-again", "closer-stopped", "closer-rated",
         "closer-lengths", "closer-months", "closer-journal"]


@pytest.fixture(autouse=True)
def pinned_today(monkeypatch):
    from app.routers import pages
    monkeypatch.setattr(pages, "_today", lambda: TODAY)


# --- seeds ----------------------------------------------------------------------------

def _item(db, title, **kw):
    return _insert_item(db, title=title, isbn=None, **kw)


def _read(db, user_id, item_id, ended, outcome="finished"):
    return db.execute(
        "INSERT INTO user_reads (user_id, item_id, ended_at, outcome) VALUES (?, ?, ?, ?) "
        "RETURNING id", (user_id, item_id, ended, outcome)).fetchone()[0]


def _book(db, user_id, title, ended, **kw):
    """A book with one finished read by `user_id`. Returns (item id, read id)."""
    item_id = _item(db, title, state_user=user_id, **kw)
    return item_id, _read(db, user_id, item_id, ended)


def _entry(db, read_id, entered_on, kind="note", body="a note"):
    db.execute("INSERT INTO reading_entries (read_id, entered_on, kind, body) VALUES (?, ?, ?, ?)",
               (read_id, entered_on, kind, body))


def _goal(user_id, year, goal, household_id=1):
    with household.household_scope(household_id), household.user_scope(user_id), get_db() as conn:
        reading_goals.save(conn, year, goal)


def _all_seven(db, user_id):
    """Every fact has something to say about 2025."""
    again, _ = _book(db, user_id, "Long and Loved", "2024-05-01", rating=10, page_count=412)
    read_id = _read(db, user_id, again, "2025-02-03")
    _book(db, user_id, "Short and Fine", "2025-04-04", rating=9, page_count=90)
    _book(db, user_id, "Some Time", "2025")
    _read(db, user_id, _item(db, "Given Up"), "2025-06-01", "dnf")
    _entry(db, read_id, "2025-01-20")
    _entry(db, read_id, "2025-01-21", "quote", "An older quote")
    _entry(db, read_id, "2025-01-22", "quote", "A newer quote")
    db.commit()
    _goal(user_id, 2025, 3)
    return again


# --- reading the page -----------------------------------------------------------------

SECTION = re.compile(r'<section data-testid="wrapup-closer".*?</section>', re.S)


def _page(client, period="2025"):
    resp = client.get(URL, params={"period": period} if period else {})
    assert resp.status_code == 200
    return resp.text


def _section(page):
    """The section's markup, or "" when the page has none."""
    found = SECTION.findall(page)
    assert len(found) == page.count('data-testid="wrapup-closer"') <= 1
    return found[0] if found else ""


def _facts(section):
    return [t for t in re.findall(r'data-testid="([^"]+)"', section) if t in FACTS]


def _text(markup):
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


def _fact(section, testid):
    """The text of one fact, without its term."""
    assert testid in _facts(section)
    block = section.split(f'data-testid="{testid}"', 1)[1].split(">", 1)[1]
    for other in FACTS:
        block = block.split(f'data-testid="{other}"', 1)[0]
    return _text(block.split("</dt>", 1)[1].rsplit("</div>", 1)[0])


# --- the facts ------------------------------------------------------------------------

def test_all_seven_facts_in_order_and_in_words(viewer_client, viewer_user, db):
    again = _all_seven(db, viewer_user["id"])
    section = _section(_page(viewer_client))
    assert _facts(section) == FACTS
    assert "Only you see this. It is not in the image." in section
    assert _fact(section, "closer-goal") == "3 of 3 books in 2025 · Goal reached"
    assert _fact(section, "closer-again") == "1 of these you had finished before"
    assert _fact(section, "closer-stopped") == "1"
    assert _fact(section, "closer-rated") == (
        "Long and Loved 5 of 5 stars Short and Fine 4½ of 5 stars")
    assert _fact(section, "closer-lengths") == "Long and Loved 412 pages Short and Fine 90 pages"
    assert "<title>Feb: 1</title>" in section and "<title>Apr: 1</title>" in section
    assert "1 book has no month, so it is not in the chart." in _fact(section, "closer-months")
    assert _fact(section, "closer-journal") == (
        "3 entries A newer quote Long and Loved An older quote Long and Loved")
    assert 'href="/journal"' in section
    # Top rated, the longest book and two quotes link to it, back to Stats.
    assert section.count(f'href="/item/{again}?from=stats"') == 4


def test_the_other_plural_of_each_count(viewer_client, viewer_user, db):
    me = viewer_user["id"]
    _, read_id = _book(db, me, "One Page", "2025-01-01", page_count=1)
    _book(db, me, "Two Pages", "2025-01-02", page_count=2)
    _book(db, me, "Year One", "2025")
    _book(db, me, "Year Two", "2025")
    _entry(db, read_id, "2025-01-01")
    db.commit()
    _goal(me, 2025, 1)
    section = _section(_page(viewer_client))
    assert _fact(section, "closer-goal").startswith("4 of 1 book in 2025")
    assert _fact(section, "closer-lengths") == "Two Pages 2 pages One Page 1 page"
    assert "2 books have no month, so they are not in the chart." in _fact(section, "closer-months")
    assert _fact(section, "closer-journal") == "1 entry"


def _only_again(db, me):
    item, _ = _book(db, me, "Twice", "2024-01-01")
    _read(db, me, item, "2025-03-01")


def _only_stopped(db, me):
    _read(db, me, _item(db, "Given Up"), "2025-03-01", "dnf")


def _only_rated(db, me):
    _book(db, me, "Loved", "2025-03-01", rating=8)


def _only_lengths(db, me):
    _book(db, me, "Long", "2025-03-01", page_count=500)
    _book(db, me, "Short", "2025-03-02", page_count=100)


def _only_journal(db, me):
    _entry(db, _read(db, me, _item(db, "Being Read"), None, None), "2025-03-01")


def _only_goal(db, me):
    _goal(me, 2025, 12)


def _only_months(db, me):
    _book(db, me, "Plain", "2025-03-01")


@pytest.mark.parametrize("seed, period, fact", [
    (_only_goal, "2025", "closer-goal"),
    (_only_again, "2025-03", "closer-again"),
    (_only_stopped, "2025-03", "closer-stopped"),
    (_only_rated, "2025-03", "closer-rated"),
    (_only_lengths, "2025-03", "closer-lengths"),
    (_only_months, "2025", "closer-months"),
    (_only_journal, "2025-03", "closer-journal"),
])
def test_a_fact_shows_alone_and_the_others_are_absent(viewer_client, viewer_user, db,
                                                      seed, period, fact):
    seed(db, viewer_user["id"])
    db.commit()
    section = _section(_page(viewer_client, period))
    assert _facts(section) == [fact]
    assert "closer-no-month" not in section and "closer-quote" not in section


def test_an_unreached_goal_does_not_say_reached(viewer_client, viewer_user, db):
    _only_goal(db, viewer_user["id"])
    assert _fact(_section(_page(viewer_client)), "closer-goal") == "0 of 12 books in 2025"


def test_no_facts_no_section(viewer_client, viewer_user, db):
    """A month with one plain finish, and a year with only an addition."""
    _book(db, viewer_user["id"], "Plain", "2025-03-01", page_count=100, rating=7)
    _item(db, "Added", created_at="2023-02-02 10:00:00")
    db.commit()
    for period in ("2025-03", "2023"):
        page = _page(viewer_client, period)
        assert 'data-testid="wrapup-data"' in page
        assert _section(page) == ""


@pytest.mark.parametrize("seed", [_only_goal, _only_stopped, _only_journal])
def test_the_section_follows_the_empty_box(viewer_client, viewer_user, db, seed):
    """Nothing was finished or added, but there is still something to say."""
    seed(db, viewer_user["id"])
    db.commit()
    page = _page(viewer_client)
    assert len(_facts(_section(page))) == 1
    assert page.index('data-testid="wrapup-empty"') < page.index('data-testid="wrapup-closer"')
    for absent in ("wrapup-data", "wrapup-canvas", "wrapup-download", "wrapup-share"):
        assert f'id="{absent}"' not in page


# --- the image does not change -----------------------------------------------------------

def test_nothing_in_the_section_can_reach_the_image(viewer_client, viewer_user, db, monkeypatch):
    """wrapup.js reads #wrapup-data and every [data-wrapup-tile] in the page.
    The section holds neither, and the rest of the page does not know of it."""
    _all_seven(db, viewer_user["id"])
    page = _page(viewer_client)
    section = _section(page)
    assert _facts(section) == FACTS
    assert "data-wrapup-" not in section
    assert "wrapup-data" not in section
    start = page.index(section)
    assert page.index('id="wrapup-canvas"') < start < page.index('data-testid="wrapup-tiles"')

    monkeypatch.setattr(wrapups, "closer_look", lambda *a, **kw: None)
    bare = _page(viewer_client)
    assert _section(bare) == ""
    assert page.replace(section, "").split() == bare.split()


# --- numbers that must agree --------------------------------------------------------------

def test_the_goal_and_the_months_agree_with_stats(viewer_client, viewer_user, db):
    me, year = viewer_user["id"], TODAY.year
    for ended in (f"{year}-01-01", f"{year}-01-09", f"{year}-03-01", f"{year}", f"{year}-00-15"):
        _book(db, me, f"Read {ended}", ended)
    _book(db, me, "A Film", f"{year}-02-01", media_type="dvd")
    db.commit()
    _goal(me, year, 10)
    section = _section(_page(viewer_client, str(year)))
    stats = viewer_client.get("/stats").text
    on_stats = _text(stats.split('data-testid="reading-goal-progress">', 1)[1].split("</span>", 1)[0])
    assert _fact(section, "closer-goal") == on_stats == f"5 of 10 books in {year}"

    bars = [int(n) for n in re.findall(r"<title>\w+: (\d+)</title>", section)]
    no_month = int(re.search(r"(\d+) books have no month", section).group(1))
    assert (bars, no_month) == ([2, 1], 2)
    with household.household_scope(1), household.user_scope(me), get_db() as conn:
        assert sum(bars) + no_month == finishes.books_in_year(conn, year)


# --- only what the reader may see -----------------------------------------------------------
#
# Each seed gives whom the foreign item answers for, in which library, and a step
# that hides it. It is seen first by that reader, so its absence later means something.

def _foreign(db, user_id, household_id=1):
    """Two finishes, a stop, the best rating, the longest book and a quote."""
    item, _ = _book(db, user_id, "Foreign Title", "2025-02-01", rating=10, page_count=9999,
                    household_id=household_id)
    read_id = _read(db, user_id, item, "2025-03-01")
    _read(db, user_id, item, "2025-04-01", "dnf")
    _entry(db, read_id, "2025-12-30", "quote", "Foreign quote")
    _book(db, user_id, "Foreign Companion", "2025-05-01", page_count=2, household_id=household_id)
    db.commit()
    _goal(user_id, 2025, 77, household_id)
    return item


def _another_member(db, viewer, editor):
    _foreign(db, editor["id"])
    return editor, 1, None


def _another_library(db, viewer, editor):
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _add_member(db, viewer["id"], household_id=2, role="viewer")
    _foreign(db, viewer["id"], household_id=2)
    return viewer, 2, None


def _trashed(db, viewer, editor):
    _foreign(db, viewer["id"])
    return viewer, 1, "UPDATE items SET deleted_at = datetime('now') WHERE title LIKE 'Foreign%'"


def _private(db, viewer, editor):
    _foreign(db, viewer["id"])
    return viewer, 1, "UPDATE items SET visibility = 'private' WHERE title LIKE 'Foreign%'"


def _in_library(client, user, library):
    signed_in(client, user)
    resp = client.post(f"/api/libraries/{library}/switch", follow_redirects=False)
    assert resp.status_code == 303


@pytest.mark.parametrize("seed", [_another_member, _another_library, _trashed, _private])
def test_the_section_shows_only_what_the_reader_may_see(client, viewer_user, editor_user, db, seed):
    _all_seven(db, viewer_user["id"])
    control = _section(_page(signed_in(client, viewer_user)))
    assert _facts(control) == FACTS and "Foreign" not in control

    whom, library, hide = seed(db, viewer_user, editor_user)
    db.commit()
    if library != 1:
        _in_library(client, whom, library)
    seen = _section(_page(signed_in(client, whom)))
    assert " of 77 books in 2025" in _fact(seen, "closer-goal")
    assert _fact(seen, "closer-again").split()[0] in ("1", "2")
    assert _fact(seen, "closer-stopped") in ("1", "2")
    assert "Foreign Title 5 of 5 stars" in _fact(seen, "closer-rated")
    assert _fact(seen, "closer-lengths") == "Foreign Title 9999 pages Foreign Companion 2 pages"
    assert "Foreign quote" in _fact(seen, "closer-journal")

    if hide:
        db.execute(hide)
        db.commit()
        # `_foreign` raised the reader's own goal to 77; put it back.
        _goal(viewer_user["id"], 2025, 3)
    if library != 1:
        _in_library(client, viewer_user, 1)
    assert _section(_page(signed_in(client, viewer_user))) == control


# --- the Period menu ------------------------------------------------------------------------

@pytest.mark.parametrize("outcome, entry", [("dnf", False), (None, True)])
def test_the_menu_reaches_back_to_an_older_stop_or_entry(viewer_client, viewer_user, db,
                                                         outcome, entry):
    item = _item(db, "Recent", created_at="2026-08-02 10:00:00")
    read_id = _read(db, viewer_user["id"], item, None if entry else "2021-05-05", outcome)
    if entry:
        _entry(db, read_id, "2021-05-05")
    db.commit()
    bare = _page(viewer_client, None)
    assert "August 2026 Wrap-up" in bare
    assert '<option value="2021">' in bare
    assert '<option value="2020">' not in bare
    older = _page(viewer_client, "2021")
    assert '<option value="2021" selected>' in older
    assert len(_facts(_section(older))) == 1

    set_feature_enabled(db, "journal", False)
    db.commit()
    assert ('<option value="2021">' in _page(viewer_client, None)) is not entry


def test_a_year_below_1000_keeps_its_leading_zero(viewer_client, viewer_user, db):
    """A mistyped year is still a year: its menu choices open it, and the months
    and the year count the same books."""
    _book(db, viewer_user["id"], "Mistyped", "0999-03-01")
    db.commit()
    section = _section(_page(viewer_client, "0999"))
    assert "<title>Mar: 1</title>" in section and "closer-no-month" not in section
    assert '<option value="0999-03" selected>' in _page(viewer_client, "0999-03")


# --- the journal feature, escaping, the base path -------------------------------------------

def test_with_the_journal_off_the_section_has_no_journal(viewer_client, viewer_user, db):
    _all_seven(db, viewer_user["id"])
    set_feature_enabled(db, "journal", False)
    db.commit()
    section = _section(_page(viewer_client))
    assert _facts(section) == FACTS[:-1]
    assert "quote" not in section
    assert 'href="/journal"' not in section


def test_a_title_and_a_quote_are_escaped(viewer_client, viewer_user, db):
    hostile = """<script>alert("x")</script> 'q'"""
    _, read_id = _book(db, viewer_user["id"], hostile, "2025-02-02", rating=10, page_count=10)
    _book(db, viewer_user["id"], "Other", "2025-02-03", page_count=20)
    _entry(db, read_id, "2025-02-02", "quote", hostile)
    db.commit()
    section = _section(_page(viewer_client))
    assert "<script" not in section
    # Top rated, the shortest book, the quote and its title.
    assert section.count("&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt; &#39;q&#39;") == 4


def test_links_carry_the_base_path(viewer_client, viewer_user, db, with_base_path):
    _all_seven(db, viewer_user["id"])
    links = re.findall(r'href="([^"]*)"', _section(_page(viewer_client)))
    assert len(links) == 7
    assert all(link.startswith(f"{with_base_path}/") for link in links)
