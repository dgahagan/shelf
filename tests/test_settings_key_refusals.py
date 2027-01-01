"""A key that no request can carry is refused when it is saved in Settings: which
field, why, and never the key. Nothing of that form is stored."""
import re
from urllib.parse import unquote

import pytest

from app import next_page
from app.crypto import SENSITIVE_KEYS, encrypt_value, get_encryption_key
from app.database import get_db, get_setting
from app.routers import settings as settings_router
from app.services import sendable, user_settings

HX = {"HX-Request": "true"}
MARK = "marker-typed-key"
LINE, CHAR, SPACE = f"{MARK}\nrest", f"{MARK}\u201d", f"{MARK} rest"
WHY = {LINE: "The key has a line break in it, so Shelf cannot send it. Copy it again.",
       CHAR: "The key has a character in it that Shelf cannot send. Copy it again.",
       SPACE: "The key has a space in it. It may have been a line break: a browser turns one "
              "into a space. Copy the key again in one piece."}
VISION = ("anthropic_api_key", "openai_api_key")
FIELDS = {
    "abs_token": "Audiobookshelf API Token",
    "isbndb_api_key": "ISBNdb API Key",
    "tmdb_api_key": "TMDb credential (API Key or Read Access Token)",
    "hardcover_token": "Hardcover Metadata token",
    "google_books_api_key": "Google Books API Key",
    "librarything_token": "LibraryThing API token",
    "igdb_client_id": "Twitch Client ID",
    "igdb_client_secret": "Twitch Client Secret",
    "bgg_api_token": "BGG API token",
    "gameupc_api_key": "GameUPC API key (optional)",
    "discogs_token": "Discogs Personal access token",
    "anthropic_api_key": "Anthropic API Key",
    "openai_api_key": "OpenAI API Key",
}
# Another field of the same form, which must not be stored either.
BESIDE = {"abs_token": ("abs_url", "http://abs.example"), "igdb_client_secret": ("igdb_client_id", "good-id"),
          "igdb_client_id": ("igdb_client_secret", "good-secret"), "bgg_api_token": ("gameupc_api_key", "good-key"),
          "gameupc_api_key": ("bgg_api_token", "good-token"),
          "anthropic_api_key": ("anthropic_vision_model", "m"), "openai_api_key": ("openai_vision_model", "m")}


def _form(key, **values):
    """The form that holds `key`. In the vision card its provider is the chosen one."""
    return ({"vision_provider": key.split("_")[0]} if key in VISION else {}) | values


def _url(key):
    return "/api/settings/vision" if key in VISION else "/api/settings"


def _rows():
    with get_db() as db:
        return dict(db.execute("SELECT key, value FROM settings").fetchall())


def _setting(key):
    with get_db() as db:
        return get_setting(db, key)


def _store(key, value):
    with get_db() as db:
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                   (key, encrypt_value(value, get_encryption_key())))


@pytest.fixture(autouse=True)
def _no_key_in_the_environment(monkeypatch):
    for key in (*FIELDS, "abs_url"):
        monkeypatch.delenv(key.upper(), raising=False)


def test_every_key_setting_is_covered():
    """Kavita has its own save, below. The notification address is no key: its own
    form checks it."""
    assert set(FIELDS) == set(settings_router._KEY_FIELDS) == SENSITIVE_KEYS - {"kavita_api_key", "notify_url"}


@pytest.mark.parametrize("bad", [LINE, CHAR, SPACE], ids=["line-break", "character", "space"])
@pytest.mark.parametrize("key", FIELDS)
def test_the_card_is_told_which_field_and_why_and_nothing_is_stored(admin_client, key, bad):
    form = _form(key, **dict([BESIDE.get(key, ("x", ""))]), **{key: bad})
    before = _rows()
    resp = admin_client.post(_url(key), data=form, headers=HX, follow_redirects=False)
    assert resp.status_code == 200 and "hx-redirect" not in resp.headers
    said = re.findall(r'<p[^>]*role="alert"[^>]*>([^<]*)</p>', resp.text)
    assert said == [f"{FIELDS[key]}: {WHY[bad]} Nothing was saved."]
    assert MARK not in resp.text
    assert _rows() == before


@pytest.mark.parametrize("key", FIELDS)
def test_a_plain_form_says_it_on_the_next_page(admin_client, key):
    before = _rows()
    resp = admin_client.post(_url(key), data=_form(key, **{key: CHAR}), headers={"Accept": "text/html"}, follow_redirects=False)
    assert (resp.status_code, resp.headers["location"]) == (303, "/settings?tab=integrations")
    assert unquote(resp.cookies[next_page.COOKIE].strip('"')) == (
        f"{FIELDS[key]}: {WHY[CHAR]} Nothing was saved.&error")
    assert MARK not in str(resp.headers) and _rows() == before


@pytest.mark.parametrize("key", FIELDS)
def test_white_space_around_a_key_is_taken_off(admin_client, key):
    resp = admin_client.post(_url(key), data={key: " \t good-key \r\n"}, headers=HX, follow_redirects=False)
    assert resp.headers["hx-redirect"] == "/settings"
    assert _setting(key) == "good-key"


@pytest.mark.parametrize("token,stored", [
    ("Bearer good-token", True), ("bearer  good-token", True), (f"Bearer {SPACE}", False), (SPACE, False)])
def test_a_hardcover_token_may_begin_with_bearer(admin_client, admin_user, token, stored):
    """As Hardcover shows it, in Settings and on the Account page."""
    admin_client.post("/api/settings", data={"hardcover_token": token}, headers=HX, follow_redirects=False)
    assert _setting("hardcover_token") == (token if stored else "")
    answer = admin_client.post("/api/account/hardcover", data={"hardcover_token": token}).json()
    assert answer["ok"] is stored and (stored or answer["message"] == WHY[SPACE])
    with get_db() as db:
        assert user_settings.get(db, admin_user["id"], "hardcover_token") == (token if stored else "")


def test_a_key_with_a_space_is_refused_only_when_it_is_typed():
    """Stored by an older version or set in the environment, it is used as before."""
    assert sendable.typed_problem(SPACE) and sendable.problem(SPACE) is None
    assert not sendable.refuses({"Authorization": f"Bearer {SPACE}"})


@pytest.mark.parametrize("bad", [LINE, SPACE], ids=["line-break", "space"])
@pytest.mark.parametrize("key", FIELDS)
def test_a_stored_bad_key_stops_no_other_save_and_can_be_removed(admin_client, key, bad):
    _store(key, bad)
    other, value = BESIDE.get(key, ("gameupc_api_key", "good-key"))
    if key == "abs_token":
        other, value = "abs_public_url", "https://books.example"
    resp = admin_client.post(_url(key), data={key: "", other: value}, headers=HX, follow_redirects=False)
    assert resp.headers["hx-redirect"] == "/settings"
    assert (_setting(other), _setting(key)) == (value, bad)
    # The box removes it, whatever still stands in the field.
    admin_client.post(_url(key), data={key: CHAR, f"clear_{key}": "on"}, headers=HX, follow_redirects=False)
    assert _setting(key) == ""


@pytest.mark.parametrize("provider,good,bad", [
    ("anthropic", "anthropic_api_key", "openai_api_key"), ("openai", "openai_api_key", "anthropic_api_key")])
@pytest.mark.parametrize("sent", ["htmx", "plain"])
def test_a_bad_key_of_the_hidden_provider_is_left_out_and_named(admin_client, provider, good, bad, sent):
    """Its field is not on the page, so it cannot be corrected there; and a typed
    key is never dropped without a word. The key stored before stays."""
    _store(bad, "stored-key")
    resp = admin_client.post("/api/settings/vision", data={
        "vision_provider": provider, good: "good-key", bad: SPACE},
        headers=HX if sent == "htmx" else {"Accept": "text/html"}, follow_redirects=False)
    assert resp.headers["hx-redirect" if sent == "htmx" else "location"] == "/settings"
    assert unquote(resp.cookies[next_page.COOKIE].strip('"')) == (
        f"Saved, but without the {FIELDS[bad]}. {WHY[SPACE]}&error")
    assert (_setting("vision_provider"), _setting(good), _setting(bad)) == (provider, "good-key", "stored-key")


@pytest.mark.parametrize("box", ["igdb_client_id", "igdb_client_secret"])
def test_one_box_removes_both_igdb_keys(admin_client, box):
    """With or without the two fields, and whatever still stands in them."""
    for fields in ({"igdb_client_id": "", "igdb_client_secret": ""}, {"igdb_client_secret": CHAR}, {}):
        for key in ("igdb_client_id", "igdb_client_secret"):
            _store(key, "stored")
        resp = admin_client.post("/api/settings", data={**fields, f"clear_{box}": "on"}, headers=HX,
                                 follow_redirects=False)
        assert resp.headers["hx-redirect"] == "/settings"
        assert (_setting("igdb_client_id"), _setting("igdb_client_secret")) == ("", ""), fields


SERVERS = {"kavita": ("api_key", "clear_api_key", "kavita_api_key", "Auth key"),
           "komga": ("api_key", "clear_api_key", "komga_api_key", "API key"),
           "romm": ("token", "clear_token", "romm_token", "Client API token")}


@pytest.mark.parametrize("server", SERVERS)
def test_the_server_panels_refuse_too(admin_client, server):
    field, clear, stored, label = SERVERS[server]
    admin_client.post(f"/api/settings/features/{server}", data={"enabled": "1"}, follow_redirects=False)
    url, body = f"/api/{server}/settings", {"url": f"http://{server}.example", "public_url": ""}

    def save(**more):
        return admin_client.post(url, json=body | more)

    before = _rows()
    for bad in (CHAR, SPACE):
        resp = save(**{field: bad})
        assert f"{label}: {WHY[bad]} Nothing was saved." in resp.json().values()
        assert MARK not in resp.text and _rows() == before

    assert save(**{field: " good-key\n"}).json().get("ok", True)
    _store(stored, LINE)
    assert save(public_url="https://public.example").json().get("ok", True)
    assert _rows()[f"{server}_public_url"] == "https://public.example"
    save(**{field: CHAR, clear: True})
    assert _rows()[stored] == ""


def test_every_key_form_keeps_what_was_typed(admin_client):
    """Sent by htmx, with a place for the message above Save."""
    page = admin_client.get("/settings").text
    forms = [f for f in re.findall(r"<form .*?</form>", page, re.S)
             if re.search(r'name="(%s)"' % "|".join(FIELDS), f)]
    seen = {k for k in FIELDS for f in forms if f'name="{k}"' in f}
    assert seen == set(FIELDS) and len(forms) == 10
    for form in forms:
        tag = form[:form.index(">")]
        box = re.search(r'hx-target="#([\w-]+)"', tag)[1]
        assert "data-keep-edits" in tag and 'hx-post="/api/settings' in tag
        assert page.count(f'id="{box}"') == 1
        assert re.search(rf'id="{box}" data-form-message[^>]*></div>\s*<button type="submit"', form)
