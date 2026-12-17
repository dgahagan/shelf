"""E2E harness: `_boot_server` boots again on a port clash and accepts only its own server.

Pins the helper itself (no browser): a taken port must cost a retry on a new
port, never a false "ready" from whoever holds the port, and a server that dies
for another reason must fail at once with its output.
"""
import contextlib
import json
import socket
import time
import urllib.request

import pytest

import tests.e2e.conftest as harness

pytestmark = pytest.mark.e2e


def _offer(monkeypatch, *ports):
    """Make `_free_port` answer the given ports in order, then real ones."""
    real = harness._free_port
    queue = list(ports)
    monkeypatch.setattr(harness, "_free_port", lambda: queue.pop(0) if queue else real())


@contextlib.contextmanager
def _held_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        yield s.getsockname()[1]


def _health(url):
    return json.loads(urllib.request.urlopen(f"{url}/health", timeout=5).read())


def test_a_port_held_by_a_plain_socket_moves_to_the_next(monkeypatch, upc_stub):
    second = harness._free_port()
    with _held_port() as first:
        _offer(monkeypatch, first, second)
        with harness._boot_server(None, upc_stub_url=upc_stub["url"]) as server:
            assert server["port"] == second
            assert server["origin"] == f"http://127.0.0.1:{second}"
            assert server["url"] == server["origin"]
            assert _health(server["url"])["status"] == "ok"


def test_a_port_held_by_another_shelf_server_is_not_taken_for_ours(monkeypatch, upc_stub):
    with harness._boot_server(None, upc_stub_url=upc_stub["url"]) as other:
        second = harness._free_port()
        _offer(monkeypatch, other["port"], second)
        with harness._boot_server(None, upc_stub_url=upc_stub["url"]) as server:
            assert server["port"] == second
            assert server["output"] is not other["output"]
            assert f":{second}" in server["output"].tail()
            assert f":{other['port']}" not in server["output"].tail()


def test_a_server_that_cannot_start_fails_at_once_with_its_error(upc_stub):
    start = time.monotonic()
    with pytest.raises(RuntimeError) as exc:
        with harness._boot_server(None, upc_stub_url=upc_stub["url"], target="app.no_such_module:app"):
            pass
    assert time.monotonic() - start < 15
    assert "no_such_module" in str(exc.value)


def test_every_port_taken_raises_after_three_attempts(monkeypatch, upc_stub):
    starts = []
    real_popen = harness.subprocess.Popen

    def counting_popen(*args, **kwargs):
        starts.append(1)
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(harness.subprocess, "Popen", counting_popen)
    with _held_port() as held:
        _offer(monkeypatch, held, held, held, held)
        with pytest.raises(RuntimeError) as exc:
            with harness._boot_server(None, upc_stub_url=upc_stub["url"]):
                pass
    assert "address already in use" in str(exc.value).lower()
    assert len(starts) == 3
