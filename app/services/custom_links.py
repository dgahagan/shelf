"""Custom links: a server admin's own "look it up elsewhere" links on the item page.

One that uses ``{barcode}`` alone is also shown in Store Mode (``price_links``). One that
uses ``{query}`` is shown under a Browse search instead of on the item page.

Safety property: an address is ``http(s)://`` with a fixed host, or a path on
the host Shelf is opened at. A placeholder may stand only after the host, and
every value goes through ``quote(value, safe="")``, so an item's text or a search can
neither choose the host nor add a path segment or a parameter. Templates can therefore
render ``url`` with normal escaping and must never apply ``|safe``.

``configured`` re-validates whatever is stored, so a row written outside the
save route cannot reach a page. Shelf only builds the link; it never contacts
the site.
"""
from dataclasses import dataclass
import json
import re
from urllib.parse import quote, urlsplit

from app import i18n
from app.database import get_setting
from app.services import isbn as isbn_svc
from app.services import upc as upc_svc

SETTING = "custom_links"
MAX_LINKS = 5
MAX_NAME = 40
MAX_URL = 500
PLACEHOLDERS = ("title", "author", "isbn", "barcode", "query")
_PLACEHOLDER_RE = re.compile(r"\{(%s)\}" % "|".join(PLACEHOLDERS))


@dataclass(frozen=True)
class CustomLink:
    name: str
    url: str


def _address_ok(url):
    # A browser drops tabs and newlines and reads "\" as "/", so either could
    # turn a path into another host after this check.
    if "\\" in url or any(c.isspace() or not c.isprintable() for c in url):
        return False
    if url.startswith("/"):
        return not url.startswith("//")
    try:
        parts = urlsplit(url)
        parts.port  # raises on a port that is not a number in range
    except ValueError:
        return False
    return (parts.scheme in ("http", "https") and bool(parts.hostname)
            and "@" not in parts.netloc and not set("{}") & set(parts.netloc))


def problem(name, url):
    """Why this link cannot be saved, as a sentence, or None when it can."""
    if not name or not url:
        return i18n.gettext("Enter both a name and an address")
    if len(name) > MAX_NAME or not name.isprintable():
        return i18n.gettext("The name may be up to %(max)s characters") % {"max": MAX_NAME}
    if len(url) > MAX_URL:
        return i18n.gettext("The address may be up to %(max)s characters") % {"max": MAX_URL}
    if not _address_ok(url):
        return i18n.gettext(
            "The address must start with http:// or https:// and a fixed host, "
            "or be a path such as /search, with no spaces, user name or password")
    if set("{}") & set(_PLACEHOLDER_RE.sub("", url)):
        return i18n.gettext("The address can only use {title}, {author}, {isbn}, {barcode} and {query} in braces")
    if len(used := set(_PLACEHOLDER_RE.findall(url))) > 1 and "query" in used:
        return i18n.gettext("An address with {query} cannot use any of the others, because a search is not one item")
    return None


def configured(db):
    """The saved links that still pass every rule, in order."""
    try:
        rows = json.loads(get_setting(db, SETTING) or "[]")
    except ValueError:
        return []
    links = []
    for row in rows if isinstance(rows, list) else []:
        name, url = (row.get("name"), row.get("url")) if isinstance(row, dict) else (None, None)
        if isinstance(name, str) and isinstance(url, str) and problem(name, url) is None:
            links.append(CustomLink(name, url))
    return links[:MAX_LINKS]


def by_barcode(db):
    """The links Store Mode can fill in: a whole address, with only the barcode in it."""
    return [link for link in configured(db)
            if set(_PLACEHOLDER_RE.findall(link.url)) == {"barcode"} and not link.url.startswith("/")]


def for_search(db, query):
    """The links for a Browse search: those with `{query}`, filled with the text as typed."""
    query = (query or "").strip()
    if not query:
        return []
    return build([link for link in configured(db) if "query" in _PLACEHOLDER_RE.findall(link.url)],
                 {"query": query})


def dump(links):
    return json.dumps([{"name": link.name, "url": link.url} for link in links], ensure_ascii=False)


def build(links, values):
    """Fill in each address. A link that needs a value the item lacks is left out."""
    built = []
    for link in links:
        if all(values.get(key) for key in _PLACEHOLDER_RE.findall(link.url)):
            url = _PLACEHOLDER_RE.sub(lambda m: quote(values[m.group(1)], safe=""), link.url)
            built.append(CustomLink(link.name, url))
    return built


def for_item(db, item, item_authors):
    """Links for an item row. `item_authors` is its `(id, name, role)` rows, in order.

    `{author}` is one person, the first without a role such as illustrator,
    because a catalog search for every name on the cover rarely finds the book.
    `{barcode}` is the item's own, or its ISBN-13 when it has none.
    """
    links = configured(db)
    if not links:
        return []
    names = [name for _, name, role in item_authors if not role] or [name for _, name, _ in item_authors]
    pair = isbn_svc.canonical_isbn_pair(item["isbn"]) if item["isbn"] else None
    # The shorter form, without the zero in front: what is printed on the box.
    codes = upc_svc.match_codes(item["upc"])
    return build(links, {
        "title": (item["title"] or "").strip(),
        "author": (names[0] if names else item["authors"] or "").strip(),
        "isbn": pair[0] if pair else "",
        "barcode": min(codes, key=len) if codes else pair[0] if pair else "",
    })
