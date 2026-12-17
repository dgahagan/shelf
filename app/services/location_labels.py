"""The QR labels of locations: one code per place, and the text beside it.

A code holds the full address of the place's page (`public_address.location_url`)
and grants nothing: whoever scans it signs in as usual.
"""

import segno

from app import i18n
from app.services import public_address

#: The printed width of a code, quiet zone included. Fits the smaller stock.
QR_MM = 21.0
QUIET_MODULES = 4
#: Below this module width a phone camera stops reading the code reliably.
MIN_QR_MODULE_MM = 0.33


def qr_svg(url: str) -> str | None:
    """The code for `url` as inline SVG, or None when it cannot be printed
    readably at `QR_MM` or does not fit a QR code at all.

    The template marks the result `|safe` (G58). That is right because the SVG
    holds only fixed markup and numbers that segno computed: never pass segno a
    title, a description or a class taken from data.
    """
    try:
        code = segno.make(url, error="m", micro=False)
    except segno.DataOverflowError:
        return None
    modules = code.symbol_size(border=QUIET_MODULES)[0]
    if QR_MM / modules < MIN_QR_MODULE_MM:
        return None
    return code.svg_inline(border=QUIET_MODULES, omitsize=True)


def cells(address: str, rows: list[dict]) -> list[dict]:
    """One label per row of `locations.subtree`, for `label_sheet_base.html`.

    Drawing takes about 3 ms a code: call it off the event loop.
    """
    out = []
    for row in rows:
        url = public_address.location_url(address, row["id"])
        svg = qr_svg(url)
        out.append({
            "key": row["id"], "name": row["label"], "path": row["name"], "url": url, "svg": svg,
            "note": None if svg else i18n.gettext("Address too long to print as a code"),
        })
    return out
