"""The feature guide: three questions, the preview, saving it, and who may."""

import html
import re

import pytest

from app import features
from app.config import MEDIA_TYPES
from app.features import FEATURES, feature_enabled
from app.services.setup_guide import OPTIONAL_KEYS
from tests.conftest import _insert_borrower, _insert_item
from tests.test_base_path_render import _escapes
from tests.test_features_gate import off

GUIDE = "/settings/guide"
DONE = "/settings/guide/done"


def _get(client, **params):
    resp = client.get(GUIDE, params=params)
    assert resp.status_code == 200
    return resp.text


def _checked(page, prefix):
    """The test ids of the ticked inputs that start with `prefix`."""
    inputs = re.findall(r"<input\b[^>]*>", page)
    ids = {re.search(r'data-testid="([^"]*)"', i).group(1) for i in inputs
           if "checked" in re.sub(r'class="[^"]*"', "", i) and "data-testid" in i}
    return {i.removeprefix(prefix) for i in ids if i.startswith(prefix)}


def _row(page, key):
    """One feature's row in the preview, up to the next row, the next group or the form's end."""
    m = re.search(rf'<div data-testid="guide-row-{key}".*?(?=<div data-testid="guide-row-|<div role="group"|</form>)', page, re.S)
    assert m, f"no row for {key}"
    return m.group(0)


def _piece(markup, testid):
    """(class list, text) of one marked span, or None."""
    m = re.search(rf'<span data-testid="{testid}" class="([^"]*)">(.*?)</span>', markup, re.S)
    return (m.group(1).split(), html.unescape(m.group(2)).strip()) if m else None


def _count(page):
    return html.unescape(re.search(r'data-testid="guide-change-count"[^>]*>(.*?)</p>', page, re.S).group(1)).strip()


def _settings_rows():
    from app.database import get_db
    with get_db() as db:
        return [tuple(r) for r in db.execute("SELECT key, value FROM settings ORDER BY key")]


def _save(key, value):
    from app.database import get_db, set_setting
    with get_db() as db:
        set_setting(db, key, value)


def _on_keys(page):
    return _checked(page, "guide-box-")


# --- The questions ---


def test_without_answers_it_shows_the_form_and_no_preview(admin_client):
    page = _get(admin_client)
    assert 'data-testid="guide-show"' in page
    assert 'data-testid="guide-preview"' not in page
    assert _checked(page, "guide-detail-") == {"simple"}


def test_without_answers_the_form_describes_the_switches_in_use(admin_client):
    off(*(k for k in FEATURES if k not in ("lending", "music")))
    page = _get(admin_client)
    assert _checked(page, "guide-own-") == {"book", "vinyl", "cassette", "cd", "digital_music"}
    assert _checked(page, "guide-want-") == {"lend"}


@pytest.mark.parametrize("go,shown", [("1", True), ("yes", True), ("", False), (" ", False)])
def test_any_non_blank_go_means_answered(admin_client, go, shown):
    assert ('data-testid="guide-preview"' in _get(admin_client, go=go, own="book")) is shown


def test_the_answers_stay_chosen_beside_the_preview(admin_client):
    page = _get(admin_client, go="1", own=["book", "cd"], want=["lend", "abs"], detail="simple")
    assert _checked(page, "guide-own-") == {"book", "cd"}
    assert _checked(page, "guide-want-") == {"lend", "abs"}
    assert _checked(page, "guide-detail-") == {"simple"}
    assert _on_keys(page) == {"lending", "abs_sync", "music"}
    # The save form carries the same media for the page that follows it.
    form = page[page.index('<form method="post" action="/settings/guide"'):]
    assert re.findall(r'name="own" value="([^"]*)"', form) == ["book", "cd"]
    assert re.findall(r'name="shown" value="([^"]*)"', form) == (
        [k for k in FEATURES if k in _on_keys(page)] + [k for k in FEATURES if k not in _on_keys(page)]
    )


def test_each_group_of_media_is_named_for_a_screen_reader(admin_client):
    page = _get(admin_client, go="1", own="book")
    named = re.findall(r'role="group" aria-labelledby="([^"]*)"', page)
    assert len(named) == len(set(named)) > 2
    for group_id in named:
        assert page.count(f'id="{group_id}"') == 1


@pytest.mark.parametrize("params", [
    {"own": "spaceship"},
    {"want": "spaceship"},
    {"detail": "spaceship"},
    {"own": "", "want": "", "detail": ""},
    {"own": ["spaceship"] * 200, "want": ["lend"] * 200},
    {"own": '"><script>spaceship</script>', "want": "<b>spaceship", "detail": '"spaceship'},
])
def test_junk_answers_are_ignored(admin_client, params):
    page = _get(admin_client, go="1", **params)
    assert "spaceship" not in page
    assert _checked(page, "guide-detail-") == {"everyday"}


# --- The preview ---


def test_looking_writes_nothing(admin_client):
    off("journal", "share")
    _save("tmdb_api_key", "")
    before = _settings_rows()
    _get(admin_client)
    _get(admin_client, go="1", own=["book", "dvd"], want="lend", detail="all")
    assert _settings_rows() == before


def test_half_of_a_task_is_proposed_off_and_counted(admin_client):
    off(*(k for k in FEATURES if k != "stats"))
    page = _get(admin_client, go="1", own="book", detail="simple")
    assert "stats" not in _on_keys(page)
    classes, text = _piece(_row(page, "stats"), "guide-change-stats")
    assert text == "Now on" and "group-has-checked/row:hidden" in classes and "hidden" not in classes
    assert _count(page) == "1 switch would change."


def test_a_feature_that_is_off_is_marked_while_its_box_is_ticked(admin_client):
    off("lending")
    classes, text = _piece(_row(_get(admin_client, go="1", want="lend"), "lending"), "guide-change-lending")
    assert text == "Now off" and "hidden" in classes and "group-has-checked/row:inline" in classes


def test_the_count_says_when_nothing_would_change(admin_client):
    off(*(k for k in FEATURES if k != "lending"))
    page = _get(admin_client, go="1", own="book", want="lend", detail="simple")
    assert _count(page) == "This is what you have now. No switch would change."


def test_the_count_is_the_number_of_rows_that_differ(admin_client):
    off("lending", "series")
    page = _get(admin_client, go="1", own="book", want=["lend", "series"], detail="simple")
    turned_off = len(FEATURES) - 2
    assert _count(page) == f"{turned_off + 2} switches would change."


def test_no_feature_suggested_still_fills_the_on_group(admin_client):
    page = _get(admin_client, go="1", own="book", detail="simple")
    assert _on_keys(page) == set()
    assert "None of the optional features." in page


def test_each_row_gives_its_reason(admin_client):
    page = _get(admin_client, go="1", own=["book", "cd"], want="lend", detail="all")
    for key, words in (("lending", "You picked: Lend things to friends and family"), ("music", "For what you own"),
                       ("series", "An everyday extra"), ("share", "Fits what you own"),
                       ("romm", "Not needed for what you picked")):
        assert words in _row(page, key), key


def test_active_share_links_are_named_where_sharing_would_go_off(admin_client, db):
    for token in ("one", "two"):
        db.execute("INSERT INTO share_links (token, scope) VALUES (?, 'collection')", (token,))
    db.commit()
    page = _get(admin_client, go="1", own="book", detail="simple")
    classes, text = _piece(_row(page, "share"), "guide-loss-share")
    assert text == "2 active share links stop working for the people you sent them to."
    assert "group-has-checked/row:hidden" in classes
    off("share")
    assert _piece(_row(_get(admin_client, go="1"), "share"), "guide-loss-share") is None


def test_the_lending_warning_does_not_depend_on_this_librarys_loans(admin_client, db):
    """The loan is in a second library and the active one is empty."""
    from app import household
    from app.database import get_db
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    db.commit()
    with household.household_scope(2), get_db() as other:
        item = _insert_item(other, title="Lent elsewhere", household_id=2)
        borrower = other.execute("INSERT INTO borrowers (name, household_id) VALUES ('Pat', 2)").lastrowid
        other.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (item, borrower))
    with household.household_scope(2):
        assert FEATURES["lending"].probes[0]()[0] == 1
    everywhere = "Turning off Lending pauses overdue reminders in every library."

    _classes, text = _piece(_row(_get(admin_client, go="1"), "lending"), "guide-loss-lending")
    assert text == everywhere

    item = _insert_item(db, title="Lent here", isbn="9780306406157")
    db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (item, _insert_borrower(db)))
    db.commit()
    classes, text = _piece(_row(_get(admin_client, go="1"), "lending"), "guide-loss-lending")
    assert text.startswith(everywhere) and "1 open loan to 1 borrower" in text
    assert "group-has-checked/row:hidden" in classes

    off("lending")
    assert _piece(_row(_get(admin_client, go="1"), "lending"), "guide-loss-lending") is None


# --- What a feature needs ---


def test_an_env_only_token_reads_works_now(admin_client, monkeypatch):
    row = _row(_get(admin_client, go="1", want="hardcover"), "hardcover")
    assert "Free to set up" in row and "Needs a free Hardcover token." in row
    assert 'href="/settings?tab=integrations#hardcover_token"' in row
    monkeypatch.setenv("HARDCOVER_TOKEN", "env-only")
    row = _row(_get(admin_client, go="1", want="hardcover"), "hardcover")
    assert "Works now" in row
    assert "Needs a free Hardcover token." not in row and "Set it up" not in row


def test_valuation_is_ready_when_the_key_it_shares_is_saved(admin_client, monkeypatch):
    row = _row(_get(admin_client, go="1", want="worth"), "valuation")
    assert "May cost money" in row and 'href="/settings?tab=integrations#isbndb_api_key"' in row
    monkeypatch.setenv("ISBNDB_API_KEY", "env-only")
    row = _row(_get(admin_client, go="1", want="worth"), "valuation")
    assert "Works now" in row and "Set it up" not in row


@pytest.mark.parametrize("saved", [False, True])
def test_alert_features_say_what_a_key_does_not_settle(admin_client, monkeypatch, saved):
    if saved:
        monkeypatch.setenv("HARDCOVER_TOKEN", "env-only")
        monkeypatch.setenv("ISBNDB_API_KEY", "env-only")
    page = _get(admin_client, go="1", want=["prices", "volumes"])
    for key in ("price_alerts", "release_radar"):
        assert "Alerts go to a notification URL." in _row(page, key)
    assert "Also needs Hardcover on, and Series to add watches." in _row(page, "release_radar")
    assert page.count("Alerts go to a notification URL.") == 2


def test_an_optional_key_is_listed_until_it_is_saved(admin_client, monkeypatch):
    page = _get(admin_client, go="1", own="dvd")
    keys = page[page.index('data-testid="guide-keys"'):]
    # The name a reader sees, not the one the link keeps for a screen reader.
    assert re.search(r'<p class="font-medium">TMDb</p>', keys)
    assert 'href="/settings?tab=integrations#tmdb_api_key"' in keys
    assert "IGDB" not in keys
    monkeypatch.setenv("TMDB_API_KEY", "env-only")
    assert 'data-testid="guide-keys"' not in _get(admin_client, go="1", own="dvd")


def test_a_key_of_two_parts_needs_both(admin_client):
    _save("igdb_client_id", "half")
    page = _get(admin_client, go="1", own="video_game")
    assert "IGDB" in page[page.index('data-testid="guide-keys"'):]


def test_the_discogs_sentence_names_music(admin_client):
    page = _get(admin_client, go="1", own="cd")
    keys = page[page.index('data-testid="guide-keys"'):]
    assert html.escape(next(k.text for k in OPTIONAL_KEYS if k.name == "Discogs")) in keys
    assert "With Music on" in keys


# --- Saving ---


def _post(client, **data):
    return client.post(GUIDE, data=data, follow_redirects=False)


def _enabled():
    return {k for k in FEATURES if feature_enabled(k)}


def _flag_rows():
    return {k: v for k, v in _settings_rows() if k.startswith("feature.")}


def test_the_preview_offers_to_save(admin_client):
    page = _get(admin_client, go="1", own="book")
    form = page[page.index('<form method="post" action="/settings/guide"'):]
    form = form[:form.index("</form>")]
    assert re.search(r'<button type="submit" data-testid="guide-save"[^>]*>Save these features</button>', form)
    assert "You can change any box before you save." in form
    assert 'data-testid="guide-save"' not in _get(admin_client)


def test_saving_writes_the_boxes_as_sent(admin_client):
    off("store", "komga")
    resp = _post(admin_client, shown=["lending", "series", "store"], on=["store", "lending"],
                 own=["cd", "spaceship", "book", "cd"])
    assert resp.status_code == 303
    assert resp.headers["location"] == "/settings/guide/done?own=book&own=cd"
    # Komga keeps its row, and the features that had none still have none.
    assert _flag_rows() == {"feature.lending": "1", "feature.series": "0", "feature.store": "1",
                            "feature.komga": "0"}


def _form_data(page):
    """What a browser would send for the save form: each hidden input and each
    ticked box, by its own name and value."""
    form = page[page.index('<form method="post" action="/settings/guide"'):]
    data = {}
    for tag in re.findall(r"<input\b[^>]*>", form[:form.index("</form>")]):
        bare = re.sub(r'class="[^"]*"', "", tag)
        kind, name, value = (re.search(rf'\b{a}="([^"]*)"', bare).group(1) for a in ("type", "name", "value"))
        if "disabled" not in bare and (kind == "hidden" or re.search(r"\bchecked\b", bare)):
            data.setdefault(name, []).append(value)
    return data


def test_saving_the_preview_unchanged_gives_what_it_suggests(admin_client):
    page = _get(admin_client, go="1", own=["book", "cd"], want=["lend", "abs"], detail="simple")
    data = _form_data(page)
    assert data["shown"] and sorted(data["shown"]) == sorted(FEATURES)
    resp = _post(admin_client, **data)
    assert resp.headers["location"] == DONE + "?own=book&own=cd"
    assert _enabled() == {"lending", "abs_sync", "music"}


def test_every_box_clear_is_a_valid_save(admin_client):
    resp = _post(admin_client, shown=list(FEATURES))
    assert resp.status_code == 303 and resp.headers["location"] == DONE
    assert _enabled() == set()


@pytest.mark.parametrize("data", [
    {"shown": ["lending", "spaceship"], "on": ["lending"]},
    {"shown": ["lending", "series"], "on": ["series", "spaceship"]},
    {"shown": ["lending", ""]},
    {"shown": ["lending", "series"], "on": ["series", ""]},
    {"shown": ["lending"], "on": ["lending", "series"]},
    {"on": ["lending"]},
    {"own": ["book"]},
    {},
])
def test_a_bad_save_writes_nothing(admin_client, data):
    off("lending", "komga")
    before = _settings_rows()
    assert _post(admin_client, **data).status_code == 400
    assert _settings_rows() == before


def test_saving_touches_nothing_but_the_switches(admin_client, db):
    admin_client.post("/api/settings", data={"tmdb_api_key": "kept-secret"})
    item = _insert_item(db, title="Lent")
    db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (item, _insert_borrower(db)))
    db.execute("INSERT INTO share_links (token, scope) VALUES ('one', 'collection')")
    db.commit()

    def others():
        counts = [db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("items", "share_links", "checkouts")]
        return counts, [r for r in _settings_rows() if not r[0].startswith("feature.")]

    before = others()
    # The stored bytes: the key is encrypted, so it must not read as typed.
    assert dict(before[1])["tmdb_api_key"] not in ("", "kept-secret")
    assert before[0] == [1, 1, 1]
    _post(admin_client, shown=list(FEATURES), own="dvd")
    assert _enabled() == set()
    assert others() == before


def test_a_failed_write_changes_no_switch(admin_client, monkeypatch):
    off("komga")
    before, real, calls = _settings_rows(), features.set_feature_enabled, []

    def third_fails(db, key, enabled):
        calls.append(key)
        if len(calls) == 3:
            raise RuntimeError("disk full")
        real(db, key, enabled)

    monkeypatch.setattr(features, "set_feature_enabled", third_fails)
    with pytest.raises(RuntimeError):
        _post(admin_client, shown=list(FEATURES))
    assert len(calls) == 3
    assert _settings_rows() == before
    assert _enabled() == set(FEATURES) - {"komga"}


def test_the_next_request_sees_the_new_switches(admin_client):
    nav_link = 'href="/series"'
    assert feature_enabled("series") and nav_link in admin_client.get("/browse").text
    _post(admin_client, shown=["series"])
    assert not feature_enabled("series") and nav_link not in admin_client.get("/browse").text
    _post(admin_client, shown=["series"], on=["series"])
    assert feature_enabled("series") and nav_link in admin_client.get("/browse").text


@pytest.mark.parametrize("keys,profile", [
    (sorted(features.profile_keys("standard")), "standard"),
    (["lending"], "custom"),
])
def test_the_features_card_names_what_was_saved(admin_client, keys, profile):
    _post(admin_client, shown=list(FEATURES), on=keys)
    assert f'data-profile-current="{profile}"' in admin_client.get("/settings").text


# --- After saving ---


def _done(client, *on, own=()):
    """The last page with exactly `on` switched on."""
    off(*(k for k in FEATURES if k not in on))
    resp = client.get(DONE, params={"own": list(own)})
    assert resp.status_code == 200
    return resp.text


def _setup_links(page):
    """Each "Set it up" link: (address, what it names)."""
    return re.findall(r'<a href="([^"]*)"[^>]*>Set it up<span class="sr-only">: ([^<]*)</span>', page)


_HARDCOVER = "/settings?tab=integrations#hardcover_token"
_ISBNDB = "/settings?tab=integrations#isbndb_api_key"
_DISCOGS = "/settings?tab=integrations#discogs_token"


def test_an_owner_is_offered_all_three_tasks(admin_client):
    page = _done(admin_client, "lending", "hardcover")
    assert "Your choice is saved" in page and "2 optional features are on." in page
    for testid, address in (("guide-next-scan", "/scan"),
                            ("guide-next-import", "/settings?tab=data#import-export")):
        assert f'<a href="{address}" data-testid="{testid}"' in page
    assert _setup_links(page) == [(_HARDCOVER, "Hardcover")]


def test_a_server_admin_who_is_a_viewer_is_offered_only_the_services(server_admin_viewer_client):
    page = _done(server_admin_viewer_client, "hardcover")
    assert 'data-testid="guide-next-connect"' in page
    assert "guide-next-scan" not in page and "guide-next-import" not in page


def test_a_member_who_is_a_server_admin_may_scan_but_not_import(client):
    from tests.conftest import _principal, signed_in
    page = _done(signed_in(client, _principal("adminmember", "editor", server_admin=True)))
    assert "guide-next-scan" in page and "guide-next-import" not in page


@pytest.mark.parametrize("on,words", [
    ((), "No optional feature is on. Scan and Browse are always there."),
    (("lending",), "1 optional feature is on."),
])
def test_the_last_page_counts_what_is_on(admin_client, on, words):
    page = _done(admin_client, *on)
    assert words in page
    assert 'data-testid="guide-next-connect"' not in page


def test_features_that_share_a_key_give_one_link(admin_client):
    page = _done(admin_client, "series", "hardcover", "release_radar", "valuation", "price_alerts")
    assert _setup_links(page) == [(_ISBNDB, "Valuation, Price alerts"),
                                  (_HARDCOVER, "Hardcover, Release radar")]


def test_valuation_alone_asks_for_its_key_until_it_is_saved(admin_client, monkeypatch):
    assert _setup_links(_done(admin_client, "valuation")) == [(_ISBNDB, "Valuation")]
    monkeypatch.setenv("ISBNDB_API_KEY", "env-only")
    page = _done(admin_client, "valuation")
    assert _setup_links(page) == [] and 'data-testid="guide-next-connect"' not in page


def test_a_feature_that_is_off_asks_for_nothing(admin_client):
    assert _setup_links(_done(admin_client, "price_alerts")) == [(_ISBNDB, "Price alerts")]


def test_the_optional_keys_follow_the_media_in_the_address(admin_client):
    assert _setup_links(_done(admin_client)) == []
    assert _setup_links(_done(admin_client, own=["dvd", "spaceship"])) == [
        ("/settings?tab=integrations#tmdb_api_key", "TMDb")]


def test_discogs_is_offered_only_with_music_on(admin_client):
    from app.database import get_db
    off(*FEATURES)
    assert _setup_links(admin_client.get(DONE, params={"own": "cd"}).text) == []
    with get_db() as db:
        features.set_feature_enabled(db, "music", True)
    assert _setup_links(admin_client.get(DONE, params={"own": "cd"}).text) == [(_DISCOGS, "Discogs")]


@pytest.mark.parametrize("on,missing", [
    (("release_radar",), "Series, Hardcover"),
    (("release_radar", "series"), "Hardcover"),
    (("release_radar", "hardcover"), "Series"),
    (("release_radar", "series", "hardcover"), None),
    (("lending",), None),
])
def test_release_radar_says_what_it_still_needs_on(admin_client, on, missing):
    page = _done(admin_client, *on)
    note = re.search(r'data-testid="guide-radar-note"[^>]*>(.*?)</p>', page, re.S)
    if missing is None:
        assert note is None
    else:
        assert f"Off now: {missing}." in note.group(1) and 'href="/settings/guide"' in note.group(1)


def test_opening_the_last_page_writes_nothing(admin_client):
    off("journal")
    before = _settings_rows()
    assert admin_client.get(DONE, params={"own": ["dvd", "<b>spaceship"]}).status_code == 200
    assert _settings_rows() == before


# --- Who may open it, and how it is reached ---


_ROUTES = [("GET", GUIDE), ("POST", GUIDE), ("GET", DONE)]


@pytest.mark.parametrize("method,path", _ROUTES)
@pytest.mark.parametrize("fixture", ["owner_only_client", "editor_client", "viewer_client"])
def test_only_a_server_admin_may_use_it(request, fixture, method, path):
    client = request.getfixturevalue(fixture)
    before = _settings_rows()
    data = {"shown": "lending"} if method == "POST" else None
    resp = client.request(method, path, params={"go": "1"}, data=data, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/browse"
    assert _settings_rows() == before


@pytest.mark.parametrize("method,path", _ROUTES)
def test_a_signed_out_visitor_is_sent_to_sign_in(client, admin_user, method, path):
    before = _settings_rows()
    data = {"shown": "lending"} if method == "POST" else None
    resp = client.request(method, path, data=data, follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"] == "/login"
    assert _settings_rows() == before


def test_a_server_admin_who_is_only_a_viewer_may_open_it(server_admin_viewer_client):
    assert 'data-testid="guide-preview"' in _get(server_admin_viewer_client, go="1")


def test_the_features_card_links_to_the_guide(admin_client):
    page = admin_client.get("/settings").text
    assert re.search(r'<a href="/settings/guide" data-testid="features-guide-link"[^>]*>Help me choose</a>', page)


def test_every_address_carries_the_base_path(admin_client, with_base_path):
    page = _get(admin_client, go="1", own=["book", "dvd"], want="hardcover")
    assert _escapes(page) == []
    for address in ("/settings?tab=features", "/settings/guide#guide-preview", "/settings/guide",
                    "/settings?tab=integrations#hardcover_token", "/settings?tab=integrations#tmdb_api_key"):
        assert f'"{with_base_path}{address}"' in page, address


def test_every_address_on_the_last_page_carries_the_base_path(admin_client, with_base_path):
    page = _done(admin_client, "hardcover", "release_radar", own=["dvd"])
    assert _escapes(page) == []
    for address in ("/scan", "/settings?tab=data#import-export", "/settings/guide", _HARDCOVER,
                    "/settings?tab=integrations#tmdb_api_key"):
        assert f'"{with_base_path}{address}"' in page, address


# --- The update check ---


def _check_rows():
    return {k: v for k, v in _settings_rows() if k.startswith("update_check")}


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("answers", [
    {"detail": "simple"},
    {"own": ["book", "cd"], "want": ["lend", "abs"], "detail": "everyday"},
    {"own": list(MEDIA_TYPES), "detail": "all"},
])
def test_the_update_box_shows_what_is_saved_whatever_the_answers(admin_client, answers, on):
    if on:
        _save("update_check", "1")
    page = _get(admin_client, go="1", **answers)
    data = _form_data(page)
    assert data.get("updates") == (["1"] if on else None)
    assert data["updates_was"] == ["1" if on else "0"]
    group = page.split('data-testid="guide-updates"')[1].split("</form>")[0]
    assert ">Updates</h3>" in group and "Once a day Shelf asks GitHub for the newest version." in group


def test_the_update_box_is_not_counted(admin_client):
    page = _get(admin_client, go="1", detail="simple")
    _save("update_check", "1")
    assert _count(_get(admin_client, go="1", detail="simple")) == _count(page)


@pytest.mark.parametrize("on", [True, False])
def test_an_untouched_update_box_changes_nothing(admin_client, on):
    if on:
        _save("update_check", "1")
        _save("update_check_result", "ok")
    before = _check_rows()
    assert _post(admin_client, **_form_data(_get(admin_client, go="1"))).status_code == 303
    assert _check_rows() == before


def test_the_update_box_turns_the_check_on_and_off(admin_client):
    data = _form_data(_get(admin_client, go="1"))
    _post(admin_client, **{**data, "updates": "1"})
    assert _check_rows() == {"update_check": "1"}
    data = _form_data(_get(admin_client, go="1"))
    del data["updates"]
    _post(admin_client, **data)
    assert _check_rows() == {}


@pytest.mark.parametrize("was", [{}, {"updates_was": ""}, {"updates_was": "2"}, {"updates_was": "on"}])
@pytest.mark.parametrize("on, box", [(False, {"updates": "1"}), (True, {})])
def test_a_page_that_never_showed_the_box_changes_nothing(admin_client, was, on, box):
    if on:
        _save("update_check", "1")
    before = _check_rows()
    assert _post(admin_client, shown="lending", **was, **box).status_code == 303
    assert _check_rows() == before


@pytest.mark.parametrize("drawn_on", [True, False])
def test_an_old_page_does_not_undo_another_admins_change(admin_client, drawn_on):
    if drawn_on:
        _save("update_check", "1")
    data = _form_data(_get(admin_client, go="1"))
    admin_client.post("/settings/version/updates", data={} if drawn_on else {"updates": "1"})
    changed = _check_rows()
    assert changed == ({} if drawn_on else {"update_check": "1"})
    _post(admin_client, **data)
    assert _check_rows() == changed


def test_a_refused_save_leaves_the_update_check(admin_client):
    data = {"shown": "spaceship", "updates": "1", "updates_was": "0"}
    assert _post(admin_client, **data).status_code == 400
    assert _check_rows() == {}


# --- The trip list, off after an upgrade ---


def test_the_trip_task_opens_unticked_while_the_feature_is_off(admin_client):
    assert "trip" in _checked(_get(admin_client), "guide-want-")
    off("trip")
    page = _get(admin_client)
    assert "trip" not in _checked(page, "guide-want-")
    assert "Choose books for a trip and pack them" in page


def test_a_page_from_before_the_upgrade_leaves_the_trip_list_off(admin_client):
    off("trip")
    before = [key for key in FEATURES if key != "trip"]
    assert _post(admin_client, shown=before, on=before).status_code == 303
    assert not feature_enabled("trip")
    assert _post(admin_client, shown=["trip"], on=["trip"]).status_code == 303
    assert feature_enabled("trip")
