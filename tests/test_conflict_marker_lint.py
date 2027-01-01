"""The conflict marker lint (scripts/check_conflict_markers.py), on a small repository.

No line here may begin with a marker: the lint reads this file too.
"""

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "check_conflict_markers", ROOT / "scripts" / "check_conflict_markers.py")
lint = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lint)

OURS, THEIRS = "<" * 7 + " HEAD", ">" * 7 + " feat/other"


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)

    def write(name, content, tracked=True):
        path = tmp_path / "shelf" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode() if isinstance(content, str) else content)
        if tracked:
            subprocess.run(["git", "-C", str(tmp_path), "add", "-f", str(path)], check=True)
        return tmp_path / "shelf"

    return write


def test_both_markers_are_refused_with_file_and_line(repo):
    root = repo("docs/a page.md", f"one\n{OURS}\ntwo\n=======\nthree\n{THEIRS}\n")
    assert lint.find_violations(root) == [
        f"docs/a page.md:2:{OURS}", f"docs/a page.md:6:{THEIRS}"]


@pytest.mark.parametrize("name", ["app/x.py", "Makefile", "app/locales/de/LC_MESSAGES/messages.po"])
def test_every_kind_of_text_file_is_read(repo, name):
    assert len(lint.find_violations(repo(name, f"{THEIRS}\n"))) == 1


@pytest.mark.parametrize("line", [
    f"  {OURS}", f"text {THEIRS}", "<" * 8 + " x", "<" * 7, "=" * 7, "<" * 6 + " x", ">>> 1 + 1"])
def test_what_only_looks_like_a_marker_passes(repo, line):
    assert lint.find_violations(repo("a.txt", f"{line}\n")) == []


def test_binary_and_untracked_files_are_left_out(repo):
    repo("a.bin", b"\0\1\n" + OURS.encode() + b"\n")
    assert lint.find_violations(repo("b.txt", f"{OURS}\n", tracked=False)) == []


def test_a_folder_git_does_not_know_is_an_error_and_not_clean(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    with pytest.raises(RuntimeError, match="git grep failed"):
        lint.find_violations(tmp_path)


@pytest.mark.parametrize("found,code", [([], 0), ([f"a:1:{OURS}"], 1)])
def test_the_command_fails_only_when_something_was_found(monkeypatch, capsys, found, code):
    monkeypatch.setattr(lint, "find_violations", lambda: found)
    assert lint.main() == code
    assert all(line in capsys.readouterr().out for line in found)


def test_the_instant_lints_run_it():
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    (line,) = [row for row in makefile.splitlines() if row.startswith("checks-fast:")]
    assert "check-conflicts" in line.split()
