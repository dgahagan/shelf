"""`make test-sqlite` finds every unit test file with a query plan by searching."""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "run_on_ci_sqlite.py"
# In two parts, or the search would find this file too.
PLAN = "EXPLAIN QUERY " + "PLAN SELECT 1"


def test_the_search_takes_both_names_and_leaves_out_browser_and_contract_tests(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("run_on_ci_sqlite", SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr(script, "ROOT", tmp_path)
    for name, text in {"test_a.py": PLAN, "deep/test_b.py": PLAN, "deep/c_test.py": PLAN,
                       "test_both_test.py": PLAN, "test_other.py": "SELECT 1", "helper.py": PLAN,
                       "e2e/test_d.py": PLAN, "contract/test_e.py": PLAN}.items():
        path = tmp_path / "tests" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert script.plan_test_files() == [
        "tests/deep/c_test.py", "tests/deep/test_b.py", "tests/test_a.py", "tests/test_both_test.py"]
