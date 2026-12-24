"""`app/version.py`: the version comes from the changelog's top release heading,
and only a matching RELEASE file makes a build that release."""

import ast
import logging
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app import version

ROOT = Path(__file__).resolve().parent.parent

CHANGELOG = """# Changelog

## [Unreleased]

## [1.10.0] - 2026-02-03

Intro.

### Added

- A thing.

## [1.9.2] - 2026-02-01

- Older.

[1.10.0]: https://example.test/v1.10.0
[1.9.2]: https://example.test/v1.9.2
"""


@pytest.fixture
def files(tmp_path, monkeypatch):
    """A changelog and a stamp of the test's own; the stamp does not exist yet."""
    changelog, stamp = tmp_path / "CHANGELOG.md", tmp_path / "RELEASE"
    changelog.write_text(CHANGELOG)
    monkeypatch.setattr(version, "CHANGELOG_PATH", changelog)
    monkeypatch.setattr(version, "RELEASE_PATH", stamp)
    return changelog, stamp


def _top_heading():
    return re.search(r"^## \[(\d+\.\d+\.\d+)\] - ", (ROOT / "CHANGELOG.md").read_text(), re.M)[1]


def test_the_repositorys_changelog_gives_its_first_release_heading():
    build = version.current()
    assert build.number == _top_heading()
    headings = re.findall(r"^## \[\d", (ROOT / "CHANGELOG.md").read_text(), re.M)
    assert len(build.releases) == len(headings) > 200


def test_versions_dates_and_notes_are_split_at_the_headings(files):
    first, last = version.current().releases
    assert (first.number, first.date) == ("1.10.0", "2026-02-03")
    assert first.body == "Intro.\n\n### Added\n\n- A thing."
    assert (last.number, last.date, last.body) == ("1.9.2", "2026-02-01", "- Older.")


def test_unreleased_notes_belong_to_no_version(files):
    files[0].write_text(CHANGELOG.replace("[Unreleased]\n", "[Unreleased]\n\n- Not out yet.\n"))
    build = version.current()
    assert build.number == "1.10.0"
    assert not any("Not out yet" in r.body for r in build.releases)


@pytest.mark.parametrize("stamp, is_release", [
    (None, False),
    ("", False),
    ("v1.10.0", True),
    ("v1.10.0\n", True),
    ("1.10.0", False),
    ("v1.9.2", False),
    ("v1.10.0-beta.1", False),
])
def test_only_the_matching_tag_is_a_release(files, stamp, is_release):
    if stamp is not None:
        files[1].write_text(stamp)
    build = version.current()
    assert build.is_release is is_release
    assert build.label == ("1.10.0" if is_release else "1.10.0+source")


@pytest.mark.parametrize("content", [
    None,
    b"",
    b"# Changelog\n\n## [Unreleased]\n\n- Text.\n",
    b"## [1.0.0] - 2026-01-01\n\xff\xfe\n",
], ids=["missing", "empty", "no release heading", "wrong encoding"])
def test_a_broken_changelog_is_an_unknown_version_and_one_warning(files, caplog, content):
    changelog, stamp = files
    changelog.unlink()
    if content is not None:
        changelog.write_bytes(content)
    stamp.write_text("v1.10.0")
    with caplog.at_level(logging.WARNING, logger="app.version"):
        builds = [version.current(), version.current()]
    assert builds == [version.Build(None, False, ())] * 2
    assert builds[0].label is None
    assert len([r for r in caplog.records if r.name == "app.version"]) == 1


def test_a_source_build_logs_nothing(files, caplog):
    version.current()
    assert not [r for r in caplog.records if r.name == "app.version"]


def test_the_files_are_read_once(files):
    before = version.current()
    files[0].write_text(CHANGELOG.replace("1.10.0", "2.0.0"))
    files[1].write_text("v2.0.0")
    assert version.current() is before


def _run(cwd):
    return subprocess.run([sys.executable, "-m", "app.version"], cwd=cwd,
                          capture_output=True, text=True)


def test_the_command_prints_the_label():
    done = _run(ROOT)
    assert (done.returncode, done.stdout) == (0, f"{_top_heading()}+source\n")


def test_the_command_fails_when_the_version_is_unknown(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "version.py").write_text((ROOT / "app" / "version.py").read_text())
    done = _run(tmp_path)
    assert (done.returncode, done.stdout) == (1, "unknown\n")


def test_the_module_needs_only_the_standard_library():
    tree = ast.parse((ROOT / "app" / "version.py").read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            names.add(node.module.split(".")[0])
    assert names and names <= sys.stdlib_module_names
    assert (ROOT / "app" / "__init__.py").read_text().strip() == ""
