#!/usr/bin/env python3
"""Tripwire lint: every colour in a page follows the light and the dark theme.

The colours of both themes stand in one list in static/css/input.css, and a page
names them (`text-shelf-text`, `var(--shelf-card)`). A fixed colour is right in
one theme only, and whoever writes it sees only the theme their own device has.
This reads the templates, the first-party scripts and the text the Python code
sends out, and refuses:

1. a Tailwind palette colour that is not in `ALLOWED`;
2. white text with no solid coloured fill in the same class list, and black text
   that is not on the yellow Wishlist badge;
3. a faded text colour or a placeholder colour;
4. a hex colour outside `HEX_FILES`;
5. an <html> tag without the theme class.

A class list is one `class` attribute, or one quoted string in an Alpine
expression, a script or Python. The branches of a Jinja `{% if %}` in it are read
one at a time. Comments and docstrings are skipped.

Run directly (exit 1 on violations) or via tests/test_colour_lint.py.
"""

import ast
import io
import itertools
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SCAN_GLOBS = [
    ("app/templates", "**/*.html"),
    ("static/js", "**/*.js"),
    ("app", "**/*.py"),
]

# input.css gives the three -400 text colours a value for each theme. Their -500
# tints and the loan badge's fill read well in both.
ALLOWED = {
    "text-blue-400", "text-purple-400", "text-orange-400",
    "bg-blue-500/20", "bg-blue-500/30", "bg-purple-500/20", "bg-purple-500/30",
    "bg-orange-500/20", "bg-orange-500/30", "bg-orange-700",
}
# A black layer over a picture, the camera or the page is the same in both themes.
SCRIM = re.compile(r"(?:bg|from|to|via)-black(?:/\d+)?")

# Files with colours of their own (path from the repository root: reason).
HEX_FILES = {
    "static/js/wrapup.js": "the shared picture is dark whatever the sender's theme",
    "app/templates/valuation_report.html": "printed, with print colours of its own",
    "app/templates/label_sheet_base.html": "printed: black on white",
    "app/templates/location_labels.html": "printed: black on white",
    "app/services/code128.py": "a barcode is black on white",
    "app/templates/fragments/theme_color.html": "a <meta> tag cannot read a CSS variable",
}

# (file, class, a piece of its line, reason). The piece keeps a second use in the
# same file refused. tests/test_colour_lint.py fails on a row that matches nothing.
EXCEPTIONS = [
    ("app/templates/fragments/item_card.html", "text-white", "{{ item.title }}",
     "the title over a cover, on a black gradient"),
    ("app/templates/fragments/item_card.html", "text-gray-300", "{{ item.authors }}",
     "the author over a cover, on a black gradient"),
    ("app/templates/fragments/item_card.html", "text-white", "bg-black/70 border border-white/20",
     "the RomM link over a cover"),
    ("app/templates/fragments/item_card.html", "border-white/20", "bg-black/70 border border-white/20",
     "the RomM link over a cover"),
    ("app/templates/fragments/cover_search.html", "text-gray-300", "Current: English cover",
     "a caption on black, over a cover"),
    ("app/templates/fragments/cover_search.html", "text-gray-300", "{{ c.source }}",
     "a caption on black, over a cover"),
    ("app/templates/fragments/series_card.html", "text-white", "series-number-badge",
     "the number on black, over a cover"),
    ("static/js/app.js", "text-white", "colors[type] || 'bg-shelf-accent'",
     "a toast: its fill is in the expression beside it"),
]

_VARIANTS = re.compile(r"(?:[\w\[\]&>*=.-]+:)+!?$")  # `hover:`, `sm:hover:`, just before a class
_PALETTE = (r"(?:white|black|(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan"
            r"|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3})")
_RAW = re.compile(
    r"(?<![\w-])(?P<cls>(?:text|bg|border(?:-[trblxyse])?|ring(?:-offset)?|outline|fill|stroke|from|to|via|divide|accent"
    r"|shadow|decoration|caret)-" + _PALETTE + r"(?:/(?:\d+|\[[^\]]*\]))?)(?![\w/-])")
_FADED = re.compile(r"(?<![\w-])(?P<cls>text-shelf-\w+/(?:\d+|\[[^\]]*\]))")
_PLACEHOLDER = re.compile(r"(?<![\w-])(?P<cls>placeholder-(?:shelf-\w+|" + _PALETTE + r")(?:/\d+)?)(?![\w-])")
_PLACEHOLDER_VARIANT = re.compile(r"(?<![\w-])(?P<cls>(?:[\w-]+:)*placeholder:text-[\w/-]+)")
_FILL = re.compile(r"(?P<variants>(?:[\w-]+:)*)bg-(?:shelf-(?:accent2?|success|warning|error)(?:/90)?|orange-700)")
_BACKGROUND = re.compile(r"(?P<variants>(?:[\w-]+:)*)bg-(?:shelf-|transparent\b|" + _PALETTE + r")\S*")
_TEXT = re.compile(r"(?P<variants>(?:[\w-]+:)*)text-(?:shelf-|" + _PALETTE + r")\S*")
_HEX = re.compile(r"(?<![\w&/#-])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])")
_HTML_ROOT = re.compile(r"<html\b[^\n]*", re.I)
THEME_CLASS = """class="{{ (user or {}).theme or 'auto' }}\""""

_JINJA = re.compile(r"\{%-?\s*(\w+).*?%\}|\{\{.*?\}\}", re.S)
_CLASS_ATTR = re.compile(r"""(?<![\w:.@-])class\s*=\s*(["'])""")
_QUOTED = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"")


def _blank(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def _strip_template_comments(src: str) -> str:
    """Jinja, HTML and CSS comments become spaces, so places in the file stay."""
    for pattern in (r"\{#.*?#\}", r"<!--.*?-->"):
        src = re.sub(pattern, _blank, src, flags=re.S)
    return re.sub(r"<style\b.*?</style>",
                  lambda m: re.sub(r"/\*.*?\*/", _blank, m.group(0), flags=re.S), src, flags=re.S)


_JS_TOKEN = re.compile(
    r"""(?P<comment>/\*.*?\*/|//[^\n]*)"""
    r"""|'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`"""
    # A regular expression stands where a value can start: after an operator or `return`.
    r"""|(?:(?<=[(,=:\[!&|?{};+])|(?<=return))\s*/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/""", re.S)


def _strip_js_comments(src: str) -> str:
    """Comments become spaces; `//` inside a string or a regular expression stays."""
    return _JS_TOKEN.sub(lambda m: _blank(m) if m.group("comment") else m.group(0), src)


def _joints(src: str) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """(start, end) of what stands between two literals that Python joins into
    one text, `"#" "6366f1"`: from the closing quote to past the opening one."""
    found = []
    depth, closing = 0, None  # inside how many f-strings; where the last text's quote stands
    for token in tokenize.generate_tokens(io.StringIO(src).readline):
        kind = tokenize.tok_name[token.type]
        if kind in ("NL", "COMMENT"):
            continue
        opens = re.match(r"\w*(\"\"\"|\'\'\'|[\"'])", token.string) if kind in ("STRING", "FSTRING_START") else None
        if opens and depth == 0 and closing:
            found.append((closing, (token.start[0], token.start[1] + opens.end())))
        depth += {"FSTRING_START": 1, "FSTRING_END": -1}.get(kind, 0)
        if kind in ("STRING", "FSTRING_END") and depth == 0:
            quote = len(opens[1] if opens else token.string)
            closing = (token.end[0], token.end[1] - quote)
        elif depth == 0:
            closing = None
    return found


def _python_text(src: str) -> str:
    """Only the string literals that are not docstrings, each at its own place."""
    tree = ast.parse(src)
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                  and node.body and isinstance(node.body[0], ast.Expr)}
    lines = src.encode("utf-8").splitlines(keepends=True)
    starts = list(itertools.accumulate((len(line) for line in lines), initial=0))
    raw, kept = b"".join(lines), bytearray(re.sub(rb"[^\n]", b" ", b"".join(lines)))

    def keep(node):
        a, b = starts[node.lineno - 1] + node.col_offset, starts[node.end_lineno - 1] + node.end_col_offset
        kept[a:b] = raw[a:b]

    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str) or isinstance(node, ast.JoinedStr)) \
                and id(node) not in docstrings:
            keep(node)

    def place(line, column):
        return starts[line - 1] + len(lines[line - 1].decode("utf-8")[:column].encode("utf-8"))

    # Join the literals of one text (G88). The line breaks between them move past
    # the word that the two make together, so places keep their line.
    for start, end in reversed(_joints(src)):
        a, b = place(*start), place(*end)
        after = b
        if re.match(rb"[\w#:/-]", kept[a - 1:a]):
            after += len(re.match(rb"[\w#:/-]*", kept[b:]).group(0))
        kept[a:after] = kept[b:after] + b"\n" * raw.count(b"\n", a, b)
    text = kept.decode("utf-8", errors="replace")
    # An issue number in the comment of an SQL string: `-- Music releases (#109)`.
    return re.sub(r"(?m)(?:^|(?<=\s))--\s[^\n]*",
                  lambda m: re.sub(r"\(#\d+[a-z]?\)", _blank, m.group(0)), text)


def _attr_end(src: str, start: int, quote: str) -> int:
    """The end of an attribute value; a quote inside a Jinja tag does not end it."""
    i = start
    while i < len(src) and src[i] != quote:
        tag = _JINJA.match(src, i)
        i = tag.end() if tag else i + 1
    return i


def _branches(value: str) -> list[str]:
    """Every text a class attribute can have: one per way through its {% if %}s,
    and one per quoted string of a {{ … if … else … }}."""
    root: list = []
    stack = [root]            # the open sequence of parts
    choices: list[list] = []  # per open if: its arms, and whether it has an else
    at = 0

    def add(part):
        stack[-1].append(part)

    for tag in _JINJA.finditer(value):
        add(value[at:tag.start()])
        at = tag.end()
        word = tag.group(1)
        if word is None:
            strings = [a or b for a, b in _QUOTED.findall(tag.group(0))]
            add([[s] for s in strings] or " ")
        elif word == "if":
            choices.append([[], False])
            stack.append(choices[-1][0])
            arm: list = []
            choices[-1][0] = [arm]
            stack[-1] = arm
        elif word in ("elif", "else") and choices:
            arm = []
            choices[-1][0].append(arm)
            choices[-1][1] = choices[-1][1] or word == "else"
            stack[-1] = arm
        elif word == "endif" and choices:
            arms, complete = choices.pop()
            stack.pop()
            add(arms if complete else [*arms, []])
    add(value[at:])

    def texts(sequence) -> list[str]:
        ways = [[part] if isinstance(part, str) else [t for arm in part for t in texts(arm)] for part in sequence]
        # Past this many, take the whole as one list rather than hang.
        if len(ways) and _product(ways) > 4096:
            return [" ".join(t for way in ways for t in way)]
        return ["".join(way) for way in itertools.product(*ways)]

    return texts(root)


def _product(ways: list[list[str]]) -> int:
    total = 1
    for way in ways:
        total *= len(way)
    return total


def _class_lists(text: str, template: bool) -> list[tuple[int, int, list[str]]]:
    """(start, end, texts) of every `class` attribute of a template."""
    if not template:
        return []
    found = []
    for m in _CLASS_ATTR.finditer(text):
        end = _attr_end(text, m.end(), m.group(1))
        found.append((m.end(), end, _branches(text[m.end():end])))
    return found


def _around(text: str, a: int, b: int) -> str:
    """The quoted string that holds text[a:b]: up to the nearest quotes."""
    start = max(text.rfind(q, 0, a) for q in "'\"`") + 1
    ends = [e for e in (text.find(q, b) for q in "'\"`") if e >= 0]
    return text[start:min(ends) if ends else len(text)]


def _fills(variants: str, words: list[str]) -> bool:
    """A solid fill that is there whenever the text colour is: also in a state,
    such as hover, that changes the fill and leaves the text."""
    fills: dict[str, bool] = {}
    for word in words:
        if m := _BACKGROUND.fullmatch(word):
            fills[m["variants"]] = bool(_FILL.fullmatch(word))
    if not fills.get(variants, fills.get("", False)):
        return False
    own_text = {m["variants"] for w in words if (m := _TEXT.fullmatch(w))}
    return bool(variants) or all(solid for state, solid in fills.items() if state not in own_text)


def _unreadable(cls: str, variants: str, texts: list[str]) -> bool:
    """White or black text that some way through its class list leaves without its fill."""
    for text in texts:
        words = text.replace("!", "").split()
        if variants + cls not in words:
            continue
        if cls == "text-black":
            if not ("dark" in words and any(re.fullmatch(r"bg-shelf-warning(?:/90)?", w) for w in words)):
                return True
        elif not _fills(variants, words):
            return True
    return False


# An id, not a colour: `href="#add"`, `hx-target="#bad"`, `querySelector('#fed')`.
_ID_BEFORE = re.compile(
    r"""(?:\b(?:href|action|formaction|for|hx-[\w-]+|data-[\w-]*(?:source|target))\s*=\s*["'][^"']*"""
    r"""|(?:querySelector(?:All)?|closest|matches|find|findAll|locator|getElementById)\(\s*["'`][^"'`]*"""
    r"""|\bhtmx\.\w+\([^()]*|\b(?:target|source|select)\s*:\s*["'])$""")


def _violations(name: str, text: str, src: str) -> list[tuple[int, str, str]]:
    template = name.endswith(".html")
    lists = _class_lists(text, template)
    lines = src.split("\n")
    found: list[tuple[int, str, str]] = []

    def line_of(at: int) -> int:
        return text.count("\n", 0, at) + 1

    def variants_of(at: int) -> str:
        m = _VARIANTS.search(text, max(0, at - 60), at)
        return m.group(0).rstrip("!") if m else ""

    def refuse(at: int, what: str, instead: str) -> None:
        line = line_of(at)
        cls = what.rsplit(":", 1)[-1]
        if not any(file == name and c == cls and piece in lines[line - 1] for file, c, piece, _ in EXCEPTIONS):
            found.append((line, what, instead))

    for m in _RAW.finditer(text):
        cls, variants = m["cls"], variants_of(m.start())
        if cls in ALLOWED or SCRIM.fullmatch(cls):
            continue
        what = variants + cls
        if cls in ("text-white", "text-black"):
            texts = next((t for a, b, t in lists if a <= m.start() < b), None) or [_around(text, m.start(), m.end())]
            if not _unreadable(cls, variants, texts):
                continue
            refuse(m.start(), what,
                   "text-shelf-strong on a neutral surface; white needs a solid bg-shelf-* or bg-orange-700 "
                   "in the same class list" if cls == "text-white" else
                   "text-shelf-strong; black is for `dark bg-shelf-warning/90`, all three in the same class list")
            continue
        refuse(m.start(), what, "a shelf-* colour, which has a value for each theme")
    for m in _FADED.finditer(text):
        refuse(m.start(), variants_of(m.start()) + m["cls"],
               "the colour without fading: text-shelf-muted is the faintest that can be read in both themes")
    for pattern in (_PLACEHOLDER, _PLACEHOLDER_VARIANT):
        for m in pattern.finditer(text):
            refuse(m.start(), m["cls"], "nothing: input.css colours every placeholder")
    if name not in HEX_FILES:
        for m in _HEX.finditer(text):
            before = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
            if not _ID_BEFORE.search(before):
                refuse(m.start(), m.group(0), "var(--shelf-…) in a style or an SVG, or a shelf-* class")
    if template:
        for m in _HTML_ROOT.finditer(text):
            if THEME_CLASS not in m.group(0):
                refuse(m.start(), "<html> without the theme", THEME_CLASS)
    return sorted(found)


def find_violations(root: Path = ROOT) -> list[str]:
    violations = []
    for base, glob in SCAN_GLOBS:
        for path in sorted((root / base).glob(glob)):
            name = path.relative_to(root).as_posix()
            src = path.read_text(encoding="utf-8")
            strip = {".html": _strip_template_comments, ".js": _strip_js_comments, ".py": _python_text}[path.suffix]
            violations += [f"{name}:{line}: {what} — write this instead: {instead}"
                           for line, what, instead in _violations(name, strip(src), src)]
    return violations


def main() -> int:
    violations = find_violations()
    if violations:
        print(f"Colour lint: {len(violations)} colour(s) that ignore the theme\n")
        for v in violations:
            print(f"  {v}")
        return 1
    print("Colour lint: every colour follows the theme.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
