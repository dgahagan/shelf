"""Wraps scripts/check_test_conventions.py so a regression fails `make test`.

Same shape as tests/test_csrf_lint.py and tests/test_alpine_csp_lint.py: the
lint is the memory for G14, G21 and G44, and a lint that only runs in
`make checks-fast` is one a hurried commit skips.
"""

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_test_conventions.py"
_spec = importlib.util.spec_from_file_location("check_test_conventions", _SCRIPT)
check_test_conventions = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_test_conventions)


def test_suite_follows_its_own_conventions():
    violations = check_test_conventions.find_violations()
    assert not violations, "\n" + "\n".join(violations)


def test_every_check_is_wired_into_the_runner():
    """A check defined but left out of CHECKS runs nowhere."""
    module_checks = {
        name for name in vars(check_test_conventions)
        if name.startswith("check_") and callable(getattr(check_test_conventions, name))
    }
    wired = {fn.__name__ for _label, fn in check_test_conventions.CHECKS}
    assert module_checks == wired, (
        f"defined but not in CHECKS: {sorted(module_checks - wired)}"
    )


@pytest.mark.parametrize("source", [
    pytest.param("assert True", id="assert_true"),
    pytest.param("assert True, 'reached the end'", id="assert_true_with_a_message"),
    pytest.param("assert count > 0 or True", id="assert_true_in_an_or"),
    pytest.param('assert page.locator("body").is_visible()', id="body_visible"),
    pytest.param('assert page.is_visible("body")', id="body_visible_by_selector"),
    pytest.param('assert "mt=book" in page.url or page.locator("body").is_visible()',
                 id="body_visible_in_an_or"),
    pytest.param('body = page.locator("body")\nassert body.is_visible()', id="body_visible_by_name"),
    pytest.param('expect(page.locator("body")).to_be_visible()', id="expect_body_visible"),
    pytest.param('expect(page.locator("body")).to_be_visible(timeout=5_000)',
                 id="expect_body_visible_with_a_timeout"),
    pytest.param('body = page.locator("body")\nexpect(body).to_be_visible()',
                 id="expect_body_visible_by_name"),
    pytest.param('assert page.locator("body").inner_text() != ""', id="body_text"),
    pytest.param('assert page.locator("body").text_content() != ""', id="body_text_content"),
    pytest.param('assert page.inner_text("body") != ""', id="body_text_by_selector"),
    pytest.param('assert page.locator("body").inner_text()', id="body_text_bare"),
    pytest.param('body = page.locator("body")\nassert cards.count() > 0 or body.inner_text() != ""',
                 id="body_text_by_name_in_an_or"),
    pytest.param('assert "error" not in page.locator("h1").inner_text() or \\\n'
                 '    page.locator("body").inner_text() != ""', id="body_text_over_two_lines"),
    pytest.param('assert page.is_visible(selector="body")', id="body_visible_by_keyword"),
    pytest.param('assert page.inner_text(selector="body")', id="body_text_by_keyword"),
    pytest.param('assert page.locator(selector="body").is_visible()', id="body_located_by_keyword"),
    pytest.param('body = page.locator("body")\nassert body.is_visible()\nbody = page.locator("h1")',
                 id="name_reused_only_after_the_assertion"),
    pytest.param('body: Locator = page.locator("body")\nassert body.is_visible()', id="annotated_name"),
    pytest.param('body: Locator\nbody = page.locator("body")\nassert body.is_visible()',
                 id="annotation_without_a_value"),
    pytest.param('body = page.locator("body"); assert body.is_visible()', id="name_on_the_same_line"),
    pytest.param('body = page.locator("body")\nlabels = [body for body in cards]\nassert body.is_visible()',
                 id="name_reused_inside_a_comprehension"),
    pytest.param('body = page.locator("body")\nfor card in cards:\n    assert body.is_visible()\n'
                 'body = page.locator("h1")', id="name_reused_after_the_loop"),
])
def test_an_assertion_that_is_always_true_is_refused(source):
    in_a_test = "def test_x(page):\n" + "".join(f"    {line}\n" for line in source.splitlines())
    assert len(check_test_conventions.always_true_assertions(source)) == 1
    assert len(check_test_conventions.always_true_assertions(in_a_test)) == 1


@pytest.mark.parametrize("source", [
    pytest.param('body = page.locator("body")\nassert "Dune" in body.inner_text()', id="text_in_body"),
    pytest.param('expect(page.locator("body")).to_contain_text("Dune")', id="to_contain_text"),
    pytest.param('expect(page.locator("body")).to_be_focused()', id="to_be_focused"),
    pytest.param('assert page.locator("body").inner_text() != before', id="text_changed"),
    pytest.param('assert page.locator("h1").inner_text() != ""', id="text_of_another_element"),
    pytest.param('assert page.locator("h1").is_visible()', id="another_element_visible"),
    pytest.param('expect(page.locator("h1")).to_be_visible()', id="expect_another_element_visible"),
    pytest.param('body = page.locator("body")\nbody = page.locator("h1")\nassert body.is_visible()',
                 id="name_reused_for_another_element"),
    pytest.param('body = page.locator("body")\ndef check(body):\n    assert body.is_visible()\n'
                 'check(page.locator("h1"))', id="parameter_hides_the_name"),
    pytest.param('body = page.locator("body")\nif narrow:\n    body = page.locator("h1")\n'
                 'assert body.is_visible()', id="name_reused_in_one_branch"),
    pytest.param('body = page.locator("body")\nfor card in cards:\n    assert body.is_visible()\n'
                 '    body = card', id="name_reused_later_in_the_same_loop"),
    pytest.param('body = page.locator("body")\nwhile more():\n    expect(body).to_be_visible()\n'
                 '    body = page.locator("h1")', id="name_reused_later_in_a_while_loop"),
    pytest.param('body = page.locator("body")\nbody, count = parts()\nassert body.is_visible()',
                 id="name_reused_in_a_tuple"),
    pytest.param('body = page.locator("body")\nwith dialog() as body:\n    assert body.is_visible()',
                 id="name_reused_by_with"),
    pytest.param('body = page.locator("body")\nfor body in cards:\n    assert body.is_visible()',
                 id="name_reused_by_for"),
    pytest.param('body = page.locator("body")\nif (body := page.locator("h1")):\n    assert body.is_visible()',
                 id="name_reused_by_a_walrus"),
    pytest.param('body = page.locator("h1")\nbody = page.locator("body")\nassert body.is_visible()',
                 id="name_that_held_something_else_first"),
    pytest.param('body = page.locator("body")\ndef check():\n    assert body.is_visible()\n'
                 'body = page.locator("h1")\ncheck()', id="outer_name_reused_before_the_function_runs"),
    pytest.param('# assert True\n"""expect(page.locator("body")).to_be_visible()"""',
                 id="comment_and_docstring"),
    pytest.param("ready = True\nassert ready is True", id="compared_with_true"),
])
def test_an_assertion_that_can_fail_is_left_alone(source):
    assert check_test_conventions.always_true_assertions(source) == []


@pytest.mark.parametrize("source, modules", [
    ("from PIL import Image\n", ["PIL"]),
    ("def f():\n    import numpy.linalg\n", ["numpy"]),
    ("import json, httpx, jwt\nfrom app import main\nfrom tests.e2e.conftest import insert_item\n", []),
    ("import pytest\nbs4 = pytest.importorskip('bs4')\n", []),
])
def test_an_import_of_an_undeclared_package_is_refused(source, modules):
    declared = check_test_conventions.declared_packages("httpx==1.0 \\\n    --hash=sha256:x\npyjwt==2.0\npytest==9.0\n")
    found = check_test_conventions.undeclared_imports(source, declared)
    assert [module for _line, module in found] == modules
