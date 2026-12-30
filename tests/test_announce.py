"""Nothing Shelf shows a person can bypass static/js/announce.js by accident.

The browser half (what reaches a live region, and when) is tests/e2e/test_announce.py.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "app" / "templates"
SCRIPTS = ROOT / "static" / "js"

# A whole start tag, with Jinja blocks and quoted values that may hold a ">".
_TAG = re.compile(r"""<\w+(?:"[^"]*"|'[^']*'|\{[{%#].*?[}%#]\}|[^>"'])*>""", re.S)

# Red text that a script shows or fills and that is no message: a word in a list, a
# button, a badge. The camera overlay's badge is spoken by announceOverlay (app.js).
_NO_MESSAGE = (
    'x-text="entry.w"', 'data-testid="series-book-missing"', 'data-testid="libraries-delete"',
    'x-show="plan.summary.errors.length > 0"', 'x-text="scanResult.label',
)


def _tags():
    for path in sorted(TEMPLATES.rglob("*.html")):
        for tag in _TAG.findall(path.read_text(encoding="utf-8")):
            yield path.relative_to(TEMPLATES).as_posix(), tag


def test_only_show_toast_puts_something_in_the_toast_container():
    users = {p.name for p in SCRIPTS.glob("*.js") if "toast-container" in p.read_text(encoding="utf-8")}
    # The load guard asks whether the page has one, and Browse where it lies.
    assert users == {"app.js", "browse.js", "component-load-guard.js"}
    browse = (SCRIPTS / "browse.js").read_text(encoding="utf-8")
    assert browse.count("toast-container") == 1
    assert "toasts.append" not in browse
    guard = (SCRIPTS / "component-load-guard.js").read_text(encoding="utf-8")
    assert guard.count("getElementById('toast-container')") == 1
    assert "if (!document.getElementById('toast-container')) return;" in guard

    app = (SCRIPTS / "app.js").read_text(encoding="utf-8")
    assert app.count("getElementById('toast-container')") == 1
    body = app[app.index("function showToast("):app.index("// Listen for HX-Trigger showToast")]
    assert "getElementById('toast-container')" in body
    assert body.index("announce(spoken || message)") > body.index("container.appendChild(el)")


def test_every_red_message_that_a_script_shows_is_marked():
    silent = [(name, tag) for name, tag in _tags()
              if "text-shelf-error" in tag and re.search(r"\bx-(text|show)=", tag)
              and "data-announce=" not in tag and 'role="alert"' not in tag and 'role="status"' not in tag
              and not any(known in tag for known in _NO_MESSAGE)]
    assert silent == [], "Add data-announce=\"error\" (docs/development.md, Rules that bite)"


def test_a_message_has_a_role_or_a_mark_and_never_both():
    marked = [(name, tag) for name, tag in _tags() if "data-announce=" in tag]
    assert len(marked) > 40
    assert [m for m in marked if re.search(r'\brole="|\baria-live="', m[1])] == []
    for name, tag in marked:
        value = re.search(r'data-announce="([^"]*)"', tag).group(1)
        assert value in ("error", "status") or re.fullmatch(r"\w+\.ok \? 'status' : 'error'", value), (name, tag)


def test_every_whole_page_with_a_mark_loads_the_script():
    for path in TEMPLATES.glob("*.html"):
        text = path.read_text(encoding="utf-8")
        if "data-announce=" in text and "<!DOCTYPE" in text:
            assert "js/announce.js" in text, path.name
    base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    assert "js/announce.js" in base


def test_no_message_is_reset_to_false():
    """x-text writes "false" into the element, and a marked one then says it."""
    found = [(p.name, line.strip()) for p in sorted(SCRIPTS.glob("*.js"))
             for line in p.read_text(encoding="utf-8").splitlines()
             if re.search(r"\b\w*(error|Error|failure|message|Message)(:| =) (false|null)\b", line)]
    assert found == [], "Reset it to '' instead"


def test_store_mode_can_announce_offline():
    worker = (ROOT / "static" / "sw.js").read_text(encoding="utf-8")
    assert "'/static/js/announce.js'," in worker
