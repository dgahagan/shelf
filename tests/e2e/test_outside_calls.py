"""E2E harness: a test server's call to an outside host is refused, recorded and reported.

Every test here runs a stub and a server of its own, so the calls it causes on
purpose never reach the session stub that the autouse check reads.
"""
import contextlib
import re

import httpx
import pytest

import tests.e2e.conftest as harness

pytestmark = pytest.mark.e2e

UNKNOWN_ISBN = "9789010000323"
UNKNOWN_DISC = "999999999120"
BOOK_HOSTS = {"data.bibliotheken.nl", "openlibrary.org", "www.googleapis.com"}


@contextlib.contextmanager
def _signed_in(browser, stub, env_extra=None):
    """A server on `stub`, and an HTTP client signed in to it as the admin."""
    with harness._boot_server(env_extra, upc_stub_url=stub["url"]) as server:
        credentials = harness._run_setup_wizard(browser, server["url"])
        cookies = harness._get_auth_cookies(server, browser, credentials)
        with httpx.Client(base_url=server["url"], cookies=cookies, trust_env=False, timeout=30,
                          headers={"X-CSRF-Token": cookies["csrf_token"]}) as client:
            yield client


def _queue_unknown_isbn(client):
    reply = client.post("/api/store/queue", json={"isbns": [UNKNOWN_ISBN]})
    assert reply.status_code == 200, reply.text
    assert [r["status"] for r in reply.json()["results"]] == ["added_bare"]


def _scan_disc(client):
    reply = client.post("/api/scan", data={"isbn": UNKNOWN_DISC, "media_type": "dvd"})
    assert reply.status_code == 200, reply.text


def test_an_undeclared_call_is_recorded_and_fails_the_check(browser):
    with harness.run_upc_stub() as stub:
        with _signed_in(browser, stub) as client:
            assert stub["refused"] == []
            _queue_unknown_isbn(client)
        assert set(stub["refused"]) == BOOK_HOSTS
        assert stub["requests"] == []

        with pytest.raises(AssertionError) as exc:
            harness.check_outside_calls(stub)
        for host in BOOK_HOSTS:
            assert host in str(exc.value)
        assert "docs/development.md" in str(exc.value)
        # Reported once: the next check starts after these calls.
        harness.check_outside_calls(stub)

        stub["checked"] = 0
        harness.check_outside_calls(stub, BOOK_HOSTS)


def test_a_declared_host_that_was_not_asked_fails_the_check():
    with harness.run_upc_stub() as stub:
        stub["refused"].append("openlibrary.org")
        with pytest.raises(AssertionError, match=re.escape("never asked: www.googleapis.com")) as exc:
            harness.check_outside_calls(stub, ["openlibrary.org", "www.googleapis.com"])
        assert "openlibrary.org" not in str(exc.value)


def test_a_second_local_server_is_reached(browser):
    with harness.run_upc_stub() as stub, harness.run_upc_stub() as other:
        env = {"SHELF_UPC_LOOKUP_URL": f"{other['url']}/lookup"}
        with _signed_in(browser, stub, env) as client:
            _scan_disc(client)
        assert other["requests"] == [("/lookup", UNKNOWN_DISC)]
        assert stub["refused"] == other["refused"] == []


def test_a_plain_http_target_is_refused_even_on_a_path_the_stub_answers(browser):
    with harness.run_upc_stub() as stub:
        env = {"SHELF_UPC_LOOKUP_URL": "http://Outside.invalid/lookup"}
        with _signed_in(browser, stub, env) as client:
            _scan_disc(client)
        assert set(stub["refused"]) == {"outside.invalid"}
        assert stub["requests"] == []


@pytest.mark.parametrize("method", ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
def test_every_method_is_refused_for_another_host(method):
    with harness.run_upc_stub() as stub:
        with httpx.Client(proxy=stub["url"], trust_env=False) as client:
            reply = client.request(method, "http://outside.invalid/hardcover/graphql",
                                   content=b"{}" if method in ("POST", "PUT", "PATCH") else None)
        assert reply.status_code == 403
        assert stub["refused"] == ["outside.invalid"]
        assert stub["requests"] == []


def test_the_hosts_own_proxy_and_hardcover_token_do_not_reach_a_server(browser, monkeypatch):
    with harness.run_upc_stub() as stub, harness.run_upc_stub() as inherited:
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            monkeypatch.setenv(name, inherited["url"])
            monkeypatch.setenv(name.lower(), inherited["url"])
        monkeypatch.setenv("NO_PROXY", "*")
        monkeypatch.setenv("no_proxy", "*")
        monkeypatch.setenv("HARDCOVER_TOKEN", "inherited-token")
        with _signed_in(browser, stub) as client:
            _queue_unknown_isbn(client)
        assert set(stub["refused"]) == BOOK_HOSTS
        assert inherited["refused"] == inherited["requests"] == []
        assert not [r for r in stub["requests"] if r[0] == "/hardcover/graphql"]
