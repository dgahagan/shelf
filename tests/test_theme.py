"""The light theme: the setting, the class it puts on <html>, and the palette."""
import re
from pathlib import Path

import pytest

from app.database import get_db

CSS = (Path(__file__).parent.parent / "static/css/input.css").read_text(encoding="utf-8")
SURFACES = ("bg", "card", "hover")
TEXTS = ("text", "muted", "accent", "accent2", "success", "warning", "error", "strong")


def _palette(selector: str) -> dict[str, str]:
    body = re.search(re.escape(selector) + r" \{\n(.*?)\}", CSS, re.S).group(1)
    return dict(re.findall(r"(--[\w-]+): (#[0-9a-f]{6});", body))


def _luminance(colour: str) -> float:
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _html_class(page: str) -> str:
    return re.search(r'<html[^>]* class="([^"]*)"', page).group(1)


def test_the_two_light_palettes_are_the_same():
    light = _palette(":root.light")
    assert light and light == _palette(":root.auto")


def test_dark_inside_a_page_restores_the_theme_colours():
    theme, dark = _palette("@theme"), _palette("\n.dark")
    assert theme.items() <= dark.items()
    # Everything the light theme changes has to come back, not only shelf-*.
    changed = {name for name in _palette(":root.light") if name.startswith("--color-")}
    assert changed - {"--color-purple-400", "--color-orange-400"} <= dark.keys()


@pytest.mark.parametrize("text", TEXTS)
@pytest.mark.parametrize("surface", SURFACES)
def test_light_text_meets_wcag_aa(text, surface):
    light = _palette(":root.light")
    assert _contrast(light[f"--color-shelf-{text}"], light[f"--color-shelf-{surface}"]) >= 4.5


@pytest.mark.parametrize("button", ("accent", "accent2", "success", "warning", "error"))
def test_white_text_on_a_light_theme_button_meets_wcag_aa(button):
    assert _contrast("#ffffff", _palette(":root.light")[f"--color-shelf-{button}"]) >= 4.5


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
        assert db.execute("SELECT theme FROM users WHERE theme IS NOT NULL").fetchone()[0] == "light"


def test_the_sign_in_page_follows_the_device(client, admin_client):
    client.cookies.clear()
    assert _html_class(client.get("/login").text) == "auto"
