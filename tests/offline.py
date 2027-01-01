"""The unit suite asks nobody outside this machine.

Python announces every connection, datagram and name lookup to its audit hooks
before it does it, whoever asks: httpx, asyncio, `socket`, any thread. The hook
here refuses each one whose target is not the loopback, so nothing leaves the
machine, not even the lookup of a name. It replaces nothing, so a test may put its
own `socket.getaddrinfo` or transport in place.

The refusal is an `OSError`, which the app takes for a lost connection, and many
callers go on without the answer. So each refused call is also written down, and
the teardown of the test fails with it.

Not seen: a child process, and a library with an event loop or a resolver of its
own (uvloop). `docs/development.md` says what to do with a failure. The browser
suite has its own guard (`_no_outside_calls` in `tests/e2e/conftest.py`), and
`tests/contract/` may call out.
"""

import contextlib
import ipaddress
import sys

import pytest

_TO_ADDRESS = frozenset({"socket.connect", "socket.sendto", "socket.sendmsg"})
_TO_NAME = frozenset({"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
                      "socket.getnameinfo"})
_WATCHED = _TO_ADDRESS | _TO_NAME
_FREE = ("tests/e2e/", "tests/contract/")

_on = True
_test = "before the first test"
_calls: list[str] = []


class OutsideCall(OSError):
    """A test asked for another machine."""


def _numeric(host: str):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _target(event: str, args: tuple) -> str | None:
    """The outside host (and port) an announced call is for, or `None`."""
    port = None
    if event in _TO_ADDRESS or event == "socket.getnameinfo":
        address = args[-1]
        if not isinstance(address, tuple) or not address:
            return None  # a local (Unix) socket, or one that is connected already
        host, port = address[0], address[1] if len(address) > 1 else None
    else:
        host = args[0]
        port = args[1] if event == "socket.getaddrinfo" else None
    if isinstance(host, (bytes, bytearray)):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str) or host in ("", "localhost"):
        return None
    address = _numeric(host)
    if address is not None:
        # Reading a numeric address asks nobody; its reverse lookup does.
        if address.is_loopback or address.is_unspecified or event in ("socket.getaddrinfo", "socket.gethostbyname"):
            return None
    return f"{host}:{port}" if port else host


def _hook(event: str, args: tuple) -> None:
    if event not in _WATCHED or not _on:
        return
    target = _target(event, args)
    if target is None:
        return
    _calls.append(target)
    raise OutsideCall(f"{_test} asked for {target}. The unit suite is offline (tests/offline.py).")


def _message(calls: list[str]) -> str:
    return (f"{_test} asked for outside hosts: {', '.join(sorted(set(calls)))}. Each call was refused. "
            "Give the test a stand-in. A call that a thread made late can belong to the previous test "
            "in this worker. See docs/development.md, Unit tests are offline.")


@contextlib.contextmanager
def refused():
    """The calls refused in this block, for a test that means to make them. Yields
    a list that is filled at the end; the test does not fail for them."""
    found: list[str] = []
    start = len(_calls)
    try:
        yield found
    finally:
        found += _calls[start:]
        del _calls[start:]


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item):
    global _on, _test
    _test = item.nodeid
    _on = not (item.nodeid.startswith(_FREE) or item.get_closest_marker("live"))
    return (yield)


# Outermost, so it looks after every fixture of the test has closed, the app's
# background tasks with them.
@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item):
    try:
        return (yield)
    finally:
        calls = _calls[:]
        _calls.clear()
        if calls:
            pytest.fail(_message(calls), pytrace=False)


if "_hooked" not in globals():  # an audit hook stays for the life of the process
    _hooked = True
    sys.addaudithook(_hook)
