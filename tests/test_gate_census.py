"""Every route's gate, classified (Households 2a, design §1, decision D10).

Instance routes (`require_server_admin()`) are pinned below by method and
path. A route with no gate at all is pinned in UNGATED. Every other route is
a library route: its gate is `require_role(<min>)` on the ACTIVE library.
A route added later is classified here or this file fails.

The refuse side is a real request (the gate answers before the handler). The
pass side evaluates the route's own gate dependencies against the principal:
running ~180 mutating handlers as an authorised user would start syncs and
write backups.
"""

import asyncio
import re
from types import SimpleNamespace


from app.auth import _ResponseException
from tests.test_features import _route_census

INSTANCE = {
    ("GET", "/api/libraries"),
    ("POST", "/api/libraries"),
    ("POST", "/api/libraries/{library_id}/owner-invite"),
    ("POST", "/api/libraries/{library_id}/delete"),
    ("DELETE", "/api/users/{user_id}"),
    ("GET", "/api/komga/libraries"),
    ("GET", "/api/komga/status"),
    ("GET", "/api/komga/sync/stream"),
    ("GET", "/api/kavita/libraries"),
    ("GET", "/api/kavita/status"),
    ("GET", "/api/kavita/sync/stream"),
    ("GET", "/api/romm/platforms"),
    ("GET", "/api/romm/status"),
    ("GET", "/api/romm/sync/stream"),
    ("GET", "/api/settings/backup"),
    ("GET", "/api/sync/audiobookshelf/libraries"),
    ("GET", "/api/sync/audiobookshelf/stream"),
    ("GET", "/api/tokens/all"),
    ("GET", "/api/users"),
    ("GET", "/logs"),
    ("GET", "/settings/guide"),
    ("GET", "/settings/guide/done"),
    ("GET", "/settings/version"),
    ("POST", "/settings/version/updates"),
    ("POST", "/settings/version/check"),
    ("POST", "/settings/version/dismiss"),
    ("POST", "/settings/version/seen"),
    ("POST", "/api/hardcover/schedule"),
    ("POST", "/api/hardcover/test"),
    ("POST", "/api/igdb/test-key"),
    ("POST", "/api/komga/libraries"),
    ("POST", "/api/komga/settings"),
    ("POST", "/api/komga/test"),
    ("POST", "/api/kavita/libraries"),
    ("POST", "/api/kavita/schedule"),
    ("POST", "/api/kavita/settings"),
    ("POST", "/api/kavita/test"),
    ("POST", "/api/platforms"),
    ("POST", "/api/platforms/{platform_id}/delete"),
    ("POST", "/api/romm/platforms"),
    ("POST", "/api/romm/settings"),
    ("POST", "/api/romm/test"),
    ("POST", "/api/settings"),
    ("POST", "/api/settings/backup"),
    ("POST", "/api/settings/buy-links"),
    ("POST", "/api/settings/custom-links"),
    ("POST", "/api/settings/display"),
    ("POST", "/api/settings/features/{key}"),
    ("POST", "/api/settings/features/{key}/enable"),
    ("POST", "/api/settings/google-books/test"),
    ("POST", "/api/settings/labels"),
    ("POST", "/api/settings/price-links"),
    ("POST", "/api/settings/public-address"),
    ("POST", "/api/settings/lending"),
    ("POST", "/api/settings/nav"),
    ("POST", "/api/settings/notify-test"),
    ("POST", "/api/settings/price-alerts"),
    ("POST", "/api/settings/profile"),
    ("POST", "/api/settings/release-radar"),
    ("POST", "/api/settings/restore"),
    ("POST", "/api/settings/trash"),
    ("POST", "/api/settings/vision"),
    ("POST", "/api/sync/audiobookshelf"),
    ("POST", "/api/sync/audiobookshelf/libraries"),
    ("POST", "/api/sync/audiobookshelf/libraries/cleanup"),
    ("POST", "/api/sync/audiobookshelf/schedule"),
    ("POST", "/api/sync/audiobookshelf/test"),
    ("POST", "/api/tmdb/test-key"),
    ("POST", "/api/users"),
    ("POST", "/api/users/{user_id}/password"),
    ("POST", "/api/users/{user_id}/server-admin"),
    ("POST", "/api/valuate/test-key"),
    ("POST", "/settings/guide"),
}

# Open to either capability: a server admin or the active library's owner. The
# page then renders each card for the capability its own routes demand (T4).
EITHER = {("GET", "/settings")}

# Public or self-gated: sign-in, setup, health, the service worker, the
# manifest, public share pages, and /covers (the route checks for a session itself).
UNGATED = {
    ("GET", "/covers/{name}"),
    ("GET", "/health"),
    # Invite links (Households 2a, T9): the token is the authority, and the
    # route resolves an optional session itself (app/routers/join.py).
    ("GET", "/join/{token}"),
    ("POST", "/join/{token}"),
    ("GET", "/login"),
    ("GET", "/setup"),
    ("GET", "/share/{token}"),
    ("GET", "/share/{token}/cover/{item_id}"),
    # The browser fetches the manifest without credentials.
    ("GET", "/static/manifest.webmanifest"),
    ("GET", "/sw.js"),
    ("POST", "/login"),
    ("POST", "/logout"),
    ("POST", "/setup"),
}

OWNER_ONLY = {"id": 0, "role": "admin", "is_server_admin": False}
SERVER_ADMIN_VIEWER = {"id": 0, "role": "viewer", "is_server_admin": True}


def _routes():
    return [(m, p, [c for c in calls if hasattr(c, "gate")]) for _mod, m, p, _k, calls in _route_census()]


def _gate_kind(gates):
    kinds = {g.gate for g in gates}
    if "either" in kinds:
        return "either"
    if "server_admin" in kinds:
        return "server_admin"
    for level in ("admin", "editor", "viewer"):
        if level in kinds:
            return level
    return None


def _passes(gates, user):
    request = SimpleNamespace(state=SimpleNamespace(user=user), headers={}, method="GET",
                              url=SimpleNamespace(path="/x"))
    try:
        for g in gates:
            asyncio.run(g(request))
    except _ResponseException:
        return False
    return True


def _concrete(path):
    return re.sub(r"\{[^}]+\}", "1", path)


def test_every_route_is_classified():
    problems = []
    for method, path, gates in _routes():
        kind = _gate_kind(gates)
        row = (method, path)
        if kind == "server_admin" and row not in INSTANCE:
            problems.append(f"{row} is gated on the server admin but not pinned in INSTANCE")
        if kind == "either" and row not in EITHER:
            problems.append(f"{row} is open to either capability but not pinned in EITHER")
        if row in EITHER and kind != "either":
            problems.append(f"{row} is pinned EITHER but its gate is {kind}")
        if row in INSTANCE and kind != "server_admin":
            problems.append(f"{row} is pinned INSTANCE but its gate is {kind}")
        if kind is None and row not in UNGATED:
            problems.append(f"{row} has no gate: classify it, or pin it in UNGATED with a reason")
    assert not problems, "\n".join(problems)


def test_the_pass_side_by_principal():
    problems = []
    for method, path, gates in _routes():
        kind = _gate_kind(gates)
        if kind is None:
            continue
        owner, sadmin = _passes(gates, OWNER_ONLY), _passes(gates, SERVER_ADMIN_VIEWER)
        want = {"either": (True, True), "server_admin": (False, True), "admin": (True, False),
                "editor": (True, False), "viewer": (True, True)}[kind]
        if (owner, sadmin) != want:
            problems.append(f"{method} {path} ({kind}): owner_only={owner} server_admin_viewer={sadmin}")
    assert not problems, "\n".join(problems)


def _refused(resp, path):
    if path.startswith("/api/"):
        return resp.status_code == 403
    return resp.status_code == 303 and resp.headers["location"].endswith("/browse")


def _send(client, method, path):
    return client.request(method, _concrete(path), follow_redirects=False)


def test_instance_routes_refuse_an_owner_who_is_not_a_server_admin(owner_only_client):
    bad = [f"{m} {p}: {r.status_code}" for m, p in sorted(INSTANCE)
           if not _refused(r := _send(owner_only_client, m, p), p)]
    assert not bad, "\n".join(bad)


def test_library_owner_and_editor_routes_refuse_a_server_admin_viewer(server_admin_viewer_client):
    bad = []
    for method, path, gates in _routes():
        if _gate_kind(gates) in ("admin", "editor"):
            r = _send(server_admin_viewer_client, method, path)
            if not _refused(r, path):
                bad.append(f"{method} {path}: {r.status_code}")
    assert not bad, "\n".join(bad)


def test_the_account_page_is_a_viewer_library_route():
    """T10: /account is pinned by its gate, not by INSTANCE, EITHER or UNGATED."""
    rows = {(m, p): _gate_kind(g) for m, p, g in _routes()}
    assert rows[("GET", "/account")] == "viewer"
    assert ("GET", "/account") not in INSTANCE | EITHER | UNGATED


def test_the_personal_hardcover_routes_are_viewer_library_routes():
    """T11: saving and testing one's own Hardcover token is any reader's."""
    rows = {(m, p): _gate_kind(g) for m, p, g in _routes()}
    for route in (("POST", "/api/account/hardcover"), ("POST", "/api/account/hardcover-test")):
        assert rows[route] == "viewer", route
        assert route not in INSTANCE | EITHER | UNGATED, route


def test_the_personal_audiobookshelf_routes_are_viewer_library_routes():
    """Saving and testing one's own Audiobookshelf key is any reader's, and so
    are previewing and importing the finished books it opens."""
    rows = {(m, p): _gate_kind(g) for m, p, g in _routes()}
    for route in (("POST", "/api/account/audiobookshelf"), ("POST", "/api/account/audiobookshelf-test"),
                  ("POST", "/api/account/audiobookshelf/finished"),
                  ("POST", "/api/account/audiobookshelf/import")):
        assert rows[route] == "viewer", route
        assert route not in INSTANCE | EITHER | UNGATED, route


def test_the_personal_notify_routes_are_viewer_library_routes():
    """T12 (D17): the route gate is viewer; `may_set_notify_url` in the handler
    narrows it to owners and members (tests/test_account_notify.py)."""
    rows = {(m, p): _gate_kind(g) for m, p, g in _routes()}
    for route in (("POST", "/api/account/notify"), ("POST", "/api/account/notify-test")):
        assert rows[route] == "viewer", route
        assert route not in INSTANCE | EITHER | UNGATED, route
