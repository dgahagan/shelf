"""The auth cookies' Secure flag follows the request's scheme (#124).

The shared `client` fixture's base URL is https://testserver, so every request
here names its scheme explicitly rather than inheriting it (a relative URL would
silently test the https branch twice).
"""

from datetime import datetime, timedelta, timezone

import jwt as pyjwt
import pytest

from app.auth import get_secret_key
from app.config import JWT_ALGORITHM, JWT_EXPIRY_SECONDS


def _cookie_headers(resp) -> dict[str, str]:
    """Map cookie name -> its raw Set-Cookie header (the jar hides the Secure flag)."""
    out = {}
    for header in resp.headers.get_list("set-cookie"):
        out[header.split("=", 1)[0].strip()] = header
    return out


def _is_secure(header: str) -> bool:
    return any(part.strip().lower() == "secure" for part in header.split(";"))


@pytest.mark.parametrize("scheme,secure", [("http", False), ("https", True)])
def test_login_cookie_secure_follows_scheme(client, admin_user, scheme, secure):
    resp = client.post(
        f"{scheme}://testserver/login",
        data={"username": "admin", "password": "password123"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    cookies = _cookie_headers(resp)
    assert _is_secure(cookies["access_token"]) is secure
    assert _is_secure(cookies["csrf_token"]) is secure
    assert "httponly" in cookies["access_token"].lower()
    assert "samesite=strict" in cookies["access_token"].lower()


@pytest.mark.parametrize("scheme,secure", [("http", False), ("https", True)])
def test_setup_cookie_secure_follows_scheme(client, scheme, secure):
    resp = client.post(
        f"{scheme}://testserver/setup",
        data={
            "username": "admin",
            "display_name": "Admin",
            "password": "password123",
            "password_confirm": "password123",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    cookies = _cookie_headers(resp)
    assert _is_secure(cookies["access_token"]) is secure
    assert _is_secure(cookies["csrf_token"]) is secure


def _past_half_life_token(user) -> str:
    """A valid session token old enough that the middleware would refresh it."""
    iat = datetime.now(timezone.utc) - timedelta(seconds=JWT_EXPIRY_SECONDS * 0.6)
    payload = {
        "sub": str(user["id"]),
        "username": user["username"],
        "role": user["role"],
        "display_name": user["display_name"],
        "tv": 1,
        "iat": iat,
        "exp": iat + timedelta(seconds=JWT_EXPIRY_SECONDS),
    }
    return pyjwt.encode(payload, get_secret_key(), algorithm=JWT_ALGORITHM)


@pytest.mark.parametrize("scheme,secure", [("http", False), ("https", True)])
def test_sliding_refresh_reissues_with_request_scheme(client, admin_user, scheme, secure):
    client.cookies.set("access_token", _past_half_life_token(admin_user))

    resp = client.get(f"{scheme}://testserver/browse", follow_redirects=False)
    assert resp.status_code == 200
    cookies = _cookie_headers(resp)
    assert "access_token" in cookies, "past half-life, the middleware must re-issue"
    assert _is_secure(cookies["access_token"]) is secure


# --- the route's own session cookie wins over the refresh ---------------------------

def _lines(resp, name) -> list[str]:
    """Every Set-Cookie line for `name`: a second line would win in the browser."""
    return [h for h in resp.headers.get_list("set-cookie") if h.split("=", 1)[0].strip() == name]


def test_sign_out_past_half_life_is_not_undone_by_the_refresh(client, admin_user):
    client.cookies.set("access_token", _past_half_life_token(admin_user))

    resp = client.post("/logout", follow_redirects=False)
    assert resp.status_code == 303
    for name in ("access_token", "csrf_token"):
        lines = _lines(resp, name)
        assert lines, name
        assert all("max-age=0" in line.lower() for line in lines), lines

    # The browser now holds no session, so the page it lands on is the login
    # page, with the script that clears this device.
    client.cookies.clear()
    landed = client.get(resp.headers["location"], follow_redirects=False)
    assert landed.status_code == 200
    assert "/static/live/js/signed-out.js" in landed.text


def test_password_change_past_half_life_keeps_the_new_session(client, admin_user):
    client.cookies.set("access_token", _past_half_life_token(admin_user))

    resp = client.post("/api/account/password",
                       data={"current_password": "password123", "new_password": "password456"})
    assert resp.json()["ok"] is True
    lines = _lines(resp, "access_token")
    tokens = [line.split(";", 1)[0].split("=", 1)[1] for line in lines]
    versions = [pyjwt.decode(t, get_secret_key(), algorithms=[JWT_ALGORITHM])["tv"] for t in tokens]
    assert versions == [2]

    client.cookies.clear()
    client.cookies.set("access_token", tokens[-1])
    assert client.get("/browse", follow_redirects=False).status_code == 200
