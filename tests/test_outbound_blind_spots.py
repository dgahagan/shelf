"""Pins the outbound calls that the browser suite's proxy guard cannot see.

`_boot_server` (tests/e2e/conftest.py) keeps a test server offline through the
standard proxy variables. httpx obeys them unless it is given a transport of
its own or told to ignore the environment; a child process or a raw connection
never sees them.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCANNED = ("app/services", "app/routers")
KNOWN = {"app/services/manual_cover.py", "app/services/oszk.py"}

NAMES = {
    "HTTPTransport", "AsyncHTTPTransport", "BaseTransport", "AsyncBaseTransport",
    "trust_env",
    "create_subprocess_exec", "create_subprocess_shell",
    "open_connection", "create_connection",
}
KEYWORDS = {"transport", "mounts", "proxy", "trust_env"}
OS_CALLS = {"system", "popen"}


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
            elif node.attr in OS_CALLS and isinstance(node.value, ast.Name) and node.value.id == "os":
                names = [f"os.{node.attr}"]
        elif isinstance(node, ast.Call):
            names = [f"{k.arg}=" for k in node.keywords if k.arg in KEYWORDS]
        elif isinstance(node, ast.Import):
            names = ["subprocess" for a in node.names if a.name == "subprocess"]
        elif isinstance(node, ast.ImportFrom):
            if node.module == "subprocess":
                names = ["subprocess"]
            else:
                names = [a.name for a in node.names if a.name in NAMES
                         or (node.module == "os" and a.name in OS_CALLS)]
        found += [f"{node.lineno}: {name}" for name in names]
    return found


def test_only_the_two_known_services_go_round_the_proxy():
    found = {}
    for folder in SCANNED:
        for path in sorted((ROOT / folder).rglob("*.py")):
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
    }
    for source, name in samples.items():
        assert _bypasses(source) == [f"1: {name}"], source
    assert _bypasses('"""trust_env, transport= and import subprocess"""\n# os.system\nhttpx.AsyncClient()') == []
