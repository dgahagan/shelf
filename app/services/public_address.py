"""The address other devices use to reach this Shelf, for printed location codes.

A printed code cannot be corrected later, so Shelf never takes the address from
a request: a server admin saves it in Settings. No address range is refused
(G12): a LAN address is the normal case.
"""

import ipaddress
import re
from urllib.parse import urlsplit

import httpx

from app import config
from app.database import get_setting
from app.services.integration_url import validate_http_url

KEY = "public_address"
MAX_LENGTH = 100

_SCHEME = re.compile(r"https?://", re.IGNORECASE)
_HOST = re.compile(r"[a-z0-9._-]+")
_NUMBER = re.compile(r"[0-9]+|0x[0-9a-f]*")


def normalise(raw: str | None) -> tuple[str, str | None]:
    """Return (origin, None), or ("", code) when `raw` is refused.

    An empty value is valid and clears the setting. The codes are fixed words:
    "too_long", "scheme", "extra" and "invalid". Settings has a sentence for each.
    """
    value = (raw or "").strip()
    if not value:
        return "", None
    if len(value) > MAX_LENGTH:
        return "", "too_long"
    scheme = _SCHEME.match(value)
    if not scheme:
        return "", "scheme"
    rest = value[scheme.end():].removesuffix("/")
    # Characters, not parsed parts: `https://host?` parses to an empty query.
    if any(c in rest for c in "/?#@\\"):
        return "", "extra"
    if validate_http_url(value):
        return "", "invalid"
    url = httpx.URL(value)
    host = url.raw_host.decode("ascii").lower()
    if "[" in rest:
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            return "", "invalid"
        if "%" in host:  # a zone id means something on one machine only
            return "", "invalid"
        host = f"[{host}]"
    elif not _HOST.fullmatch(host) or _is_half_an_ipv4(host):
        return "", "invalid"
    if url.port == 0:
        return "", "invalid"
    port = "" if url.port is None else f":{url.port}"  # None for the scheme's default
    origin = f"{url.scheme}://{host}{port}"
    if len(origin) > MAX_LENGTH:  # an international name grows in its ASCII form
        return "", "too_long"
    return origin, None


def _is_half_an_ipv4(host: str) -> bool:
    """True when a browser reads `host` as an IPv4 address it does not spell out.

    `192.168.1` opens 192.168.0.1, and `1.2.3.4.5` opens nothing. Browsers take
    a name that ends in a number for an address, so the admin must write all
    four parts.
    """
    name = host.removesuffix(".")
    if not _NUMBER.fullmatch(name.rpartition(".")[2]):
        return False
    try:
        ipaddress.IPv4Address(name)
    except ValueError:
        return True
    return False


def get(db) -> str:
    """The saved address, or "". A row edited by hand into a bad value reads as ""."""
    return normalise(get_setting(db, KEY))[0]


def location_url(address: str, location_id: int) -> str:
    """The full address of a location's page, as its printed code holds it."""
    return f"{address}{config.BASE_PATH}/location/{location_id}"


def is_this_device_only(address: str) -> bool:
    """True when other devices cannot open `address`: localhost, loopback or unspecified."""
    host = (urlsplit(address).hostname or "").rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_unspecified
