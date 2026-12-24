"""Text that no reader can get in their language, because nothing marks it.

`scripts/i18n.py --check` runs this. The catalogs can only be complete for the
strings that are marked, so this looks for the ones that are not:

  1. scripts     a sentence in the first argument of a call that shows it (a
                 toast, a status line, the browser's own dialogs), outside t()
  2. templates   any word in the question before a delete, and two plain words in
                 a row in page text or in an attribute that a reader sees or hears
  3. templates   a media type printed as its code or its English name

It is a net for the common slip and not a proof. It misses a single word, and
text built in Python.

A line that is right as it is carries `i18n: ok — <reason>` in a comment: on the
line of the text, or on any line of the tag that holds the attribute. A marker
with no reason is itself refused.
"""

import re
from html.parser import HTMLParser
from pathlib import Path

from babel.messages.jslexer import tokenize
from jinja2 import Environment, TemplateSyntaxError, nodes

ADVICE = "mark it for translation, or add `i18n: ok — <reason>`"
# The reason ends where the comment does, or with the line.
_MARKER = re.compile(r"i18n:\s*ok\b\s*(?:[—–]|-(?!->))*\s*(.*?)\s*(?=#\}|\*/|-->|$)")

Hit = tuple[int, int, int, str]  # line, first and last line a marker may be on, text


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _short(text: str) -> str:
    return " ".join(text.split())[:80]


# --- rule 1: scripts ------------------------------------------------------------

_SHOWS_TEXT = {"showToast", "setStatus", "alert", "confirm", "prompt"}
_OPEN, _CLOSE = ("(", "[", "{"), (")", "]", "}")


def _is_text(literal: str) -> bool:
    """Whether a string literal holds words: not a lone identifier, nor a lone {place}."""
    body = re.sub(r"\$\{[^}]*\}", " ", literal) if literal[0] == "`" else literal
    body = body[1:-1]
    if re.fullmatch(r"[A-Za-z_][\w-]*|\{\w+\}", body):
        return False
    return re.search(r"[A-Za-z]{2}", body) is not None


def script_hits(source: str) -> list[Hit]:
    tokens = [t for t in tokenize(source, dotted=False) if "comment" not in t.type]
    hits = []
    for i, token in enumerate(tokens[:-1]):
        if token.type != "name" or token.value not in _SHOWS_TEXT or tokens[i + 1].value != "(":
            continue
        depth, translated_at = 0, None  # the depth of the t( that is open
        for j in range(i + 1, len(tokens)):
            t = tokens[j]
            if t.type == "operator" and t.value in _OPEN:
                depth += 1
                if translated_at is None and t.value == "(" and tokens[j - 1].type == "name" \
                        and tokens[j - 1].value == "t":
                    translated_at = depth
            elif t.type == "operator" and t.value in _CLOSE:
                if translated_at == depth:
                    translated_at = None
                depth -= 1
                if depth == 0:
                    break
            elif t.type == "operator" and t.value == "," and depth == 1:
                break  # only the first argument is shown
            elif t.type in ("string", "template_string") and translated_at is None and _is_text(t.value):
                hits.append((t.lineno, t.lineno, t.lineno + t.value.count("\n"), _short(t.value)))
    return hits


# --- templates: Jinja apart from HTML ---------------------------------------------


def _jinja_parts(source: str) -> list[tuple[str, int, int]]:
    """(opening, start, end) of every comment, expression and tag, in order."""
    parts, at = [], 0
    while m := re.compile(r"\{[#{%]").search(source, at):
        opening, start = m.group(), m.start()
        if opening == "{#":
            end = source.find("#}", start + 2)
            end = len(source) if end < 0 else end + 2
        else:
            end = _jinja_end(source, start + 2, "}}" if opening == "{{" else "%}")
        parts.append((opening, start, end))
        at = end
    return parts


def _jinja_end(source: str, at: int, closing: str) -> int:
    quote, depth = "", 0
    while at < len(source):
        c = source[at]
        if quote:
            if c == "\\":
                at += 1
            elif c == quote:
                quote = ""
        elif c in "\"'":
            quote = c
        elif depth == 0 and source.startswith(closing, at):
            return at + 2
        elif c in _OPEN:
            depth += 1
        elif c in _CLOSE:
            depth -= 1
        at += 1
    return len(source)


def _without_jinja(source: str, parts) -> str:
    """The HTML alone. Spaces stand in for the Jinja, so every offset stays right."""
    out, at = [], 0
    for _, start, end in parts:
        out += [source[at:start], re.sub(r"[^\n]", " ", source[start:end])]
        at = end
    return "".join(out) + source[at:]


# --- rule 2: words in a template ----------------------------------------------------

_QUESTIONS = ("hx-confirm", "data-confirm")
_READ_ATTRIBUTES = ("placeholder", "title", "aria-label", "alt")
_WORD = re.compile(r"[A-Za-z]{2,}")
_TWO_WORDS = re.compile(r"[A-Za-z][A-Za-z'’]+ [a-z][a-z'’]+")


class _Page(HTMLParser):
    """Collects the bare words, and where each tag is."""

    def __init__(self, source: str):
        super().__init__(convert_charrefs=True)
        self.starts = [0] + [m.end() for m in re.finditer("\n", source)]
        self.tags: list[tuple[int, int]] = []
        self.hits: list[Hit] = []
        self.skipping = ""
        self.feed(source)
        self.close()

    def _offset(self) -> int:
        line, column = self.getpos()
        return self.starts[line - 1] + column

    def handle_starttag(self, tag, attrs):
        text = self.get_starttag_text()
        first = self.getpos()[0]
        self.tags.append((self._offset(), self._offset() + len(text)))
        if tag in ("script", "style"):
            self.skipping = tag
        for name, value in attrs:
            pattern = _WORD if name in _QUESTIONS else _TWO_WORDS if name in _READ_ATTRIBUTES else None
            if pattern and value and pattern.search(value):
                at = re.search(rf"(?<![\w:-]){name}\s*=", text, re.I)
                line = first + text.count("\n", 0, at.start() if at else 0)
                self.hits.append((line, first, first + text.count("\n"), f'{name}="{_short(value)}"'))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.skipping = ""

    def handle_endtag(self, tag):
        if tag == self.skipping:
            self.skipping = ""

    def handle_data(self, data):
        if self.skipping:
            return
        for n, line in enumerate(data.split("\n"), self.getpos()[0]):
            if _TWO_WORDS.search(line):
                self.hits.append((n, n, n, _short(line)))


# --- rule 3: media types --------------------------------------------------------------

_ENV = Environment(extensions=["jinja2.ext.i18n"])
_TABLE = re.compile(r"(\w+_)?media_type(s|_labels)")
_TRANSLATES = {"_", "gettext", "ngettext", "pgettext"}


def _name(node) -> str:
    return node.name if isinstance(node, nodes.Name) else node.attr if isinstance(node, nodes.Getattr) else ""


def _is_table(node) -> bool:
    return _TABLE.fullmatch(_name(node)) is not None


def _is_code(node) -> bool:
    if isinstance(node, nodes.Getitem):
        return isinstance(node.arg, nodes.Const) and node.arg.value == "media_type"
    return isinstance(node, nodes.Getattr) and node.attr == "media_type"


def _known_code(node: nodes.CondExpr):
    """The code x of `_(table[x]) if x in table else …`, or None."""
    test, shown = node.test, node.expr1
    if (isinstance(test, nodes.Compare) and len(test.ops) == 1 and test.ops[0].op == "in"
            and _is_table(test.ops[0].expr) and isinstance(shown, nodes.Call)
            and _name(shown.node) in _TRANSLATES and len(shown.args) == 1
            and isinstance(shown.args[0], nodes.Getitem)
            and shown.args[0].node == test.ops[0].expr and shown.args[0].arg == test.expr):
        return test.expr
    return None


def _prints_a_type(node, labels: set[str], allowed=None, argument=False) -> bool:
    """Whether printing `node` can print a media type that nothing translates.

    `labels` are the names of a loop over the table. `allowed` is the one code
    that an unknown type falls back to. An `argument` of some other function is
    not printed itself, so there only an untranslated lookup counts.
    """
    def inside(child, **kw):
        return _prints_a_type(child, labels, **({"allowed": allowed, "argument": argument} | kw))

    if isinstance(node, nodes.CondExpr):
        code = _known_code(node)
        if code is not None:
            return node.expr2 is not None and inside(node.expr2, allowed=code)
        return inside(node.expr1) or (node.expr2 is not None and inside(node.expr2))
    if isinstance(node, nodes.Call):
        if isinstance(node.node, nodes.Getattr) and node.node.attr == "get" and _is_table(node.node.node):
            return True
        values = [k.value for k in node.kwargs]
        if _name(node.node) in _TRANSLATES:
            return any(inside(v) for v in values)  # the values are printed as they are
        return any(inside(v, argument=True) for v in node.args + values)
    if isinstance(node, nodes.Getitem) and _is_table(node.node):
        return True
    if _is_code(node):
        return not argument and node != allowed
    if isinstance(node, nodes.Name):
        return not argument and node.name in labels and node != allowed
    if isinstance(node, (nodes.Compare, nodes.Test, nodes.Not, nodes.Getattr, nodes.Getitem)):
        return False
    if isinstance(node, nodes.Filter) and node.name in ("length", "count"):
        return False
    return any(inside(child) for child in node.iter_child_nodes())


def _parse(source: str):
    try:
        return _ENV.parse(source).body[0]
    except (TemplateSyntaxError, IndexError):
        return None  # the app's own tests load every template


def _loop_labels(tag: str) -> set[str]:
    """The names a `{% for %}` tag gives to the entries of a media type table."""
    loop = _parse(tag + "{% endfor %}")
    if not isinstance(loop, nodes.For):
        return set()
    if not any(c.node.attr == "items" and _is_table(c.node.node)
               for c in ([loop.iter] if isinstance(loop.iter, nodes.Call) else []) + list(loop.iter.find_all(nodes.Call))
               if isinstance(c.node, nodes.Getattr)):
        return set()
    return {loop.target.name} if isinstance(loop.target, nodes.Name) else {
        n.name for n in loop.target.find_all(nodes.Name)}


def _media_type_hits(source: str, parts, tags) -> list[Hit]:
    hits, loops = [], []
    for opening, start, end in parts:
        part = source[start:end]
        if opening == "{%":
            word = re.match(r"\{%[-+]?\s*(\w+)", part)
            if word and word[1] == "for":
                loops.append(_loop_labels(part))
            elif word and word[1] == "endfor" and loops:
                loops.pop()
        elif opening == "{{" and not any(a < start < b for a, b in tags):
            output = _parse(part)
            if isinstance(output, nodes.Output) and any(
                    _prints_a_type(n, set().union(*loops)) for n in output.nodes):
                first = _line(source, start)
                hits.append((first, first, _line(source, end), _short(part)))
    return hits


def template_hits(source: str) -> list[Hit]:
    parts = _jinja_parts(source)
    page = _Page(_without_jinja(source, parts))
    return page.hits + _media_type_hits(source, parts, page.tags)


# --- the tree -------------------------------------------------------------------------


def _reason(line: str) -> str | None:
    """The reason in a line's marker: "" when it gives none, None without a marker."""
    m = _MARKER.search(line)
    return m and m[1]


def file_problems(name: str, source: str, find) -> list[str]:
    lines = source.split("\n")
    problems = [(n, f"{name}:{n}: `i18n: ok` needs a reason")
                for n, line in enumerate(lines, 1) if _reason(line) == ""]
    problems += [(line, f"{name}:{line}: {text!r}: {ADVICE}")
                 for line, first, last, text in find(source)
                 if not any(_reason(line) for line in lines[first - 1:last])]
    return [p for _, p in sorted(problems)]


def check_text(root: Path) -> list[str]:
    problems = []
    for folder, pattern, find in (("static/js", "*.js", script_hits),
                                  ("app/templates", "**/*.html", template_hits)):
        for path in sorted((root / folder).glob(pattern)):
            problems += file_problems(path.relative_to(root).as_posix(), path.read_text(encoding="utf-8"), find)
    return problems
