"""The status lists in app.js agree with the colours the templates give (G62).

The scan card's badge and the persisted history row each colour a status; the
camera overlay and the toast classify the same status from three lists in
app.js, where an unlisted one reads as a failure. `copy_added` was green on the
card and missing from the lists. The files are read as source, and compared in
both directions, so a status on one side only fails here.

The history row also names each status in words, never as the stored key.
"""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRAGMENTS = ROOT / "app" / "templates" / "fragments"

# Which lists a colour may belong to. Blue is both: 'moved' is a success and
# 'elsewhere' a report.
COLOUR_LISTS = {
    "bg-shelf-success": {"OK"},
    "bg-purple-500": {"OK"},
    "bg-orange-500": {"OK"},
    "bg-blue-500": {"OK", "INFO"},
    "bg-shelf-warning": {"WARN"},
}
CHOICES = {"board_game_choice", "music_choice", "film_choice", "scan_check"}
# Listed statuses that a colour chain does not name. On the card: those with a
# card or an arm of their own. In the history: those that are never logged,
# because nothing is filed until the reader answers.
LEGACY = {"legacy_ambiguous", "legacy_incomplete"}
# 'put_aside' is a Shelf Fill session card (fill_session_put_aside.html): its own
# template, never a scan_result badge and never logged to the history.
NO_CARD_COLOUR = CHOICES | LEGACY | {"periodical_confirm", "put_aside"}
NO_HISTORY_COLOUR = CHOICES | LEGACY | {"put_aside"}

QUOTED = r"""['"](\w+)['"]"""


def _js_lists():
    js = (ROOT / "static" / "js" / "app.js").read_text()
    lists = {}
    for name in ("OK", "WARN", "INFO"):
        found = re.findall(rf"var SCAN_{name}_STATUSES = \[(.*?)\];", js, re.S)
        assert len(found) == 1, f"SCAN_{name}_STATUSES not found once in app.js"
        lists[name] = re.findall(QUOTED, found[0])
        assert lists[name], f"SCAN_{name}_STATUSES parsed as empty"
    return lists


def _colour_chain(source, variable):
    """{status: colour} from the first if/elif chain on `variable` in `source`."""
    start = re.search(rf"{{%\s*if {re.escape(variable)} ", source)
    assert start, f"no chain on {variable}"
    end = source.find("{% else %}", start.start())
    assert end != -1, f"the chain on {variable} has no else arm"
    chain = source[start.start():end]
    arms = re.findall(
        rf"{{%\s*(?:if|elif) {re.escape(variable)} (?:in \(([^)]*)\)|== (['\"]\w+['\"]))\s*%}}(bg-[\w-]+)/",
        chain,
    )
    # An arm the pattern cannot read must not be skipped in silence.
    assert arms and len(arms) == len(re.findall(r"{%\s*(?:if|elif)\b", chain)), chain
    colours = {}
    for many, one, colour in arms:
        for status in re.findall(QUOTED, many or one):
            assert status not in colours, f"{status} has two colours"
            colours[status] = colour
    return colours


def _card_colours():
    source = (FRAGMENTS / "scan_result.html").read_text()
    # The last badge: the earlier arms have fixed amber badges of their own.
    at = source.rfind("data-scan-badge")
    assert at != -1, "no data-scan-badge in scan_result.html"
    return _colour_chain(source[at:], "status")


def _history_colours():
    return _colour_chain((FRAGMENTS / "recent_scans.html").read_text(), "scan.result")


def test_the_parsers_find_the_statuses_they_should():
    for colours in (_card_colours(), _history_colours()):
        assert {"added", "wishlisted", "duplicate", "checked_out", "elsewhere"} <= set(colours)
    assert "duplicate" in _js_lists()["WARN"]


@pytest.mark.parametrize("colours", [_card_colours, _history_colours], ids=["card", "history"])
def test_every_coloured_status_is_in_one_list_with_the_same_meaning(colours):
    lists = _js_lists()
    wrong = {}
    for status, colour in colours().items():
        assert colour in COLOUR_LISTS, f"{status} has the unknown colour {colour}"
        holders = [name for name, members in lists.items() for s in members if s == status]
        if len(holders) != 1 or holders[0] not in COLOUR_LISTS[colour]:
            wrong[status] = (colour, holders)
    assert wrong == {}


@pytest.mark.parametrize("colours, without",
                         [(_card_colours, NO_CARD_COLOUR), (_history_colours, NO_HISTORY_COLOUR)],
                         ids=["card", "history"])
def test_every_listed_status_has_a_colour(colours, without):
    listed = {s for members in _js_lists().values() for s in members}
    assert listed - set(colours()) == without


def test_failures_are_in_no_list():
    listed = {s for members in _js_lists().values() for s in members}
    assert listed.isdisjoint({"not_found", "not_owned", "error"})


def test_the_choice_cards_are_information():
    lists = _js_lists()
    assert CHOICES <= set(lists["INFO"])
    assert CHOICES.isdisjoint(lists["OK"] + lists["WARN"])


def test_put_aside_is_information():
    # A put-aside card is a report, not a failure and not a shelved success (decision 10).
    lists = _js_lists()
    assert "put_aside" in lists["INFO"]
    assert "put_aside" not in lists["OK"] + lists["WARN"]


def test_a_copy_that_left_is_amber_on_the_card_and_in_the_history():
    assert _card_colours()["copy_left"] == "bg-shelf-warning"
    assert _history_colours()["copy_left"] == "bg-shelf-warning"
    assert "copy_left" in _js_lists()["WARN"]


# --- The history row's words ------------------------------------------------

def _strings(node):
    """The string constants an expression can be: not a conditional's test."""
    if isinstance(node, ast.IfExp):
        return _strings(node.body) | _strings(node.orelse)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    return set()


def _logged_statuses():
    """What the history can hold: `_log_scan`'s literals, and app.js's lists
    for the statuses that reach it through a variable."""
    found = set()
    for path in sorted((ROOT / "app").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            if name == "_log_scan" and len(node.args) > 2:
                found |= _strings(node.args[2])
    listed = {s for members in _js_lists().values() for s in members}
    return found | (listed - NO_HISTORY_COLOUR)


def test_every_logged_status_has_a_word():
    source = (FRAGMENTS / "recent_scans.html").read_text()
    words = re.findall(r"{% set scan_words = {(.*?)} %}", source, re.S)
    assert len(words) == 1, "scan_words not found once in recent_scans.html"
    keys = set(re.findall(r"'(\w+)':", words[0]))

    logged = _logged_statuses()

    # A parser that finds nothing must not pass.
    assert {"unreadable", "not_found"} <= logged
    # `marked_read` takes the item type's verb instead of an entry.
    assert logged - keys - {"marked_read"} == set()


def _history_word(client, db, status, media_type="book"):
    """The badge text of a history that holds this one row."""
    db.execute("INSERT INTO scan_log (isbn, media_type, result, mode) "
               "VALUES ('9780000000088', ?, ?, 'add')", (media_type, status))
    db.commit()
    page = client.get("/api/recent-scans?mode=add")
    assert page.status_code == 200
    badges = re.findall(r'<span class="text-xs px-2 py-1 rounded-full[^"]*">(.*?)</span>',
                        page.text, re.S)
    assert len(badges) == 1, page.text
    return badges[0].strip()


# One row per request: the route returns at most 20.
@pytest.mark.parametrize("status", sorted(_logged_statuses()))
def test_no_history_badge_shows_a_stored_key(admin_client, db, status):
    word = _history_word(admin_client, db, status)

    assert word and "_" not in word


@pytest.mark.parametrize("status, word", [
    ("checked_out", "lent"), ("already_checked_out", "already lent"),
    ("not_checked_out", "not lent"), ("in_trash", "in Trash"),
    ("not_found", "not found"), ("not_owned", "not found"),
    ("unreadable", "no ISBN"), ("periodical_confirm", "to confirm"),
])
def test_the_history_uses_the_words_of_the_card(admin_client, db, status, word):
    assert _history_word(admin_client, db, status) == word


@pytest.mark.parametrize("media_type, word",
                         [("book", "read"), ("dvd", "watched"), ("", "finished")])
def test_a_finished_item_reads_in_its_type_s_verb(admin_client, db, media_type, word):
    assert _history_word(admin_client, db, "marked_read", media_type) == word
