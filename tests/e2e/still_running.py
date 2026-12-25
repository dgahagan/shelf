"""Names a test that is still running after a limit, while it runs.

A browser test that hangs prints nothing: pytest shows a test's output when the
test ends, and this one never does. The notice therefore goes straight to the
log, past pytest's capture, and says which test, in which phase, on which line
and on which page. It only prints: the test goes on, and its result is its own.
"""
import os
import sys
import threading
import traceback
from pathlib import Path

import greenlet
import pytest


class StillRunning:
    """One timer for each test, from before its setup until after its teardown."""

    def __init__(self, limit, pages, fd):
        self.limit, self.pages, self.fd = limit, pages, fd
        self.phase = "setup"

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_protocol(self, item):
        self.phase = "setup"
        timer = threading.Timer(
            self.limit, self._say, (item, greenlet.getcurrent(), threading.get_ident()))
        timer.daemon = True
        try:
            timer.start()
        except RuntimeError:  # no thread to be had: the test runs without a notice
            pass
        try:
            return (yield)
        finally:
            timer.cancel()

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_call(self):
        self.phase = "call"

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_teardown(self):
        self.phase = "teardown"

    def _say(self, item, runner, thread):
        lines = [f"STILL RUNNING after {self.limit:g} s: {item.nodeid} ({self.phase})"]
        for details in (lambda: _frames(runner, thread, item.config.rootpath), self._addresses):
            try:
                lines += details()
            except Exception as exc:
                lines.append(f"  (no more detail: {exc!r})")
        try:
            os.write(self.fd, ("\n" + "\n".join(lines) + "\n").encode(errors="replace"))
        except OSError:
            pass

    def _addresses(self):
        lines = []
        for page in list(self.pages()):
            try:
                # Playwright keeps the address in Python. Ask the browser for
                # nothing here: that call would hang as well.
                lines.append(f"  page: {page.url}")
            except Exception as exc:
                lines.append(f"  page: unknown ({exc!r})")
        return lines


def _frames(runner, thread, root):
    """Where the test waits, innermost first: only the project's own code.

    Playwright runs the browser's messages in a second greenlet, so while a test
    waits for the browser, the thread's stack does not hold the test's frames.
    The test's greenlet does. It has none when the test waits in the thread
    itself, and then the thread's stack is the right one.
    """
    frame = runner.gr_frame or sys._current_frames()[thread]
    lines = []
    for entry in reversed(traceback.extract_stack(frame)):
        path = Path(entry.filename)
        if path.is_relative_to(root) and "site-packages" not in path.parts:
            lines.append(f"  at {path.relative_to(root)}:{entry.lineno}: {entry.line}")
    return lines


def register(config, limit, pages):
    """Name each test of this run that takes longer than `limit` seconds.

    `pages` returns the open pages of the test that runs now.
    """
    capture = config.pluginmanager.getplugin("capturemanager")
    if capture is None:
        fd = os.dup(2)
    else:
        # While pytest captures, descriptor 2 is its temporary file.
        with capture.global_and_fixture_disabled():
            fd = os.dup(2)
    config.pluginmanager.register(StillRunning(limit, pages, fd), "still-running")
