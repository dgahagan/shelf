"""scripts/nightly_report.py: both nightly runs become one issue."""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "nightly_report.py"
BOT = "github-actions[bot]"


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location("nightly_report", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _issue(number, title="Nightly serial E2E run is failing", login=BOT, pull=False):
    row = {"number": number, "title": title, "user": {"login": login}}
    if pull:
        row["pull_request"] = {}
    return row


class Gh:
    """A fake `run` that records every command; `fail` is a substring of one to fail."""

    def __init__(self, rows=(), fail=None):
        self.rows, self.fail, self.calls = list(rows), fail, []

    def __call__(self, command, **kwargs):
        assert kwargs["check"], "every call must raise on failure"
        self.calls.append(command)
        if self.fail and self.fail in " ".join(command):
            raise subprocess.CalledProcessError(1, command, stderr="boom")
        is_read = "GET" in command
        return subprocess.CompletedProcess(command, 0, json.dumps(self.rows) if is_read else "")

    @property
    def writes(self):
        return [c for c in self.calls if "GET" not in c]


def _env(chromium, firefox=None):
    """Both engines ended alike unless a test names Firefox's own result."""
    return {"CHROMIUM_RESULT": chromium, "FIREFOX_RESULT": chromium if firefox is None else firefox,
            "GITHUB_SHA": "abc123", "GITHUB_RUN_ID": "99"}


def _kinds(gh):
    out = []
    for c in gh.writes:
        if "PATCH" in c:
            out.append(("close", c[4].split("/")[-1]))
        elif c[2].endswith("/comments"):
            out.append(("comment", c[2].split("/")[-2]))
        else:
            out.append(("open", None))
    return out


def test_the_first_red_opens_one_issue(script):
    gh = Gh()
    assert script.main(_env("failure"), gh) == 0
    assert gh.calls[0] == [
        "gh", "api", "-X", "GET", "repos/dgahagan/shelf/issues",
        "-f", "state=open", "-f", f"creator={BOT}", "-f", "per_page=100",
    ]
    (post,) = gh.writes
    assert post[4] == "repos/dgahagan/shelf/issues"
    text = " ".join(post)
    assert "POST" in post and "title=Nightly serial E2E run is failing" in post
    assert "assignees[]=dgahagan" in post
    assert "abc123" in text and "https://github.com/dgahagan/shelf/actions/runs/99" in text
    assert "G253" in text and "@" not in "".join(a for a in post if a.startswith("body="))


@pytest.mark.parametrize("result", ["cancelled", "skipped"])
def test_a_timeout_or_skip_counts_as_red(script, result):
    gh = Gh()
    assert script.main(_env(result), gh) == 0
    assert _kinds(gh) == [("open", None)]


def test_a_second_red_comments_and_opens_nothing(script):
    gh = Gh([_issue(7)])
    assert script.main(_env("failure"), gh) == 0
    assert _kinds(gh) == [("comment", "7")]
    assert "Still failing at abc123. Chromium: failure, Firefox: failure." in " ".join(gh.writes[0])


@pytest.mark.parametrize("chromium, firefox, hint, other", [
    ("success", "failure", "G330", "G253"),
    ("failure", "success", "G253", "G330"),
    ("success", "cancelled", "G330", "G253"),
    ("skipped", "success", "G253", "G330"),
])
def test_one_red_engine_is_named_and_keeps_the_issue_open(script, chromium, firefox, hint, other):
    named = f"Chromium: {chromium}, Firefox: {firefox}"
    gh = Gh()
    assert script.main(_env(chromium, firefox), gh) == 0
    assert _kinds(gh) == [("open", None)]
    text = " ".join(gh.writes[0])
    assert named in text and hint in text and other not in text

    gh = Gh([_issue(7)])
    assert script.main(_env(chromium, firefox), gh) == 0
    assert _kinds(gh) == [("comment", "7")]
    assert named in " ".join(gh.writes[0])


def test_green_comments_then_closes(script):
    gh = Gh([_issue(7)])
    assert script.main(_env("success"), gh) == 0
    assert _kinds(gh) == [("comment", "7"), ("close", "7")]
    assert "Passed in Chromium and Firefox at abc123." in " ".join(gh.writes[0])
    assert "state=closed" in gh.writes[1]


def test_green_with_none_open_writes_nothing(script):
    gh = Gh()
    assert script.main(_env("success"), gh) == 0
    assert gh.writes == []


def test_another_authors_issue_is_left_alone(script):
    other = _issue(5, login="someone")
    gh = Gh([other])
    assert script.main(_env("failure"), gh) == 0
    assert _kinds(gh) == [("open", None)]
    gh = Gh([other])
    assert script.main(_env("success"), gh) == 0
    assert gh.writes == []


def test_a_pull_request_with_the_title_is_ignored(script):
    gh = Gh([_issue(5, pull=True)])
    assert script.main(_env("failure"), gh) == 0
    assert _kinds(gh) == [("open", None)]


def test_a_different_title_is_ignored(script):
    gh = Gh([_issue(5, title="Nightly serial E2E run is failing too")])
    assert script.main(_env("failure"), gh) == 0
    assert _kinds(gh) == [("open", None)]


def test_red_comments_on_the_lowest_number_and_green_closes_all(script):
    rows = [_issue(9), _issue(4)]  # GitHub lists the newest first
    gh = Gh(rows)
    assert script.main(_env("failure"), gh) == 0
    assert _kinds(gh) == [("comment", "4")]
    gh = Gh(rows)
    assert script.main(_env("success"), gh) == 0
    assert _kinds(gh) == [("comment", "4"), ("close", "4"), ("comment", "9"), ("close", "9")]


def test_a_full_page_is_an_error_and_writes_nothing(script):
    gh = Gh([_issue(n, title="other") for n in range(1, 101)])
    assert script.main(_env("failure"), gh) == 1
    assert gh.writes == []


@pytest.mark.parametrize("fail, rows, result", [
    ("GET", [], "failure"),
    ("POST", [], "failure"),
    ("/comments", [_issue(7)], "failure"),
    ("/comments", [_issue(7)], "success"),
    ("PATCH", [_issue(7)], "success"),
])
def test_a_gh_failure_exits_non_zero(script, capsys, fail, rows, result):
    gh = Gh(rows, fail=fail)
    assert script.main(_env(result), gh) == 1
    assert "boom" in capsys.readouterr().out


@pytest.mark.parametrize("env", [
    _env(""),
    _env("success", ""),
    _env("", "success"),
    _env("passed"),
    _env("success", "passed"),
    {**_env("failure"), "GITHUB_SHA": ""},
    {**_env("failure"), "GITHUB_RUN_ID": ""},
    {"CHROMIUM_RESULT": "success", "GITHUB_SHA": "a", "GITHUB_RUN_ID": "1"},
])
def test_a_bad_environment_exits_non_zero_without_a_call(script, env):
    gh = Gh()
    assert script.main(env, gh) == 1
    assert gh.calls == []
