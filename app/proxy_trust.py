"""Apply SHELF_TRUST_PROXY in the app, and keep the socket peer first.

Shelf used to let uvicorn rewrite `scope["client"]` and `scope["scheme"]` from
`X-Forwarded-For` / `X-Forwarded-Proto` at server level. By the time any app
stage ran, the address of the hop that actually opened the socket was gone, so
nothing could ask "did this request come from the trusted proxy?".

`PeerCapture` is now the outermost stage. It records the socket peer, and
whether that peer is in the `SHELF_TRUST_PROXY` list, into the scope, and only
then runs uvicorn's own `ProxyHeadersMiddleware`. The rewrite is the 0.54.0 rule
exactly: the same list, the same class, the same right-to-left walk over
`X-Forwarded-For`. uvicorn's `_TrustedHosts` is the only address parser here;
there is deliberately no second one.

Scope keys it sets, on every `http` and `websocket` scope:

- `shelf.socket_peer` — the `(host, port)` the socket reported, or `None`.
- `shelf.peer_trusted` — `True` only when that peer is in the trust list.

Both are assigned, never `setdefault`: a value an outer wrapper put there is
not evidence of anything.

An unset `SHELF_TRUST_PROXY` trusts `127.0.0.1` for forwarded headers, which is
uvicorn's own default and what the docs have always promised. `explicit` on the
resolved record says whether the operator named a list; proxy sign-in requires
one. The value is read at call time (the config import trap in CLAUDE.md), and
the parse is memoised per raw string — reset it with `reset_cache()` (G13).

Pure ASGI, importing nothing from FastAPI or `app`. It reads no body and never
wraps `receive` or `send`.

Proxy sign-in settings (design section 2) live here too, because they are a
question about this trust list: `settings()` says whether header identity is
on, `read_header()` validates one request's header, and `startup_report()`
logs the verdict once at start-up. Log text is never translated (G154).
"""
from __future__ import annotations

import functools
import logging
import os
import re
import time
from dataclasses import dataclass

from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware, _TrustedHosts

logger = logging.getLogger(__name__)

ENV_NAME = "SHELF_TRUST_PROXY"
DEFAULT_TRUSTED = "127.0.0.1"


def trust_raw() -> str:
    """The raw `SHELF_TRUST_PROXY` value, stripped, read at call time."""
    return os.environ.get(ENV_NAME, "").strip()


@dataclass(frozen=True)
class Trust:
    """One parsed trust list.

    `hosts` is uvicorn's own parsed container (`peer in hosts` is the test).
    `explicit` is True when the operator set a non-empty `SHELF_TRUST_PROXY`.
    """

    raw: str
    hosts: _TrustedHosts
    explicit: bool


@functools.lru_cache(maxsize=16)
def resolve(raw: str) -> Trust:
    """Parse a raw trust value once. An empty value means uvicorn's default."""
    return Trust(raw=raw, hosts=_TrustedHosts(raw or DEFAULT_TRUSTED), explicit=bool(raw))


def current() -> Trust:
    """The trust list in force for the request being handled now."""
    return resolve(trust_raw())


def reset_cache() -> None:
    resolve.cache_clear()


class PeerCapture:
    """Outermost ASGI stage: record the socket peer, then apply the rewrite."""

    def __init__(self, app) -> None:
        self.app = app
        # One uvicorn stage per (PeerCapture instance, trust list). The global
        # memo holds only the parsed list, never a middleware instance, and no
        # stage's attributes are mutated per request.
        self._stages: dict[str, ProxyHeadersMiddleware] = {}

    def _stage(self, trust: Trust) -> ProxyHeadersMiddleware:
        stage = self._stages.get(trust.raw)
        if stage is None:
            if len(self._stages) >= 16:
                self._stages.clear()
            stage = ProxyHeadersMiddleware(self.app, trusted_hosts=DEFAULT_TRUSTED)
            stage.trusted_hosts = trust.hosts
            self._stages[trust.raw] = stage
        return stage

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        trust = current()
        peer = scope.get("client")
        scope["shelf.socket_peer"] = peer
        scope["shelf.peer_trusted"] = bool(peer) and peer[0] in trust.hosts
        await self._stage(trust)(scope, receive, send)


# --- Proxy sign-in settings ---------------------------------------------------

SWITCH_ENV = "SHELF_TRUSTED_PROXY_AUTH"
HEADER_ENV = "SHELF_PROXY_AUTH_HEADER"
ADMINS_ENV = "SHELF_PROXY_AUTH_ADMINS"
DEFAULT_HEADER = "Remote-User"

ON_WORDS = frozenset({"1", "on", "true", "yes"})

# RFC 7230 `token`: the only shape a header field name may take.
_TOKEN = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")

# Credentials, forwarding headers, and Shelf's own request-control headers. A
# proxy that sets one of these to a username either clobbers something Shelf
# relies on or is configured wrongly; either way the feature stays off.
_REFUSED_NAMES = frozenset({"authorization", "cookie", "host", "forwarded", "x-csrf-token", "origin"})
_REFUSED_PREFIXES = ("x-forwarded-", "sec-")

# `Settings.problem` codes, and the start-up error text for each.
PROBLEM_TEXT = {
    "trust_list_unset": (
        "SHELF_TRUST_PROXY is not set. Set the proxy's address explicitly, "
        "e.g. SHELF_TRUST_PROXY=127.0.0.1"
    ),
    "trust_list_wildcard": (
        "SHELF_TRUST_PROXY is '*', which would let any client name any user. "
        "Set the proxy's address explicitly, e.g. SHELF_TRUST_PROXY=127.0.0.1"
    ),
    "trust_list_not_single_hosts": (
        "SHELF_TRUST_PROXY holds a network or a value that is not an IP address; "
        "proxy sign-in needs every entry to be one host address (a /32 or /128 at most). "
        "Set the proxy's address explicitly, e.g. SHELF_TRUST_PROXY=127.0.0.1"
    ),
    "header_name_invalid": "SHELF_PROXY_AUTH_HEADER is not a valid HTTP header name",
    "header_name_refused": (
        "SHELF_PROXY_AUTH_HEADER names a credential, forwarding or request-control "
        "header, which cannot carry a username"
    ),
}


@dataclass(frozen=True)
class Settings:
    """Proxy sign-in, resolved from the environment.

    `enabled` is the only thing a request path should test. `header` is the
    lower-cased name to read. `problem` is a `PROBLEM_TEXT` key naming the first
    reason the switch is on but the feature is off, else None. `switch_raw` and
    `admins_raw` keep the raw values for the start-up report.
    """

    enabled: bool
    header: str
    admins: bool
    problem: str | None
    switch_raw: str = ""
    admins_raw: str = ""


def _on(raw: str) -> bool:
    return raw.strip().lower() in ON_WORDS


def single_hosts(hosts: _TrustedHosts) -> bool:
    """True when the parsed list names only individual host addresses (D9).

    Asks uvicorn's own parse: no literal (a value that is not an address), not
    `*`, at least one entry, and every network exactly one address wide.
    """
    if hosts.always_trust or hosts.trusted_literals:
        return False
    if not hosts.trusted_hosts and not hosts.trusted_networks:
        return False
    return all(net.num_addresses == 1 for net in hosts.trusted_networks)


def header_name_problem(name: str) -> str | None:
    """The `PROBLEM_TEXT` key that refuses this header name, or None."""
    if not _TOKEN.fullmatch(name):
        return "header_name_invalid"
    low = name.lower()
    if low in _REFUSED_NAMES or low.startswith(_REFUSED_PREFIXES):
        return "header_name_refused"
    return None


def settings() -> Settings:
    """Proxy sign-in settings, read from the environment at call time.

    No cache of its own: the only parse it needs, the trust list, is already
    memoised by `resolve()`.
    """
    switch_raw = os.environ.get(SWITCH_ENV, "").strip()
    admins_raw = os.environ.get(ADMINS_ENV, "").strip()
    header = os.environ.get(HEADER_ENV, "").strip() or DEFAULT_HEADER
    switch = _on(switch_raw)
    admins = _on(admins_raw)

    problem = None
    if switch:
        trust = current()
        if not trust.explicit:
            problem = "trust_list_unset"
        elif trust.hosts.always_trust:
            problem = "trust_list_wildcard"
        elif not single_hosts(trust.hosts):
            problem = "trust_list_not_single_hosts"
        else:
            problem = header_name_problem(header)

    return Settings(
        enabled=switch and problem is None,
        header=header.lower(),
        admins=admins,
        problem=problem,
        switch_raw=switch_raw,
        admins_raw=admins_raw,
    )


# --- One request's header ------------------------------------------------------

MAX_HEADER_VALUE = 64
PREVIEW_LEN = 64


@dataclass(frozen=True)
class HeaderRead:
    """The outcome of reading the identity header from one request.

    - `value`: the accepted, trimmed username, or None.
    - `problem`: None, `"duplicated"` or `"malformed"`. An absent header is
      `value=None, problem=None`.
    - `preview`: what the header held, safe to log or display: repeats joined
      with `", "`, every control character replaced by `?`, cut to
      `PREVIEW_LEN` characters. None when the header is absent.
    """

    value: str | None
    problem: str | None
    preview: str | None


def _is_control(ch: str) -> bool:
    o = ord(ch)
    return o < 0x20 or 0x7F <= o <= 0x9F


def _preview(raw: str) -> str:
    return "".join("?" if _is_control(c) else c for c in raw)[:PREVIEW_LEN]


def read_header(request, name: str) -> HeaderRead:
    """Validate the identity header `name` on `request` (anything with `.headers`).

    Uses `getlist`, never `get`: `Headers.get` returns the first of a repeated
    header, which would hide the repeat (G8's trap, for headers).
    """
    values = request.headers.getlist(name)
    if not values:
        return HeaderRead(None, None, None)
    preview = _preview(", ".join(values))
    if len(values) != 1:
        return HeaderRead(None, "duplicated", preview)
    value = values[0].strip(" \t")
    if (
        not value
        or len(value) > MAX_HEADER_VALUE
        or "," in value
        or any(_is_control(c) for c in value)
    ):
        return HeaderRead(None, "malformed", preview)
    return HeaderRead(value, None, preview)


# --- Start-up -------------------------------------------------------------------

def startup_report() -> Settings:
    """Log the proxy sign-in verdict once. Call outside any DB block (G3).

    Unset switch: nothing. Unrecognised switch value: one WARNING. Switch on:
    one ERROR naming the problem, or one INFO naming the header and the admin
    opt-in (plus one WARNING for an unrecognised admin opt-in value).
    """
    s = settings()
    if s.switch_raw and not _on(s.switch_raw):
        logger.warning(
            "%s=%r is not one of %s; proxy sign-in stays off",
            SWITCH_ENV, s.switch_raw, "/".join(sorted(ON_WORDS)),
        )
    if _on(s.switch_raw) and s.admins_raw and not s.admins:
        logger.warning(
            "%s=%r is not one of %s; server admins are not signed in by header",
            ADMINS_ENV, s.admins_raw, "/".join(sorted(ON_WORDS)),
        )
    if s.problem:
        logger.error("Proxy sign-in is OFF: %s", PROBLEM_TEXT[s.problem])
    elif s.enabled:
        logger.info(
            "Proxy sign-in is on: header %s from %s; server admins %s",
            s.header, current().raw,
            "may sign in by header" if s.admins else "must use local login",
        )
    return s


# --- Refused sign-ins, logged once a minute per peer -------------------------------

REFUSAL_REASONS = frozenset({"unknown_user", "admin_not_allowed", "duplicated", "malformed"})
REFUSAL_INTERVAL = 60.0
REFUSAL_MAX_KEYS = 1000

# (peer_host, reason) -> time.monotonic() of the last line. Insertion-ordered,
# so the oldest key is the first. Reset in tests/conftest.py (G13).
_last_refusal: dict[tuple[str, str], float] = {}


def reset_refusals() -> None:
    _last_refusal.clear()


def note_refusal(peer_host: str, reason: str, label: str, client_ip: str) -> bool:
    """Log one WARNING per `(peer_host, reason)` per 60 seconds. True if it logged.

    `label` is already safe to log: the caller builds it with the one
    sanitiser, `auth_routes._log_name` (this module cannot import it: the
    cycle auth_routes -> auth -> proxy_trust). Call outside any DB block (G3).
    """
    key = (peer_host, reason)
    now = time.monotonic()
    last = _last_refusal.get(key)
    if last is not None and now - last < REFUSAL_INTERVAL:
        return False
    _last_refusal.pop(key, None)
    _last_refusal[key] = now
    while len(_last_refusal) > REFUSAL_MAX_KEYS:
        del _last_refusal[next(iter(_last_refusal))]
    logger.warning(
        "Proxy sign-in refused (%s) for %s via %s from %s",
        reason, label, peer_host, client_ip,
    )
    return True


def report_refusal(request, identity, log_name) -> bool:
    """Report a refused proxy sign-in on `request`, if `identity` is one.

    `identity` is `auth.Identity`; `log_name` is `auth_routes._log_name`. The
    validated name is logged when there is one, else the header's scrubbed
    preview (cut to `PREVIEW_LEN`, so a full-length preview is marked
    truncated). An absent header and a successful sign-in report nothing.
    """
    reason = identity.refusal or identity.header_problem
    if reason not in REFUSAL_REASONS or not identity.proxy_peer:
        return False
    if identity.name is not None:
        label = log_name(identity.name)
    else:
        preview = identity.preview or ""
        label = log_name(preview)
        if len(preview) >= PREVIEW_LEN:
            label += " (truncated)"
    peer = request.scope.get("shelf.socket_peer")
    client = request.client.host if request.client else "unknown"
    return note_refusal(peer[0] if peer else "unknown", reason, label, client)
