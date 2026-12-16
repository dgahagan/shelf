"""Compare and show integration URLs. Pure functions, no I/O.

This module compares addresses and never blocks one. Shelf is self-hosted, so
LAN and loopback addresses are the normal case: add no private-address check
here (GOTCHAS G12).
"""
from urllib.parse import urlsplit

_DEFAULT_PORTS = {"http": 80, "https": 443}


def origin(url: str | None) -> tuple[str, str, int] | None:
    """Return `(scheme, host, port)` for an http(s) URL, else None.

    Scheme and host are lower case and the port defaults to 80 or 443. Blank,
    unparseable, hostless and bad-port input all give None. Never raises.
    """
    if not url or not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url.strip())
        scheme = parts.scheme.lower()
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if scheme not in _DEFAULT_PORTS or not host:
        return None
    return scheme, host.lower(), port if port is not None else _DEFAULT_PORTS[scheme]


def same_server(a: str | None, b: str | None) -> bool:
    """True when both URLs have an origin and the origins, paths (trailing
    slashes removed), user info and queries are equal.

    Two blank or unparseable values are not the same server.
    """
    oa, ob = origin(a), origin(b)
    if oa is None or ob is None or oa != ob:
        return False
    try:
        pa, pb = urlsplit(a.strip()), urlsplit(b.strip())
    except ValueError:
        return False
    return (
        pa.path.rstrip("/") == pb.path.rstrip("/")
        and pa.netloc.rpartition("@")[0] == pb.netloc.rpartition("@")[0]
        and pa.query == pb.query
    )


def display(url: str) -> str:
    """Return `scheme://host[:port]` for `url`, safe to log — no userinfo, path
    or query.

    Deliberately not `netloc`: that carries `user:pass@`, and ntfy documents
    `https://user:pass@host/topic` for authenticated topics. `hostname` and
    `port` are the parsed halves without it.

    Both reads stay inside the `try`. `parts.port` raises `ValueError` on a
    non-numeric or out-of-range port, and this is called from inside
    `send_notification`'s `except` arm — a raise escaping here
    would break that function's "returns False" contract.
    """
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return "<unparseable url>"
    if not host:
        return "<unparseable url>"
    if ":" in host:
        host = f"[{host}]"  # `hostname` drops an IPv6 address's brackets
    return f"{parts.scheme}://{host}:{port}" if port else f"{parts.scheme}://{host}"
