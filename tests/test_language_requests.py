"""scripts/language_requests.py: Weblate language requests become issues."""

import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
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


def _pages(results):
    return {"next": None, "results": results}


def _weblate(listed=("de", "nl", "pt_BR", "zh_Hans"), comments=()):
    """A fake Weblate: its language list, comment history, and every POST it is sent."""
    posts = []

    def get(url, data=None):
        if data is not None:
            posts.append((url, data))
            return {}
        if url.endswith("/languages/"):
            return [{"code": code} for code in listed]
        if "/changes/" in url:
            code = url.split("/messages/")[1].split("/")[0]
            return _pages([{"details": {"comment": c}} for lang, c in comments if lang == code])
        if "/units/" in url:
            return _pages([{"id": 42}])
        raise AssertionError(url)

    return get, posts


def test_only_open_unwelcomed_languages_with_a_requester_are_due(script):
    get, _ = _weblate(comments=[("de", f"@a German {script.WELCOME} here")])
    requests = {"de": ["a"], "nl": ["b"], "pt_br": ["c"], "zh_Hans": [], "es": ["d"]}
    # de: welcomed. zh_Hans: nobody to tell. es: not open yet.
    assert script.to_welcome(requests, get) == ["nl", "pt_BR"]


def test_a_comment_without_the_marker_is_not_a_welcome(script):
    get, _ = _weblate(comments=[("pt_BR", "Is this the right word?")])
    assert script.to_welcome({"pt_BR": ["c"]}, get) == ["pt_BR"]


def test_the_welcome_mentions_every_requester(script):
    text = script.welcome("Spanish", ["a.b", "c"])
    assert text.startswith("@a.b @c ") and f"Spanish {script.WELCOME}" in text


def test_the_welcome_goes_on_the_first_string(script):
    get, posts = _weblate()
    script.post_welcome("pt_BR", "hello", get)
    assert posts == [(script.API + "units/42/comments/", {"scope": "translation", "comment": "hello"})]


def test_the_token_goes_only_to_weblate(script, monkeypatch):
    sent = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b""

    monkeypatch.setattr(script.urllib.request, "urlopen",
                        lambda request, timeout: sent.append(request) or Response())
    assert script.fetch(script.API + "x/", token="wlp_secret", data={"a": 1}) == {}
    assert sent[0].get_header("Authorization") == "Token wlp_secret"
    assert sent[0].get_method() == "POST"
    script.fetch(script.API + "x/")
    assert sent[1].get_header("Authorization") is None
    with pytest.raises(ValueError):
        script.fetch("https://example.com/api/", token="wlp_secret")


def test_a_redirect_does_not_carry_the_token(script, monkeypatch):
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen[self.path] = self.headers.get("Authorization")
            self.send_response(302 if self.path == "/api/" else 200)
            if self.path == "/api/":
                self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            monkeypatch.setattr(script, "API", f"http://127.0.0.1:{server.server_port}/api/")
            script.fetch(script.API, token="wlp_secret")
        finally:
            server.shutdown()
    assert seen == {"/api/": "Token wlp_secret", "/elsewhere": None}


def _main(script, monkeypatch, capsys, token, argv=()):
    get, posts = _weblate()
    monkeypatch.setattr(script, "fetch", lambda url, token="", data=None: get(url, data))
    monkeypatch.setattr(script, "requested", lambda get: {"pt_BR": ["c"]})
    monkeypatch.setattr(script, "existing_titles", lambda: ["Language request: Portuguese (pt_BR)"])
    monkeypatch.setattr(script, "language_name", lambda code, get: "Portuguese")
    if token:
        monkeypatch.setenv("WEBLATE_TOKEN", token)
    else:
        monkeypatch.delenv("WEBLATE_TOKEN", raising=False)
    code = script.main(list(argv))
    return code, posts, capsys.readouterr().out


def test_a_due_welcome_without_a_token_fails_the_run(script, monkeypatch, capsys):
    code, posts, out = _main(script, monkeypatch, capsys, "")
    assert code == 1 and posts == [] and "pt_BR" in out


def test_a_dry_run_posts_nothing(script, monkeypatch, capsys):
    code, posts, out = _main(script, monkeypatch, capsys, "", ["--dry-run"])
    assert code == 0 and posts == [] and "would welcome on pt_BR: @c " in out


def test_a_due_welcome_is_posted(script, monkeypatch, capsys):
    code, posts, out = _main(script, monkeypatch, capsys, "wlp_secret")
    assert code == 0 and len(posts) == 1 and "wlp_secret" not in out
