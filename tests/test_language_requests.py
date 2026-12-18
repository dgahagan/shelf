"""scripts/language_requests.py: Weblate language requests become issues."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "language_requests.py"


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location("language_requests", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _change(code, user="someone", when="2026-12-17T10:00:00+01:00", action=49):
    return {"action": action, "timestamp": when, "details": {"language": code},
            "user": user and f"https://hosted.weblate.org/api/users/{user}/"}


def test_repeat_requests_are_one_language_across_pages(script):
    pages = {
        script.CHANGES: {"next": script.API + "p2", "results": [
            _change("nl", "b", "2026-12-17T11:00:00+01:00"), _change("nl", "b")]},
        script.API + "p2": {"next": None, "results": [
            _change("nl", "a", "2026-12-16T10:00:00+01:00"), _change("pt-BR", None)]},
    }
    assert script.requested(pages.__getitem__) == {"nl": ["a", "b"], "pt_BR": []}


@pytest.mark.parametrize("code", ["", None, "../x", "nl\n## hi", "nl) @someone"])
def test_an_unusable_code_is_skipped(script, code):
    assert script.requested(lambda url: {"next": None, "results": [_change(code)]}) == {}


def test_an_ignored_filter_is_an_error(script):
    with pytest.raises(ValueError):
        script.requested(lambda url: {"next": None, "results": [_change("nl", action=0)]})


def test_endless_pages_are_an_error(script):
    with pytest.raises(ValueError):
        script.requested(lambda url: {"next": url, "results": []})


def test_only_weblate_is_fetched(script):
    with pytest.raises(ValueError):
        script.fetch("https://example.com/api/")


def test_a_catalog_or_an_issue_means_nothing_to_open(script, tmp_path):
    (tmp_path / "zh_Hans").mkdir()
    requests = {"zh_Hans": [], "pl": [], "pt": [], "pt_BR": []}
    titles = ["Language request: Polish (pl)", "Language request: Portuguese (Brazil) (pt_BR)",
              "Something else (pt)"]
    assert script.missing(requests, titles, tmp_path) == ["pt"]


def test_closed_issues_count(script):
    def run(command, **kwargs):
        assert command[command.index("--state") + 1] == "all"
        assert kwargs["check"]
        return SimpleNamespace(stdout=json.dumps([{"title": "Language request: Polish (pl)"}]))
    assert script.existing_titles(run) == ["Language request: Polish (pl)"]


def test_the_body_names_the_requester_without_a_mention(script):
    text = script.body("pl", "Polish", ["Dawid55a"])
    assert "`Dawid55a`" in text
    assert '"pl"' in text
    assert "@" not in text
