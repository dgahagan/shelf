"""scripts/translators.py: who counts as a translator, from git history."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "translators.py"
HEADER = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location("translators", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _po(*entries):
    """entries: (msgid, msgstr) or (msgid, msgstr, "fuzzy")."""
    body = ""
    for msgid, msgstr, *flags in entries:
        body += (f"#, {flags[0]}\n" if flags else "") + f'msgid "{msgid}"\nmsgstr "{msgstr}"\n\n'
    return HEADER + body


@pytest.fixture
def repo(tmp_path):
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")

    def commit(author, files, remove=()):
        for path in remove:
            git("rm", "-q", path)
        for path, text in files.items():
            (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / path).write_text(text)
            git("add", path)
        git("-c", f"user.name={author}", "-c", "user.email=x@example.com",
            "commit", "-q", "-m", "change")

    commit.path = tmp_path
    return commit


DE = "app/locales/de/LC_MESSAGES/messages.po"
ZH = "app/locales/zh/LC_MESSAGES/messages.po"
ZH_HANS = "app/locales/zh_Hans/LC_MESSAGES/messages.po"


def _found(script, repo, languages=("de",), skip=()):
    return dict(script.translators(repo.path, list(languages), set(skip)))


def test_only_new_translated_text_counts(script, repo):
    repo("Dan Gahagan", {DE: _po(("Title", "Titel"))})
    repo("Coder", {DE: _po(("Title", "Titel"), ("Author", ""))})  # new string, untranslated
    repo("Drafter", {DE: _po(("Title", "Titel"), ("Author", "Autor", "fuzzy"))})
    repo("Rewording", {DE: _po(("Book title", "Titel"), ("Author", "Autor", "fuzzy"))})
    repo("Translator", {DE: _po(("Book title", "Titel"), ("Author", "Autor"))})
    assert _found(script, repo) == {"de": ["Translator"]}


def test_a_renamed_catalog_credits_no_one(script, repo):
    repo("Someone", {ZH: _po(("Title", "标题"))})
    repo("Renamer", {ZH_HANS: _po(("Title", "标题"))}, remove=[ZH])
    assert _found(script, repo, ["zh_Hans"]) == {}


def test_a_filled_book_language_name_credits_no_one(script, repo):
    repo("Coder", {DE: _po(("Dutch", "Niederländisch"))})
    assert _found(script, repo, skip=["Dutch"]) == {}


@pytest.mark.parametrize("name", ["Dan Gahagan", "github-actions[bot]", "Weblate",
                                  "someone@example.com"])
def test_bots_the_maintainer_and_addresses_are_not_credited(script, repo, name):
    repo(name, {DE: _po(("Title", "Titel"))})
    assert _found(script, repo) == {}


def test_each_translator_is_named_once_in_order(script, repo):
    repo("B", {DE: _po(("Title", "Titel"))})
    repo("A", {DE: _po(("Title", "Titel"), ("Author", "Autor"))})
    repo("B", {DE: _po(("Title", "Titel"), ("Author", "Autor"), ("Type", "Typ"))})
    assert _found(script, repo) == {"de": ["B", "A"]}


def test_a_language_with_no_one_invites_help(script):
    text = script.render({"de": ["A"]}, ["de", "nl"])
    assert "## Deutsch · German\n\n- A\n" in text
    assert "## Nederlands · Dutch\n\nNo one yet. [Help translate]" in text


def test_a_shallow_clone_is_refused(script, repo, tmp_path, capsys):
    repo("A", {DE: _po(("Title", "Titel"))})
    repo("A", {DE: _po(("Title", "Titel"), ("Author", "Autor"))})
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{repo.path}", str(shallow)],
                   check=True, capture_output=True)
    assert script.main(["--history", str(shallow)]) == 1
    assert "shallow" in capsys.readouterr().out
