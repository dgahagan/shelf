"""The light theme: the setting, the class it puts on <html>, and the palette."""
import math
import re
from pathlib import Path

import pytest

from app.database import get_db
from app.services import invites, user_settings
from tests.conftest import _create_reader, _create_user, _insert_item, signed_in

ROOT = Path(__file__).parent.parent
CSS = (ROOT / "static/css/input.css").read_text(encoding="utf-8")
WHITE = (1.0, 1.0, 1.0)
SURFACES = ("bg", "card", "hover")
TEXTS = ("text", "muted", "accent", "accent2", "success", "warning", "error", "strong",
         "blue", "purple", "orange", "placeholder")
# Tailwind's own values, which the templates use as fills and tints.
TINTS = {"blue": "oklch(62.3% .214 259.815)", "purple": "oklch(62.7% .265 303.9)",
         "orange": "oklch(70.5% .213 47.604)"}
ORANGE_700 = "oklch(55.3% .195 38.402)"
# The dark look before there was a light one. Changing a line here changes
# what everybody with a dark device sees.
DARK = {
    "bg": "#0f1117", "card": "#1a1d27", "hover": "#242836", "accent": "#6366f1",
    "accent2": "#818cf8", "text": "#e2e8f0", "muted": "#94a3b8", "border": "#2d3148",
    "success": "#22c55e", "warning": "#eab308", "error": "#ef4444", "strong": "#ffffff",
    "blue": "oklch(70.7% .165 254.624)", "purple": "oklch(71.4% .203 305.504)",
    "orange": "oklch(75% .183 55.934)", "placeholder": "#9ca3af", "control": "#2d3148",
}


def _rule(first_property: str) -> tuple[str, str]:
    """(selector, body) of the one rule that starts with `first_property`."""
    css = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    [found] = re.findall(r"([^{}]+)\{\s*(" + re.escape(first_property) + r":[^}]*)\}", css)
    return found[0].strip(), found[1]


def _palettes() -> tuple[dict[str, str], dict[str, str]]:
    """The light and the dark value of each colour in the list."""
    rows = re.findall(r"--shelf-([\w-]+): var\(--light, (#[0-9a-f]{6})\) var\(--dark, (.+)\);", _rule("--shelf-bg")[1])
    return {n: light for n, light, _ in rows}, {n: dark for n, _, dark in rows}


LIGHT, DARK_NOW = _palettes()


def _rgb(colour: str) -> tuple[float, float, float]:
    """sRGB, 0 to 1, of a hex or an oklch() colour."""
    if colour.startswith("#"):
        return tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lightness, chroma, hue = re.fullmatch(r"oklch\(([\d.]+)% ([\d.]+) ([\d.]+)\)", colour).groups()
    a = float(chroma) * math.cos(math.radians(float(hue)))
    b = float(chroma) * math.sin(math.radians(float(hue)))
    light = float(lightness) / 100
    l, m, s = ((light + x * a + y * b) ** 3 for x, y in (
        (0.3963377774, 0.2158037573), (-0.1055613458, -0.0638541728), (-0.0894841775, -1.2914855480)))
    linear = (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
              -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
              -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)
    return tuple(12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
                 for c in (min(1, max(0, c)) for c in linear))


def _over(colour, share: float, below):
    return tuple(c * share + d * (1 - share) for c, d in zip(colour, below))


def _luminance(rgb) -> float:
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(a, b) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _html_class(page: str) -> str:
    return re.search(r'<html[^>]* class="([^"]*)"', page).group(1)


def test_the_colour_helpers_agree_with_known_values():
    assert _contrast(_rgb("#000000"), WHITE) == pytest.approx(21)
    assert _contrast(_rgb("#767676"), WHITE) == pytest.approx(4.54, abs=0.01)
    assert [round(c * 255) for c in _rgb(DARK["blue"])] == [81, 162, 255]


def test_the_list_and_the_default_stand_on_the_root_and_on_a_dark_part():
    """A value is computed where it is declared: without `.dark` here, a dark part
    of a light page would inherit the light colours."""
    assert _rule("--shelf-bg")[0] == ":root, .dark"
    assert re.findall(r"([^{}]+)\{ --light: ; --dark: initial; \}", re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
                      )[0].strip() == ":root, .dark"


def test_the_dark_colours_are_the_ones_from_before():
    assert DARK_NOW == DARK


def test_every_tailwind_name_points_at_the_list():
    names = re.findall(r"--color-(?:shelf-)?([\w-]+): var\(--shelf-([\w-]+)\);", _rule("--color-shelf-bg")[1])
    assert len(names) == 15
    assert {a.removesuffix("-400") for a, _ in names} == {b for _, b in names} == DARK.keys() - {"placeholder", "control"}
    assert all(a.removesuffix("-400") == b for a, b in names)


@pytest.mark.parametrize("text", TEXTS)
@pytest.mark.parametrize("surface", SURFACES)
def test_light_text_meets_wcag_aa(text, surface):
    assert _contrast(_rgb(LIGHT[text]), _rgb(LIGHT[surface])) >= 4.5


@pytest.mark.parametrize("text", ("success", "warning", "error", "blue", "purple", "orange"))
@pytest.mark.parametrize("surface", SURFACES)
def test_light_text_on_its_own_tint_meets_wcag_aa(text, surface):
    tint = _over(_rgb(TINTS.get(text, LIGHT[text])), 0.2, _rgb(LIGHT[surface]))
    assert _contrast(_rgb(LIGHT[text]), tint) >= 4.5


@pytest.mark.parametrize("surface", SURFACES)
def test_a_light_field_edge_is_visible(surface):
    assert _contrast(_rgb(LIGHT["control"]), _rgb(LIGHT[surface])) >= 3


@pytest.mark.parametrize("fill, share", [
    ("accent", 1), ("accent2", 1), ("success", 1), ("warning", 1), ("error", 1),
    ("accent", 0.9), ("error", 0.9), (ORANGE_700, 1)])
def test_white_text_on_a_light_theme_fill_meets_wcag_aa(fill, share):
    assert _contrast(WHITE, _over(_rgb(LIGHT.get(fill, fill)), share, WHITE)) >= 4.5


def test_the_browser_bar_has_the_page_colours():
    fragment = (ROOT / "app/templates/fragments/theme_color.html").read_text(encoding="utf-8")
    assert set(re.findall(r"#[0-9a-f]{6}", fragment)) == {LIGHT["bg"], DARK["bg"]}


def test_a_new_account_follows_the_device(admin_client):
    page = admin_client.get("/browse").text
    assert _html_class(page) == "auto"
    assert page.count('name="theme-color"') == 2


@pytest.mark.parametrize("theme, colour", [("light", "#f8fafc"), ("dark", "#0f1117")])
def test_a_picked_theme_is_on_the_page(admin_client, theme, colour):
    assert admin_client.post("/api/account/theme", data={"theme": theme}).json() == {"ok": True}
    page = admin_client.get("/browse").text
    assert _html_class(page) == theme
    assert re.findall(r'<meta name="theme-color" content="([^"]+)"', page) == [colour]
    assert _html_class(admin_client.get("/store").text) == theme

    admin_client.post("/api/account/theme", data={"theme": ""})
    assert _html_class(admin_client.get("/browse").text) == "auto"


def test_a_viewer_can_pick_a_theme(viewer_client):
    assert viewer_client.post("/api/account/theme", data={"theme": "dark"}).json() == {"ok": True}


def test_an_unknown_theme_is_refused_and_changes_nothing(admin_client):
    admin_client.post("/api/account/theme", data={"theme": "light"})
    refused = admin_client.post("/api/account/theme", data={"theme": 'x" onload="'}).json()
    assert refused["ok"] is False
    with get_db() as db:
        rows = db.execute("SELECT value FROM user_settings WHERE key = 'theme'").fetchall()
    assert [r["value"] for r in rows] == ["light"]


def test_automatic_again_leaves_no_row(admin_client):
    admin_client.post("/api/account/theme", data={"theme": "dark"})
    admin_client.post("/api/account/theme", data={"theme": ""})
    with get_db() as db:
        assert db.execute("SELECT 1 FROM user_settings WHERE key = 'theme'").fetchone() is None


@pytest.mark.parametrize("stored", ["auto", "Light", 'x" onload="', "dark light"])
def test_a_stored_value_that_is_neither_word_counts_as_automatic(admin_client, admin_user, stored):
    with get_db() as db:
        user_settings.put(db, admin_user["id"], "theme", stored)
    page = admin_client.get("/account").text
    assert _html_class(page) == "auto"
    assert 'data-theme=""' in page


def test_two_members_do_not_share_a_choice(client):
    ann = _create_user("ann", "password123", "Ann", "admin")
    ben = _create_user("ben", "password123", "Ben", "viewer")
    signed_in(client, ann)
    assert client.post("/api/account/theme", data={"theme": "light"}).json() == {"ok": True}
    signed_in(client, ben)
    assert _html_class(client.get("/browse").text) == "auto"
    assert client.post("/api/account/theme", data={"theme": "dark"}).json() == {"ok": True}
    signed_in(client, ann)
    assert _html_class(client.get("/browse").text) == "light"


def test_a_proxy_sign_in_shows_the_choice(proxied_client):
    member = _create_user("member", "password123", "Member", "editor")
    headers = {"Remote-User": "member"}
    assert _html_class(proxied_client.get("/browse", headers=headers).text) == "auto"
    with get_db() as db:
        user_settings.put(db, member["id"], "theme", "light")
    assert _html_class(proxied_client.get("/browse", headers=headers).text) == "light"


def test_reading_as_a_reader_keeps_the_guardians_theme(client):
    owner = _create_user("olive", "password123", "Olive", "admin")
    reader = _create_reader("Mia", guardians=(owner["id"],))
    with get_db() as db:
        user_settings.put(db, owner["id"], "theme", "light")
        user_settings.put(db, reader, "theme", "dark")
    signed_in(client, owner)
    client.cookies.set("shelf_reading_as", str(reader))
    page = client.get("/browse").text
    assert f'<meta name="shelf-reading-as" content="{reader}">' in page
    assert _html_class(page) == "light"


def test_the_setup_page_follows_the_device(client):
    page = client.get("/setup")
    assert page.status_code == 200
    assert _html_class(page.text) == "auto"


def test_signed_out_pages_follow_the_device(client, admin_client, admin_user):
    # Dark for the person signed in: none of it may reach the pages below.
    admin_client.post("/api/account/theme", data={"theme": "dark"})
    share = admin_client.post("/api/share", data={"scope": "collection", "label": "Family"},
                              follow_redirects=False)
    assert share.status_code == 303
    with get_db() as db:
        token = db.execute("SELECT token FROM share_links").fetchone()["token"]
        invite = invites.create(db, 1, "member", created_by=admin_user["id"])["token"]

    # The share link while signed in, then all three signed out.
    assert _html_class(admin_client.get(f"/share/{token}").text) == "auto"
    client.cookies.clear()
    for path in (f"/share/{token}", f"/join/{invite}", "/login"):
        page = client.get(path)
        assert page.status_code == 200, path
        assert _html_class(page.text) == "auto", path


def test_the_stale_page_shows_the_choice(client):
    """A tab opened before the switch of reader: its write is refused with a page
    of its own, which is drawn for the guardian."""
    owner = _create_user("olive", "password123", "Olive", "admin")
    reader = _create_reader("Mia", guardians=(owner["id"],))
    with get_db() as db:
        user_settings.put(db, owner["id"], "theme", "light")
    signed_in(client, owner)
    client.cookies.set("shelf_reading_as", str(reader))
    resp = client.post("/api/items/1/reading-status?reading_as=self",
                       data={"status": "reading"}, follow_redirects=False)
    assert resp.status_code == 409
    assert "<html" in resp.text
    assert _html_class(resp.text) == "light"


def test_every_page_with_its_own_root_takes_the_theme():
    """Nine templates own an <html>; one that names a theme itself ignores the choice."""
    roots = {path.name: tag for path in (ROOT / "app/templates").rglob("*.html")
             for tag in re.findall(r"^<html[^\n]*", path.read_text(encoding="utf-8"), re.M)}
    assert {"base.html", "store.html", "reading_as_stale.html"} <= roots.keys()
    for name, tag in roots.items():
        assert """class="{{ (user or {}).theme or 'auto' }}\"""" in tag, name


def test_the_field_edge_leaves_focus_and_a_refused_field_alone():
    css = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    [selector] = re.findall(r"([^{}]+)\{ border-color: var\(--shelf-control\); \}", css)
    assert selector.strip() == (
        ":is(input, select, textarea).border-shelf-border:not(:focus, .border-shelf-error)")


def test_the_loan_badge_colour_is_the_one_measured():
    built = (ROOT / "static/css/app.css").read_text(encoding="utf-8")
    assert f"--color-orange-700:{ORANGE_700}" in built


def test_an_empty_star_can_be_seen_in_both_themes(admin_client, db):
    """An outline, so that it is not taken for a full star either."""
    item = _insert_item(db, title="Unrated Book")
    db.commit()
    page = admin_client.get(f"/item/{item}").text
    control = page[page.index("data-rating-control"):]
    [name] = set(re.findall(r'<svg aria-hidden="true" class="[^"]*text-shelf-([\w-]+)" viewBox="0 0 24 24" '
                            r'fill="none" stroke="currentColor"', control))
    for palette in (LIGHT, DARK_NOW):
        assert min(_contrast(_rgb(palette[name]), _rgb(palette[s])) for s in SURFACES) >= 3
