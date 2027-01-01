#!/usr/bin/env python3
"""Tripwire lint: test-suite conventions that a green run cannot enforce.

Most checks below graduated from a GOTCHAS.md entry whose Verify line was
already a grep. Separate traps, one thing in common: **the suite passes
either way**. A test that imports `app.main` at module level poisons other
tests' isolation; a `wait_for_function` call is refused by the CSP and shows up
as a timeout somewhere else; an unguarded Playwright page reports nothing at
all, which is precisely the failure the guard exists to end; a `networkidle`
wait placed right after a `.click(`/`.press(` races the assertion instead of
the response it meant to wait for; an assertion that `body` is visible or has
some text is true on every page, the error page included; a test that imports
a package only the author's machine has stops every test on GitHub.

Run directly (exit 1 on violations) or via tests/test_test_conventions.py.
"""

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"

# G21: the one legitimate wait_for_function call site — the service-worker
# wait, which has no CSP-safe equivalent because it must run in the page.
_WAIT_FOR_FUNCTION_ALLOWED = 1


def _test_files():
    return sorted(p for p in TESTS.rglob("*.py") if p.name != "__init__.py")


def _lines(path):
    return list(enumerate(path.read_text().splitlines(), 1))


def check_no_module_level_app_import():
    """G14 — importing `app.main` at module level breaks test isolation.

    The autouse fixture redirects DATA_DIR into a tmp dir per test. A module
    level import runs at collection, before any fixture, so app.main captures
    the real paths and every later test in the process inherits them.
    """
    bad = []
    pattern = re.compile(r"^(from app\.main import|import app\.main)")
    for path in _test_files():
        for num, line in _lines(path):
            if pattern.match(line):
                bad.append(
                    f"{path.relative_to(ROOT)}:{num}: module-level `app.main` "
                    "import — move it inside the test function or a fixture (G14)"
                )
    return bad


def check_no_wait_for_function():
    """G21 — `page.wait_for_function` needs eval(), which the CSP refuses.

    Poll from Python with `page.evaluate` in a loop instead. One call site is
    allowed: the service-worker wait, which genuinely has to run in the page.
    """
    hits = []
    for path in sorted((TESTS / "e2e").rglob("*.py")):
        for num, line in _lines(path):
            if "wait_for_function(" in line and not line.lstrip().startswith("#"):
                hits.append(f"{path.relative_to(ROOT)}:{num}: {line.strip()}")
    if len(hits) <= _WAIT_FOR_FUNCTION_ALLOWED:
        return []
    return [
        f"{len(hits)} wait_for_function call sites, at most "
        f"{_WAIT_FOR_FUNCTION_ALLOWED} allowed — the CSP refuses its eval(), so "
        "it times out rather than failing where it is written (G21):"
    ] + [f"  {h}" for h in hits]


def check_new_pages_are_guarded():
    """G44 — every `new_page()` must be wrapped in `attach_page_guard`.

    The shared `page`/`authed_page` fixtures are not the suite boundary: most
    Page objects are built directly because the test needs a UA override, an
    offline toggle, an unauthenticated view or the setup wizard. A page built
    outside the guard reports nothing — no console error, no uncaught
    exception — and the run stays green.
    """
    bad = []
    for path in sorted((TESTS / "e2e").rglob("*.py")):
        for num, line in _lines(path):
            if "new_page(" not in line or line.lstrip().startswith("#"):
                continue
            # Guarded either inline, or by assignment from a helper that wraps.
            if "attach_page_guard(" in line:
                continue
            bad.append(
                f"{path.relative_to(ROOT)}:{num}: unguarded page — wrap it as "
                f"attach_page_guard(...new_page()) and assert_page_clean() "
                f"before the context closes (G44)\n      {line.strip()}"
            )
    return bad


_BARE_CLOSE_TOKENS = {")", "):", "),", ")):"}


def _nearest_preceding_code_line(lines, index):
    """Scan backwards from `index` (0-based) for the nearest real code line.

    Skips blank lines, comments, and bare closing parens — none of those are
    where the click that triggered a wait would be written.
    """
    for i in range(index - 1, -1, -1):
        _, line = lines[i]
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            continue
        if stripped in _BARE_CLOSE_TOKENS:
            continue
        return line
    return None


def check_no_wait_after_click():
    """G83 — a `networkidle` wait right after a click races the assertion.

    `networkidle` after `goto()` is the documented use and is left alone. The
    trap is `.click(`/`.press(` immediately (modulo blanks, comments, and a
    bare closing paren) followed by `wait_for_load_state(..., "networkidle")`
    — the wait resolves on whatever the page happens to be doing, not on the
    response the click triggered, so the assertion after it races that
    response instead of waiting for it.
    """
    hits = []
    for path in sorted((TESTS / "e2e").rglob("*.py")):
        lines = _lines(path)
        for i, (num, line) in enumerate(lines):
            if "wait_for_load_state(" not in line or "networkidle" not in line:
                continue
            if line.lstrip().startswith("#"):
                continue
            preceding = _nearest_preceding_code_line(lines, i)
            if preceding and (".click(" in preceding or ".press(" in preceding):
                hits.append(f"{path.relative_to(ROOT)}:{num}: {line.strip()}")
    if not hits:
        return []
    return [
        f"{len(hits)} networkidle wait(s) sitting right after a click/press — "
        "delete the wait if the click makes no request at all; "
        "`with page.expect_navigation(): click()` when the assertion reads "
        "the new document; `with page.expect_response(<predicate>): click()` "
        "when it reads the response or the DB behind it, e.g. matching "
        "\"/api/search\" when it reads a swapped HTMX fragment — and arm the "
        "context manager *before* the click, that is the whole point (G83):"
    ] + [f"  {h}" for h in hits]


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _nodes_of(scope):
    """Every node of a module or function, without the functions inside it."""
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        node = todo.pop()
        yield node
        if not isinstance(node, _FUNCTIONS):
            todo.extend(ast.iter_child_nodes(node))


def _is_method(node, *names):
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in names)


def _parameters(function):
    """Every parameter name of a function; each hides an outer name."""
    args = function.args
    named = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
    return {arg.arg for arg in named if arg}


def _names_body(node):
    """The call's first argument, or its `selector=`, is "body"."""
    given = node.args[:1] or [k.value for k in node.keywords if k.arg == "selector"]
    return bool(given) and isinstance(given[0], ast.Constant) and given[0].value == "body"


def _is_body(node, body_names):
    """`x.locator("body")`, or a name that holds that here."""
    if isinstance(node, ast.Name):
        return node.id in body_names
    return _is_method(node, "locator") and _names_body(node)


def _asks_body(node, body_names, *names):
    """`<body>.method()` or `page.method("body")`, for any of the methods."""
    return _is_method(node, *names) and (_is_body(node.func.value, body_names) or _names_body(node))


def _clauses(test):
    """The parts of an asserted expression, with `and` and `or` taken apart."""
    if isinstance(test, ast.BoolOp):
        return [clause for value in test.values for clause in _clauses(value)]
    return [test]


def _position(node):
    return node.lineno, node.col_offset


def _bindings(nodes):
    """`[(name, position, holds_body), ...]` for each place that gives a name a value.

    Every kind counts: a tuple, `with ... as`, `for` and `:=` as well as `=`.
    """
    holds, skipped = set(), set()
    for node in nodes:
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if node.value is None:  # `name: Type` alone gives it no value
                skipped.update(map(id, targets))
            elif _is_body(node.value, ()):
                holds.update(map(id, targets))
        elif isinstance(node, ast.comprehension):  # its names live only inside it
            skipped.update(map(id, ast.walk(node.target)))
    return [(node.id, _position(node), id(node) in holds) for node in nodes
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and id(node) not in skipped]


def always_true_assertions(source):
    """`[(line, what), ...]` for each assertion in `source` that cannot fail.

    Read with `ast`, so a statement over two lines and a `body` held in a
    variable are seen, and a comment or a docstring is not (G53).

    A name is judged where the assertion uses it: every value it was given
    before that, or in a loop around both, must be `body`. A name that held
    something else first is left alone on purpose, because only a real flow
    analysis could tell what it holds. A function inside another one may run at
    any time, so there an outer name counts only if it never holds anything else.
    """
    hits = []

    def scan(scope, inherited):
        nodes = list(_nodes_of(scope))
        bindings = _bindings(nodes)
        loops = [(_position(node), (node.end_lineno, node.end_col_offset)) for node in nodes
                 if isinstance(node, (ast.For, ast.AsyncFor, ast.While))]
        from_outside = set(inherited) - {name for name, _, _ in bindings}

        def names_that_hold_body(counts):
            good, bad = set(), set()
            for name, at, holds in bindings:
                if counts(at):
                    (good if holds else bad).add(name)
            return from_outside | (good - bad)

        def body_names_at(node):
            here = _position(node)
            around = [(start, end) for start, end in loops if start <= here < end]
            return names_that_hold_body(
                lambda at: at < here or any(start <= at < end for start, end in around))

        for node in nodes:
            if isinstance(node, _FUNCTIONS):
                scan(node, names_that_hold_body(lambda at: True) - _parameters(node))
            elif isinstance(node, ast.Assert):
                for clause in _clauses(node.test):
                    body_names = body_names_at(clause)
                    if isinstance(clause, ast.Constant) and clause.value is True:
                        hits.append((clause.lineno, "`assert True`"))
                    elif _asks_body(clause, body_names, "is_visible"):
                        hits.append((clause.lineno, "`body` is always visible"))
                    elif _asks_body(clause, body_names, "inner_text", "text_content"):
                        hits.append((clause.lineno, "the text of `body` is never empty"))
                    elif isinstance(clause, ast.Compare) and isinstance(clause.ops[0], ast.NotEq):
                        sides = [clause.left, *clause.comparators]
                        if any(isinstance(s, ast.Constant) and s.value == "" for s in sides) and any(
                                _asks_body(s, body_names, "inner_text", "text_content") for s in sides):
                            hits.append((clause.lineno, "the text of `body` is never empty"))
            elif (_is_method(node, "to_be_visible") and isinstance(node.func.value, ast.Call)
                    and isinstance(node.func.value.func, ast.Name)
                    and node.func.value.func.id == "expect" and node.func.value.args
                    and _is_body(node.func.value.args[0], body_names_at(node))):
                hits.append((node.lineno, "`body` is always visible"))

    scan(ast.parse(source), ())
    return sorted(hits)


def check_no_empty_assertions():
    """An assertion about `body` as a whole is true whatever the app does.

    A blank page and an error page both have a visible `body` with some text
    in it. Assert on what the page is for: a heading, a row, a control.
    """
    return [
        f"{path.relative_to(ROOT)}:{num}: {what}, so this assertion cannot fail "
        "— assert on the element or text the test is named for"
        for path in sorted((TESTS / "e2e").rglob("*.py"))
        for num, what in always_true_assertions(path.read_text())
    ]


# Packages whose import name is not their name in requirements-dev.txt.
_IMPORT_NAMES = {"jwt": "pyjwt", "yaml": "pyyaml"}


def declared_packages(lock):
    """The package names in a hashed lock file, spelled as an import would be."""
    return {m.group(1).lower().replace("-", "_") for m in re.finditer(r"^([A-Za-z0-9._-]+)==", lock, re.M)}


def undeclared_imports(source, declared):
    """(line, module) for each import that is neither standard library, nor this
    repository, nor a declared package. Optional ones (`pytest.importorskip`)
    are calls and do not count."""
    own = {"app", "scripts", "tests"} | {p.stem for p in ROOT.glob("scripts/*.py")} | {
        p.stem for p in TESTS.rglob("*.py")}
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            names = [node.module]
        else:
            continue
        for name in names:
            top = name.split(".")[0]
            if top not in sys.stdlib_module_names and top not in own \
                    and _IMPORT_NAMES.get(top, top).lower() not in declared:
                found.append((node.lineno, top))
    return found


def check_imports_are_declared():
    """A package that only this machine has lets the suite pass here, and stops
    the collection of every test on GitHub (Pillow, 0.188.0)."""
    declared = declared_packages((ROOT / "requirements-dev.txt").read_text())
    return [
        f"{path.relative_to(ROOT)}:{num}: `{module}` is not in requirements-dev.txt "
        "— do without it, or declare it in requirements-dev.in and run `make lock`"
        for path in _test_files()
        for num, module in undeclared_imports(path.read_text(), declared)
    ]


CHECKS = (
    ("module-level app.main import (G14)", check_no_module_level_app_import),
    ("wait_for_function under CSP (G21)", check_no_wait_for_function),
    ("unguarded Playwright pages (G44)", check_new_pages_are_guarded),
    ("networkidle wait after a click (G83)", check_no_wait_after_click),
    ("assertions that are always true", check_no_empty_assertions),
    ("imports of undeclared packages", check_imports_are_declared),
)


def find_violations():
    out = []
    for label, check in CHECKS:
        found = check()
        if found:
            out.append(f"{label}:")
            out.extend(f"  {f}" for f in found)
    return out


def main() -> int:
    violations = find_violations()
    if violations:
        print("Test-convention lint: violations found\n")
        for v in violations:
            print(v)
        return 1
    print(f"Test-convention lint: {len(CHECKS)} checks pass "
          "(G14 app-import isolation, G21 CSP waits, G44 page guards, "
          "G83 no wait-after-click, no always-true assertions, declared imports).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
