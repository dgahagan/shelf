"""The browser suite names a test that hangs (tests/e2e/still_running.py).

Each case runs a small pytest of its own, with a short limit. No browser is
needed: a test that waits in a second greenlet has the same shape. A slow inner
test ends when it reads its own name in the log, not after a fixed time. That
proves the notice came while the test still ran.
"""
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.e2e import still_running

ROOT = Path(__file__).resolve().parent.parent
LIMIT = 2

CONFTEST = f"""
import shared
from tests.e2e import still_running

def pytest_configure(config):
    still_running.register(config, {LIMIT}, lambda: shared.PAGES)
"""

SHARED = """
import os, time

PAGES = []

def wait_until_named(test):
    end = time.monotonic() + 60
    while time.monotonic() < end:
        with open(os.environ["NOTICE_LOG"]) as log:
            if f"::{test} (" in log.read():
                return
        time.sleep(0.05)
    raise AssertionError(f"{test} was not named while it ran")
"""

INNER = """
import greenlet, pytest, shared

def test_warm_up():
    pass

class Broken:
    @property
    def url(self):
        raise RuntimeError("this page is gone")

class Good:
    url = "http://127.0.0.1:1/browse"

def test_other_greenlet():
    shared.PAGES[:] = [Broken(), Good()]
    greenlet.greenlet(shared.wait_until_named).switch("test_other_greenlet")  # other_greenlet
    shared.PAGES.clear()

def test_fast():
    pass

def test_same_thread(capfd):
    shared.wait_until_named("test_same_thread")  # same_thread
    assert "STILL RUNNING" not in capfd.readouterr().err

@pytest.fixture
def slow_before():
    shared.wait_until_named("test_slow_before")  # slow_before

def test_slow_before(slow_before):
    pass

@pytest.fixture
def slow_after():
    yield
    shared.wait_until_named("test_slow_after")  # slow_after

def test_slow_after(slow_after):
    pass
"""


@pytest.fixture(scope="module", params=[[], ["-n", "1"]], ids=["serial", "worker"])
def inner(request, tmp_path_factory):
    """The finished inner run: its exit code, its stdout and its stderr."""
    folder = tmp_path_factory.mktemp("inner")
    for name, text in (("pytest.ini", "[pytest]\n"), ("conftest.py", CONFTEST),
                       ("shared.py", SHARED), ("test_inner.py", INNER)):
        (folder / name).write_text(text)
    log = folder / "stderr.log"
    # The outer run may be a worker itself, and its variables are not for this one.
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    env |= {"PYTHONPATH": str(ROOT), "NOTICE_LOG": str(log)}
    with log.open("w") as stderr:
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
             f"--basetemp={folder / 'tmp'}", *request.param],
            cwd=folder, env=env, stdout=subprocess.PIPE, stderr=stderr, text=True, timeout=400)
    return SimpleNamespace(code=done.returncode, out=done.stdout, err=log.read_text())


def _notices(inner, test):
    """Each notice about `test`, as its lines."""
    blocks = re.split(r"\n(?=STILL RUNNING)", inner.err)
    return [b.rstrip("\n").split("\n") for b in blocks
            if b.startswith("STILL RUNNING") and f"::{test} (" in b.split("\n")[0]]


def test_the_notice_changes_no_result(inner):
    assert inner.code == 0, inner.out + inner.err
    assert "6 passed" in inner.out


@pytest.mark.parametrize("test, phase", [
    ("other_greenlet", "call"),
    ("same_thread", "call"),
    ("slow_before", "setup"),
    ("slow_after", "teardown"),
])
def test_a_slow_test_is_named_once_with_its_phase_and_line(inner, test, phase):
    notices = _notices(inner, f"test_{test}")
    assert len(notices) == 1, inner.err
    first, *details = notices[0]
    assert first == f"STILL RUNNING after {LIMIT} s: test_inner.py::test_{test} ({phase})"
    number, line = next((n, text) for n, text in enumerate(INNER.split("\n"), 1)
                        if text.endswith(f"# {test}"))
    assert f"  at test_inner.py:{number}: {line.strip()}" in details
    assert all(re.match(r"  (at (test_inner|shared)\.py:\d+: |page: )", d) for d in details), details


def test_a_fast_test_is_not_named(inner):
    assert _notices(inner, "test_fast") == []


def test_a_page_that_cannot_be_read_hides_nothing_else(inner):
    [notice] = _notices(inner, "test_other_greenlet")
    assert [d for d in notice if d.startswith("  page: ")] == [
        "  page: unknown (RuntimeError('this page is gone'))",
        "  page: http://127.0.0.1:1/browse",
    ]


@pytest.mark.parametrize("fails", [False, True])
def test_the_timer_ends_with_the_test(monkeypatch, fails):
    calls = []

    class Timer:
        def __init__(self, limit, function, args):
            calls.append(limit)

        def start(self):
            calls.append("start")

        def cancel(self):
            calls.append("cancel")

    monkeypatch.setattr(still_running.threading, "Timer", Timer)
    protocol = still_running.StillRunning(7, list, 2).pytest_runtest_protocol(None)
    next(protocol)
    assert calls == [7, "start"]
    with pytest.raises(KeyboardInterrupt if fails else StopIteration):
        protocol.throw(KeyboardInterrupt()) if fails else protocol.send(True)
    assert calls == [7, "start", "cancel"]


@pytest.mark.parametrize("fails", [False, True])
def test_a_timer_that_cannot_start_leaves_the_test_alone(monkeypatch, fails):
    def start(timer):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(still_running.threading.Timer, "start", start)
    protocol = still_running.StillRunning(7, list, 2).pytest_runtest_protocol(None)
    next(protocol)  # the test runs here
    if fails:
        # A RuntimeError of the run itself is not the timer's, and goes on.
        with pytest.raises(RuntimeError, match="its own"):
            protocol.throw(RuntimeError("its own"))
    else:
        with pytest.raises(StopIteration) as stop:
            protocol.send(True)
        assert stop.value.value is True


def test_a_notice_that_cannot_be_written_or_filled_in_raises_nothing(tmp_path):
    item = SimpleNamespace(nodeid="t.py::test_x")  # no config, so no frames
    log = tmp_path / "log"
    with log.open("w") as out:
        still_running.StillRunning(7, lambda: 1 / 0, out.fileno())._say(item, None, 0)
    assert log.read_text().startswith("\nSTILL RUNNING after 7 s: t.py::test_x (setup)\n  (no more detail: ")
    still_running.StillRunning(7, list, -1)._say(item, None, 0)
