"""Text that no reader can get in their language, because nothing marks it.

`scripts/i18n.py --check` runs this. The catalogs can only be complete for the
strings that are marked, so this looks for the ones that are not:

  1. scripts     a sentence in the first argument of a call that shows it (a
                 toast, a status line, the browser's own dialogs), outside t().
                 The code in a `${...}` is read like the code around it
  2. templates   any word in the question before a delete, and two plain words in
                 a row in page text or in an attribute that a reader sees or
                 hears. A line break may stand between them; Jinja keeps them
                 apart. In the same places, one word that a `{{ ... }}` can show,
                 and two in a row that it or a `{% call %}` hands to a macro
  3. templates   a media type printed as its code or its English name, also from
                 a loop over the table

It is a net for the common slip and not a proof. It misses a single word in page
text or handed to a macro, a call through an attribute (`ns.f(...)`), a value
handed to `_()`, words in `{% set %}`, and text built in Python.

A line that is right as it is carries `i18n: ok — <reason>` in a comment: on any
line from the first word of the text to the second, on any line of the tag that
holds the attribute, or on any line of the `{{ ... }}`. A marker with no reason is itself refused.
"""

import re
from html import unescape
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


def _template_literal(literal: str) -> tuple[str, list[str]]:
    """The literal with a space for each `${...}`, and the code of each."""
    text, codes, at = "", [], 0
    while (start := literal.find("${", at)) >= 0:
        end = _jinja_end(literal, start + 2, "}") - 1  # just past the brace
        if literal[end - 1] != "}":
            break  # it does not close, so it stays text
        text += literal[at:start] + " "
        codes.append(literal[start + 2:end - 1])
        at = end
    return text + literal[at:], codes


def _shows_text(literal: str) -> bool:
    if literal[0] != "`":
        return _is_text(literal)
    text, codes = _template_literal(literal)
    return _is_text(text) or any(script_hits(f"alert({code})") for code in codes)


def _is_text(literal: str) -> bool:
    """Whether a string literal holds words: not a lone identifier, nor a lone {place}."""
    body = literal[1:-1]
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
            elif t.type in ("string", "template_string") and translated_at is None and _shows_text(t.value):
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


def _without_jinja(source: str, parts, fill: str = " ") -> str:
    """The HTML alone. `fill` stands in for the Jinja, so every offset stays right."""
    out, at = [], 0
    for _, start, end in parts:
        out += [source[at:start], re.sub(r"[^\n]", fill, source[start:end])]
        at = end
    return "".join(out) + source[at:]


# --- rule 2: words in a template ----------------------------------------------------

_QUESTIONS = ("hx-confirm", "data-confirm")
_READ_ATTRIBUTES = ("placeholder", "title", "aria-label", "alt")
_WORD = re.compile(r"[A-Za-z]{2,}")
# From the start of a word, and a lookahead: the second word may start a pair too.
_TWO_WORDS = re.compile(r"(?<![A-Za-z])(?<![A-Za-z]['’])(?=([A-Za-z][A-Za-z'’]+\s+[a-z][a-z'’]+))")
# Jinja may stand before a quoted value, and choose between two of them.
_ATTRIBUTE = re.compile(
    r"""([^\s"'>/=\0]+)\s*=(?:((?:[\s\0]*(?:"[^"]*"|'[^']*'))+)|\s*([^\s"'>]+))""")
_APART = "\0"  # stands in for Jinja, so that the words on either side are not a pair


def _unescape(raw: str) -> str:
    """The text as a reader sees it, with its line breaks where the source has them."""
    return "\n".join(unescape(line).replace("\n", " ") for line in raw.split("\n"))


class _Page(HTMLParser):
    """Collects the bare words, and where each tag, attribute value and unread part is."""

    def __init__(self, source: str, parts):
        super().__init__(convert_charrefs=True)
        self.marked = _without_jinja(source, parts, _APART)
        self.starts = [0] + [m.end() for m in re.finditer("\n", source)]
        self.tags: list[tuple[int, int]] = []
        self.values: list[tuple[int, int, str]] = []  # with the attribute's name
        self.unread: list[tuple[int, int]] = []  # scripts, styles and comments
        self.hits: list[Hit] = []
        self.skipping = ""
        self.feed(_without_jinja(source, parts))  # spaces: Jinja may stand between attributes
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
            self._leave_unread(self.tags[-1][1], f"</{tag}")
        # The parser's own `attrs` do not say where Jinja stood in a value.
        for m in _ATTRIBUTE.finditer(self.marked[self.tags[-1][0]:self.tags[-1][1]]):
            name = m[1].lower()
            self.values.append((*(self.tags[-1][0] + at for at in m.span(m.lastindex)), name))
            pattern = _WORD if name in _QUESTIONS else _TWO_WORDS if name in _READ_ATTRIBUTES else None
            value = _unescape((m[2] or m[3]).strip("\"'\0 \n"))
            if pattern and pattern.search(value):
                line = first + text.count("\n", 0, m.start())
                self.hits.append((line, first, first + text.count("\n"),
                                  f'{name}="{_short(value.replace(_APART, " "))}"'))

    def _leave_unread(self, start, closing):
        end = self.marked.lower().find(closing, start)
        self.unread.append((start, end if end >= 0 else len(self.marked)))

    def handle_comment(self, data):
        self._leave_unread(self._offset(), "-->")

    def shows(self, at: int) -> bool:
        """Whether a reader sees or hears what stands at this offset."""
        if any(a <= at < b for a, b in self.unread):
            return False
        if any(a < at < b for a, b in self.tags):
            return any(a <= at < b and name in _READ_ATTRIBUTES + _QUESTIONS for a, b, name in self.values)
        return True

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.skipping = ""

    def handle_endtag(self, tag):
        if tag == self.skipping:
            self.skipping = ""

    def handle_data(self, data):
        if self.skipping:
            return
        # `data` is unescaped, so its length says nothing: text ends at the next `<`.
        start, first = self._offset(), self.getpos()[0]
        end = self.marked.find("<", start)
        text = _unescape(self.marked[start:end if end >= 0 else None])
        lines, reported = text.split("\n"), set()
        for m in _TWO_WORDS.finditer(text):
            one, two = text.count("\n", 0, m.start()), text.count("\n", 0, m.end(1))
            if one not in reported:
                reported.add(one)
                shown = " ".join(lines[one:two + 1]).replace(_APART, " ")
                self.hits.append((first + one, first + one, first + two, _short(shown)))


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
    return _name(node) == "media_type"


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
    if isinstance(node, (nodes.Getitem, nodes.Getattr)) and _is_table(node.node):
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
    if not any(c.node.attr in ("items", "values") and _is_table(c.node.node)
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


# --- rule 2, continued: words in an expression -------------------------------------------


def _literals(node) -> list[str]:
    """The string literals that printing `node` can show."""
    if isinstance(node, nodes.Const):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, nodes.CondExpr):
        shown = [node.expr1, node.expr2]
    elif isinstance(node, (nodes.Or, nodes.And, nodes.Add)):
        shown = [node.left, node.right]
    elif isinstance(node, nodes.Concat):
        shown = node.nodes
    elif isinstance(node, nodes.Filter):
        shown = [node.node, *(node.args[:1] if node.name in ("default", "d") else [])]
    else:
        return []
    return [text for child in shown if child is not None for text in _literals(child)]


def _arguments(node) -> list[str]:
    """The string literals handed to a macro or a function that does not translate."""
    return [text for call in node.find_all(nodes.Call)
            if isinstance(call.node, nodes.Name) and call.node.name not in _TRANSLATES
            for value in [*call.args, *(k.value for k in call.kwargs)] for text in _literals(value)]


def _literal_hits(source: str, parts, page: _Page) -> list[Hit]:
    hits = []
    for opening, start, end in parts:
        part = source[start:end]
        is_call = opening == "{%" and re.match(r"\{%[-+]?\s*call\b", part)
        if not (opening == "{{" or is_call) or not page.shows(start):
            continue
        node = _parse(part + "{% endcall %}" if is_call else part)
        if node is None:
            continue
        printed = [text for n in node.nodes for text in _literals(n)] if isinstance(node, nodes.Output) else []
        # One word is enough in what is printed. In an argument it is mostly a key.
        found = [text for text in printed if _WORD.search(text)]
        found += [text for text in _arguments(node) if _TWO_WORDS.search(text)]
        if found:
            first = _line(source, start)
            hits.append((first, first, _line(source, end), _short(found[0])))
    return hits


def template_hits(source: str) -> list[Hit]:
    parts = _jinja_parts(source)
    page = _Page(source, parts)
    return page.hits + _media_type_hits(source, parts, page.tags) + _literal_hits(source, parts, page)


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
