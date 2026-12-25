"""Pins the outbound calls that the browser suite's proxy guard cannot see.

`_boot_server` (tests/e2e/conftest.py) keeps a test server offline through the
standard proxy variables. httpx obeys them unless it is given a transport of
its own or told to ignore the environment; a child process or a raw connection
never sees them.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KNOWN = {
    "app/services/manual_cover.py",
    "app/services/oszk.py",
    # Docker runs it as a program of its own. It asks only 127.0.0.1, and no
    # browser test server loads it.
    "app/healthcheck.py",
}

NAMES = {
    "HTTPTransport", "AsyncHTTPTransport", "BaseTransport", "AsyncBaseTransport",
    "trust_env",
    "create_subprocess_exec", "create_subprocess_shell",
    "open_connection", "create_connection", "create_datagram_endpoint", "sock_connect",
    "subprocess_exec", "subprocess_shell",
    "connect_tcp", "open_process", "run_process",
    # urllib.request obeys the proxy variables, unless it is given this.
    "ProxyHandler",
}
KEYWORDS = {"transport", "mounts", "proxy", "trust_env"}
OS_CALLS = {"system", "popen", "posix_spawn", "posix_spawnp", "fork", "forkpty"}
MODULES = {
    "subprocess", "multiprocessing", "pty",
    "socket", "http.client", "smtplib", "ftplib", "imaplib", "poplib", "xmlrpc.client",
    "httpcore", "urllib3", "aiohttp",
}


def _starts_a_process(name: str) -> bool:
    """Whether `os.<name>` does."""
    return name in OS_CALLS or name.startswith(("spawn", "exec"))


def _modules(dotted: list[str]) -> list[str]:
    """The modules of MODULES that these whole dotted names are, or are inside."""
    return sorted(m for m in MODULES if any(d == m or d.startswith(f"{m}.") for d in dotted))


def _bypasses(source: str) -> list[str]:
    """Each way round the proxy that `source` uses, as `line: name`."""
    found = []
    for node in ast.walk(ast.parse(source)):
        names = []
        if isinstance(node, ast.Name):
            names = [node.id] if node.id in NAMES else []
        elif isinstance(node, ast.Attribute):
            if node.attr in NAMES:
                names = [node.attr]
            elif _starts_a_process(node.attr) and isinstance(node.value, ast.Name) and node.value.id == "os":
                names = [f"os.{node.attr}"]
        elif isinstance(node, ast.Call):
            names = [f"{k.arg}=" for k in node.keywords if k.arg in KEYWORDS]
        elif isinstance(node, ast.Import):
            names = _modules([a.name for a in node.names])
        elif isinstance(node, ast.ImportFrom):
            # A relative import is one of the app's own modules, whatever its name.
            module = node.module if node.level == 0 else ""
            if module:
                names = _modules([module, *(f"{module}.{a.name}" for a in node.names)])
            names = names or [a.name for a in node.names if a.name in NAMES
                              or (module == "os" and _starts_a_process(a.name))]
        found += [f"{node.lineno}: {name}" for name in names]
    return found


def test_only_the_known_files_go_round_the_proxy():
    found = {}
    for path in sorted((ROOT / "app").rglob("*.py")):
        hits = _bypasses(path.read_text(encoding="utf-8"))
        if hits:
            found[path.relative_to(ROOT).as_posix()] = hits
    assert set(found) == KNOWN, (
        "The browser suite keeps its servers offline through the proxy variables, and a call "
        "like these goes round them, so a browser test could reach a live site unseen. Use a "
        f"plain httpx client, or add the file to KNOWN and stub it in every browser test. Found: {found}"
    )


def test_the_scan_finds_each_kind_and_skips_prose():
    samples = {
        "httpx.HTTPTransport()": "HTTPTransport",
        "httpx.AsyncHTTPTransport()": "AsyncHTTPTransport",
        "class T(httpx.BaseTransport): pass": "BaseTransport",
        "class T(httpx.AsyncBaseTransport): pass": "AsyncBaseTransport",
        "from httpx import AsyncHTTPTransport as T": "AsyncHTTPTransport",
        "httpx.AsyncClient(transport=t)": "transport=",
        "httpx.AsyncClient(mounts=m)": "mounts=",
        "httpx.AsyncClient(proxy=p)": "proxy=",
        "httpx.AsyncClient(trust_env=False)": "trust_env=",
        "client.trust_env = False": "trust_env",
        "asyncio.create_subprocess_exec('x')": "create_subprocess_exec",
        "asyncio.create_subprocess_shell('x')": "create_subprocess_shell",
        "import subprocess": "subprocess",
        "from subprocess import run": "subprocess",
        "os.system('x')": "os.system",
        "os.popen('x')": "os.popen",
        "from os import popen": "popen",
        "asyncio.open_connection('h', 1)": "open_connection",
        "socket.create_connection(('h', 1))": "create_connection",
        "import socket": "socket",
        "from socket import socket": "socket",
        "import http.client": "http.client",
        "import http.client as h": "http.client",
        "from http import client": "http.client",
        "from http.client import HTTPSConnection as C": "http.client",
        "import smtplib": "smtplib",
        "import ftplib": "ftplib",
        "import imaplib": "imaplib",
        "import poplib": "poplib",
        "import xmlrpc.client": "xmlrpc.client",
        "from xmlrpc import client": "xmlrpc.client",
        "import multiprocessing": "multiprocessing",
        "from multiprocessing.pool import Pool": "multiprocessing",
        "import pty": "pty",
        "import httpcore": "httpcore",
        "import urllib3": "urllib3",
        "import aiohttp": "aiohttp",
        "os.posix_spawn('x', [], {})": "os.posix_spawn",
        "os.posix_spawnp('x', [], {})": "os.posix_spawnp",
        "from os import posix_spawn": "posix_spawn",
        "os.fork()": "os.fork",
        "os.forkpty()": "os.forkpty",
        "os.spawnlp(0, 'x')": "os.spawnlp",
        "os.execvp('x', [])": "os.execvp",
        "from os import execv": "execv",
        "loop.create_datagram_endpoint(p)": "create_datagram_endpoint",
        "loop.subprocess_exec(p, 'x')": "subprocess_exec",
        "loop.subprocess_shell(p, 'x')": "subprocess_shell",
        "loop.sock_connect(s, a)": "sock_connect",
        "anyio.connect_tcp('h', 1)": "connect_tcp",
        "anyio.open_process('x')": "open_process",
        "from anyio import run_process": "run_process",
        "urllib.request.ProxyHandler({})": "ProxyHandler",
    }
    for source, name in samples.items():
        assert _bypasses(source) == [f"1: {name}"], source
    assert _bypasses('"""trust_env, transport= and import subprocess"""\n# os.system\nhttpx.AsyncClient()') == []
    for source in ("import http", "from http import HTTPStatus", "from urllib.parse import quote",
                   "import urllib.request", "from .socket import x", "from . import socket",
                   "import socketserver", "import os\nos.environ"):
        assert _bypasses(source) == [], source
