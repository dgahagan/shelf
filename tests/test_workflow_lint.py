"""Workflow lint runs with the unit suite.

Every action in .github/workflows/ is pinned by commit SHA with an exact
version comment, Python/Node are set once per workflow, and every job has a
time limit. This wraps scripts/check_workflows.py so the tripwire fires in
`make test`, and proves each rule against a throwaway tree.
"""

import importlib.util
from pathlib import Path

import pytest
import yaml

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_workflows.py"
_spec = importlib.util.spec_from_file_location("check_workflows", _SCRIPT)
check_workflows = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_workflows)

SHA_A = "a" * 40
SHA_B = "b" * 40

GOOD = f"""name: T
env:
  PYTHON_VERSION: '3.12'
  NODE_VERSION: '20'
jobs:
  j:
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@{SHA_A} # v7.0.1
      - uses: actions/setup-python@{SHA_B} # v6.3.0
        with:
          python-version: ${{{{ env.PYTHON_VERSION }}}}
      - uses: actions/setup-node@{SHA_B[:-1]}c # v4.4.0
        with:
          node-version: ${{{{ env.NODE_VERSION }}}}
"""


def _tree(tmp_path, workflow=GOOD, dockerfile="FROM python:3.12-slim\n", name="t.yml"):
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True, exist_ok=True)
    (wf / name).write_text(workflow)
    if dockerfile is not None:
        (tmp_path / "Dockerfile").write_text(dockerfile)
    return tmp_path


def test_committed_workflows_are_clean():
    violations = check_workflows.find_violations()
    assert not violations, "\n" + "\n".join(violations)


def test_good_tmp_tree_is_clean(tmp_path):
    assert check_workflows.find_violations(_tree(tmp_path)) == []


def test_collect_pins_reads_each_pin(tmp_path):
    pins = check_workflows.collect_pins(_tree(tmp_path))
    assert [(p.action, p.line, p.tag) for p in pins][0] == ("actions/checkout", 9, "v7.0.1")
    assert len(pins) == 3


def test_rule1_unpinned_tag_flagged(tmp_path):
    wf = GOOD.replace(f"actions/checkout@{SHA_A} # v7.0.1", "actions/checkout@v7")
    v = check_workflows.find_violations(_tree(tmp_path, wf))
    assert len(v) == 1 and ".github/workflows/t.yml:9:" in v[0]


def test_rule1_major_only_comment_flagged(tmp_path):
    wf = GOOD.replace("# v7.0.1", "# v7")
    v = check_workflows.find_violations(_tree(tmp_path, wf))
    assert len(v) == 1 and "t.yml:9:" in v[0]


def test_rule1_missing_comment_flagged(tmp_path):
    wf = GOOD.replace(" # v7.0.1", "")
    v = check_workflows.find_violations(_tree(tmp_path, wf))
    assert len(v) == 1 and "t.yml:9:" in v[0]


def test_comments_local_and_docker_uses_not_flagged(tmp_path):
    wf = GOOD + (
        "      # uses: actions/checkout@v4\n"
        "      - uses: ./local-action\n"
        "      - uses: docker://alpine:3.20\n"
        "  # python-version: '3.9'\n"
    )
    assert check_workflows.find_violations(_tree(tmp_path, wf)) == []


def test_rule2_two_shas_for_one_action(tmp_path):
    second = f"name: U\njobs:\n  j:\n    timeout-minutes: 5\n    steps:\n      - uses: actions/checkout@{"d" * 40} # v7.0.1\n"
    root = _tree(tmp_path)
    (root / ".github/workflows/u.yml").write_text(second)
    v = check_workflows.find_violations(root)
    assert len(v) == 1 and "u.yml:6:" in v[0] and "one SHA" in v[0]


def test_rule2_one_sha_two_version_comments(tmp_path):
    second = f"name: U\njobs:\n  j:\n    timeout-minutes: 5\n    steps:\n      - uses: other/thing@{SHA_A} # v1.0.0\n"
    root = _tree(tmp_path)
    (root / ".github/workflows/u.yml").write_text(second)
    v = check_workflows.find_violations(root)
    assert len(v) == 1 and "u.yml:6:" in v[0] and "v1.0.0" in v[0]


def test_rule3_literal_python_and_node_versions(tmp_path):
    wf = GOOD.replace("${{ env.PYTHON_VERSION }}", "'3.12'").replace(
        "${{ env.NODE_VERSION }}", "20"
    )
    v = check_workflows.find_violations(_tree(tmp_path, wf))
    assert len(v) == 2
    assert any("t.yml:12:" in x for x in v) and any("t.yml:15:" in x for x in v)


def test_rule4_env_referenced_but_not_defined(tmp_path):
    wf = GOOD.replace("env:\n  PYTHON_VERSION: '3.12'\n  NODE_VERSION: '20'\n", "")
    v = check_workflows.find_violations(_tree(tmp_path, wf))
    assert len(v) == 2 and all("no top-level `env:`" in x for x in v)
    assert all(x.startswith(".github/workflows/t.yml:") for x in v)


def test_rule5_python_differs_from_dockerfile(tmp_path):
    v = check_workflows.find_violations(_tree(tmp_path, dockerfile="# x\nFROM python:3.13-slim\n"))
    assert len(v) == 1 and "t.yml:3:" in v[0] and "Dockerfile:2" in v[0]


def test_rule5_unreadable_dockerfile_from_fails(tmp_path):
    v = check_workflows.find_violations(_tree(tmp_path, dockerfile="FROM ${BASE}\n"))
    assert len(v) == 1 and v[0].startswith("Dockerfile:1:")


def test_rule5_missing_dockerfile_fails(tmp_path):
    v = check_workflows.find_violations(_tree(tmp_path, dockerfile=None))
    assert len(v) == 1 and v[0].startswith("Dockerfile:1:")


# --- check-actions: resolving each pin against its tag (no network) -------------

import subprocess  # noqa: E402


def _fake_run(stdout="", returncode=0, exc=None):
    def run(cmd, **kw):
        assert cmd[:2] == ["git", "ls-remote"]
        if exc:
            raise exc
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="boom")

    return run


def _online(tmp_path, run):
    pins = check_workflows.collect_pins(_tree(tmp_path))
    return check_workflows.check_pins_online(pins, run)


def test_resolve_match_passes(tmp_path):
    def run(cmd, **kw):
        sha = {"v7.0.1": SHA_A, "v6.3.0": SHA_B, "v4.4.0": SHA_B[:-1] + "c"}[cmd[3].rsplit("/", 1)[1]]
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{sha}\t{cmd[3]}\n", stderr="")

    ok, problems = _online(tmp_path, run)
    assert problems == [] and len(ok) == 3


def test_resolve_mismatch_names_both_shas(tmp_path):
    ok, problems = _online(tmp_path, _fake_run(f"{'d' * 40}\trefs/tags/v7.0.1\n"))
    assert any(
        "actions/checkout pins " + SHA_A in p and "v7.0.1 is " + "d" * 40 in p for p in problems
    )


def test_resolve_annotated_tag_uses_peeled_sha():
    out = f"{'1' * 40}\trefs/tags/v7.0.1\n{SHA_A}\trefs/tags/v7.0.1^{{}}\n"
    assert check_workflows.resolve_tag("actions/checkout", "v7.0.1", _fake_run(out)) == SHA_A
    # order must not matter
    out = f"{SHA_A}\trefs/tags/v7.0.1^{{}}\n{'1' * 40}\trefs/tags/v7.0.1\n"
    assert check_workflows.resolve_tag("actions/checkout", "v7.0.1", _fake_run(out)) == SHA_A


def test_resolve_lightweight_tag_uses_plain_sha():
    out = f"{SHA_A}\trefs/tags/v7.0.1\n"
    assert check_workflows.resolve_tag("actions/checkout", "v7.0.1", _fake_run(out)) == SHA_A


def _assert_not_checked(tmp_path, run):
    ok, problems = _online(tmp_path, run)
    assert ok == []
    assert problems and all("could not resolve" in p and "the pin was NOT checked" in p for p in problems)


def test_resolve_empty_output_fails(tmp_path):
    _assert_not_checked(tmp_path, _fake_run(""))


def test_resolve_nonzero_exit_fails(tmp_path):
    _assert_not_checked(tmp_path, _fake_run(f"{SHA_A}\trefs/tags/v7.0.1\n", returncode=128))


def test_resolve_timeout_fails(tmp_path):
    _assert_not_checked(tmp_path, _fake_run(exc=subprocess.TimeoutExpired("git", 30)))


# Diff review codex-M1: YAML allows a space before the colon and a quoted key,
# so both spellings must be read as the same key, not skipped.
def test_space_before_colon_uses_still_judged(tmp_path):
    wf = GOOD.replace(f"- uses: actions/checkout@{SHA_A} # v7.0.1", "- uses : actions/checkout@v7")
    v = check_workflows.find_violations(_tree(tmp_path, wf))
    assert len(v) == 1 and "t.yml:9:" in v[0]


def test_quoted_uses_key_still_judged(tmp_path):
    wf = GOOD.replace(f"- uses: actions/checkout@{SHA_A} # v7.0.1", "- 'uses': actions/checkout@v7")
    v = check_workflows.find_violations(_tree(tmp_path, wf))
    assert len(v) == 1 and "t.yml:9:" in v[0]


def test_space_before_colon_python_version_still_judged(tmp_path):
    wf = GOOD.replace("python-version: ${{ env.PYTHON_VERSION }}", "python-version : '3.13'")
    v = check_workflows.find_violations(_tree(tmp_path, wf))
    assert len(v) == 1 and "t.yml:12:" in v[0]


def test_space_before_colon_top_env_still_defines(tmp_path):
    wf = GOOD.replace("env:\n  PYTHON_VERSION: '3.12'", "env :\n  PYTHON_VERSION : '3.12'")
    assert check_workflows.find_violations(_tree(tmp_path, wf)) == []


# Diff review codex-M2: a job- or step-level env: that redefines either name
# would shadow the top-level value for that job, so it is refused.
def test_job_level_env_redefinition_flagged(tmp_path):
    wf = GOOD.replace("    steps:", "    env:\n      PYTHON_VERSION: '3.13'\n    steps:")
    v = check_workflows.find_violations(_tree(tmp_path, wf))
    assert len(v) == 1 and "t.yml:9:" in v[0] and "PYTHON_VERSION" in v[0]


def test_step_level_env_redefinition_flagged(tmp_path):
    wf = GOOD.replace(
        "        with:\n          node-version:",
        "        env:\n          NODE_VERSION: '22'\n        with:\n          node-version:",
    )
    v = check_workflows.find_violations(_tree(tmp_path, wf))
    assert len(v) == 1 and "NODE_VERSION" in v[0]


# --- rule 6: a time limit on every job ------------------------------------------

LIMIT = "    timeout-minutes: 5\n"


def _limits(tmp_path, workflow):
    return check_workflows.find_violations(_tree(tmp_path, workflow))


def test_rule6_a_job_without_a_limit_is_flagged(tmp_path):
    v = _limits(tmp_path, GOOD.replace(LIMIT, ""))
    assert len(v) == 1 and "t.yml:6:" in v[0] and "`j` has no `timeout-minutes:`" in v[0]


def test_rule6_a_limit_on_a_step_does_not_count(tmp_path):
    step = "      - run: make test\n        timeout-minutes: 5\n"
    v = _limits(tmp_path, GOOD.replace(LIMIT, "") + step)
    assert len(v) == 1 and "`j` has no" in v[0]
    # A list may start in the same column as its key.
    v = _limits(tmp_path, "jobs:\n  j:\n    steps:\n    - timeout-minutes: 5\n      run: x\n")
    assert len(v) == 1 and "`j` has no" in v[0]


def test_rule6_a_second_job_without_a_limit_is_flagged(tmp_path):
    second = "  k:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: make test\n"
    v = _limits(tmp_path, GOOD + second)
    assert len(v) == 1 and "t.yml:16:" in v[0] and "`k` has no" in v[0]


def test_rule6_other_spellings_of_the_key_count(tmp_path):
    for line in ("    'timeout-minutes': 5\n", '    "timeout-minutes" : 5\n',
                 "    timeout-minutes: 5  # a hung test\n"):
        assert _limits(tmp_path, GOOD.replace(LIMIT, line)) == []


def test_rule6_a_quoted_job_and_another_indent_are_read(tmp_path):
    wf = "'jobs' :\n    'j' :\n        runs-on: x\n{}        steps:\n            - run: x\n"
    assert _limits(tmp_path, wf.format("        timeout-minutes: 5\n")) == []
    v = _limits(tmp_path, wf.format(""))
    assert len(v) == 1 and "`j` has no" in v[0]


def test_rule6_a_limit_that_is_no_positive_whole_number_is_flagged(tmp_path):
    for value in ("0", "-5", "1.5", "'30'", "${{ vars.LIMIT }}", "", "!!str 5", "!!float 5", "!tag 5"):
        v = _limits(tmp_path, GOOD.replace(LIMIT, f"    timeout-minutes: {value}\n"))
        assert len(v) == 1 and "t.yml:7:" in v[0] and "whole number" in v[0], value


def test_rule6_a_workflow_whose_jobs_cannot_be_read_fails(tmp_path):
    for wf in ("name: T\n", "name: T\njobs:\n"):
        v = _limits(tmp_path, wf)
        assert len(v) == 1 and "cannot read a `jobs:` block" in v[0]
    for wf, line in (("jobs: {j: {runs-on: x}}\n", 1), ("jobs:\n  j: {runs-on: x}\n", 2)):
        v = _limits(tmp_path, wf)
        assert len(v) == 1 and f"t.yml:{line}:" in v[0] and "`j` has no `timeout-minutes:`" in v[0]


def test_rule6_every_committed_job_needs_its_own_limit(tmp_path):
    """Take the limits out of the real workflows one at a time."""
    workflows = _SCRIPT.parent.parent / ".github" / "workflows"
    removed = 0
    for path in sorted(workflows.glob("*.yml")):
        lines = path.read_text().splitlines(keepends=True)
        for i, line in enumerate(lines):
            if line.startswith("    timeout-minutes:"):
                removed += 1
                v = _limits(tmp_path, "".join(lines[:i] + lines[i + 1:]))
                assert len(v) == 1 and "has no `timeout-minutes:`" in v[0], (path.name, i + 1, v)
    assert removed >= 9


@pytest.mark.parametrize("workflow", [
    pytest.param("jobs:\n  j:\n    runs-on: x\n    steps: [{\n    run: x,\n    timeout-minutes: 5\n    }]\n",
                 id="a step's limit in a list over several lines"),
    pytest.param('jobs:\n  j:\n    name: "a\n    timeout-minutes: 5\n    b"\n    runs-on: x\n',
                 id="text in a name over several lines"),
    pytest.param("x: &t {timeout-minutes: 5}\njobs:\n  j:\n    <<: *t\n    runs-on: x\n", id="a merge key"),
])
def test_rule6_what_only_looks_like_the_jobs_own_limit_does_not_count(tmp_path, workflow):
    (_, job), = yaml.compose(workflow).value[-1][1].value
    assert "timeout-minutes" not in [key.value for key, _ in job.value]
    v = _limits(tmp_path, workflow)
    assert len(v) == 1 and "`j` has no `timeout-minutes:`" in v[0]


def test_rule6_a_job_on_one_line_is_read(tmp_path):
    workflow = "jobs:\n  j: {runs-on: x, timeout-minutes: 5}\n"
    assert yaml.safe_load(workflow)["jobs"]["j"]["timeout-minutes"] == 5
    assert _limits(tmp_path, workflow) == []


def test_a_file_that_is_not_yaml_is_one_problem(tmp_path):
    workflow = "name: T\njobs: [\n"
    with pytest.raises(yaml.YAMLError):
        yaml.safe_load(workflow)
    v = _limits(tmp_path, workflow)
    assert len(v) == 1 and v[0].endswith(": not valid YAML") and ".github/workflows/t.yml:3:" in v[0]
    v = _limits(tmp_path, "name: \x07\n")  # an error that has no line
    assert v == [".github/workflows/t.yml:1: not valid YAML"]


# --- rule 7: nothing hides from the line rules ------------------------------------

ONE_JOB = "jobs:\n  j:\n    timeout-minutes: 5\n    steps:\n"
SETUP = f"      - uses: actions/setup-python@{SHA_B} # v6.3.0\n"


@pytest.mark.parametrize("workflow, line, key, value", [
    pytest.param(ONE_JOB + "      - {uses: actions/checkout@v7}\n", 5, "uses", "actions/checkout@v7",
                 id="an action in braces"),
    pytest.param(ONE_JOB + "      - uses:\n          actions/checkout@v7\n", 5, "uses", "actions/checkout@v7",
                 id="the value on the next line"),
    pytest.param(ONE_JOB + "      - ? uses\n        : actions/checkout@v7\n", 5, "uses", "actions/checkout@v7",
                 id="a key marked with a question mark"),
    pytest.param(ONE_JOB + '      - "us\\x65s": actions/checkout@v7\n', 5, "uses", "actions/checkout@v7",
                 id="an escaped key"),
    pytest.param(ONE_JOB + SETUP + "        with: {python-version: '3.9'}\n", 6, "python-version", "3.9",
                 id="a Python version in braces"),
    pytest.param(ONE_JOB + SETUP + "        with: {node-version: '18'}\n", 6, "node-version", "18",
                 id="a Node version in braces"),
    pytest.param("env: {PYTHON_VERSION: '3.9'}\n" + ONE_JOB + "      - run: x\n", 1, "PYTHON_VERSION", "3.9",
                 id="the workflow's Python in braces"),
    pytest.param(ONE_JOB + "      - run: x\n        env: {NODE_VERSION: '18'}\n", 6, "NODE_VERSION", "18",
                 id="a step's Node in braces"),
    # The line rules read the first key of the line, find a local action and go on.
    pytest.param("jobs:\n  j:\n    timeout-minutes: 5\n    steps: [{\n"
                 "      uses: ./local}, {uses: actions/checkout@v7}]\n", 5, "uses", "actions/checkout@v7",
                 id="a second action on the line of a good one"),
])
def test_rule7_a_key_the_line_rules_cannot_read_is_flagged(tmp_path, workflow, line, key, value):
    def pairs(node):
        for k, v in node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ():
            yield k, v
            yield from pairs(v)

    assert (key, value) in list(pairs(yaml.safe_load(workflow)))
    v = _limits(tmp_path, workflow)
    assert len(v) == 1 and f"t.yml:{line}: write `{key}:` on a line of its own" in v[0], v


@pytest.mark.parametrize("key, written, value", [
    pytest.param("NODE_VERSION", '\n    "18"', "18", id="on the next line"),
    pytest.param("PYTHON_VERSION", " 3.12#old", "3.12#old", id="with a # that starts no comment"),
    pytest.param("PYTHON_VERSION", " 3.12\n    .4", "3.12 .4", id="continued on the next line"),
])
def test_rule7_a_version_that_the_line_rules_misread_is_flagged(tmp_path, key, written, value):
    workflow = f"env:\n  {key}:{written}\n" + ONE_JOB + f"      - run: echo ${{{{ env.{key} }}}}\n"
    assert yaml.safe_load(workflow)["env"] == {key: value}
    v = _limits(tmp_path, workflow)
    assert len(v) == 1 and f"t.yml:2: write `{key}:` on a line of its own, with its value" in v[0], v


def test_rule7_a_version_with_a_comment_after_it_passes(tmp_path):
    workflow = GOOD.replace("'3.12'", "3.12 #old").replace("'20'", '"20"  # LTS')
    assert yaml.safe_load(workflow)["env"] == {"PYTHON_VERSION": 3.12, "NODE_VERSION": "20"}
    assert _limits(tmp_path, workflow) == []


def test_rule7_a_key_that_is_a_list_is_passed_over(tmp_path):
    workflow = ONE_JOB + "      - ? [uses]\n        : x\n"
    assert yaml.compose(workflow)  # safe_load refuses such a key
    assert _limits(tmp_path, workflow) == []


def test_rule7_guards_every_key_that_a_line_rule_names():
    """A new line rule must be named in rule 7 (G161)."""
    assert set(check_workflows._LINE_RULES) == {
        "uses", "python-version", "node-version", *check_workflows._ENV_NAMES.values()}
