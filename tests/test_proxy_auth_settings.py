"""Proxy sign-in settings, the identity-header reader, and the start-up check.

`app/proxy_trust.py` decides whether header identity is on (`settings()`),
validates one request's header (`read_header()`), and logs the verdict once at
start-up (`startup_report()`). Every refusal row is its own case, with its own
`problem` and exactly one ERROR.
"""
from __future__ import annotations

import logging

import pytest
from starlette.requests import Request

from app import proxy_trust

ENVS = (
    proxy_trust.ENV_NAME,
    proxy_trust.SWITCH_ENV,
    proxy_trust.HEADER_ENV,
    proxy_trust.ADMINS_ENV,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ENVS:
        monkeypatch.delenv(name, raising=False)
    proxy_trust.reset_cache()
    yield
    proxy_trust.reset_cache()


def _env(monkeypatch, **values):
    names = {
        "trust": proxy_trust.ENV_NAME,
        "switch": proxy_trust.SWITCH_ENV,
        "header": proxy_trust.HEADER_ENV,
        "admins": proxy_trust.ADMINS_ENV,
    }
    for key, value in values.items():
        monkeypatch.setenv(names[key], value)


def _records(caplog, level):
    return [r for r in caplog.records if r.name == "app.proxy_trust" and r.levelno == level]


def _report(caplog):
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="app.proxy_trust"):
        return proxy_trust.startup_report()


# --- settings(): on and off ---------------------------------------------------

def test_off_by_default(caplog):
    s = _report(caplog)
    assert s.enabled is False
    assert s.problem is None
    assert caplog.records == []


def test_on_with_one_trusted_host(monkeypatch, caplog):
    _env(monkeypatch, switch="1", trust="10.0.0.5")
    s = _report(caplog)
    assert s.enabled is True
    assert s.problem is None
    assert s.header == "remote-user"
    assert s.admins is False
    info = _records(caplog, logging.INFO)
    assert len(info) == 1
    assert "remote-user" in info[0].getMessage()
    assert "must use local login" in info[0].getMessage()
    assert _records(caplog, logging.ERROR) == []


@pytest.mark.parametrize("word", ["1", "on", "true", "yes", "ON", "True", " yes "])
def test_every_on_word_turns_it_on(monkeypatch, word):
    _env(monkeypatch, switch=word, trust="10.0.0.5")
    assert proxy_trust.settings().enabled is True


@pytest.mark.parametrize("trust", ["10.0.0.5/32", "::1/128", "10.0.0.5, ::1"])
def test_single_host_networks_and_mixed_families_are_on(monkeypatch, trust):
    _env(monkeypatch, switch="1", trust=trust)
    assert proxy_trust.settings().enabled is True


def test_admin_opt_in_is_reported(monkeypatch, caplog):
    _env(monkeypatch, switch="1", trust="10.0.0.5", admins="yes")
    s = _report(caplog)
    assert s.admins is True
    assert "may sign in by header" in _records(caplog, logging.INFO)[0].getMessage()


def test_custom_header_name_is_lower_cased(monkeypatch):
    _env(monkeypatch, switch="1", trust="10.0.0.5", header="X-Auth-Request-User")
    s = proxy_trust.settings()
    assert s.enabled is True
    assert s.header == "x-auth-request-user"


@pytest.mark.parametrize("header", ["", "   "], ids=["empty", "whitespace"])
def test_empty_header_setting_means_remote_user(monkeypatch, header):
    _env(monkeypatch, switch="1", trust="10.0.0.5", header=header)
    s = proxy_trust.settings()
    assert s.enabled is True
    assert s.header == "remote-user"


# --- settings(): every refusal, its own problem, exactly one ERROR ------------

def _assert_refused(caplog, problem):
    s = _report(caplog)
    assert s.enabled is False
    assert s.problem == problem
    errors = _records(caplog, logging.ERROR)
    assert len(errors) == 1, [r.getMessage() for r in caplog.records]
    assert _records(caplog, logging.INFO) == []
    return errors[0].getMessage()


def test_refused_when_trust_list_unset(monkeypatch, caplog):
    _env(monkeypatch, switch="1")
    message = _assert_refused(caplog, "trust_list_unset")
    assert "SHELF_TRUST_PROXY=127.0.0.1" in message


def test_refused_when_trust_list_is_wildcard(monkeypatch, caplog):
    _env(monkeypatch, switch="1", trust="*")
    _assert_refused(caplog, "trust_list_wildcard")


def test_refused_when_trust_list_holds_a_network(monkeypatch, caplog):
    _env(monkeypatch, switch="1", trust="10.0.0.5,172.17.0.0/16")
    message = _assert_refused(caplog, "trust_list_not_single_hosts")
    assert "SHELF_TRUST_PROXY=127.0.0.1" in message


def test_refused_when_trust_list_is_legacy_one(monkeypatch, caplog):
    # Outside Docker the raw `1` reaches the app; uvicorn parses it as a literal.
    _env(monkeypatch, switch="1", trust="1")
    _assert_refused(caplog, "trust_list_not_single_hosts")


def test_refused_when_trust_list_mixes_a_wildcard_in(monkeypatch, caplog):
    _env(monkeypatch, switch="1", trust="10.0.0.5,*")
    _assert_refused(caplog, "trust_list_not_single_hosts")


@pytest.mark.parametrize("header", [
    "Authorization", "Cookie", "Host", "Forwarded", "X-Forwarded-User",
    "x-forwarded-for", "X-CSRF-Token", "Origin", "Sec-Fetch-Site", "Sec-Anything",
])
def test_refused_header_names(monkeypatch, caplog, header):
    _env(monkeypatch, switch="1", trust="10.0.0.5", header=header)
    _assert_refused(caplog, "header_name_refused")


@pytest.mark.parametrize("header", ["Remote User", "Remote:User", "Rémote-User"])
def test_refused_header_name_that_is_not_a_token(monkeypatch, caplog, header):
    _env(monkeypatch, switch="1", trust="10.0.0.5", header=header)
    _assert_refused(caplog, "header_name_invalid")


# --- D12: what entrypoint.sh hands over ---------------------------------------
# For the legacy `1` and for a rejected value the shell unsets SHELF_TRUST_PROXY;
# an explicit `127.0.0.1` passes through unchanged.

@pytest.mark.parametrize("handed_over, enabled", [
    (None, False),          # legacy `1` -> unset
    (None, False),          # a rejected value -> unset
    ("127.0.0.1", True),    # explicit loopback
], ids=["legacy-one", "rejected-value", "explicit-loopback"])
def test_entrypoint_handover_trusts_loopback_but_signs_in_only_when_explicit(
    monkeypatch, caplog, handed_over, enabled,
):
    _env(monkeypatch, switch="1")
    if handed_over is not None:
        _env(monkeypatch, trust=handed_over)
    assert "127.0.0.1" in proxy_trust.current().hosts
    s = _report(caplog)
    assert s.enabled is enabled
    if not enabled:
        assert s.problem == "trust_list_unset"
        assert "SHELF_TRUST_PROXY=127.0.0.1" in _records(caplog, logging.ERROR)[0].getMessage()


# --- unrecognised on-words ----------------------------------------------------

def test_unrecognised_switch_value_is_off_with_one_warning(monkeypatch, caplog):
    _env(monkeypatch, switch="enabled", trust="10.0.0.5")
    s = _report(caplog)
    assert s.enabled is False
    assert s.problem is None
    assert len(_records(caplog, logging.WARNING)) == 1
    assert _records(caplog, logging.ERROR) == []
    assert _records(caplog, logging.INFO) == []


def test_unrecognised_admin_value_is_off_with_one_warning(monkeypatch, caplog):
    _env(monkeypatch, switch="1", trust="10.0.0.5", admins="sure")
    s = _report(caplog)
    assert s.enabled is True
    assert s.admins is False
    assert len(_records(caplog, logging.WARNING)) == 1


def test_admin_value_without_the_switch_logs_nothing(monkeypatch, caplog):
    _env(monkeypatch, admins="sure")
    _report(caplog)
    assert caplog.records == []


# --- read_header ---------------------------------------------------------------

def _request(*pairs):
    headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in pairs]
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers})


def test_read_header_one_valid_value():
    r = proxy_trust.read_header(_request(("Remote-User", "alice")), "remote-user")
    assert r == proxy_trust.HeaderRead("alice", None, "alice")


def test_read_header_trims():
    r = proxy_trust.read_header(_request(("Remote-User", "  alice \t")), "remote-user")
    assert r.value == "alice"
    assert r.problem is None


def test_read_header_duplicated():
    r = proxy_trust.read_header(
        _request(("Remote-User", "alice"), ("Remote-User", "admin")), "remote-user",
    )
    assert r.value is None
    assert r.problem == "duplicated"
    assert r.preview == "alice, admin"


@pytest.mark.parametrize("raw", ["", "   "], ids=["empty", "blank"])
def test_read_header_empty(raw):
    r = proxy_trust.read_header(_request(("Remote-User", raw)), "remote-user")
    assert (r.value, r.problem) == (None, "malformed")


def test_read_header_64_characters_is_accepted():
    r = proxy_trust.read_header(_request(("Remote-User", "a" * 64)), "remote-user")
    assert r.value == "a" * 64


def test_read_header_65_characters():
    r = proxy_trust.read_header(_request(("Remote-User", "a" * 65)), "remote-user")
    assert (r.value, r.problem) == (None, "malformed")
    assert r.preview == "a" * 64


def test_read_header_comma():
    r = proxy_trust.read_header(_request(("Remote-User", "alice,admin")), "remote-user")
    assert (r.value, r.problem) == (None, "malformed")


def test_read_header_tab():
    r = proxy_trust.read_header(_request(("Remote-User", "ali\tce")), "remote-user")
    assert (r.value, r.problem) == (None, "malformed")
    assert r.preview == "ali?ce"


def test_read_header_del():
    r = proxy_trust.read_header(_request(("Remote-User", "ali\x7fce")), "remote-user")
    assert (r.value, r.problem) == (None, "malformed")
    assert r.preview == "ali?ce"


def test_read_header_absent():
    r = proxy_trust.read_header(_request(("X-Other", "alice")), "remote-user")
    assert r == proxy_trust.HeaderRead(None, None, None)


# --- lifespan wiring -----------------------------------------------------------

def test_lifespan_runs_the_startup_report(monkeypatch, caplog):
    from starlette.testclient import TestClient

    from app.main import app

    _env(monkeypatch, switch="1", trust="*")
    with caplog.at_level(logging.DEBUG, logger="app.proxy_trust"):
        with TestClient(app):
            pass
    errors = _records(caplog, logging.ERROR)
    assert len(errors) == 1
    assert "'*'" in errors[0].getMessage()
