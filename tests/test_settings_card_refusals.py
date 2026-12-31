"""The six settings cards that answer through `_card_answer`: Lending, Trash,
Buy links, Custom links, Price alerts and Release radar. Every refusal of each card, sent by
htmx and by a plain form, and a save both ways."""
import re

import pytest

from app.database import get_db, get_setting

HX = {"HX-Request": "true"}
STORED_URL = "https://ntfy.example/stored-secret-topic"
TYPED_URL = "typed-secret-topic"

# Each card's stored rows, and a form that changes every one of them.
CARDS = {
    "lending": (
        {"lending_overdue_days": "21", "notify_format": "webhook"},
        {"lending_overdue_days": "7", "notify_format": "ntfy", "notify_url": "https://ntfy.example/new"}),
    "trash": ({"trash_retention_days": "45"}, {"trash_retention_days": "90"}),
    "buy-links": (
        {"buy_links_bookshop_id": "513", "buy_links_bookshop_host": "bookshop.org",
         "buy_links_amazon_tag": "shelf-20", "buy_links_amazon_host": "www.amazon.com",
         "buy_links_open_library": ""},
        {"buy_links_bookshop_id": "999", "buy_links_bookshop_host": "bookshop.org",
         "buy_links_amazon_tag": "other-20", "buy_links_amazon_host": "www.amazon.co.uk",
         "buy_links_open_library": "1"}),
    "custom-links": (
        {"custom_link_name_1": "Library", "custom_link_url_1": "https://library.example/?q={title}"},
        {"custom_link_name_1": "Shop", "custom_link_url_1": "/shop?isbn={isbn}"}),
    "price-links": ({"price_links_ebay_host": "ebay.com"}, {"price_links_ebay_host": "ebay.de"}),
    "price-alerts": (
        {"price_alert_threshold_pct": "25", "price_alert_nightly_cap": "60"},
        {"price_alert_threshold_pct": "30", "price_alert_nightly_cap": "70"}),
    "release-radar": ({"release_radar_cap": "20"}, {"release_radar_cap": "30"}),
}

# Custom links keeps its rows in one setting, so its form and its stored row differ.
STORED = {"custom-links": {"custom_links": '[{"name": "Shop", "url": "/shop?isbn={isbn}"}]'}}

REFUSALS = [
    ("lending", {"lending_overdue_days": "1e2"}, "Overdue days must be a whole number from 0 to 36,500"),
    ("lending", {"notify_format": "pigeon"}, "Unknown notification format"),
    ("lending", {"notify_url": f"ftp://{TYPED_URL}"}, None),
    ("trash", {"trash_retention_days": "5.0"}, "Retention days must be a whole number"),
    ("buy-links", {"buy_links_bookshop_id": "abc"}, "Bookshop.org affiliate id is digits only, up to 12"),
    ("buy-links", {"buy_links_amazon_tag": "a b"},
     "Amazon tag may use letters, digits and hyphens, up to 40 characters"),
    ("buy-links", {"buy_links_bookshop_host": "x.example"}, "Unknown Bookshop.org site"),
    ("buy-links", {"buy_links_amazon_host": "x.example"}, "Unknown Amazon marketplace"),
    ("custom-links", {"custom_link_url_1": "ftp://library.example"},
     "Link 1: The address must start with http:// or https:// and a fixed host, "
     "or be a path such as /search, with no spaces, user name or password"),
    ("price-links", {"price_links_ebay_host": "ebay.example"}, "Unknown eBay site"),
    ("price-alerts", {"price_alert_threshold_pct": "1e1"},
     "Drop threshold must be a whole number from 1 to 100"),
    ("price-alerts", {"price_alert_nightly_cap": "5.0"},
     "Books per night must be a whole number from 1 to 500"),
    ("release-radar", {"release_radar_cap": "1e1"}, "Series per day must be a whole number from 1 to 200"),
]
IDS = [f"{card}-{next(iter(bad))}" for card, bad, _ in REFUSALS]


def _sentence(sentence):
    from app.services.notify import validate_url
    return sentence or validate_url(f"ftp://{TYPED_URL}")


def _rows():
    with get_db() as db:
        return dict(db.execute("SELECT key, value FROM settings").fetchall())


@pytest.fixture
def stored(admin_client, monkeypatch):
    """Every card saved once, so a refusal has something to leave alone."""
    monkeypatch.delenv("NOTIFY_URL", raising=False)
    for card, (rows, _) in CARDS.items():
        extra = {"notify_url": STORED_URL} if card == "lending" else {}
        resp = admin_client.post(f"/api/settings/{card}", data={**rows, **extra}, follow_redirects=False)
        assert resp.status_code == 303, card
    return admin_client


@pytest.mark.parametrize("card,bad,sentence", REFUSALS, ids=IDS)
def test_a_refusal_sent_by_htmx_is_one_message_and_stores_nothing(stored, card, bad, sentence):
    before = _rows()
    resp = stored.post(f"/api/settings/{card}", data={**CARDS[card][1], **bad},
                       headers=HX, follow_redirects=False)
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert re.findall(r'<p[^>]*role="alert"[^>]*>([^<]*)</p>', resp.text) == [_sentence(sentence)]
    assert "location" not in resp.headers and "hx-redirect" not in resp.headers
    assert _rows() == before
    for secret in (TYPED_URL, STORED_URL, before["notify_url"], "https://ntfy.example/new"):
        assert secret not in resp.text


@pytest.mark.parametrize("card,bad,sentence", REFUSALS, ids=IDS)
def test_a_refusal_of_the_plain_form_is_still_json(stored, card, bad, sentence):
    before = _rows()
    resp = stored.post(f"/api/settings/{card}", data={**CARDS[card][1], **bad}, follow_redirects=False)
    assert resp.status_code == 200
    assert resp.json() == {"ok": False, "message": _sentence(sentence)}
    assert _rows() == before


@pytest.mark.parametrize("htmx", [True, False], ids=["htmx", "plain"])
@pytest.mark.parametrize("card", CARDS)
def test_a_save_stores_the_card_and_loads_settings(stored, card, htmx):
    form = CARDS[card][1]
    resp = stored.post(f"/api/settings/{card}", data=form, headers=HX if htmx else {},
                       follow_redirects=False)
    if htmx:
        assert (resp.status_code, resp.text) == (200, "")
        assert resp.headers["hx-redirect"] == "/settings"
        assert "location" not in resp.headers
    else:
        assert (resp.status_code, resp.headers["location"]) == (303, "/settings")
        assert "hx-redirect" not in resp.headers
    with get_db() as db:
        want = STORED.get(card, form)
        assert {k: get_setting(db, k) for k in want} == want


def test_the_six_forms_are_sent_by_htmx_and_the_browser_still_checks_them(admin_client):
    """`novalidate` would send an unreadable number as blank, and blank is saved
    as the default."""
    page = admin_client.get("/settings").text
    for card in CARDS:
        form, = re.findall(rf'<form method="POST" action="/api/settings/{card}"[^>]*>', page)
        assert f'hx-post="/api/settings/{card}"' in form and f'hx-target="#{card}-message"' in form
        assert "data-keep-edits" in form and "novalidate" not in form
        save, = re.findall(rf'<button[^>]*id="{card}-save"[^>]*>', page)
        assert "data-busy-keep-enabled" in save
        assert re.search(rf'id="{card}-message" data-form-message[^>]*></div>\s*<button type="submit" id="{card}-save"', page)
