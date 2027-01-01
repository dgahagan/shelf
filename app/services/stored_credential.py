"""Decide when a stored credential may go to an address. Pure functions, no I/O.

A credential saved in Settings belongs to the address saved beside it. These
two questions keep the connection tests and the saves of Audiobookshelf, Komga,
Kavita and RomM, and the save of the OpenAI-compatible vision card, from sending it
anywhere else. They compare addresses and never block one (GOTCHAS G12).

A blank address means "off" here. On the OpenAI card it means OpenAI itself, so
that caller replaces a blank with the default address before it asks.
"""
from app.services import url_origin


def _unchanged(url: str, stored_url: str | None) -> bool:
    # The exact text comes first: an address that has no origin, such as one
    # saved without a scheme, is still the stored one when it is sent back.
    return url == (stored_url or "").strip() or url_origin.same_server(url, stored_url)


def may_use_stored(sent_url: str | None, stored_url: str | None) -> bool:
    """True when the stored credential may be used for this request: no address
    was sent, or it is the stored server."""
    sent = (sent_url or "").strip()
    return not sent or _unchanged(sent, stored_url)


def save_would_move(
    new_url: str | None, stored_url: str | None, *, stored: bool, typed: bool, cleared: bool
) -> bool:
    """True when saving `new_url` would point a kept credential at another server.

    `stored` is "the settings row is not empty", `typed` is "a new credential
    came with this save" and `cleared` is "the remove box is ticked". A blank
    new address sends nothing, so it is always allowed. A blank stored one
    counts as a change.
    """
    new = (new_url or "").strip()
    if not new or not stored or typed or cleared:
        return False
    return not _unchanged(new, stored_url)
