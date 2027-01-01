"""Whether a key can go into an HTTP header. Pure, no I/O.

httpx refuses a header with a line break in it, and its error quotes the whole
header, so the key would end up wherever that error is logged or shown. So ask
here before a request is made. `outbound.fetch` asks for every client that goes
through it; a client that calls httpx itself asks at its own header.

The last line, for an error nobody thought of, is `log_handler.quiet_http_errors`.
"""
from collections.abc import Mapping

from app import i18n


def problem(key: str) -> str | None:
    """Why `key` cannot be sent, as a sentence for a person, or None.

    The sentence never holds any part of the key, so it may be logged. White
    space inside a key counts as fine, apart from a line break or a tab: an
    HTTP header can hold a space.
    """
    if "\n" in key or "\r" in key:
        return i18n.gettext(
            "The key has a line break in it, so Shelf cannot send it. Copy it again.")
    if not (key.isascii() and key.isprintable()):
        return i18n.gettext(
            "The key has a character in it that Shelf cannot send. Copy it again.")
    return None


def typed_problem(key: str, *, bearer: bool = False) -> str | None:
    """Why a key somebody just typed is refused, or None. Only for a save: a key that
    is stored, or comes from the environment, is used if it can be sent.

    Also refuses a space. A browser turns the line break of a pasted key into one,
    and the field shows dots. With `bearer` the key may begin with "Bearer ".
    """
    if why := problem(key):
        return why
    if bearer and key[:7].lower() == "bearer ":
        key = key[7:].strip()
    if " " in key:
        return i18n.gettext("The key has a space in it. It may have been a line break: "
                            "a browser turns one into a space. Copy the key again in one piece.")
    return None


def refusal(field: str, key: str, *, bearer: bool = False) -> str | None:
    """Why a save with `key` typed into `field` is refused, or None. `field` is the
    label the person sees, already translated. Judge only a typed key with this: a
    stored one must not stop a save of something else."""
    why = typed_problem(key, bearer=bearer)
    return refused(field, why) if why else None


def refused(field: str, why: str) -> str:
    return i18n.gettext("%(field)s: %(reason)s Nothing was saved.") % {"field": field, "reason": why}


def refuses(headers: Mapping[str, str] | None) -> bool:
    """True when one of a request's headers cannot be sent."""
    return any(problem(str(value)) for value in (headers or {}).values())
