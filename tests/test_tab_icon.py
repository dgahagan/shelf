"""Every whole page names its tab icon.

Without the link a browser asks the server's root for /favicon.ico. Under
SHELF_BASE_PATH that is another app's address. No browser test sees it: neither
engine loads a tab icon there (tests/e2e/conftest.py).
"""

import re
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent.parent / "app" / "templates"
INCLUDE = '{% include "fragments/tab_icon.html" %}'


def test_every_whole_page_names_its_icon():
    pages = [p for p in TEMPLATES.rglob("*.html") if "<!DOCTYPE" in p.read_text()]
    assert len(pages) >= 9
    without = [p.name for p in pages if INCLUDE not in p.read_text().split("</head>")[0]]
    assert without == []


def test_the_icon_is_served_to_somebody_signed_out(client, admin_client):
    page = client.get("/login")
    (href,) = re.findall(r'<link rel="icon"[^>]* href="([^"]+)"', page.text)
    icon = client.get(href, follow_redirects=False)
    assert (icon.status_code, icon.headers["content-type"]) == (200, "image/png")
