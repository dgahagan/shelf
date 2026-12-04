"""Item visibility (row 14d, T5) — every allowlisted physical read says how it
treats a private item.

Each entry of ALLOWLIST and COPIES_ALLOWLIST in scripts/check_items_live.py
carries exactly one `[visibility: <tag>]` comment line directly above its key,
and the tag is one of a closed set. The reason lives in a comment, so this
test reads the script's source: the comment block touching the key's first
line, walking up while lines stay comments.

An entry tagged `predicate` must name a file that uses `visible_sql`.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = ROOT / "scripts" / "check_items_live.py"

TAGS = {"predicate", "caller-guarded", "sees-all, gated", "sees-all, probe", "n/a, boot"}
_TAG = re.compile(r"\[visibility:\s*([^\]]*)\]")


def _entries():
    """(dict name, path, first line of the key, tags found above it)."""
    source = _SCRIPT.read_text()
    lines = source.split("\n")
    out = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.AnnAssign)
                and getattr(node.target, "id", "") in ("ALLOWLIST", "COPIES_ALLOWLIST")):
            continue
        for path_key, inner in zip(node.value.keys, node.value.values):
            for key in inner.keys:
                tags, i = [], key.lineno - 2  # zero-based index of the line above
                while i >= 0 and lines[i].strip().startswith("#"):
                    tags += [m.strip() for m in _TAG.findall(lines[i])]
                    i -= 1
                out.append((node.target.id, path_key.value, key.lineno, tags))
    return out


def test_the_scan_finds_the_allowlists():
    entries = _entries()
    assert {e[0] for e in entries} == {"ALLOWLIST", "COPIES_ALLOWLIST"}
    assert len(entries) > 60


def test_every_entry_carries_exactly_one_tag_from_the_closed_set():
    bad = [(name, path, line, tags) for name, path, line, tags in _entries()
           if len(tags) != 1 or tags[0] not in TAGS]
    assert not bad, f"allowlist entries without exactly one valid visibility tag: {bad}"


def test_a_predicate_entry_names_a_file_that_uses_the_predicate():
    for name, path, line, tags in _entries():
        if tags == ["predicate"]:
            assert "visible_sql" in (ROOT / path).read_text(), (
                f"{path} (script line {line}) is tagged predicate but never calls visible_sql")


def test_every_tag_in_the_set_is_used():
    used = {t for *_, tags in _entries() for t in tags}
    assert used == TAGS
