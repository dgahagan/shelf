"""The nightly E2E workflow stays in step with test.yml, and only `report` can write.

Reads the files as text: PyYAML is not a declared dependency (GOTCHAS.md, G165).
Every helper fails when it cannot find what it was asked for, so a renamed job
or a reformatted file is a red test and not an empty comparison.
"""

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"

_spec = importlib.util.spec_from_file_location(
    "check_workflows", ROOT / "scripts" / "check_workflows.py"
)
check_workflows = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_workflows)

GUARD = "github.repository == 'dgahagan/shelf' && github.ref == 'refs/heads/main'"


def _lines(name):
    """The file's lines without blank lines and comments."""
    out = []
    for line in (WORKFLOWS / name).read_text().splitlines():
        line = re.sub(r"(^|\s)#.*$", "", line).rstrip()
        if line:
            out.append(line)
    return out


def _indent(line):
    return len(line) - len(line.lstrip())


def _key(line):
    """The mapping key on a line, in any spelling YAML reads as the same key."""
    m = re.match(r"\s*(?:-\s+)?['\"]?([\w-]+)['\"]?\s*:(?:\s|$)", line)
    return m.group(1) if m else None


def _find(lines, key, indent):
    """Index of the one line that holds `key` at this indent."""
    at = [i for i, line in enumerate(lines) if _indent(line) == indent and _key(line) == key]
    assert len(at) == 1, f"expected one `{key}:` at indent {indent}, found {len(at)}"
    return at[0]


def _block(lines, key, indent):
    """The lines nested under `key`."""
    start = _find(lines, key, indent) + 1
    end = start
    while end < len(lines) and _indent(lines[end]) > indent:
        end += 1
    assert end > start, f"`{key}:` has nothing under it"
    return lines[start:end]


def _value(lines, key, indent):
    return lines[_find(lines, key, indent)].split(":", 1)[1].strip()


def _job(name, job):
    return _block(_block(_lines(name), "jobs", 0), job, 2)


def _steps(name, job):
    """Each step of a job, as a list of its lines."""
    steps = []
    for line in _block(_job(name, job), "steps", 4):
        if _indent(line) == 6:
            assert line.startswith("      - "), f"not a step: {line!r}"
            steps.append([])
        steps[-1].append(line)
    return steps


def _calls(steps):
    """The `uses:` or `run:` value of every step, in order."""
    calls = []
    for step in steps:
        found = [
            line.split(":", 1)[1].strip()
            for line in step
            if _key(line) in ("uses", "run") and _indent(line) <= 8
        ]
        assert len(found) == 1, f"expected one uses: or run: in {step}"
        calls.append(found[0])
    return calls


def _condition(job):
    value = _value(_job("nightly-e2e.yml", job), "if", 4)
    m = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", value)
    return m.group(1) if m else value


def test_python_and_node_versions_equal_test_yml():
    def versions(name):
        env = check_workflows._top_env(WORKFLOWS / name)
        return {key: env[key][1] for key in ("PYTHON_VERSION", "NODE_VERSION")}

    assert versions("nightly-e2e.yml") == versions("test.yml")


def test_e2e_runs_the_same_actions_and_commands_as_test_yml():
    nightly = _calls(_steps("nightly-e2e.yml", "e2e"))
    push = _calls(_steps("test.yml", "e2e"))
    assert nightly[:-1] == push[:-1]
    assert push[-1].split()[:2] == ["make", "test-e2e"]


def test_e2e_setup_steps_have_the_same_settings_as_test_yml():
    # Not the checkout, whose settings differ on purpose, nor the suite itself.
    assert _steps("nightly-e2e.yml", "e2e")[1:-1] == _steps("test.yml", "e2e")[1:-1]


def test_nightly_runs_the_whole_suite():
    assert _calls(_steps("nightly-e2e.yml", "e2e"))[-1] == "make test-e2e"
    assert "E2E_SHARD" not in "\n".join(_lines("nightly-e2e.yml"))


def test_the_firefox_job_is_e2e_with_the_other_browser():
    def swap(line):
        return line.replace("Chromium", "Firefox").replace("chromium", "firefox")

    push = _steps("test.yml", "e2e")[1:-1]
    assert _steps("nightly-e2e.yml", "firefox")[1:-1] == [[swap(line) for line in step] for step in push]
    calls = _calls(_steps("nightly-e2e.yml", "firefox"))
    assert "playwright install --with-deps firefox" in calls
    assert calls[-1] == "make test-e2e-firefox"


def test_only_the_nightly_run_uses_firefox():
    for path in WORKFLOWS.glob("*.yml"):
        if path.name != "nightly-e2e.yml":
            assert "firefox" not in "\n".join(_lines(path.name)), path.name


def test_the_make_target_runs_the_marked_tests_in_firefox():
    lines = (ROOT / "Makefile").read_text().splitlines()
    recipe = lines[lines.index("test-e2e-firefox:") + 1]
    assert recipe.startswith("\tE2E_BROWSER=firefox python -m pytest tests/e2e/ ")
    assert recipe.endswith('-m "e2e and firefox and not live"')


def test_checkouts_keep_no_token_and_name_no_ref():
    for job in ("e2e", "firefox", "report"):
        checkout = _steps("nightly-e2e.yml", job)[0]
        assert "actions/checkout@" in checkout[0]
        assert [line.strip() for line in checkout[1:]] == ["with:", "persist-credentials: false"]


def test_only_the_report_job_can_write():
    # Any "write" at all, so `write-all` or a quoted value is caught too.
    writes = [line.strip() for line in _lines("nightly-e2e.yml") if "write" in line]
    assert writes == ["issues: write"]
    report = _block(_job("nightly-e2e.yml", "report"), "permissions", 4)
    assert "issues: write" in [line.strip() for line in report]
    # With no top-level block, a job gets the repository's default token.
    top = _block(_lines("nightly-e2e.yml"), "permissions", 0)
    assert [line.strip() for line in top] == ["contents: read"]


def test_every_job_carries_the_same_guard():
    assert _condition("e2e") == GUARD
    assert _condition("firefox") == GUARD
    assert _condition("report") == f"always() && {GUARD}"


def test_report_passes_both_results_to_the_script():
    report = _job("nightly-e2e.yml", "report")
    assert _value(report, "needs", 4) == "[e2e, firefox]"
    assert _calls(_steps("nightly-e2e.yml", "report"))[1:] == ["python3 scripts/nightly_report.py"]
    env = [line.strip() for line in report]
    assert "CHROMIUM_RESULT: ${{ needs.e2e.result }}" in env
    assert "FIREFOX_RESULT: ${{ needs.firefox.result }}" in env
    assert "GH_TOKEN: ${{ github.token }}" in env


def test_only_triggers_are_the_schedule_and_a_manual_run():
    triggers = _block(_lines("nightly-e2e.yml"), "on", 0)
    assert [_key(line) for line in triggers if _indent(line) == 2] == [
        "schedule",
        "workflow_dispatch",
    ]
