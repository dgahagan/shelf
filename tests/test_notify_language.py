"""Every notification is written in the language of the person who gets it.

A stub catalog marks each text with the language it went through, so the tests
hold while the new strings are untranslated: German reads `{de}…`, English is
plain. Each run happens while the current locale is a third language (French),
the one an acting person's request would leave behind: `{fr}` must never be sent.
"""

import json
from contextlib import contextmanager
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx

from app import household, i18n
from app.crypto import encrypt_value, get_encryption_key
from app.database import get_db
from app.services import notify, notify_text, provider_result, user_settings
from tests.conftest import (
    _create_user,
    _insert_borrow_request,
    _insert_borrower,
    _insert_item,
    signed_in,
)

DE_URL = "https://hook.example/greta"
EN_URL = "https://hook.example/emil"
SHARED_URL = "https://hook.example/kitchen"
SERVER_URL = "https://hook.example/server"


@pytest.fixture(autouse=True)
def stub_catalog(monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "on")
    monkeypatch.delenv("SHELF_DEFAULT_LANGUAGE", raising=False)

    def catalog(domain, lang):
        mark = "" if lang == "en" else f"{{{lang}}}"
        return SimpleNamespace(
            gettext=lambda m: mark + m,
            ngettext=lambda one, many, n: mark + (one if n == 1 else many),
            pgettext=lambda context, m: mark + m,
        )

    monkeypatch.setattr(i18n, "_catalog", catalog)


@pytest.fixture
def sent():
    """What went over the wire: {url: [the JSON body of each POST]}."""
    got = {}

    def answer(request):
        got.setdefault(str(request.url), []).append(json.loads(request.content))
        return httpx.Response(200)

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url__startswith="https://hook.example/").mock(side_effect=answer)
        yield got


@pytest.fixture(autouse=True)
def _no_leak(sent):
    yield
    assert "{fr}" not in json.dumps(sent)


@contextmanager
def _open(hid=1):
    with household.household_scope(hid), household.user_scope(None), get_db() as db:
        yield db


def _person(name, language, url=None, role="editor"):
    uid = _create_user(name, "password123", name.title(), role)["id"]
    with get_db() as db:
        db.execute("UPDATE users SET language = ? WHERE id = ?", (language, uid))
        if url:
            user_settings.put(db, uid, "notify_url", url)
            user_settings.put(db, uid, "notify_format", "webhook")
    return uid


def _sign_in(client, uid):
    with get_db() as db:
        user = dict(db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())
    signed_in(client, user)


def _set(key, value):
    with get_db() as db:
        db.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def _server_wide(url=SERVER_URL):
    _set("notify_url", encrypt_value(url, get_encryption_key()))
    _set("notify_format", "webhook")


@pytest.fixture
def readers():
    """German, English, German: a language left over from one message of a loop
    would show in the next."""
    return SimpleNamespace(
        greta=_person("greta", "de", DE_URL),
        emil=_person("emil", "en", EN_URL),
        gustav=_person("gustav", "de", "https://hook.example/gustav"),
    )


async def _as_french(coro):
    with i18n.speaking("fr"):
        result = await coro
        assert i18n.current_locale.get() == "fr"
    return result


# --- one test per kind of message ---------------------------------------------


def _lend(title, lender, days):
    with _open() as db:
        item = _insert_item(db, title=title, isbn=None)
        borrower = _insert_borrower(db, name=f"B-{title}")
        db.execute("INSERT INTO checkouts (item_id, borrower_id, checked_out, due_date, lent_by) "
                   "VALUES (?, ?, datetime('now', ?), '2020-01-01', ?)",
                   (item, borrower, f"-{days} days", lender))


@pytest.mark.asyncio
async def test_the_overdue_digest(readers, sent):
    from app.main import check_loan_reminders

    _lend("Dune", readers.greta, 40)
    _lend("Emma", readers.emil, 1)
    _lend("Ulysses", readers.gustav, 40)
    _person("root", "de", role="admin")
    _server_wide()
    _lend("Old", None, 40)

    assert await _as_french(check_loan_reminders()) is True
    assert sent == {
        DE_URL: [{"title": "{de}Shelf: {de}1 overdue loan", "message": "{de}Dune — B-Dune (40 days out)"}],
        EN_URL: [{"title": "Shelf: 1 overdue loan", "message": "Emma — B-Emma (1 day out)"}],
        "https://hook.example/gustav": [
            {"title": "{de}Shelf: {de}1 overdue loan", "message": "{de}Ulysses — B-Ulysses (40 days out)"}],
        # The server-wide URL speaks the server's language, whatever its admin's is.
        SERVER_URL: [{"title": "Shelf: 1 overdue loan", "message": "Old — B-Old (40 days out)"}],
    }


@pytest.mark.asyncio
async def test_the_price_drop_digest(readers, sent):
    from app.main import check_price_alerts

    with _open() as db:
        item = _insert_item(db, title="Dune", isbn="9780441013593", wishlisted=True)
        db.execute("INSERT INTO price_history (item_id, price) VALUES (?, 2000.0)", (item,))
    _set("isbndb_api_key", "test-key")
    with patch("app.services.isbndb._load_cache", return_value={}), \
         patch("app.services.isbndb._save_cache"), \
         patch("app.services.isbndb.lookup_price", new=AsyncMock(return_value={"msrp": "1000.00"})):
        assert await _as_french(check_price_alerts()) is True

    # Amounts keep one form in every language.
    line = "Dune — $2,000.00 → $1,000.00 (−50%)"
    german = {"title": "{de}Shelf: {de}1 wishlist price drop", "message": line}
    assert sent == {
        DE_URL: [german],
        EN_URL: [{"title": "Shelf: 1 wishlist price drop", "message": line}],
        "https://hook.example/gustav": [german],
    }


@pytest.mark.asyncio
async def test_the_release_digest(readers, sent):
    from app.main import check_release_radar

    soon = (date.today() + timedelta(days=60)).isoformat()
    with _open() as db:
        _insert_item(db, title="Dune", isbn=None, series_name="Dune")
        db.execute("INSERT INTO release_watches (series_name) VALUES ('Dune')")
    _set("hardcover_token", "test-token")
    rows = [
        {"hardcover_book_id": n, "title": title, "authors": "A", "cover_url": None,
         "series_position": pos, "release_date": day, "release_year": date.today().year + 1}
        for n, title, pos, day in [(10, "Vol 5", 5, soon), (11, "Vol 6", None, None)]
    ]
    with patch("app.services.hardcover.get_series_upcoming",
               new=AsyncMock(return_value=provider_result.found("hardcover", rows))):
        assert await _as_french(check_release_radar()) is True

    german = {"title": "{de}Shelf: {de}2 release updates",
              "message": f"{{de}}New:\nVol 5 — Dune #5 — {soon}\nVol 6 — Dune — {{de}}date TBA"}
    assert sent == {
        DE_URL: [german],
        EN_URL: [{"title": "Shelf: 2 release updates",
                  "message": f"New:\nVol 5 — Dune #5 — {soon}\nVol 6 — Dune — date TBA"}],
        "https://hook.example/gustav": [german],
    }


def test_out_this_week_is_translated_too():
    row = {"title": "Vol 4", "series_name": "Dune", "series_position": 4, "release_date": "2026-10-25"}
    assert notify_text.releases("de", [], [row])[1] == "{de}Out this week:\nVol 4 — Dune #4 — 2026-10-25"


def test_a_new_borrow_request(client, readers, sent):
    """The person who asks reads French: neither reader's message does."""
    asker = _person("vic", "fr", role="viewer")
    with _open() as db:
        item = _insert_item(db, title="Dune", isbn=None)
    _sign_in(client, asker)
    assert client.post(f"/api/items/{item}/borrow-request", follow_redirects=False).status_code == 303

    german = {"title": "{de}Shelf: {de}borrow request", "message": "{de}Dune — requested by Vic"}
    assert sent == {
        DE_URL: [german],
        EN_URL: [{"title": "Shelf: borrow request", "message": "Dune — requested by Vic"}],
        "https://hook.example/gustav": [german],
    }


ANSWERS = [
    ("approve", {"due_days": "7"}, "borrow request approved", "%sDune — approved, due DUE"),
    ("approve", {"due_days": "0"}, "borrow request approved", "%sDune — approved, no due date"),
    ("decline", {"reply": "not now"}, "borrow request declined", "%sDune — declined: not now"),
    ("decline", {}, "borrow request declined", "%sDune — declined"),
]


@pytest.mark.parametrize("action, data, title, body", ANSWERS)
def test_the_answer_to_a_request(client, sent, action, data, title, body):
    decider = _person("fleur", "fr")
    askers = {"de": (_person("greta", "de", DE_URL), DE_URL), "en": (_person("emil", "en", EN_URL), EN_URL)}
    _sign_in(client, decider)
    for asker, _ in askers.values():
        with _open() as db:
            rid = _insert_borrow_request(db, _insert_item(db, title="Dune", isbn=None), asker)
        resp = client.post(f"/api/borrow-requests/{rid}/{action}", data=data, follow_redirects=False)
        assert resp.status_code == 303
    with _open() as db:
        due = db.execute("SELECT MAX(due_date) FROM checkouts").fetchone()[0]
    body = body.replace("DUE", due or "")
    assert sent == {
        DE_URL: [{"title": "{de}Shelf: {de}" + title, "message": body % "{de}"}],
        EN_URL: [{"title": "Shelf: " + title, "message": body % ""}],
    }


@pytest.mark.parametrize("hidden, german, english", [
    (1, "{de}{de}an item — declined", "an item — declined"),
    (2, "{de}2 requests declined", "2 requests declined"),
])
def test_a_request_declined_by_hiding_names_no_item(client, sent, hidden, german, english):
    actor = _person("fleur", "fr")
    askers = [_person("greta", "de", DE_URL), _person("emil", "en", EN_URL)]
    with _open() as db:
        items = [_insert_item(db, title=f"Secret {n}", isbn=None) for n in range(hidden)]
        for asker in askers:
            for item in items:
                _insert_borrow_request(db, item, asker)
    _sign_in(client, actor)
    resp = client.post("/api/items/bulk-visibility", json={"item_ids": items, "visibility": "private"})
    assert resp.status_code == 200, resp.text
    assert {url: [m["message"] for m in messages] for url, messages in sent.items()} == {
        DE_URL: [german], EN_URL: [english]}
    assert "Secret" not in json.dumps(sent)


@pytest.mark.parametrize("language, mark", [("de", "{de}"), ("en", ""), (None, "")])
def test_the_test_message_of_the_account_page(client, sent, language, mark):
    """In the language the real messages will have: the saved one, never this browser's."""
    uid = _person("greta", language, DE_URL)
    _sign_in(client, uid)
    resp = client.post("/api/account/notify-test", json={}, headers={"Accept-Language": "fr"})
    assert resp.json()["ok"] is True
    assert sent == {DE_URL: [{"title": mark + "Shelf test notification",
                              "message": mark + "Notifications from Shelf are working!"}]}


def test_the_test_message_of_the_server_wide_url(client, sent, monkeypatch):
    monkeypatch.setenv("SHELF_DEFAULT_LANGUAGE", "de")
    uid = _person("root", "fr", role="admin")
    _sign_in(client, uid)
    resp = client.post("/api/settings/notify-test", json={"url": SERVER_URL, "format": "webhook"})
    assert resp.json()["ok"] is True
    assert [m["title"] for m in sent[SERVER_URL]] == ["{de}Shelf test notification"]


# --- which language an address has ---------------------------------------------


def _locales():
    with get_db() as db:
        return [(t.url, t.locale) for t in notify.notify_targets(db, 1)]


@pytest.mark.parametrize("first, second, server, expected", [
    ("de", "en", "it", "it"),   # two languages: the server's
    ("de", "de", "it", "de"),   # one language: theirs
    ("de", None, "it", "it"),   # no choice counts as the server's, so again two
    (None, None, "it", "it"),
    ("it", None, "it", "it"),
    ("de", "en", "", "en"),     # no server language set: English
])
def test_a_shared_address_gets_one_message(monkeypatch, first, second, server, expected):
    monkeypatch.setenv("SHELF_DEFAULT_LANGUAGE", server)
    _person("alma", first, SHARED_URL)
    _person("bert", second, f"{SHARED_URL} ")
    assert _locales() == [(SHARED_URL, expected)]


def test_the_server_wide_url_has_the_servers_language(monkeypatch):
    monkeypatch.setenv("SHELF_DEFAULT_LANGUAGE", "it")
    _person("root", "de", role="admin")
    _server_wide()
    assert _locales() == [(SERVER_URL, "it")]


def test_one_persons_own_url_that_is_also_the_server_wide_one_stays_theirs(monkeypatch):
    monkeypatch.setenv("SHELF_DEFAULT_LANGUAGE", "it")
    _person("root", "de", SERVER_URL, role="admin")
    _server_wide()
    assert _locales() == [(SERVER_URL, "de")]


def test_with_the_translated_interface_off_every_message_is_english(monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "off")
    monkeypatch.setenv("SHELF_DEFAULT_LANGUAGE", "it")
    _person("greta", "de", DE_URL)
    assert _locales() == [(DE_URL, "en")]


@pytest.mark.parametrize("saved, expected", [("de", "de"), (None, "it"), ("", "it"), ("xx", "it")])
def test_a_person_without_a_choice_gets_the_servers_language(monkeypatch, saved, expected):
    monkeypatch.setenv("SHELF_DEFAULT_LANGUAGE", "it")
    with i18n.speaking("fr"):
        assert i18n.person_locale(saved) == expected


def test_the_previous_locale_comes_back_after_an_error():
    with i18n.speaking("fr"):
        with pytest.raises(KeyError):
            notify_text.overdue_loans("de", [{}])
        assert i18n.current_locale.get() == "fr"


def test_a_message_without_an_item_title_never_says_none():
    from app.services import notify_text
    for _, body in (notify_text.borrow_requested("en", None, "Ann"), notify_text.borrow_approved("en", None, None),
                    notify_text.borrow_approved("en", None, "2027-01-05"), notify_text.borrow_declined("en", None, "no")):
        assert body.startswith("an item — ")
