"""The Public address setting: what it accepts, who may save it, what it builds."""

import re

import pytest

from app import config
from app.features import set_feature_enabled
from app.services import public_address

ACCEPTED = [
    ("https://shelf.example:8443", "https://shelf.example:8443"),
    ("  https://shelf.example  ", "https://shelf.example"),
    ("HTTP://Shelf.Example/", "http://shelf.example"),
    ("http://192.0.2.5:18888", "http://192.0.2.5:18888"),
    ("http://192.168.1.20", "http://192.168.1.20"),
    ("http://127.0.0.1", "http://127.0.0.1"),
    ("http://nas1", "http://nas1"),
    ("http://1.2.3.example", "http://1.2.3.example"),
    ("http://localhost:8000", "http://localhost:8000"),
    ("http://home_server:8000", "http://home_server:8000"),
    ("https://[2001:DB8::1]:8443", "https://[2001:db8::1]:8443"),
    ("https://[2001:db8::1]", "https://[2001:db8::1]"),
    ("https://shelf.example:443", "https://shelf.example"),
    ("http://shelf.example:80", "http://shelf.example"),
    ("http://shelf.example:443", "http://shelf.example:443"),
    ("https://Bücher.example:8443", "https://xn--bcher-kva.example:8443"),
    ("https://" + "a" * 92, "https://" + "a" * 92),
    ("", ""),
    ("   ", ""),
    (None, ""),
]

REFUSED = [
    ("https://" + "a" * 93, "too_long"),
    ("https://" + "a" * 92 + ":443", "too_long"),  # as typed, before the port is dropped
    ("ftp://" + "a" * 95, "too_long"),  # the length is read first
    ("https://" + "ü" * 40 + "." + "ü" * 40 + ".example", "too_long"),  # 97 typed, longer in ASCII
    ("shelf.example", "scheme"),
    ("shelf.example:8443", "scheme"),
    ("ftp://shelf.example", "scheme"),
    ("javascript:alert(1)", "scheme"),
    ("//shelf.example", "scheme"),
    ("https://shelf.example/shelf", "extra"),
    ("https://shelf.example//", "extra"),
    ("https://shelf.example?", "extra"),
    ("https://shelf.example/?a=1", "extra"),
    ("https://shelf.example#", "extra"),
    ("https://user:pw@shelf.example", "extra"),
    ("https://@shelf.example", "extra"),
    ("https://shelf.example\\x", "extra"),
    ("https://shelf example", "invalid"),
    ("https://shelf\x01.example", "invalid"),
    ("https://shelf\n.example", "invalid"),
    ("https://", "invalid"),
    ("https:///", "invalid"),
    ("https://:8443", "invalid"),
    ("https://shelf.example:0", "invalid"),
    ("https://shelf.example:70000", "invalid"),
    ("https://shelf.example:x", "invalid"),
    ("https://shelf!.example", "invalid"),
    ("https://shelf%41.example", "invalid"),
    ('https://shelf".example', "invalid"),
    ("https://[2001:db8::1", "invalid"),
    ("https://[shelf.example]", "invalid"),
    ("https://[fe80::1%25eth0]", "invalid"),
    # A browser reads each of these as another address, or as none.
    ("http://192.168.1", "invalid"),
    ("http://192.168.1.", "invalid"),
    ("http://127.1:8000", "invalid"),
    ("http://0x7f.1", "invalid"),
    ("http://0x", "invalid"),
    ("http://2130706433", "invalid"),
    ("http://1.2.3.4.5", "invalid"),
    ("http://192.168.1.256", "invalid"),
    ("http://010.0.0.1", "invalid"),
]


def _stored(db):
    row = db.execute("SELECT value FROM settings WHERE key = 'public_address'").fetchone()
    return row["value"] if row else None


def _store(db, value):
    db.execute("INSERT INTO settings (key, value) VALUES ('public_address', ?)", (value,))
    db.commit()


def _post(client, value):
    return client.post("/api/settings/public-address", data={"public_address": value},
                       follow_redirects=False)


@pytest.mark.parametrize("raw,expected", ACCEPTED)
def test_an_accepted_address_is_stored_as_an_origin(raw, expected):
    assert public_address.normalise(raw) == (expected, None)
    assert public_address.normalise(expected) == (expected, None)


@pytest.mark.parametrize("raw,code", REFUSED)
def test_a_refused_address_names_the_reason(raw, code):
    assert public_address.normalise(raw) == ("", code)


def test_a_save_then_a_clear(admin_client, db):
    r = _post(admin_client, "HTTPS://Shelf.Example:8443/")
    assert r.status_code == 303 and r.headers["location"] == "/settings"
    assert _stored(db) == "https://shelf.example:8443"
    assert 'value="https://shelf.example:8443"' in admin_client.get("/settings").text

    r = _post(admin_client, "")
    assert r.status_code == 303 and r.headers["location"] == "/settings"
    assert _stored(db) == ""


@pytest.mark.parametrize("raw,code,sentence", [
    ("https://" + "a" * 93, "too_long", "at most 100 characters"),
    ("shelf.example", "scheme", "must start with http:// or https://"),
    ("https://shelf.example/shelf", "extra", "with nothing after them"),
    ("https://shelf.example:0", "invalid", "Check the host name and the port"),
    ("http://192.168.1", "invalid", "Check the host name and the port"),
])
def test_a_refusal_keeps_the_stored_address_and_says_why(admin_client, db, raw, code, sentence):
    _store(db, "https://kept.example")
    r = _post(admin_client, raw)
    assert _stored(db) == "https://kept.example"
    assert r.status_code == 303
    assert r.headers["location"] == f"/settings?public_address_error={code}"
    page = admin_client.get(r.headers["location"]).text
    assert page.count('data-testid="public-address-error"') == 1
    assert sentence in page


@pytest.mark.parametrize("fixture", ["owner_only_client", "editor_client", "viewer_client"])
def test_only_a_server_admin_may_save(fixture, request, db):
    r = _post(request.getfixturevalue(fixture), "https://shelf.example")
    assert r.status_code == 403
    assert _stored(db) is None


def test_an_unknown_error_code_is_not_in_the_page(admin_client):
    r = admin_client.get("/settings", params={"public_address_error": "<b>zzhostile</b>"})
    assert r.status_code == 200
    assert "zzhostile" not in r.text
    assert 'data-testid="public-address-error"' not in r.text


@pytest.mark.parametrize("collector", [True, False])
def test_the_card_does_not_need_collector_tools(admin_client, db, collector):
    set_feature_enabled(db, "collector", collector)
    db.commit()
    html = admin_client.get("/settings").text
    assert ('name="copy_barcode_prefix"' in html) is collector
    assert len(re.findall(r"data-public-address(?!-)", html)) == 1
    assert len(re.findall(r"data-public-address-hint[^>]* hidden>", html)) == 1
    assert 'action="/api/settings/public-address"' in html


def test_an_owner_does_not_see_the_card(owner_only_client):
    html = owner_only_client.get("/settings").text
    assert "Locations" in html
    assert "public_address" not in html and "data-public-address" not in html


def test_a_stored_row_is_checked_again_when_read(db):
    assert public_address.get(db) == ""
    _store(db, "https://shelf.example/elsewhere")
    assert public_address.get(db) == ""
    db.execute("UPDATE settings SET value = 'HTTPS://Shelf.Example/' WHERE key = 'public_address'")
    db.commit()
    assert public_address.get(db) == "https://shelf.example"


@pytest.mark.parametrize("base,expected", [
    ("", "https://shelf.example:8443/location/7"),
    ("/books", "https://shelf.example:8443/books/location/7"),
])
def test_a_location_address_carries_the_base_path(monkeypatch, base, expected):
    monkeypatch.setattr(config, "BASE_PATH", base)
    assert public_address.location_url("https://shelf.example:8443", 7) == expected


@pytest.mark.parametrize("address,expected", [
    ("http://localhost:8000", True),
    ("http://shelf.localhost", True),
    ("http://127.0.0.1:8000", True),
    ("http://127.8.0.1", True),
    ("http://[::1]:8000", True),
    ("http://0.0.0.0:8000", True),
    ("http://[::]", True),
    ("http://192.168.1.20", False),
    ("https://shelf.example", False),
    ("https://localhost.example", False),
    ("https://notlocalhost", False),
    ("https://[2001:db8::1]", False),
])
def test_an_address_only_this_device_can_open(address, expected):
    assert public_address.is_this_device_only(address) is expected
