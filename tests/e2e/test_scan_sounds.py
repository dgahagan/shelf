"""E2E: a scan's result has a sound, and the sound belongs to its own answer.

No headless browser can be heard, so `AudioContext` is replaced by a recorder:
each test reads which notes were started. The recorder starts suspended, as a
browser's does, and runs after `resume()`, so a page that never unlocks its
context plays nothing here either. A note counts only if it reaches the speaker
through a gain above zero. Cards are rendered from the real templates.

`sounds_at`, `notes`, `sounds`, `wait_for_sounds` and `audio` are the helpers for
the rest of this file.
"""
import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import assert_page_clean, attach_page_guard, template_env
from tests.e2e.test_scan import _STATUS_CASES, _render_status_card
from tests.e2e.test_scan_failures import CODE, PAGES, _on_scan, _toasts, _type
from tests.e2e.test_scan_failures import scan_at as scan_at, shelf_id as shelf_id, where as where

pytestmark = pytest.mark.e2e

# kind -> (frequencies in Hz, length in ms, silences included)
KINDS = {
    "done": ((988,), 100),
    "look": ((740, 740), 310),
    "failed": ((494, 440, 392), 620),
}

# A test may set `state`, `time` and `resumeWorks` on window.__audio at any time.
_FAKE_AUDIO = """
window.__audio = {
    state: 'suspended', time: 0, resumeWorks: true, contexts: 0, notes: [],
    // The notes that can be heard: oscillator -> gain above zero -> destination.
    heard() {
        return this.notes.filter(function (n) {
            var gain = n.osc.to;
            return gain && gain.gain && gain.to === n.ctx.destination &&
                gain.gain.set.some(function (s) {
                    return s.value > 0 && s.at >= n.start && s.at <= n.stop;
                });
        }).map(function (n) {
            return { freq: n.freq, start: n.start, stop: n.stop, cancelled: n.cancelled };
        });
    }
};
(function () {
    var a = window.__audio;
    function param() {
        var set = [];
        function record(value, at) { set.push({ value: value, at: at }); }
        return { value: 0, set: set, setValueAtTime: record, linearRampToValueAtTime: record };
    }
    class FakeAudioContext {
        constructor() { a.contexts += 1; this.destination = {}; this.closed = false; }
        get state() { return this.closed ? 'closed' : a.state; }
        get currentTime() { return a.time; }
        resume() {
            if (!a.resumeWorks) return Promise.reject(new Error('not allowed'));
            return Promise.resolve().then(function () { a.state = 'running'; });
        }
        close() {
            this.closed = true;
            a.state = 'suspended';  // for the next context
            a.notes.forEach((n) => {
                if (n.ctx === this && n.stop > a.time) n.cancelled = true;
            });
            return Promise.resolve();
        }
        createGain() { return { gain: param(), to: null, connect(node) { this.to = node; } }; }
        createOscillator() {
            var note = { freq: null, start: null, stop: null, cancelled: false, ctx: this };
            var osc = note.osc = {
                frequency: param(),
                to: null,
                connect(node) { this.to = node; },
                start(at) {
                    note.freq = osc.frequency.value;
                    note.start = at === undefined ? a.time : at;
                    a.notes.push(note);
                },
                stop(at) { note.stop = at === undefined ? a.time : at; }
            };
            return osc;
        }
    }
    window.AudioContext = window.webkitAudioContext = FakeAudioContext;
})();
"""


@pytest.fixture
def sounds_at(scan_at):
    """Open one of PAGES, signed in, with the audio recorder in place."""
    def open_(where):
        pg = scan_at(where)
        pg.add_init_script(_FAKE_AUDIO)
        # The history is the server's, so in a serial run it holds other files'
        # scans. These tests count the cards in the list: start from none.
        pg.route("**/api/recent-scans**",
                 lambda route: route.fulfill(content_type="text/html", body=""))
        pg.reload()
        pg.wait_for_load_state("networkidle")
        return pg
    return open_


def audio(pg, **state):
    """Set the recorder's `state`, `time` or `resumeWorks`."""
    pg.evaluate("(s) => Object.assign(window.__audio, s)", state)


def notes(pg):
    """The notes that reach the speaker, in order, cancelled ones included."""
    return pg.evaluate("window.__audio.heard()")


def sounds(pg):
    """The sounds started so far, in order, as [(kind, start, stop)], times in ms.

    Notes closer than 100 ms are one sound: the rest after a sound is 150 ms.
    """
    groups = []
    for note in notes(pg):
        start, stop = round(note["start"] * 1000), round(note["stop"] * 1000)
        if groups and 0 <= start - groups[-1][-1][2] < 100:
            groups[-1].append((note["freq"], start, stop))
        else:
            groups.append([(note["freq"], start, stop)])
    out = []
    for group in groups:
        heard = (tuple(n[0] for n in group), group[-1][2] - group[0][1])
        kind = next((k for k, v in KINDS.items() if v == heard), heard)
        out.append((kind, group[0][1], group[-1][2]))
    return out


def wait_for_sounds(pg):
    """The kinds played, once one has started and any second one has had time to."""
    waited = 0
    while not notes(pg) and waited < 5_000:
        pg.wait_for_timeout(50)
        waited += 50
    pg.wait_for_timeout(300)
    return [s[0] for s in sounds(pg)]


def _card(status):
    return template_env().get_template("fragments/scan_result.html").render(
        status=status, isbn=CODE, title="Dune", authors="Frank Herbert", item_id=7,
        media_type="book", message="Invalid ISBN", mode="add")


def _answer(pg, where, body):
    pg.route("**" + where["api"],
             lambda route: route.fulfill(content_type="text/html", body=body))


def _gesture(pg):
    """Unlock the audio: the camera path is called from the test, without a tap."""
    pg.keyboard.press("Shift")


@pytest.mark.parametrize("status, kind",
                         [("added", "done"), ("duplicate", "look"), ("error", "failed")])
@pytest.mark.parametrize("path", ["typed", "camera"])
def test_a_scan_plays_the_sound_of_its_card(sounds_at, where, path, status, kind):
    pg = sounds_at(where)
    _answer(pg, where, _card(status))
    if path == "typed":
        _type(pg, where)
    else:
        _gesture(pg)
        _on_scan(pg, where)
    assert wait_for_sounds(pg) == [kind]
    expect(pg.locator(f"{where['list']} [data-scan-status={status}]")).to_have_count(1)


def test_the_three_sounds_differ_in_notes_and_length(sounds_at):
    pg = sounds_at(PAGES["scan"])
    _gesture(pg)
    count, length = {}, {}
    for kind in ("done", "look", "failed"):
        pg.evaluate("(kind) => { window.__audio.notes = []; playScanSound(kind); }", kind)
        played = notes(pg)
        count[kind] = len(played)
        length[kind] = round((played[-1]["stop"] - played[0]["start"]) * 1000)
    assert count == {"done": 1, "look": 2, "failed": 3}
    assert length == {"done": 100, "look": 310, "failed": 620}


def test_reading_a_barcode_plays_nothing_before_the_answer(sounds_at, where):
    pg = sounds_at(where)
    held = []
    pg.route("**" + where["api"], lambda route: held.append(route))
    _gesture(pg)
    # Not returned to evaluate, which would wait for the held reply (G246).
    pg.evaluate(
        """([name, code]) => {
            Alpine.$data(document.querySelector(`[x-data="${name}"]`)).onScan(code);
        }""", [where["data"], CODE])
    waited = 0
    while not held and waited < 10_000:
        pg.wait_for_timeout(50)
        waited += 50
    assert held, "the camera scan's POST was never sent"
    pg.wait_for_timeout(300)
    assert pg.evaluate("window.__audio.state") == "running"
    assert sounds(pg) == []

    held[0].fulfill(content_type="text/html", body=_card("added"))
    assert wait_for_sounds(pg) == ["done"]


def test_a_camera_scan_with_candidates_needs_a_look(sounds_at):
    """onScan returns early for a choice card; the sound must not be skipped."""
    where = PAGES["scan"]
    pg = sounds_at(where)
    card = template_env().get_template("fragments/dvd_search_results.html").render(
        from_scan=True, status="film_choice", upc="025192107801", fallback_title="Dune",
        location_id="", mode="add", pick_action="/api/dvds/add",
        results=[{"tmdb_id": 1, "title": "Dune", "kind": "movie", "publish_year": 1984},
                 {"tmdb_id": 2, "title": "Dune", "kind": "movie", "publish_year": 2021}])
    _answer(pg, where, card)
    _gesture(pg)
    _on_scan(pg, where)
    assert wait_for_sounds(pg) == ["look"]
    expect(pg.locator(f"{where['list']} [data-scan-status=film_choice]")).to_have_count(1)


def test_the_switch_holds_on_both_pages(sounds_at, live_server, shelf_id, where):
    other = PAGES["shelf_fill" if where is PAGES["scan"] else "scan"]
    pg = sounds_at(where)
    box = pg.get_by_test_id("scan-sounds")
    expect(box).to_be_checked()
    box.uncheck()

    def scans_in_silence(page_):
        expect(box).not_to_be_checked()
        if page_ is PAGES["shelf_fill"]:
            pg.select_option("#shelf-fill-location", str(shelf_id))
        _answer(pg, page_, _card("added"))
        shown = pg.locator(f"{page_['list']} [data-scan-status=added]")
        _type(pg, page_)
        expect(shown).to_have_count(1)
        _on_scan(pg, page_)
        expect(shown).to_have_count(2)
        pg.wait_for_timeout(300)
        assert sounds(pg) == []

    scans_in_silence(where)
    pg.reload()
    pg.wait_for_load_state("networkidle")
    scans_in_silence(where)
    pg.goto(live_server["url"] + other["path"])
    pg.wait_for_load_state("networkidle")
    scans_in_silence(other)

    # No context exists yet on this page: the sample waits for it to run.
    assert pg.evaluate("window.__audio.contexts") == 0
    box.check()
    assert wait_for_sounds(pg) == ["done"]
    pg.reload()
    pg.wait_for_load_state("networkidle")
    expect(box).to_be_checked()


@pytest.mark.parametrize("muted_from", ["this_tab", "another_tab"])
def test_turning_sounds_off_stops_what_is_already_scheduled(
        sounds_at, live_server, where, muted_from):
    pg = sounds_at(where)
    box = pg.get_by_test_id("scan-sounds")
    _answer(pg, where, _card("error"))
    _type(pg, where)
    _until_notes(pg, 3)
    _answer(pg, where, _card("added"))
    _type(pg, where)
    _until_notes(pg, 4)
    assert [s[0] for s in sounds(pg)] == ["failed", "done"]

    audio(pg, time=0.2)  # the first of the three failed notes has ended
    if muted_from == "this_tab":
        box.uncheck()
    else:
        other = attach_page_guard(pg.context.new_page())
        other.goto(live_server["url"] + where["path"])
        other.get_by_test_id("scan-sounds").uncheck()
        expect(box).not_to_be_checked()
        assert_page_clean(other)
        other.close()
    assert [(n["freq"], n["cancelled"]) for n in notes(pg)] == [
        (494, False), (440, True), (392, True), (988, True)]

    pg.evaluate("window.__audio.notes = []")
    box.check()
    assert wait_for_sounds(pg) == ["done"]
    assert sounds(pg) == [("done", 200, 300)]  # the sample, with no old rest to wait for


# --- every status, and the choice cards -----------------------------------------

# Written out here, not read from app.js: the design's table.
_DONE = {"added", "restored", "copy_added", "wishlisted", "promoted", "checked_out",
         "returned", "moved", "confirmed", "relocated", "found", "marked_read"}
_LOOK = {"duplicate", "already_checked_out", "not_checked_out", "in_trash",
         "legacy_ambiguous", "legacy_incomplete", "elsewhere", "periodical_confirm"}
_FAILED = {"not_found", "not_owned", "error"}
EXPECTED = {**dict.fromkeys(_DONE, "done"), **dict.fromkeys(_LOOK, "look"),
            **dict.fromkeys(_FAILED, "failed")}


def _film_choice(**over):
    ctx = dict(from_scan=True, status="film_choice", upc="025192107801",
               fallback_title="Dune", location_id="", mode="add", pick_action="/api/dvds/add",
               results=[{"tmdb_id": 1, "title": "Dune", "kind": "movie", "publish_year": 1984},
                        {"tmdb_id": 2, "title": "Dune", "kind": "movie", "publish_year": 2021}])
    ctx.update(over)
    return template_env().get_template("fragments/dvd_search_results.html").render(**ctx)


def _board_game_choice():
    return template_env().get_template("fragments/board_game_search_results.html").render(
        from_scan=True, upc="025192107801", location_id="", mode="add",
        results=[{"bgg_id": 1, "title": "Catan", "publish_year": 1995},
                 {"bgg_id": 2, "title": "Catan Junior", "publish_year": 2007}])


def _music_choice():
    return template_env().get_template("fragments/music_scan_choices.html").render(
        status="music_choice", upc="025192107801", location_id="", mode="add",
        pick_action="/api/music/scan-add", media_types={},
        releases=[{"musicbrainz_release_id": "a", "title": "Kind of Blue"},
                  {"musicbrainz_release_id": "b", "title": "Kind of Blue (reissue)"}])


def test_every_status_has_its_sound(sounds_at):
    assert set(EXPECTED) == set(_STATUS_CASES), "a status has no sound written for it"
    pg = sounds_at(PAGES["scan"])
    cards = {status: _render_status_card(status, **case)
             for status, case in _STATUS_CASES.items()}
    cards.update(film_choice=_film_choice(), board_game_choice=_board_game_choice(),
                 music_choice=_music_choice())
    heard = pg.evaluate(
        """(cards) => Object.fromEntries(Object.entries(cards).map(([status, html]) =>
            [status, scanSoundFor(scanCardOutcome(scanReplyCard(html)))]))""", cards)
    assert heard == {**EXPECTED, "film_choice": "look", "board_game_choice": "look",
                     "music_choice": "look"}
    assert pg.evaluate("scanSoundFor(null)") == "failed"


# --- order and ownership ----------------------------------------------------------

def _camera_scan_unawaited(pg, where):
    """Not returned to evaluate, which would wait for a held reply (G246)."""
    pg.evaluate(
        """([name, code]) => {
            Alpine.$data(document.querySelector(`[x-data="${name}"]`)).onScan(code);
        }""", [where["data"], CODE])


def _hold(pg, glob):
    held = []
    pg.route(glob, lambda route: held.append(route))
    return held


def _until(pg, what, test, limit=10_000):
    waited = 0
    while not test() and waited < limit:
        pg.wait_for_timeout(50)
        waited += 50
    assert test(), what


def _until_notes(pg, count):
    _until(pg, f"{count} notes were never played",
           lambda: len(notes(pg)) >= count)


def test_two_replies_out_of_order_play_in_arrival_order(sounds_at, where):
    """The fake clock stands still, so the second sound can only wait for the first."""
    pg = sounds_at(where)
    held = _hold(pg, "**" + where["api"])
    _gesture(pg)
    _camera_scan_unawaited(pg, where)
    _until(pg, "the camera scan was never sent", lambda: len(held) == 1)
    _type(pg, where)
    _until(pg, "the typed scan was never sent", lambda: len(held) == 2)

    # The typed scan is answered first, with a different outcome from the camera's.
    held[1].fulfill(content_type="text/html", body=_card("duplicate"))
    assert wait_for_sounds(pg) == ["look"]
    held[0].fulfill(content_type="text/html", body=_card("added"))
    _until_notes(pg, 3)
    pg.wait_for_timeout(300)
    # look: 0-310 ms, then its 150 ms rest, then done. A sound that did not wait
    # for the first would start at 0.
    assert sounds(pg) == [("look", 0, 310), ("done", 460, 560)]


def test_a_sound_belongs_to_its_own_answer(sounds_at, where):
    """Two htmx requests in flight at once: a scan, and the Restore on an older card."""
    pg = sounds_at(where)
    _answer(pg, where, _render_status_card("in_trash", **_STATUS_CASES["in_trash"]))
    _type(pg, where)
    expect(pg.locator(f"{where['list']} [data-scan-status=in_trash]")).to_have_count(1)
    expect(pg.locator(".htmx-added")).to_have_count(0)
    wait_for_sounds(pg)
    pg.evaluate("window.__audio.notes = []")
    audio(pg, time=100)

    scans = _hold(pg, "**" + where["api"])
    restores = _hold(pg, "**/api/trash/items/7/restore")
    _type(pg, where)
    _until(pg, "the scan was never sent", lambda: len(scans) == 1)
    pg.get_by_test_id("scan-restore-from-trash").click()
    _until(pg, "the restore was never sent", lambda: len(restores) == 1)

    # The scan's card goes in at the top, and the restore's replaces the old card
    # lower down. The restore's sound must come from the restore's reply.
    scans[0].fulfill(content_type="text/html", body=_card("duplicate"))
    assert wait_for_sounds(pg) == ["look"]
    restores[0].fulfill(content_type="text/html", body=_card("restored"))
    _until_notes(pg, 3)
    pg.wait_for_timeout(300)
    assert [s[0] for s in sounds(pg)] == ["look", "done"]


# --- a scan that comes back without a card ---------------------------------------

def _lose(pg, where, trouble):
    if trouble == "expired":
        pg.context.clear_cookies()
    elif trouble == "500":
        pg.route("**" + where["api"], lambda route: route.fulfill(status=500, body=""))
    else:
        pg.route("**" + where["api"], lambda route: route.abort("failed"))


@pytest.mark.parametrize("path, trouble", [
    ("typed", "no_reply"), ("typed", "500"), ("typed", "expired"),
    ("camera", "500"), ("camera", "expired")])
def test_a_scan_without_a_card_plays_failed_once(sounds_at, where, path, trouble):
    pg = sounds_at(where)
    _lose(pg, where, trouble)
    if path == "typed":
        _type(pg, where)
    else:
        _gesture(pg)
        _on_scan(pg, where)
    assert wait_for_sounds(pg) == ["failed"]
    assert sounds(pg) == [("failed", 0, 620)]


# --- what a card does next --------------------------------------------------------

def _open_card(pg, where, card):
    """Scan to `card`, let it settle, and clear the recorder for what follows."""
    _answer(pg, where, card)
    _type(pg, where)
    expect(pg.locator(f"{where['list']} .scan-result")).to_have_count(1)
    expect(pg.locator(".htmx-added")).to_have_count(0)  # htmx has bound the card (G189)
    wait_for_sounds(pg)
    pg.unroute("**" + where["api"])
    pg.evaluate("window.__audio.notes = []")
    audio(pg, time=100)


def _placed(pg_where, status="moved"):
    return template_env().get_template("fragments/shelf_fill_result.html").render(
        status=status, title="Dune", authors="Frank Herbert", item_id=7, media_type="book",
        location_name="Scan Failures Shelf", location_id=1, position_order=1,
        newly_added=True, summary={"total": 1, "placed": 1, "next_position": 2},
        render_oob_summary=True)


def _scan_card(status, **over):
    return _render_status_card(status, **{**_STATUS_CASES.get(status, {}), **over})


# name -> (card the scan answers with, button, url, kind of the reply on Scan,
#          on Shelf Fill)
def _followups(where):
    shelf_fill = where is PAGES["shelf_fill"]
    pick = "/api/shelf-fill/film-pick" if shelf_fill else "/api/dvds/add"
    film_reply = (_placed(where) if shelf_fill
                  else _scan_card("added"))
    return {
        "restore": (_scan_card("in_trash"), "scan-restore-from-trash",
                    "/api/trash/items/7/restore", _scan_card("restored"), "done"),
        "another_copy": (_scan_card("duplicate", owned=True, isbn=CODE), "scan-add-copy",
                         "/api/items/7/scan-copy", _scan_card("copy_added"), "done"),
        "save_anyway": (_scan_card("not_found", isbn=CODE), "save-unresolved",
                        "/api/items/manual", _scan_card("added"),
                        "look" if shelf_fill else "done"),
        "film_pick": (_film_choice(pick_action=pick), None, pick, film_reply, "done"),
        "board_game_pick": (_board_game_choice(), None, "/api/board-games/add",
                            _scan_card("added"), "look" if shelf_fill else "done"),
    }


@pytest.mark.parametrize("name", ["restore", "another_copy", "save_anyway",
                                  "film_pick", "board_game_pick"])
@pytest.mark.parametrize("reply", ["routed", "404"])
def test_a_card_follow_up_plays_its_own_sound(sounds_at, where, name, reply):
    card, testid, url, body, kind = _followups(where)[name]
    pg = sounds_at(where)
    _open_card(pg, where, card)
    if reply == "404":
        pg.route("**" + url, lambda route: route.fulfill(status=404, body=""))
        kind = "failed"
    else:
        pg.route("**" + url,
                 lambda route: route.fulfill(content_type="text/html", body=body))
    button = (pg.get_by_test_id(testid) if testid
              else pg.locator(f"{where['list']} .scan-result form button[type=submit]").first)
    button.click()
    assert wait_for_sounds(pg) == [kind]
    assert sounds(pg)[0][1] == 100_000  # after the fake clock's own time, not the old rest


@pytest.mark.parametrize("name, kind", [("save_anyway", "look"), ("restore", "done")])
def test_a_restored_item_on_shelf_fill_still_needs_its_place(sounds_at, name, kind):
    """Save anyway can bring an item back from Trash without filing it on the shelf.
    Restore asks only for the item, so the same card is done there."""
    where = PAGES["shelf_fill"]
    card, testid, url, _, _ = _followups(where)[name]
    pg = sounds_at(where)
    _open_card(pg, where, card)
    pg.route("**" + url, lambda route: route.fulfill(
        content_type="text/html", body=_scan_card("restored")))
    pg.get_by_test_id(testid).click()
    assert wait_for_sounds(pg) == [kind]


def test_an_unplaced_card_needs_a_look(sounds_at):
    where = PAGES["shelf_fill"]
    card = template_env().get_template("fragments/shelf_fill_unplaced.html").render(
        status="added", title="Dune", authors="Frank Herbert", item_id=7,
        media_type="book", cover_path="", summary=None,
        reason="Shelf could not save its place on the shelf.")
    pg = sounds_at(where)
    _answer(pg, where, card)
    _type(pg, where)
    assert wait_for_sounds(pg) == ["look"]
    audio(pg, time=100)
    _gesture(pg)
    _on_scan(pg, where)
    _until_notes(pg, 4)
    pg.wait_for_timeout(300)
    assert [s[0] for s in sounds(pg)] == ["look", "look"]


# --- silence ----------------------------------------------------------------------

def _then_a_scan_that_plays(pg, where):
    """Proof that the recorder was listening: one scan, and it is heard."""
    pg.evaluate("window.__audio.notes = []")
    audio(pg, time=100)
    _answer(pg, where, _card("added"))
    _type(pg, where)
    assert wait_for_sounds(pg) == ["done"]


def test_a_title_search_add_is_silent(sounds_at):
    where = PAGES["scan"]
    pg = sounds_at(where)
    results = template_env().get_template("fragments/book_search_results.html").render(
        media_type="book", query="dune",
        results=[{"title": "Dune", "authors": "Frank Herbert", "isbn": CODE}])
    pg.route("**/api/title-search**",
             lambda route: route.fulfill(content_type="text/html", body=results))
    pg.route("**/api/books/add",
             lambda route: route.fulfill(content_type="text/html", body=_card("added")))
    pg.locator("#title-search-input").press_sequentially("dune")  # keyup (G216)
    add = pg.locator("#title-search-results").get_by_role("button", name="Add", exact=True)
    expect(add).to_be_visible()
    expect(pg.locator(".htmx-added")).to_have_count(0)  # htmx has bound the form (G189)
    add.click()
    expect(pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    pg.wait_for_timeout(300)
    assert sounds(pg) == []
    _then_a_scan_that_plays(pg, where)


def test_add_by_hand_is_silent(sounds_at):
    where = PAGES["scan"]
    pg = sounds_at(where)
    pg.route("**/api/items/manual",
             lambda route: route.fulfill(content_type="text/html", body=_card("added")))
    pg.locator("[data-manual-toggle]").click()
    panel = pg.locator("[data-manual-host=panel]")
    panel.locator("input[name=title]").fill("Dune")
    panel.locator("button[type=submit]").click()
    expect(pg.locator("#scan-results [data-scan-status=added]")).to_have_count(1)
    pg.wait_for_timeout(300)
    assert sounds(pg) == []
    _then_a_scan_that_plays(pg, where)


def test_a_star_on_a_marked_read_card_is_silent(sounds_at):
    where = PAGES["scan"]
    pg = sounds_at(where)
    _open_card(pg, where, _scan_card("marked_read"))
    stars = template_env().get_template("fragments/rating_control.html").render(
        item={"id": 7, "rating": 8})
    pg.route("**/api/items/7/rating",
             lambda route: route.fulfill(content_type="text/html", body=stars))
    pg.locator("[data-rating-control] button").nth(7).click()
    expect(pg.locator("[data-rating-control] [data-star-fill]")).to_have_count(4)
    pg.wait_for_timeout(300)
    assert sounds(pg) == []
    _then_a_scan_that_plays(pg, where)


@pytest.mark.parametrize("mode, said", [("Lend", "Select a borrower first"),
                                        ("Move", "Select a location first")])
def test_a_scan_refused_for_a_missing_borrower_or_location_is_silent(sounds_at, mode, said):
    where = PAGES["scan"]
    pg = sounds_at(where)
    refused = _hold(pg, "**" + where["api"])
    pg.get_by_role("button", name=mode, exact=True).click()
    _type(pg, where)
    _gesture(pg)
    _on_scan(pg, where)
    assert [t[0] for t in _toasts(pg)] == [said, said]
    assert refused == []
    assert sounds(pg) == []
    pg.unroute("**" + where["api"])
    pg.get_by_role("button", name="Add", exact=True).click()
    _then_a_scan_that_plays(pg, where)


# --- a context that is not running --------------------------------------------------

def test_a_sound_due_while_the_context_is_not_running_is_dropped(sounds_at, where):
    pg = sounds_at(where)
    held = _hold(pg, "**" + where["api"])
    audio(pg, resumeWorks=False)
    _type(pg, where)
    _until(pg, "the scan was never sent", lambda: len(held) == 1)
    held[0].fulfill(content_type="text/html", body=_card("added"))
    expect(pg.locator(f"{where['list']} [data-scan-status=added]")).to_have_count(1)
    pg.wait_for_timeout(300)
    assert sounds(pg) == []
    assert pg.evaluate("window.__audio.state") == "suspended"

    audio(pg, resumeWorks=True)
    _gesture(pg)  # the later key runs the context
    _until(pg, "the context never resumed",
           lambda: pg.evaluate("window.__audio.state") == "running")
    pg.wait_for_timeout(300)
    assert sounds(pg) == []  # not queued: it would seem to answer another scan

    pg.unroute("**" + where["api"])
    _then_a_scan_that_plays(pg, where)


# --- storage that refuses --------------------------------------------------------------

_NO_STORAGE = """
(function () {
    var get = Storage.prototype.getItem, set = Storage.prototype.setItem;
    Storage.prototype.getItem = function (key) {
        if (key === 'shelf_scan_sounds') throw new Error('storage refused');
        return get.apply(this, arguments);
    };
    Storage.prototype.setItem = function (key, value) {
        if (key === 'shelf_scan_sounds') throw new Error('storage refused');
        return set.apply(this, arguments);
    };
})();
"""


def test_the_switch_works_where_storage_refuses(sounds_at, where):
    pg = sounds_at(where)
    pg.add_init_script(_NO_STORAGE)
    pg.reload()
    pg.wait_for_load_state("networkidle")
    box = pg.get_by_test_id("scan-sounds")
    expect(box).to_be_checked()
    _then_a_scan_that_plays(pg, where)

    box.uncheck()
    expect(box).not_to_be_checked()
    pg.evaluate("window.__audio.notes = []")
    _type(pg, where)
    expect(pg.locator(f"{where['list']} [data-scan-status=added]")).to_have_count(2)
    pg.wait_for_timeout(300)
    assert sounds(pg) == []

    box.check()
    expect(box).to_be_checked()
    assert wait_for_sounds(pg) == ["done"]  # the sample
    _then_a_scan_that_plays(pg, where)


# --- the scan form stays what it was ---------------------------------------------------

def test_the_switch_is_not_a_field_of_the_scan_form(sounds_at, where):
    pg = sounds_at(where)
    posted = []

    def answer(route):
        posted.append(route.request.post_data or "")
        route.fulfill(content_type="text/html", body=_card("added"))

    pg.route("**" + where["api"], answer)
    assert pg.evaluate("document.getElementById('scan-sounds').form") is None
    pg.get_by_test_id("scan-sounds").uncheck()
    _type(pg, where)
    expect(pg.locator(f"{where['list']} [data-scan-status=added]")).to_have_count(1)
    assert posted and f"isbn={CODE}" in posted[0]
    assert "sound" not in posted[0].lower()
    expect(pg.locator(where["field"])).to_be_focused()
    expect(pg.locator(where["field"])).to_have_value("")


def test_the_scan_mode_survives_a_reload(sounds_at):
    pg = sounds_at(PAGES["scan"])
    pg.get_by_role("button", name="Wishlist", exact=True).click()
    expect(pg.locator("#scan-mode")).to_have_value("wishlist")
    pg.reload()
    pg.wait_for_load_state("networkidle")
    expect(pg.locator("#scan-mode")).to_have_value("wishlist")
