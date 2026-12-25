"""The colour lint runs with the unit suite (scripts/check_colours.py).

Each rule has text it refuses and text it lets through, so a rule that stops
seeing its target goes red here and not in a page nobody opened in light.
"""

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("check_colours", ROOT / "scripts" / "check_colours.py")
check_colours = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_colours)

PAGE = "app/templates/page.html"
SCRIPT = "static/js/page.js"
CODE = "app/page.py"


@pytest.fixture
def lint(tmp_path):
    def run(text, name=PAGE):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        found = check_colours.find_violations(tmp_path)
        path.unlink()
        # "<file>:<line>: <what> — write this instead: …" -> (line, what)
        return [(int(m[1]), m[2]) for m in (re.match(r"[^:]+:(\d+): (.+?) — write", v) for v in found)]
    return run


def test_the_tree_is_clean():
    violations = check_colours.find_violations()
    assert not violations, "\n" + "\n".join(violations)


# --- 1. palette colours ---------------------------------------------------------

@pytest.mark.parametrize("cls", [
    "text-red-400", "bg-gray-800", "border-white/20", "hover:text-yellow-300", "bg-white",
    "text-blue-500", "bg-orange-500", "bg-blue-500", "sm:hover:bg-slate-900/50", "border-t-red-500",
    "from-indigo-500", "bg-orange-700/50"])
def test_a_palette_colour_is_refused(lint, cls):
    assert lint(f'<p class="p-2 {cls} rounded">x</p>') == [(1, cls)]


def test_the_colours_with_a_light_value_pass(lint):
    assert lint('<p class="bg-blue-500/20 text-blue-400 bg-purple-500/20 text-purple-400">x</p>\n'
                '<p class="bg-orange-500/20 text-orange-400 bg-black/60 from-black/80 bg-black">x</p>\n'
                '<p class="bg-shelf-card text-shelf-text border-shelf-border hover:bg-shelf-hover/50">x</p>\n'
                '<p class="my-text-red-400 text-red-400-ish">x</p>') == []


# --- 2. white and black text ------------------------------------------------------

@pytest.mark.parametrize("markup", [
    '<b class="text-white">x</b>',
    '<b class="hover:text-white">x</b>',
    '<b class="bg-shelf-hover text-white">x</b>',
    # Not solid enough for white in light.
    '<b class="bg-shelf-accent/80 text-white">x</b>',
    '<b class="bg-shelf-accent/20 text-white">x</b>',
    # The error fill is light in the dark theme, so its text is text-shelf-bg (G313).
    '<b class="bg-shelf-error text-white">x</b>',
    '<b class="bg-shelf-error/90 text-white">x</b>',
    '<b class="{% if late %}bg-shelf-error/90{% else %}bg-orange-700{% endif %} text-white">x</b>',
    # A fill that is there only on hover, and one in another branch.
    '<b class="hover:bg-shelf-accent text-white">x</b>',
    '<b class="{% if on %}bg-shelf-accent{% endif %} text-white">x</b>',
    '<b class="{% if on %}bg-shelf-accent{% else %}bg-shelf-hover{% endif %} text-white">x</b>',
    '<b class="{% if on == "a" %}bg-shelf-accent{% else %}text-white{% endif %}">x</b>',
    # A fill in another element of the same line, and in the other string.
    '<i class="bg-shelf-accent">y</i><b class="text-white">x</b>',
    """<b :class="on ? 'bg-shelf-accent' : 'text-white'">x</b>""",
    """<b class="bg-shelf-accent" :class="on ? 'text-white' : ''">x</b>""",
    # Important, in both spellings.
    '<b class="text-white!">x</b>',
    '<b class="hover:!text-white">x</b>',
    # The fill turns neutral or thin while the text stays white.
    '<b class="bg-shelf-accent text-white hover:bg-shelf-hover">x</b>',
    '<b class="bg-shelf-accent text-white sm:hover:bg-shelf-accent/20!">x</b>',
    '<b class="bg-shelf-accent hover:bg-shelf-hover hover:text-white">x</b>',
])
def test_white_text_without_its_fill_is_refused(lint, markup):
    [(line, what)] = lint(markup)
    assert line == 1 and what in ("text-white", "hover:text-white")


@pytest.mark.parametrize("markup", [
    '<b class="bg-shelf-accent text-white hover:bg-shelf-accent2">x</b>',
    '<b class="hover:bg-shelf-accent hover:text-white">x</b>',
    '<b class="{% if late %}bg-shelf-error text-shelf-bg{% else %}bg-orange-700 text-white{% endif %}">x</b>',
    '<b class="{% if on == "a" %}bg-shelf-accent text-white{% else %}text-shelf-muted{% endif %}">x</b>',
    """<b :class="on ? 'bg-shelf-accent text-white' : 'text-shelf-muted'">x</b>""",
    """<b class="{{ 'bg-shelf-accent text-white' if on else 'text-shelf-muted' }}">x</b>""",
    '{% set btn = "bg-shelf-accent text-white" %}<b class="{{ btn }}">x</b>',
    '<b class="bg-shelf-accent! text-white!">x</b>',
    # The text changes with the fill.
    '<b class="bg-shelf-accent text-white hover:bg-shelf-hover hover:text-shelf-strong">x</b>',
])
def test_white_text_on_its_fill_passes(lint, markup):
    assert lint(markup) == []


def test_black_text_is_for_the_yellow_badge_only(lint):
    assert lint('<b class="dark bg-shelf-warning/90 text-black">x</b>') == []
    # Without `dark` the yellow is a dark brown on a light page.
    assert lint('<b class="bg-shelf-warning/90 text-black">x</b>') == [(1, "text-black")]
    assert lint('<b class="dark bg-shelf-card text-black">x</b>') == [(1, "text-black")]


# --- 3. faded text ------------------------------------------------------------------

@pytest.mark.parametrize("cls", ["text-shelf-muted/70", "hover:text-shelf-error/60", "placeholder-shelf-muted/50",
                                 "placeholder-shelf-muted", "placeholder:text-shelf-muted"])
def test_faded_text_and_placeholder_colours_are_refused(lint, cls):
    assert lint(f'<input class="border {cls}">') == [(1, cls)]


def test_a_faded_surface_passes(lint):
    assert lint('<p class="text-shelf-muted bg-shelf-accent/20 border-shelf-border/50" placeholder="x">x</p>') == []


# --- 4. hex colours -----------------------------------------------------------------

@pytest.mark.parametrize("name, text", [
    (PAGE, '<rect fill="#1a1d27"/>'),
    (PAGE, '<p style="color:#fff">x</p>'),
    (PAGE, '<style>\n.a { color: #94a3b8; }\n</style>'),
    (SCRIPT, "const line = '#6366f1';"),
    (SCRIPT, "ctx.fillStyle = `#fff`;"),
    (PAGE, '<p style="color:#fff8">x</p>'),
    ("static/js/parts/page.js", "const line = '#6366f1';"),
    (CODE, 'MARK = "#6366f1"'),
    # One text in several literals (G88).
    (CODE, 'MARK = "#" "6366f1"'),
    (CODE, "MARK = ('#63'  # half\n        f'66f1')"),
    (CODE, "MARK = f'{1}#63' \"\"\"66f1\"\"\""),
    (CODE, 'MARK = "#123"'),
    (CODE, "def f(x):\n    return f'<circle r=\"{x}\" stroke=\"#1a1d27\"/>'"),
    (CODE, "def f(x):\n    return ('<svg>'\n            f'<rect fill=\"#123456\" y=\"{x}\"/>')"),
])
def test_a_hex_colour_is_refused(lint, name, text):
    line = next(n for n, row in enumerate(text.split("\n"), 1) if "#" in row)
    [(found, what)] = lint(text, name)
    assert found == line and re.fullmatch(r"#[0-9a-f]+", what)


@pytest.mark.parametrize("name, text", [
    (PAGE, '<a href="#add">x</a><div hx-target="#bad" hx-include="#fed, #dad"></div>'),
    (PAGE, "<span>&#128214;</span>"),
    (PAGE, "{# was #1a1d27 #}<!-- and #fff -->\n<style>/* #fff */ .a { color: var(--shelf-text); }</style>"),
    (SCRIPT, "// drawn in #6366f1 (#125)\n/* #fff */\ndocument.querySelector('#add').closest('#bad');"),
    (CODE, '"""Growth in #6366f1 (#120)."""\n# and #fff\nx = 1  # "#123456"'),
    (CODE, 'TABLES = """\nCREATE TABLE a (id);\n-- RomM (#100)\nCREATE TABLE b (id);\n"""'),
])
def test_what_only_looks_like_a_hex_colour_passes(lint, name, text):
    assert lint(text, name) == []


def test_text_joined_from_several_literals_keeps_its_lines(lint):
    assert lint('A = ("é one "\n     "two "\n     "#6366f1 "\n     "x")\nB = "#1a1d27"', CODE) == [
        (3, "#6366f1"), (5, "#1a1d27")]
    # A fill in the piece before is in the same class list.
    assert lint("A = ('<b class=\"bg-shelf-accent '\n     'text-white\">')", CODE) == []
    assert lint("A = ['bg-shelf-accent ', 'text-white']", CODE) == [(1, "text-white")]


def test_an_address_in_a_script_does_not_hide_the_rest_of_its_line(lint):
    assert lint("const a = 'https://example.org', b = '#6366f1';", SCRIPT) == [(1, "#6366f1")]
    assert lint("const a = /['\"]/.test(x), b = '#6366f1'; // ok", SCRIPT) == [(1, "#6366f1")]


# --- 5. the theme on <html> ------------------------------------------------------------

def test_a_page_that_names_its_own_theme_is_refused(lint):
    assert lint('<!DOCTYPE html>\n<html lang="en" class="dark">') == [(2, "<html> without the theme")]
    assert lint('<html lang="en">') == [(1, "<html> without the theme")]
    assert lint('<HTML lang="en">') == [(1, "<html> without the theme")]
    assert lint("""<html lang="en" class="{{ (user or {}).theme or 'auto' }}">""") == []


# --- the lists of what may stand ----------------------------------------------------------

@pytest.mark.parametrize("name, cls, piece, reason", check_colours.EXCEPTIONS)
def test_every_exception_is_still_needed(name, cls, piece, reason):
    lines = (ROOT / name).read_text(encoding="utf-8").split("\n")
    assert [line for line in lines if cls in line and piece in line], "remove this exception"
    assert reason


def test_every_file_with_its_own_colours_still_has_some(monkeypatch):
    listed = set(check_colours.HEX_FILES)
    monkeypatch.setattr(check_colours, "HEX_FILES", {})
    assert {v.split(":")[0] for v in check_colours.find_violations()} == listed


def test_an_exception_covers_its_line_and_not_the_file(tmp_path):
    name, cls, piece, _ = check_colours.EXCEPTIONS[0]
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    path.write_text(f'<p class="{cls}">{piece}</p>\n<p class="{cls}">another</p>\n', encoding="utf-8")
    [violation] = check_colours.find_violations(tmp_path)
    assert violation.startswith(f"{name}:2: {cls}")


def test_make_checks_fast_runs_it():
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    [row] = re.findall(r"^checks-fast:.*$", makefile, re.M)
    assert "check-colours" in row.split()
