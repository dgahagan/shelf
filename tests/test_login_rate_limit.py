"""Sign-in draws on its own bucket, keyed by network (IPv6 by /64)."""

import pytest

BODY = {"username": "admin", "password": "wrong-password"}
V6_A = "2001:db8:1:1::1"
V6_A2 = "2001:db8:1:1:ffff::9"  # same /64 as V6_A
V6_B = "2001:db8:1:2::1"  # a different /64


def _limiter():
    """The live RateLimitMiddleware (G151: build once and assign)."""
    from app.main import RateLimitMiddleware, app

    if app.middleware_stack is None:
        app.middleware_stack = app.build_middleware_stack()
    node = app.middleware_stack
    while node is not None and not isinstance(node, RateLimitMiddleware):
        node = getattr(node, "app", None)
    assert node is not None, "RateLimitMiddleware is not in the stack"
    return node


@pytest.fixture
def limited(client, admin_user, monkeypatch):
    monkeypatch.delenv("SHELF_DISABLE_RATE_LIMIT", raising=False)
    limiter = _limiter()
    limiter._hits.clear()
    addr = {"ip": "203.0.113.5"}
    monkeypatch.setattr("app.main.get_client_ip", lambda request: addr["ip"])
    client.addr = addr
    yield client
    limiter._hits.clear()


def _login(client, ip):
    client.addr["ip"] = ip
    return client.post("/login", data=BODY, follow_redirects=False).status_code


def _fill(client, ips):
    """Ten sign-ins spread over `ips`; none may be limited."""
    for i in range(10):
        assert _login(client, ips[i % len(ips)]) != 429


def test_one_ipv6_slash_64_shares_the_bucket(limited):
    _fill(limited, [V6_A, V6_A2])
    assert _login(limited, V6_A2) == 429
    assert _login(limited, V6_A) == 429


def test_different_slash_64s_do_not_share(limited):
    _fill(limited, [V6_A])
    assert _login(limited, V6_A) == 429
    assert _login(limited, V6_B) != 429


def test_ipv4_addresses_are_per_address(limited):
    _fill(limited, ["198.51.100.1"])
    assert _login(limited, "198.51.100.1") == 429
    assert _login(limited, "198.51.100.2") != 429


def test_ipv4_mapped_ipv6_shares_with_its_ipv4(limited):
    _fill(limited, ["198.51.100.7"])
    assert _login(limited, "::ffff:198.51.100.7") == 429


def test_login_bucket_does_not_limit_api_gets(limited, admin_user):
    from app.auth import create_token

    limited.cookies.set("access_token", create_token(
        admin_user["id"], admin_user["username"], admin_user["role"], admin_user["display_name"]))
    _fill(limited, [V6_A])
    assert _login(limited, V6_A) == 429
    assert limited.get("/api/v1/stats").status_code != 429


def test_general_bucket_does_not_block_login(limited):
    for _ in range(60):
        limited.get("/api/v1/stats")
    assert limited.get("/api/v1/stats").status_code == 429
    assert _login(limited, "203.0.113.5") != 429


def test_disabled_limiter_applies_to_neither_bucket(limited, monkeypatch):
    monkeypatch.setenv("SHELF_DISABLE_RATE_LIMIT", "1")
    for _ in range(15):
        assert _login(limited, V6_A) != 429
    for _ in range(65):
        assert limited.get("/api/v1/stats").status_code != 429


def test_a_scoped_ipv6_peer_is_bucketed_by_its_slash_64():
    from app.main import _network

    assert _network("fe80::1%eth0") == _network("fe80::2") == "fe80::/64"
    assert _network("unknown") == "unknown"
