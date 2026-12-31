"""Price links: the addresses Store Mode opens to see what a used one sold for.

Shelf builds an address and never contacts the shop. No price is read or kept.

Safety property, as in ``custom_links``: the host is one of ``EBAY_HOSTS``, or
stood in a custom link that passed its rules. ``{barcode}`` and ``{title}`` come
only after the host, and ``store.js`` encodes what it puts there.
"""
from app import i18n
from app.database import get_setting
from app.services import custom_links

SETTING = "price_links_ebay_host"
#: The site decides the currency, and which sales are seen.
EBAY_HOSTS = ("ebay.com", "ebay.co.uk", "ebay.de", "ebay.ca", "ebay.com.au",
              "ebay.fr", "ebay.it", "ebay.es")


def ebay_host(db) -> str:
    """The saved eBay site, or "" while the links are off."""
    host = (get_setting(db, SETTING) or "").strip()
    return host if host in EBAY_HOSTS else ""


def for_store(db) -> list[dict[str, str]]:
    """The links as the device keeps them, ``{"name", "url"}``, still to be filled in.

    Two for eBay, because many sellers leave the barcode out. The names are in
    the viewer's language, and fixed until the device fetches its list again.
    """
    links = []
    host = ebay_host(db)
    if host:
        sold = f"https://www.{host}/sch/i.html?LH_Sold=1&LH_Complete=1&_nkw="
        links = [{"name": i18n.gettext("eBay sold, by barcode"), "url": sold + "{barcode}"},
                 {"name": i18n.gettext("eBay sold, by title"), "url": sold + "{title}"}]
    return links + [{"name": link.name, "url": link.url} for link in custom_links.by_barcode(db)]
