"""The ticket of a scan that asks before it adds (#340).

With **Check before adding** on, a scan stops just before it would write and
answers with a card. The card holds everything Add needs in one signed text:
the scan's own settings, the name of the function that files the record, and
its arguments. So Add files exactly what the card showed, with no second
lookup, no draft row, and nothing to clean up.

The ticket can be read, not changed: it is signed, not encrypted. Put no key
and nothing about another library in it. It is no permission either. The Add
route asks for the editor role again, and the filing function repeats its own
duplicate check under the write lock (G18).

The key is made for this purpose alone, as `music_match.review_key` does it, so
a ticket is never a sign-in, nor the other way round. **A change in the shape of
the arguments of any filing function needs a new label (`scan-check-v2`)**: a
ticket lives longer than an upgrade takes, and an old card then says "scan
again" instead of filing half a record.
"""

import dataclasses
import hashlib
import hmac
import time

import jwt
from fastapi import Request

from app import auth

SECONDS = 2 * 60 * 60  # people scan a pile first and look at the cards afterwards
MAX_TICKET = 256 * 1024
_LABEL = b"scan-check-v1"


@dataclasses.dataclass(frozen=True)
class Scan:
    """The settings a scan was made with. They are those of that moment, not
    those the page shows when Add is pressed.

    `picked` is the media type chosen on the page, for the line that says Shelf
    found another one."""

    code: str
    mode: str
    location_id: int | None
    tags: str
    reading_status: str
    picked: str = ""


def _key() -> bytes:
    return hmac.digest(auth.get_secret_key().encode(), _LABEL, hashlib.sha256)


def _owner(request: Request) -> str:
    """The library, person and reader the card was made for, and their session
    generation: a changed password ends the tickets with the sign-ins."""
    user = request.state.user
    return f"{auth.page_owner(user, getattr(request.state, 'reading_as', None))}:{user['token_version']}"


def sign(request: Request, scan: Scan, filer: str, args: dict) -> str | None:
    """The ticket, or `None` when the record is too large to carry."""
    ticket = jwt.encode(
        {"owner": _owner(request), "scan": dataclasses.asdict(scan), "filer": filer,
         "args": args, "exp": int(time.time()) + SECONDS},
        _key(), algorithm="HS256")
    return ticket if len(ticket) <= MAX_TICKET else None


def read(request: Request, ticket: str) -> tuple[Scan, str, dict] | None:
    """`(scan, filer, args)`, or `None` for any ticket this person may not use:
    changed, too old, too long, another key's or another person's. Never raises."""
    if not ticket or len(ticket) > MAX_TICKET:
        return None
    try:
        held = jwt.decode(ticket, _key(), algorithms=["HS256"], options={"require": ["exp"]})
        if held["owner"] != _owner(request):
            return None
        return Scan(**held["scan"]), held["filer"], held["args"]
    except (jwt.InvalidTokenError, RecursionError, KeyError, TypeError, ValueError):
        return None
