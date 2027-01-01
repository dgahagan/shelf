"""The guard that keeps the unit suite offline (tests/offline.py).

The names end in `.invalid`, which no resolver knows, in case the guard is off.
"""

import asyncio
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

from tests import offline

ROOT = Path(__file__).resolve().parent.parent
HOST = "shelf-guard.invalid"
ADDRESS = "192.0.2.1"  # reserved for documentation; routed nowhere


def _udp(address, send):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        send(sock, address)


def _tcp(connect):
    with socket.socket() as sock:
        sock.settimeout(1)
        connect(sock, (ADDRESS, 80))


@pytest.mark.parametrize("call, asked", [
    (lambda: httpx.get(f"https://{HOST}/x"), f"{HOST}:443"),
    (lambda: httpx.get(f"http://{ADDRESS}/x"), f"{ADDRESS}:80"),
    (lambda: socket.create_connection((HOST, 80), 1), f"{HOST}:80"),
    (lambda: socket.getaddrinfo(HOST.encode(), None), HOST),
    (lambda: socket.gethostbyname(HOST), HOST),
    (lambda: socket.gethostbyname_ex(HOST), HOST),
    (lambda: socket.gethostbyaddr(ADDRESS), ADDRESS),
    (lambda: socket.getnameinfo((ADDRESS, 80), 0), f"{ADDRESS}:80"),
    (lambda: _tcp(socket.socket.connect), f"{ADDRESS}:80"),
    (lambda: _tcp(socket.socket.connect_ex), f"{ADDRESS}:80"),
    (lambda: _udp((ADDRESS, 53), lambda sock, to: sock.sendto(b"x", to)), f"{ADDRESS}:53"),
    (lambda: _udp((ADDRESS, 53), lambda sock, to: sock.sendmsg([b"x"], [], 0, to)), f"{ADDRESS}:53"),
], ids=["httpx name", "httpx address", "create_connection", "getaddrinfo", "gethostbyname",
        "gethostbyname_ex", "gethostbyaddr", "getnameinfo", "connect", "connect_ex", "sendto", "sendmsg"])
def test_every_way_out_is_refused(request, call, asked):
    with offline.refused() as calls, pytest.raises((OSError, httpx.ConnectError)) as caught:
        call()
    assert calls == [asked]
    assert f"{request.node.nodeid} asked for {asked}" in str(caught.value)


async def test_an_async_client_is_refused():
    with offline.refused() as calls:
        async with httpx.AsyncClient() as client:
            with pytest.raises(httpx.ConnectError):
                await client.get(f"https://{HOST}/")
        with pytest.raises(OSError):
            await asyncio.open_connection(HOST, 443)
    assert calls == [f"{HOST}:443"] * 2


def test_this_machine_stays_open():
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        for host in ("localhost", "127.0.0.1"):
            socket.create_connection((host, port), 5).close()
    left, right = socket.socketpair()
    left.close(), right.close()
    assert socket.getaddrinfo(ADDRESS, 80)  # a number needs no lookup


def test_a_test_may_replace_the_lookup(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: ["mine"])
    assert socket.getaddrinfo(HOST, 80) == ["mine"]


SWALLOWED = f'''
import socket, threading
import pytest

def _ask():
    try:
        socket.getaddrinfo("{HOST}", 443)
    except Exception:
        pass

def test_swallowed():
    _ask()

def test_in_a_thread():
    thread = threading.Thread(target=_ask)
    thread.start()
    thread.join()

@pytest.fixture
def closing():
    yield
    _ask()

def test_while_closing(closing):
    pass

def test_innocent():
    pass
'''


@pytest.mark.parametrize("workers", [(), ("-n", "2")], ids=["serial", "xdist"])
def test_a_swallowed_call_fails_its_test_at_teardown(tmp_path, workers):
    """In a run of its own, with and without workers."""
    (tmp_path / "test_x.py").write_text(SWALLOWED)
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "tests.offline", "-p", "no:cacheprovider", "-rE", "--tb=short",
         "-c", os.devnull, "--rootdir", str(tmp_path), *workers, str(tmp_path)],
        cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True, timeout=120)
    assert run.returncode == 1, run.stdout + run.stderr
    assert "4 passed, 3 errors" in run.stdout
    for name in ("test_swallowed", "test_in_a_thread", "test_while_closing"):
        assert f"ERROR test_x.py::{name}" in run.stdout
        assert f"test_x.py::{name} asked for outside hosts: {HOST}:443." in run.stdout
    assert "test_innocent asked" not in run.stdout


def test_the_guard_is_on_here_and_costs_next_to_nothing():
    """Other events pass through the hook too, one for each file that is opened."""
    assert offline._on
    started = time.perf_counter()
    for _ in range(100_000):
        offline._hook("open", ("x", "r", 0))
    assert time.perf_counter() - started < 1


def test_a_thread_is_refused_too():
    with offline.refused() as calls:
        thread = threading.Thread(target=lambda: socket.socket().connect_ex((ADDRESS, 9)), daemon=True)
        hook, threading.excepthook = threading.excepthook, lambda args: None
        try:
            thread.start()
            thread.join()
        finally:
            threading.excepthook = hook
    assert calls == [f"{ADDRESS}:9"]
