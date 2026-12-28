"""Hardening #6 — CSRF lint runs with the unit suite.

Every mutating fetch() in templates/first-party JS must carry X-CSRF-Token;
the middleware 403s it otherwise. This wraps scripts/check_csrf_fetch.py so
the tripwire fires in `make test`, not only in `make checks`.
"""

import importlib.util
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_csrf_fetch.py"
_spec = importlib.util.spec_from_file_location("check_csrf_fetch", _SCRIPT)
check_csrf_fetch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_csrf_fetch)


def test_the_tree_is_clean():
    violations = check_csrf_fetch.find_violations()
    assert not violations, "\n" + "\n".join(violations)


def test_lint_catches_a_violation(tmp_path):
    """Guard the guard: a mutating fetch without the header must be flagged,
    while a token-carrying call and a GET must not."""
    (tmp_path / "app/templates").mkdir(parents=True)
    (tmp_path / "static/js").mkdir(parents=True)
    (tmp_path / "app/templates/bad.html").write_text(
        "<button @click=\"fetch('/api/x',{method:'POST',body:'{}'})\">bad</button>\n"
        "<button @click=\"fetch('/api/y',{method:'POST',headers:{'X-CSRF-Token':window.csrfToken()}})\">ok</button>\n"
        "<script>fetch('/api/z').then(r=>r.json())</script>\n"
    )
    violations = check_csrf_fetch.find_violations(tmp_path)
    assert len(violations) == 1
    assert "bad.html:1" in violations[0]


def test_lint_catches_a_stream_opened_without_the_helper(tmp_path):
    """Only static/js/csrf.js itself may open one: the path, not the name (G88)."""
    opens = "const es = new EventSource(shelfUrl('/api/x/stream'));\n"
    planted = ["app/templates/bad.html", "static/js/other.js", "static/js/sub/csrf.js"]
    for name in [*planted, "static/js/csrf.js"]:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(opens)
    violations = check_csrf_fetch.find_violations(tmp_path)
    assert sorted(v.split(":")[0] for v in violations) == planted
    assert all("shelfStream" in v for v in violations)


def test_the_stream_helpers_file_is_still_held_to_the_fetch_rule(tmp_path):
    (tmp_path / "static/js").mkdir(parents=True)
    (tmp_path / "static/js/csrf.js").write_text("fetch('/api/x', {method: 'POST'});\n")
    violations = check_csrf_fetch.find_violations(tmp_path)
    assert len(violations) == 1 and "static/js/csrf.js:1" in violations[0]
