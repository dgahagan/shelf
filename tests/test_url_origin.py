"""Tests for app/services/url_origin.py — compare and display, never block."""
import pytest

from app.services.url_origin import display, origin, same_server


@pytest.mark.parametrize("url,expected", [
    ("http://host", ("http", "host", 80)),
    ("https://host", ("https", "host", 443)),
    ("https://host:443/x", ("https", "host", 443)),
    ("HTTP://Host.Example:8080/a", ("http", "host.example", 8080)),
    ("http://[::1]:11434/v1", ("http", "::1", 11434)),
    ("http://[::1", None),
    ("http://host:abc", None),
    ("http://host:99999", None),
    ("ftp://host", None),
    ("http://", None),
    ("", None),
    (None, None),
])
def test_origin(url, expected):
    assert origin(url) == expected


@pytest.mark.parametrize("a,b", [
    ("http://host/api", "http://host/api/"),
    ("http://HOST/api", "http://host/api"),
    ("https://host/api", "https://host:443/api"),
])
def test_same_server_true(a, b):
    assert same_server(a, b)


@pytest.mark.parametrize("a,b", [
    ("http://host", "https://host"),
    ("http://host", "http://other"),
    ("http://host", "http://host:81"),
    ("http://host/a", "http://host/b"),
    ("http://u:p@host", "http://host"),
    ("http://u:p@host", "http://v:p@host"),
    ("http://host/?k=1", "http://host/?k=2"),
    ("", ""),
    (None, None),
    ("http://[::1", "http://[::1"),
])
def test_same_server_false(a, b):
    assert not same_server(a, b)


def test_display_drops_user_info_path_and_query():
    assert display("http://user:pass@host:11434/v1?x=1") == "http://host:11434"
    assert display("http://host:99999") == "<unparseable url>"


@pytest.mark.parametrize("url,expected", [
    ("http://user:pass@[::1]:11434/v1?token=fake", "http://[::1]:11434"),
    ("https://[2001:db8::1]/v1", "https://[2001:db8::1]"),
])
def test_display_keeps_the_brackets_of_an_ipv6_host(url, expected):
    assert display(url) == expected
