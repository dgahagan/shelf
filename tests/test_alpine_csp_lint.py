"""Hardening #1 follow-up — Alpine expressions stay CSP-build compatible.

The vendored Alpine is the CSP build (no `new Function`), which lets CSP
drop 'unsafe-eval'. Its parser cannot evaluate arrow functions, template
literals, or globals in template attributes — such logic must live in
registered Alpine.data components (static/js/components*.js). This wraps
scripts/check_alpine_csp.py so a regression fails `make test`, not just
`make checks`.
"""

import importlib.util
import re
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_alpine_csp.py"
_spec = importlib.util.spec_from_file_location("check_alpine_csp", _SCRIPT)
check_alpine_csp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_alpine_csp)


def test_all_alpine_expressions_csp_safe():
    violations = check_alpine_csp.find_violations()
    assert not violations, "\n" + "\n".join(violations)


def test_lint_catches_violations(tmp_path):
    (tmp_path / "t.html").write_text(
        '<div x-data="{ open: false }" x-show="!open" @click="open = !open"></div>\n'
        '<div @click="fetch(\'/x\').then(r => r.json())"></div>\n'
        '<span x-text="Math.round(pct) + \'%\'"></span>\n'
    )
    violations = check_alpine_csp.find_violations(tmp_path)
    assert len(violations) == 2  # line 1 is CSP-safe; fetch/arrow and Math flagged


def test_lint_catches_nested_xmodel(tmp_path):
    """x-model on a nested/bracketed path silently never writes under the CSP
    build (issue #2) — the lint must flag it. Nested paths in read-only
    directives (x-text, :value) stay allowed."""
    (tmp_path / "t.html").write_text(
        '<input x-model="newUser.username">\n'
        '<input type="checkbox" x-model="flags[1]">\n'
        '<input x-model.number="form.qty">\n'
        '<input x-model="flatProp">\n'
        '<span x-text="user.name"></span>\n'
        '<input :value="book.title" @input="setBookTitle(i, $event.target.value)">\n'
    )
    violations = check_alpine_csp.find_violations(tmp_path)
    assert len(violations) == 3, "\n" + "\n".join(violations)
    assert all("nested path" in v for v in violations)


@pytest.mark.parametrize("expression", [
    "$el.form.other.checked = $el.checked", "a.b += 1", "a.b++", "--a.b", "rows[0] = 1", "a && (b.c = 1)",
    "open = true; $refs.x.value = ''"])
def test_lint_catches_an_assignment_to_a_property(tmp_path, expression):
    """The box that should tick a second one beside it did nothing (IGDB)."""
    (tmp_path / "t.html").write_text(f'<input @change="{expression}">\n')
    violations = check_alpine_csp.find_violations(tmp_path)
    assert len(violations) == 1 and "assigns a property" in violations[0]


@pytest.mark.parametrize("expression", [
    "open = !open", "open = a.b === 1", "a.b == c", "a.b !== c.d", "a.b >= 1 || a.b <= 2", "count++",
    "picked = rows[0]", "say('a.b = 1')", "rows[0] == 1"])
def test_lint_allows_a_plain_name_and_a_comparison(tmp_path, expression):
    (tmp_path / "t.html").write_text(f'<input @change="{expression}">\n')
    assert check_alpine_csp.find_violations(tmp_path) == []


def test_lint_catches_guard_deref_forms(tmp_path):
    """GOTCHAS G5: the CSP build parses &&/|| as a BinaryExpression and
    evaluates both operands before applying the operator, and its
    MemberExpression case throws when the object is == null. So `X &&
    X.a.b` (2+ levels) or `X && X.m()` (method call) off a root that also
    appears as a bare operand of the same &&/|| expression still throws even
    though `X` looks like a guard. Each case here was measured to throw
    against the real vendored build (see the task's measurement table)."""
    # Split across two files on purpose: a violation in the first file must
    # not disturb how the second file's name is resolved. The original port
    # rebound find_violations()'s `root` parameter in this loop, which passed
    # a single-file fixture and blew up on the second file of a real tree.
    (tmp_path / "t.html").write_text(
        '<span x-text="result && result.added.length"></span>\n'
        '<span x-show="result && result.skipped.length > 0"></span>\n'
        '<template x-if="importResult && importResult.errors && importResult.errors.length > 0"></template>\n'
    )
    (tmp_path / "u.html").write_text(
        '<li :class="sel && sel.includes({{ item.id }}) ? \'a\' : \'\'"></li>\n'
        '<span x-show="nulled && nulled.a.b.c"></span>\n'
    )
    violations = check_alpine_csp.find_violations(tmp_path)
    assert len(violations) == 5, "\n" + "\n".join(violations)
    assert any(v.startswith("t.html:") for v in violations), violations
    assert any(v.startswith("u.html:") for v in violations), violations
    assert all("G5" in v for v in violations)
    assert all("ternary" in v for v in violations)
    assert any("'result'" in v for v in violations)
    assert any("'sel'" in v for v in violations)
    assert any("'nulled'" in v for v in violations)
    # the Jinja-bearing fragment (G32): the value must be analysed after
    # Jinja is stripped to '' — sel.includes('') is still a method call.
    assert any("sel" in v and "includes" in v for v in violations)


def test_lint_allows_safe_guard_forms(tmp_path):
    """Single-level derefs, negated single-level derefs, ternaries, and a
    guard chain where the root never recurs as a bare operand are all
    measured safe under the CSP build and must NOT be flagged."""
    (tmp_path / "t.html").write_text(
        '<span x-show="x && x.prop"></span>\n'
        '<span x-show="x && !x.prop"></span>\n'
        '<span x-text="result ? result.added.length : \'\'"></span>\n'
        '<template x-if="importResult.errors ? importResult.errors.length > 0 : false"></template>\n'
        '<template x-if="importResult && !importResult.error"></template>\n'
        '<template x-if="importResult.errors && importResult.errors.length > 0"></template>\n'
    )
    violations = check_alpine_csp.find_violations(tmp_path)
    assert not violations, "\n" + "\n".join(violations)


# ---------------------------------------------------------------------------
# Script load order — a registering script must be classic, the guard must be
# first, and Alpine must be last. See the <head> comment in base.html.
# ---------------------------------------------------------------------------

_ALPINE_TAG = '<script defer src="/static/vendor/alpinejs-csp-3.15.9.min.js"></script>\n'
_GUARD_TAG = '<script src="/static/js/component-load-guard.js"></script>\n'


def _fake_tree(tmp_path, head_scripts, body="", extra_js=None):
    """A templates/ dir and a static/js/ dir the check can be pointed at.

    `components.js` is the registering script in every case; the guard file is
    written too so `registering_scripts()` sees a realistic set (it must not
    count the guard itself — the guard reads Alpine.data, it never calls it).
    """
    templates = tmp_path / "templates"
    templates.mkdir()
    js = tmp_path / "js"
    js.mkdir()
    (js / "components.js").write_text("Alpine.data('navMenu', function () { return {} });\n")
    (js / "component-load-guard.js").write_text(
        "var original = window.Alpine.data;\n"
        "window.Alpine.data = function (name) { return original.apply(this, arguments); };\n"
    )
    for name, text in (extra_js or {}).items():
        (js / name).write_text(text)
    (templates / "t.html").write_text(
        "<html>\n<head>\n" + head_scripts + "</head>\n<body>\n" + body + "</body>\n</html>\n"
    )
    return templates, js


def test_real_tree_load_order_is_intact():
    assert not check_alpine_csp.check_script_load_order()


def test_load_order_rejects_deferred_registering_script(tmp_path):
    templates, js = _fake_tree(
        tmp_path,
        _GUARD_TAG
        + '<script defer src="/static/js/components.js"></script>\n'
        + _ALPINE_TAG,
    )
    violations = check_alpine_csp.check_script_load_order(templates, js)
    assert any("`defer`" in v for v in violations), violations


def test_load_order_rejects_async_registering_script(tmp_path):
    templates, js = _fake_tree(
        tmp_path,
        _GUARD_TAG
        + '<script src="/static/js/components.js" async></script>\n'
        + _ALPINE_TAG,
    )
    violations = check_alpine_csp.check_script_load_order(templates, js)
    assert any("`async`" in v for v in violations), violations


def test_load_order_rejects_alpine_above_a_registering_script(tmp_path):
    templates, js = _fake_tree(
        tmp_path,
        _GUARD_TAG
        + _ALPINE_TAG
        + '<script src="/static/js/components.js"></script>\n',
    )
    violations = check_alpine_csp.check_script_load_order(templates, js)
    assert any("Alpine must come last" in v for v in violations), violations


def test_load_order_rejects_guard_below_a_registering_script(tmp_path):
    templates, js = _fake_tree(
        tmp_path,
        '<script src="/static/js/components.js"></script>\n'
        + _GUARD_TAG
        + _ALPINE_TAG,
    )
    violations = check_alpine_csp.check_script_load_order(templates, js)
    assert any("records nothing that ran before it" in v for v in violations), violations


def test_load_order_rejects_a_head_with_no_guard_at_all(tmp_path):
    templates, js = _fake_tree(
        tmp_path,
        '<script src="/static/js/components.js"></script>\n' + _ALPINE_TAG,
    )
    violations = check_alpine_csp.check_script_load_order(templates, js)
    assert any("but no component-load-guard.js" in v for v in violations), violations


def test_load_order_accepts_the_correct_arrangement(tmp_path):
    templates, js = _fake_tree(
        tmp_path,
        _GUARD_TAG
        + '<script src="/static/js/components.js"></script>\n'
        + _ALPINE_TAG,
    )
    assert not check_alpine_csp.check_script_load_order(templates, js)


def test_load_order_tolerates_attribute_order_and_whitespace(tmp_path):
    """`defer` before `src` and `defer` after `src` are the same tag; so is
    one broken across lines. A check that only recognised one form would pass
    the other silently."""
    templates, js = _fake_tree(
        tmp_path,
        _GUARD_TAG
        + '<script\n    defer\n    src="/static/js/components.js"\n    type="text/javascript"></script>\n'
        + _ALPINE_TAG,
    )
    violations = check_alpine_csp.check_script_load_order(templates, js)
    assert any("`defer`" in v for v in violations), violations


def test_load_order_ignores_defer_named_only_inside_a_comment(tmp_path):
    """GOTCHAS G53: this check greps raw template text, and base.html's own
    <head> comment necessarily explains the rule using the words it forbids.
    An HTML comment (and a Jinja one) must be stripped before scanning, or the
    good comment becomes the false positive that gets the guard weakened."""
    templates, js = _fake_tree(
        tmp_path,
        _GUARD_TAG
        + "<!-- components.js must never carry defer or async — see G4. -->\n"
        + "{# the same claim again, as a Jinja comment: defer would break it #}\n"
        + '<script src="/static/js/components.js"></script>\n'
        + _ALPINE_TAG,
    )
    assert not check_alpine_csp.check_script_load_order(templates, js)


def test_load_order_ignores_a_head_that_registers_nothing(tmp_path):
    """store.html has its own <head> with a deferred store.js in it, and
    store.js registers no component — such a head needs no guard tag and its
    deferred script is not a violation."""
    templates, js = _fake_tree(
        tmp_path,
        '<script defer src="/static/js/store.js"></script>\n',
        extra_js={"store.js": "// no Alpine.data() here\n"},
    )
    assert not check_alpine_csp.check_script_load_order(templates, js)


def test_load_order_does_not_read_a_filename_as_a_boolean_attribute(tmp_path):
    """A src whose *filename* contains the word must not read as the bare
    attribute — the check strips the src value before testing."""
    templates, js = _fake_tree(
        tmp_path,
        _GUARD_TAG
        + '<script src="/static/js/defer-async.js"></script>\n'
        + '<script src="/static/js/components.js"></script>\n'
        + _ALPINE_TAG,
        extra_js={"defer-async.js": "Alpine.data('x', function () { return {} });\n"},
    )
    assert not check_alpine_csp.check_script_load_order(templates, js)


# ---------------------------------------------------------------------------
# The mirror of the rules above: the registering scripts must be classic, and
# Alpine's own tag must be deferred. Filed as a major on the diff review of
# feat/alpine-component-load-failure — the lint enforced the first half and
# printed "script load order intact" for the second, so stripping `defer`
# from base.html passed green.
# ---------------------------------------------------------------------------


def test_load_order_rejects_alpine_without_defer(tmp_path):
    templates, js = _fake_tree(
        tmp_path,
        _GUARD_TAG
        + '<script src="/static/js/components.js"></script>\n'
        + '<script src="/static/vendor/alpinejs-csp-3.15.9.min.js"></script>\n',
    )
    violations = check_alpine_csp.check_script_load_order(templates, js)
    assert any("without `defer`" in v for v in violations), violations


def test_load_order_rejects_async_alpine(tmp_path):
    """`async` is not a substitute for `defer` here: it drops the ordering the
    rest of this block exists to enforce, so it gets its own message rather
    than falling through to the missing-`defer` one."""
    templates, js = _fake_tree(
        tmp_path,
        _GUARD_TAG
        + '<script src="/static/js/components.js"></script>\n'
        + '<script async src="/static/vendor/alpinejs-csp-3.15.9.min.js"></script>\n',
    )
    violations = check_alpine_csp.check_script_load_order(templates, js)
    assert any("`defer`, not `async`" in v for v in violations), violations
    assert not any("without `defer`" in v for v in violations), violations


def _mutate_real_template(tmp_path, name, before, after):
    """Copy the SHIPPED app/templates/ tree, strip one attribute from one tag,
    and lint the copy. A tmp_path fixture proves the rule; only the real tree
    proves the rule is pointed at the file it is supposed to protect."""
    import shutil

    dest = tmp_path / "templates"
    shutil.copytree(check_alpine_csp.TEMPLATES, dest)
    target = dest / name
    text = target.read_text()
    assert before in text, f"{name} no longer contains {before!r}"
    target.write_text(text.replace(before, after, 1))
    return check_alpine_csp.check_script_load_order(dest)


_ALPINE_SRC = "{{ base_path }}/static/vendor/alpinejs-csp-3.15.9.min.js"


def test_real_base_html_without_defer_is_caught(tmp_path):
    violations = _mutate_real_template(
        tmp_path,
        "base.html",
        f'<script defer src="{_ALPINE_SRC}">',
        f'<script src="{_ALPINE_SRC}">',
    )
    assert any("base.html" in v and "without `defer`" in v for v in violations), violations


def test_real_setup_html_without_defer_is_caught(tmp_path):
    """setup.html has its own <head> — the one page that does not extend
    base.html, and so the one a base.html-only rule would miss."""
    violations = _mutate_real_template(
        tmp_path,
        "setup.html",
        f'<script defer src="{_ALPINE_SRC}">',
        f'<script src="{_ALPINE_SRC}">',
    )
    assert any("setup.html" in v and "without `defer`" in v for v in violations), violations


def test_main_reports_a_load_order_violation_and_exits_non_zero(capsys, monkeypatch):
    """The rules above are all exercised through check_script_load_order()
    directly. This is the one that proves main() calls it at all — delete the
    line from main() and every other test here still passes."""
    sentinel = "SENTINEL load-order violation"
    monkeypatch.setattr(
        check_alpine_csp, "check_script_load_order", lambda *a, **k: [sentinel]
    )
    rc = check_alpine_csp.main()
    assert rc == 1
    assert sentinel in capsys.readouterr().out


def test_real_guard_map_names_every_registration():
    assert check_alpine_csp.check_guard_map() == []


def test_guard_map_catches_missing_misfiled_and_stale_entries(tmp_path):
    """H-4: the guard skips a name it does not know, so a registration left
    out of SCRIPTS fails silently when its script is lost."""
    (tmp_path / "component-load-guard.js").write_text(
        "var SCRIPTS = {\n"
        "        mapped: 'a.js',\n"
        "        misfiled: 'a.js',\n"
        "        stale: 'a.js'\n"
        "    };\n"
    )
    (tmp_path / "a.js").write_text("Alpine.data('mapped', f); Alpine.data('unmapped', g);")
    (tmp_path / "b.js").write_text("Alpine.data('misfiled', h);")
    out = check_alpine_csp.check_guard_map(tmp_path)
    assert len(out) == 3
    assert any("'unmapped') is missing" in v for v in out)
    assert any("'misfiled') is mapped to a.js" in v for v in out)
    assert any("names 'stale'" in v for v in out)


def test_no_run_log_closes_with_a_transition():
    """A log box stands inside a part shown while there are lines. A new run empties the
    log and closes the box at once, and Alpine then hides the outer part only when the
    box's transition is over: after the first new line, so it stayed hidden for good."""
    boxes = [(path.name, tag) for path in (_SCRIPT.parents[1] / "app" / "templates").rglob("*.html")
             for tag in re.findall(r'<div x-show="show\w*Log"[^>]*>', path.read_text(encoding="utf-8"))]
    assert len(boxes) == 7
    assert not [box for box in boxes if "x-transition" in box[1]]
