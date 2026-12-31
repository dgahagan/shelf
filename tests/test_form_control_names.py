"""Every field and list box has a name for a screen reader.

Read from the template source, so that each tab, role and empty state counts, also
those that no browser test opens. A name is a label (around the field, or by `for`),
an aria-label or a placeholder. What a script builds is not seen here.
"""
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parent.parent / "app" / "templates"
NAMES = ("aria-label", ":aria-label", "aria-labelledby", "placeholder", ":placeholder")
NO_NAME_NEEDED = ("hidden", "submit", "button", "reset", "image")


def _lines(text):
    return "\n" * text.count("\n")


class _Controls(HTMLParser):
    def __init__(self):
        super().__init__()
        self.controls = []  # [line, tag, attributes, named]
        self.labelled = set()
        self.label = None  # {"text": bool, "holds": [controls]} inside a <label>
        self.in_select = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "label":
            self.labelled.update(attrs[k] for k in ("for", ":for") if attrs.get(k))
            self.label = {"text": False, "holds": []}
        elif self.label and attrs.get("x-text"):
            self.label["text"] = True
        if tag not in ("input", "select", "textarea") or attrs.get("type") in NO_NAME_NEEDED:
            return
        if "hidden" in (attrs.get("class") or "").split():
            return  # a file input that a button opens
        control = [self.getpos()[0], tag, attrs, any((attrs.get(k) or "").strip() for k in NAMES)]
        self.controls.append(control)
        if self.label:
            self.label["holds"].append(control)
        self.in_select = tag == "select"

    def handle_endtag(self, tag):
        if tag == "select":
            self.in_select = False
        elif tag == "label" and self.label:
            for control in self.label["holds"]:
                control[3] = control[3] or self.label["text"]
            self.label = None

    def handle_data(self, data):
        # The options of a list box inside the label are not its name.
        if self.label and data.strip() and not self.in_select:
            self.label["text"] = True


def _controls(source):
    """(how many, ["line: tag" of each without a name])"""
    source = re.sub(r"\{#.*?#\}", lambda m: _lines(m.group()), source, flags=re.S)
    source = re.sub(r"\{%.*?%\}", lambda m: _lines(m.group()), source, flags=re.S)
    # An expression can hold quotes. The same one gives the same word, so ids still match.
    words = {}
    source = re.sub(
        r"\{\{.*?\}\}",
        lambda m: f"expr{words.setdefault(''.join(m.group().split()), len(words))}" + _lines(m.group()),
        source, flags=re.S)
    parser = _Controls()
    parser.feed(source)
    return len(parser.controls), [
        f"{line}: <{tag}> {attrs.get('name') or attrs.get('x-model') or ''}"
        for line, tag, attrs, named in parser.controls
        if not named and not {attrs.get("id"), attrs.get(":id")} & parser.labelled]


def test_every_form_control_has_a_name():
    seen, nameless = 0, []
    for path in sorted(TEMPLATES.rglob("*.html")):
        count, bad = _controls(path.read_text())
        seen += count
        nameless += [f"{path.relative_to(TEMPLATES)}:{one}" for one in bad]
    assert seen > 300, "the templates were not read"
    assert not nameless, "no label, aria-label or placeholder:\n" + "\n".join(nameless)


@pytest.mark.parametrize("html, named", [
    ('<select name="x"><option>A</option></select>', False),
    ('<label>Kind</label><select name="x"></select>', False),
    ('<label><select name="x"><option>A</option></select></label>', False),
    ('<label for="{{ a.id }}">Kind</label><input id="{{ b.id }}">', False),
    ('<input aria-label="">', False),
    ('<label for="n-{{ a.id }}">Kind</label><input id="n-{{ a.id }}">', True),
    ("<label>{{ _('Kind') }} <select><option>A</option></select></label>", True),
    ('<label><input type="checkbox"><span x-text="name"></span></label>', True),
    ("<input aria-label=\"{{ _(\"Dan's\") }}\">", True),
    ('<input type="hidden" name="x"><input type="file" class="hidden">', True),
])
def test_what_counts_as_a_name(html, named):
    assert (_controls(html)[1] == []) is named


def test_no_space_stands_around_a_status_buttons_word():
    """The busy spinner would make a space after the word part of the button's name. A
    changed name is read out again, with the old state."""
    source = (TEMPLATES / "fragments" / "reading_status.html").read_text()
    words = re.findall(r'<button id="status-.*?>\n(?:\s*\{#-.*?-#\}\n)?\s*(\{\{.*?\}\})\n\s*</button>', source, re.S)
    assert len(words) == 5
    assert all(w.startswith("{{-") and w.endswith("-}}") for w in words), words
