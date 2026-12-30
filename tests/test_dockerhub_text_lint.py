"""The Docker Hub text lint runs with the unit suite.

Wraps scripts/check_dockerhub_text.py, and proves that it counts bytes.
"""

import importlib.util
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_dockerhub_text.py"
_spec = importlib.util.spec_from_file_location("check_dockerhub_text", _SCRIPT)
check_dockerhub_text = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_dockerhub_text)


def test_the_committed_text_fits():
    assert check_dockerhub_text.find_violations() == []


def test_the_limit_is_in_bytes_and_not_in_characters(tmp_path):
    readme = tmp_path / "DOCKERHUB_README.md"
    limit = check_dockerhub_text.LIMIT
    readme.write_text("x" * limit, encoding="utf-8")
    assert check_dockerhub_text.find_violations(tmp_path) == []
    readme.write_text("x" * (limit - 1) + "—", encoding="utf-8")  # as many characters, two bytes more
    [violation] = check_dockerhub_text.find_violations(tmp_path)
    assert "24,902 bytes, 2 over" in violation
