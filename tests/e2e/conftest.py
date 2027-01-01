"""
E2E test fixtures for Shelf.

Uses raw Playwright (not pytest-playwright) so we can control the server
lifecycle and auth state independently.
"""
import contextlib
import http.server
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

from tests.e2e import still_running

APP_DIR = Path(__file__).parents[2]  # shelf/
ADMIN_USERNAME = "e2eadmin"
ADMIN_PASSWORD = "e2epassword1"
ADMIN_DISPLAY = "E2E Admin"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


_SERVER_TIMEOUT = float(os.environ.get("E2E_SERVER_TIMEOUT", "30"))


class _OutputCapture:
    """Drains a subprocess pipe on a background thread into a bounded buffer.

    subprocess.PIPE has a small OS-level buffer (especially on Windows). If
    nobody reads it, the child blocks the moment it fills — which stalls
    uvicorn's own log writes and, since it's single-process, the whole server
    with it. Reading continuously here keeps the pipe drained; the last N
    lines are kept around for diagnostics if startup still fails.
    """

    def __init__(self, stream, max_lines: int = 200):
        self._lines: list[str] = []
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._drain, args=(stream, max_lines), daemon=True)
        self._thread.start()

    def _drain(self, stream, max_lines: int) -> None:
        try:
            for raw_line in iter(stream.readline, b""):
                with self._lock:
                    self._lines.append(raw_line.decode(errors="replace").rstrip("\n"))
                    if len(self._lines) > max_lines:
                        del self._lines[0]
        except Exception:
            pass

    def tail(self) -> str:
        with self._lock:
            return "\n".join(self._lines)

    def join(self, timeout: float = 2.0) -> None:
        """Wait briefly for the drain thread, so the last lines are in."""
        self._thread.join(timeout)


class _PortClash(RuntimeError):
    """The server process exited because its port was already taken."""


_BOOT_ATTEMPTS = 3
_READY_LINE = "Uvicorn running on"


def _is_port_clash(text: str) -> bool:
    low = text.lower()
    return "address already in use" in low or "winerror 10048" in low


def _wait_for_server(
    url: str, timeout: float = _SERVER_TIMEOUT, output: "_OutputCapture | None" = None,
    proc: "subprocess.Popen | None" = None,
) -> None:
    """Return once `url` answers ok AND this process printed its ready line.

    The health answer alone can come from another worker's server on the same
    port, so the process's own `Uvicorn running on` line is required too. An
    exited process is checked first: a port clash raises `_PortClash`, anything
    else raises at once with the exit code and the output.
    """
    import json
    import urllib.request
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            if output is not None:
                output.join()
            text = output.tail() if output else "(not captured)"
            if _is_port_clash(text):
                raise _PortClash(f"Server at {url} could not bind its port\nServer output:\n{text}")
            raise RuntimeError(
                f"Server at {url} exited with code {proc.returncode} before it was ready\n"
                f"Server output:\n{text}"
            )
        try:
            resp = urllib.request.urlopen(url, timeout=1)
            body = json.loads(resp.read())
            if body.get("status") == "ok" and (output is None or _READY_LINE in output.tail()):
                return
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError(
        f"Server at {url} did not start within {timeout}s\n"
        f"Server output:\n{output.tail() if output else '(not captured)'}"
    )


def _stop_process(proc: "subprocess.Popen") -> None:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


# ---------------------------------------------------------------------------
# UPC Item DB stub (issue #123)
# ---------------------------------------------------------------------------

_UPC_FIXTURES = APP_DIR / "tests" / "fixtures"

# UPC -> (status, extra headers, body). Recorded from the trial API on
# 2026-09-10 with `curl ".../prod/trial/lookup?upc=<code>"`.
_UPC_STUB_TABLE = {
    "000000000000": (
        200, {},
        (_UPC_FIXTURES / "upcitemdb_lookup_000000000000.json").read_bytes(),
    ),
    # The throwaway codes the not-found tests use, one per test, fail the API's own
    # format check — 400, and it still costs a lookup live (#123). Body
    # recorded verbatim: {"code":"INVALID_UPC","message":"Not a valid UPC code."}
    "999999999999": (400, {}, b'{"code":"INVALID_UPC","message":"Not a valid UPC code."}'),
    "888888888888": (400, {}, b'{"code":"INVALID_UPC","message":"Not a valid UPC code."}'),
    "999999999120": (400, {}, b'{"code":"INVALID_UPC","message":"Not a valid UPC code."}'),
    "999999999137": (400, {}, b'{"code":"INVALID_UPC","message":"Not a valid UPC code."}'),
    # A spent daily quota, exactly as the 0.40.0 release gate saw it (G94).
    # Retry-After is above outbound.RETRY_AFTER_MAX (30s) on purpose, so
    # outbound.fetch returns the 429 at once instead of sleeping through two
    # backoff retries — and because that is what a spent quota really looks
    # like, rather than a blip.
    "000000000429": (
        429,
        {"Retry-After": "25173", "X-RateLimit-Limit": "100", "X-RateLimit-Remaining": "0"},
        b'{"code":"EXCEED_LIMIT","message":"Exceed request limit"}',
    ),
}

# Two invented film discs for the TMDb scan pin (#252): one agrees with exactly
# one film, the other ("Sealed" is seller noise) with two same-titled films.
for _code in ("404040404048", "414141414143", "424242424248", "434343434343", "444444444448", "454545454543"):
    _UPC_STUB_TABLE[_code] = (200, {}, (_UPC_FIXTURES / f"upcitemdb_lookup_{_code}.json").read_bytes())

# A well-formed code the API does not know answers 200 with an empty list, and
# `lookup` files that as `no_match`. Mirroring it means a future test that
# scans a fresh throwaway code gets the card it would get live, with no request
# leaving the machine.
_UPC_STUB_UNKNOWN = (200, {}, b'{"code":"OK","total":0,"offset":0,"items":[]}')


# The one Audnexus book the stub knows; every other /audnexus/... path is a 404.
_AUDNEXUS_FIXTURE = _UPC_FIXTURES / "audnexus_book_B08G9PRS1K.json"

# MusicBrainz (#251): barcode -> search envelope, release id -> full release.
# All synthetic (invented titles and ids). A barcode the search table does not
# know answers the real miss shape, 200 with no releases, not a 404.
_MUSICBRAINZ_SEARCH = {
    barcode: _UPC_FIXTURES / f"musicbrainz_search_{barcode}.json"
    for barcode in ("5050505050517", "5050505050524", "5050505050531")
}
_MUSICBRAINZ_RELEASE = {
    mbid: _UPC_FIXTURES / f"musicbrainz_release_c0de0000-0000-4000-8000-{mbid}.json"
    for mbid in ("000000000a01", "000000000b01", "000000000c01", "000000000c02")
}
_MUSICBRAINZ_MISS = b'{"releases": [], "count": 0}'

# TMDb (#252): search query -> result page, film id -> details. Invented titles
# and ids, every `poster_path` null (a poster would build an image.tmdb.org URL,
# a live call). A query the table does not know answers the real miss shape.
_TMDB_SEARCH = {
    "Lantern Harbor Chronicle": _UPC_FIXTURES / "tmdb_search_lantern_harbor_chronicle.json",
    "Copper Meridian": _UPC_FIXTURES / "tmdb_search_copper_meridian.json",
}
_TMDB_MOVIE = {
    movie_id: _UPC_FIXTURES / f"tmdb_movie_{movie_id}.json" for movie_id in ("920001", "920002", "920003")
}
_TMDB_MISS = b'{"results": [], "total_results": 0}'
# TMDb TV: search query -> result page, series id -> details, (series id, season) -> season.
# Invented series "Lantern Tide Station" (id 930001, seasons 0-2); every body's `id` /
# `season_number` equals the path value (the client's identity rule).
_TMDB_SEARCH_TV = {
    "Lantern Tide Station": _UPC_FIXTURES / "tmdb_search_tv_lantern_tide_station.json",
}
_TMDB_TV = {"930001": _UPC_FIXTURES / "tmdb_tv_930001.json"}
_TMDB_TV_SEASON = {
    ("930001", season): _UPC_FIXTURES / f"tmdb_tv_930001_season_{season}.json" for season in ("1", "2")
}


def _hardcover_state() -> dict:
    return {"me_id": 424242, "user_books": {}, "next_read_id": 9000}


def _hardcover_read(read):
    return {"id": read["id"], "started_at": read.get("started_at"),
            "finished_at": read.get("finished_at"),
            "finished_at_precision": read.get("finished_at_precision")}


def _hardcover_answer(state: dict, query: str, variables: dict) -> dict:
    """One GraphQL reply for the Hardcover stub, in the shapes `services/hardcover.py` parses.

    `state` is `server.hardcover`: `me_id`, `next_read_id` and
    `user_books: {ubid: {"book_id", "title", "status_id", "rating", "reads": [...]}}`.
    The list answer carries each entry's nested `book` with a title and one
    edition with no ISBN and no image, and no `cached_image`, so the import's
    cover step has nothing to download and nothing leaves the machine.
    """
    def num(pattern):
        found = re.search(pattern, query)
        return int(found.group(1)) if found else None

    if "insert_user_book_read" in query:
        entry = state["user_books"].get(num(r"user_book_id:\s*(\d+)"))
        if entry is None:
            return {"data": {"insert_user_book_read": {"error": "not found", "id": None}}}
        rid = state["next_read_id"]
        state["next_read_id"] += 1
        read = variables.get("read") or {}
        entry["reads"].append({"id": rid, "started_at": read.get("started_at"),
                               "finished_at": read.get("finished_at")})
        return {"data": {"insert_user_book_read": {"error": None, "id": rid}}}
    if "update_user_book_read" in query:
        rid = num(r"update_user_book_read\(id:\s*(\d+)")
        for entry in state["user_books"].values():
            for read in entry["reads"]:
                if read["id"] == rid:
                    read.update(variables.get("read") or {})
                    return {"data": {"update_user_book_read": {"error": None, "id": rid}}}
        return {"data": {"update_user_book_read": {"error": "not found", "id": None}}}
    if "update_user_book(" in query:
        ubid = num(r"update_user_book\(id:\s*(\d+)")
        entry = state["user_books"].get(ubid)
        if entry is None:
            return {"data": {"update_user_book": None}}
        status_id = num(r"status_id:\s*(\d+)")
        if status_id is not None:
            entry["status_id"] = status_id
        if "rating" in variables:
            entry["rating"] = variables["rating"]
        return {"data": {"update_user_book": {"id": ubid}}}
    if "user_books_by_pk" in query:
        entry = state["user_books"].get(num(r"user_books_by_pk\(id:\s*(\d+)"))
        if entry is None:
            return {"data": {"user_books_by_pk": None}}
        newest = sorted(entry["reads"], key=lambda r: r["id"], reverse=True)[:1]
        return {"data": {"user_books_by_pk": {"user_book_reads": [
            {"id": r["id"], "finished_at": r.get("finished_at")} for r in newest]}}}
    if "user_books(" in query:
        rows = []
        for ubid, entry in state["user_books"].items():
            rows.append({
                "id": ubid, "book_id": entry["book_id"], "status_id": entry["status_id"],
                "rating": entry.get("rating"), "edition_id": None,
                "user_book_reads": [_hardcover_read(r) for r in sorted(entry["reads"], key=lambda r: r["id"])],
                "book": {
                    "id": entry["book_id"], "title": entry["title"], "subtitle": None,
                    "description": None, "cached_image": None, "release_year": None,
                    "contributions": [], "book_series": [],
                    "editions": [{"id": entry["book_id"] + 1, "isbn_13": None, "isbn_10": None,
                                  "pages": None, "publisher": None, "image": None}],
                },
            })
        return {"data": {"user_books": rows}}
    if re.search(r"\bme\s*\{", query):
        return {"data": {"me": [{"id": state["me_id"], "username": "e2e-reader"}]}}
    return {"errors": [{"message": "unrecognised operation"}]}


def reset_hardcover(stub) -> None:
    """Empty the Hardcover stub's state and its request log (the stub is session-scoped)."""
    fresh = _hardcover_state()
    stub["hardcover"].clear()
    stub["hardcover"].update(fresh)
    stub["requests"][:] = [r for r in stub["requests"] if r[0] != "/hardcover/graphql"]


_COVER_RELEASE = "c0de0000-0000-4000-8000-000000000220"
_COVER_PATH = f"/release/{_COVER_RELEASE}"
_COVER_BACK = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;" + b"\x00" * 1100


#: GitHub's answer to the update check: a version above any real one.
_SHELF_RELEASES = json.dumps([
    {"tag_name": tag, "draft": False, "prerelease": tag == "v999.1.0", "body": body} for tag, body in (
        ("v999.1.0", "- A prerelease."),
        ("v999.0.0", "### Added\n\n- A **test** release. See [the notes](https://example.test/a_(b)).\n- A second item.\n"),
        ("v998.1.0", "### Fixed\n\n- A fault <b>before</b> it.\n"),
        ("v998.0.0", None))
]).encode()


class _UpcStubHandler(http.server.BaseHTTPRequestHandler):
    """Answers the known providers and the update check on their own paths; any other path (e.g. `/issn/...`) is a 404.

    It is also the HTTP proxy of every E2E server. A request for another host is
    refused with a 403 and its host logged in `server.refused`, never in
    `server.requests`.
    """

    def parse_request(self):
        """Refuse a proxied request, whatever its method, before any `do_*` runs."""
        if not super().parse_request():
            return False
        if self.command != "CONNECT" and self.path.startswith("/"):
            return True
        target = f"//{self.path}" if self.command == "CONNECT" else self.path
        self.server.refused.append(urlsplit(target).hostname or self.path)
        # Read the body first: closing on unread data resets the connection.
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(403)
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def do_GET(self):  # noqa: N802 — BaseHTTPRequestHandler's own spelling
        parts = urlsplit(self.path)
        params = parse_qs(parts.query)
        upc = params.get("upc", [""])[0]
        if not upc:  # MusicBrainz sends the barcode inside `query` as barcode:"<digits>"
            found = re.search(r'barcode:"?(\d+)', params.get("query", [""])[0])
            upc = found.group(1) if found else ""
        self.server.requests.append((parts.path, upc))

        mb_release = re.fullmatch(r"/musicbrainz/release/c0de0000-0000-4000-8000-(\w+)", parts.path)
        if parts.path == "/audnexus/books/B08G9PRS1K":
            status, headers, body = 200, {}, _AUDNEXUS_FIXTURE.read_bytes()
        elif parts.path == "/coverart" + _COVER_PATH:
            root = "https://coverartarchive.org" + _COVER_PATH
            images = [{"image": root + "/1.jpg", "front": True},
                      {"image": root + "/2.jpg", "back": True, "thumbnails": {"1200": root + "/2-1200.jpg"}}]
            status, headers, body = 200, {}, json.dumps({"images": images}).encode()
        elif parts.path in {"/coverart" + _COVER_PATH + suffix for suffix in ("/1.jpg", "/2.jpg", "/2-1200.jpg")}:
            status, headers, body = 200, {}, _COVER_BACK
        elif parts.path == "/musicbrainz/release/":
            fixture = _MUSICBRAINZ_SEARCH.get(upc)
            status, headers, body = 200, {}, fixture.read_bytes() if fixture else _MUSICBRAINZ_MISS
        elif mb_release and mb_release.group(1) in _MUSICBRAINZ_RELEASE:
            status, headers, body = 200, {}, _MUSICBRAINZ_RELEASE[mb_release.group(1)].read_bytes()
        elif parts.path == "/tmdb/search/movie":
            fixture = _TMDB_SEARCH.get(params.get("query", [""])[0])
            status, headers, body = 200, {}, fixture.read_bytes() if fixture else _TMDB_MISS
        elif parts.path == "/tmdb/search/tv":
            fixture = _TMDB_SEARCH_TV.get(params.get("query", [""])[0])
            status, headers, body = 200, {}, fixture.read_bytes() if fixture else _TMDB_MISS
        elif re.fullmatch(r"/tmdb/tv/(\d+)", parts.path) and parts.path.rsplit("/", 1)[1] in _TMDB_TV:
            status, headers, body = 200, {}, _TMDB_TV[parts.path.rsplit("/", 1)[1]].read_bytes()
        elif (tv_season := re.fullmatch(r"/tmdb/tv/(\d+)/season/(\d+)", parts.path)) and tv_season.groups() in _TMDB_TV_SEASON:
            status, headers, body = 200, {}, _TMDB_TV_SEASON[tv_season.groups()].read_bytes()
        elif re.fullmatch(r"/tmdb/movie/(\d+)", parts.path) and parts.path.rsplit("/", 1)[1] in _TMDB_MOVIE:
            status, headers, body = 200, {}, _TMDB_MOVIE[parts.path.rsplit("/", 1)[1]].read_bytes()
        elif parts.path == "/shelf-releases":
            status, headers, body = 200, {}, _SHELF_RELEASES
        elif parts.path != "/lookup":
            status, headers, body = 404, {}, b'{"code":"NOT_FOUND"}'
        else:
            status, headers, body = _UPC_STUB_TABLE.get(upc, _UPC_STUB_UNKNOWN)

        self.send_response(status)
        self.send_header("Content-Type", "image/gif" if body is _COVER_BACK else "application/json")
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802 — BaseHTTPRequestHandler's own spelling
        """Hardcover's GraphQL endpoint, answered from `server.hardcover` (T8).

        Only `/hardcover/graphql`; any other path is a 404. The operation is
        recognised by name in the query text, most specific first. Each call
        is logged as `("/hardcover/graphql", body)` for a test to filter by path.
        """
        parts = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if parts.path != "/hardcover/graphql":
            status, payload = 404, {"code": "NOT_FOUND"}
        else:
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                body = {}
            self.server.requests.append(("/hardcover/graphql", body))
            status, payload = 200, _hardcover_answer(
                self.server.hardcover, str(body.get("query") or ""), body.get("variables") or {})
        out = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        """Drop the stdlib's per-request stderr chatter."""


@contextlib.contextmanager
def run_upc_stub():
    """A local stand-in for api.upcitemdb.com, served to every E2E server.

    Answers GET /lookup?upc=... from `_UPC_STUB_TABLE`. The request still
    leaves the app through `outbound.fetch` and `classify_response` still reads
    a real status code, so `items_common.py` is still the thing deciding —
    which is the property the scan tests pin (G31). Anything but /lookup is a
    404, so a wrong URL fails loudly instead of looking like a miss.

    Yields {"url", "requests", "refused", "checked", "hardcover"}; `hardcover` is the state of the
    `/hardcover/graphql` stub (see `_hardcover_answer`; `reset_hardcover` clears it).
    `requests` is a list of (path, upc) a test can
    assert against to prove the lookup actually went out. A MusicBrainz
    request's `upc` is the barcode read out of its `query` parameter.
    `refused` lists the outside hosts a server asked for, and `checked` counts
    how many of them `check_outside_calls` has read.
    """
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _UpcStubHandler)
    server.requests = []
    server.refused = []
    server.hardcover = _hardcover_state()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {
            "url": f"http://127.0.0.1:{server.server_address[1]}",
            "requests": server.requests,
            "refused": server.refused,
            "checked": 0,
            "hardcover": server.hardcover,
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def check_outside_calls(stub, declared=()) -> None:
    """Fail unless the outside hosts asked since the last check are exactly `declared`.

    Reads on from `stub["checked"]`, so a call made while a session or module
    server was starting is charged to the first test after it.
    """
    end = len(stub["refused"])
    seen = set(stub["refused"][stub["checked"]:end])
    stub["checked"] = end
    declared = set(declared)
    problems = []
    if seen - declared:
        problems.append(f"a test server asked for outside hosts: {', '.join(sorted(seen - declared))}")
    if declared - seen:
        problems.append(f"declared with `refuses` but never asked: {', '.join(sorted(declared - seen))}")
    if problems:
        raise AssertionError(
            "; ".join(problems) + ". Every outside call is refused. A call that a server finished "
            "late can belong to the previous test in this worker. See docs/development.md."
        )


@pytest.fixture(scope="session")
def upc_stub():
    """The one stub (`run_upc_stub`) the whole session shares."""
    with run_upc_stub() as stub:
        yield stub
    check_outside_calls(stub)


# Depends on `upc_stub` only: autouse sets it up before every other function
# fixture here, so it checks after their pages and servers have closed.
@pytest.fixture(autouse=True)
def _no_outside_calls(request, upc_stub):
    """Fail the test when a server asked an outside host it did not declare.

    `@pytest.mark.refuses("host", ...)` declares the hosts a test means to ask.
    """
    declared = {host for mark in request.node.iter_markers("refuses") for host in mark.args}
    yield
    check_outside_calls(upc_stub, declared)


# ---------------------------------------------------------------------------
# Session-scoped fixtures
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def _boot_server(
    env_extra: "dict[str, str] | None" = None, *, clear_env=(), upc_stub_url: str,
    target: str = "app.main:app", mount: str = "",
):
    """Start a uvicorn process against a fresh temp DB; yield its coordinates.

    The body `live_server` used to inline, so there is one implementation
    rather than two. Environment construction order is load-bearing: copy
    `os.environ`, drop every name in `clear_env`, apply the fixed E2E values
    (`DATA_DIR`, `SHELF_DISABLE_RATE_LIMIT`, `SHELF_DISABLE_COVER_ENRICH`,
    `SHELF_UPC_LOOKUP_URL` and the other provider addresses, the proxy
    variables), then apply `env_extra` last — so a caller can
    always opt back in to something `clear_env` removed.

    `upc_stub_url` is keyword-only and **required** on purpose. Both callers
    supply it from the `upc_stub` fixture, so every E2E server gets the stub
    without any test opting in; a third caller that forgets it fails here
    rather than silently running against the live trial API (#123).

    `target` and `mount` serve the app behind a prefix-stripping wrapper
    (`tests/e2e/prefix_app.py`, #165): the readiness poll and the yielded
    `url` carry the mount, and `origin` is the bare scheme-host-port.
    """
    tmpdir = tempfile.mkdtemp(prefix="shelf_e2e_")
    data_dir = Path(tmpdir) / "data"
    data_dir.mkdir()
    (data_dir / "covers").mkdir()

    # An exported SHELF_BASE_PATH would turn every E2E server into a
    # prefixed one (#165, G50); `env_extra` can still set it.
    # The proxy trust list and proxy sign-in switches are cleared too: a host
    # value is not an unconfigured baseline (G50). `env_extra` opts back in.
    _always_clear = {
        "SHELF_BASE_PATH",
        "SHELF_TRUST_PROXY",
        "SHELF_TRUSTED_PROXY_AUTH",
        "SHELF_PROXY_AUTH_HEADER",
        "SHELF_PROXY_AUTH_ADMINS",
        # A host TMDb key must not reach an E2E server (R4); `env_extra` is
        # applied last, so a test that wants one still sets it.
        "TMDB_API_KEY",
        # Likewise the ISBNdb key: it decides whether Price alerts reads as
        # configured.
        "ISBNDB_API_KEY",
        # And the Hardcover token: a lookup with one would add a Hardcover call
        # to the stub's log.
        "HARDCOVER_TOKEN",
        # An inherited uvicorn setting can hide the ready line or put a
        # supervisor in front of the process we poll.
        "UVICORN_LOG_CONFIG",
        "UVICORN_RELOAD",
        "UVICORN_LOG_LEVEL",
        "WEB_CONCURRENCY",
    }
    env = {k: v for k, v in os.environ.items() if k not in set(clear_env) | _always_clear}
    env.update({
        "DATA_DIR": str(data_dir),
        "SHELF_DISABLE_RATE_LIMIT": "1",
        # Disables the cover-enrichment queue worker and its startup requeue
        # too, so E2E makes no outbound cover fetches. enqueue() still works —
        # jobs simply sit, which is what the cover-poll tests rely on.
        "SHELF_DISABLE_COVER_ENRICH": "1",
        # The server outlives the price-alert loop's first five-minute sleep; a
        # test that saved an ISBNdb key beside a wishlisted ISBN would call it live.
        "SHELF_DISABLE_PRICE_ALERTS": "1",
        # Likewise the release-radar loop: a test that saved a Hardcover token
        # beside a watched series would otherwise call Hardcover live.
        "SHELF_DISABLE_RELEASE_RADAR": "1",
        # The UPC Item DB stub, in the *fixed* block rather than in `env_extra`:
        # every E2E server gets it with no test opting in, and `clear_env`
        # cannot remove it. `env_extra` is applied after, so a test that wants
        # a different stub can still override it (#123).
        "SHELF_UPC_LOOKUP_URL": f"{upc_stub_url}/lookup",
        # The same stub answers 404 for any non-/lookup path, which the ISSN
        # client classifies no_match, so E2E never reaches portal.issn.org.
        "SHELF_ISSN_PORTAL_URL": f"{upc_stub_url}/issn/{{issn}}",
        # MusicBrainz and Cover Art Archive: the stub's catch-all answers 404,
        # which the client reads as no_match / found([]), so E2E stays offline.
        "SHELF_MUSICBRAINZ_URL": f"{upc_stub_url}/musicbrainz",
        "SHELF_COVERART_URL": f"{upc_stub_url}/coverart",
        # TMDb: the stub answers 404 off its known paths; no E2E server has a key.
        "SHELF_TMDB_URL": f"{upc_stub_url}/tmdb",
        # The update check, off until a test turns it on.
        "SHELF_UPDATE_CHECK_URL": f"{upc_stub_url}/shelf-releases?per_page=100",
        # A genuine Portal404 now asks Crossref. Keep that fallback local too;
        # this fixed block applies to every server, including prefix walks.
        "SHELF_CROSSREF_JOURNAL_URL": f"{upc_stub_url}/crossref/{{issn}}",
        "SHELF_AUDNEXUS_URL": f"{upc_stub_url}/audnexus",
        # Hardcover's GraphQL endpoint: a saved token's pushes and syncs land on the stub.
        "SHELF_HARDCOVER_URL": f"{upc_stub_url}/hardcover/graphql",
        # Every other host goes through the stub as a proxy, which refuses it.
        # httpx reads both spellings, so both are set over a host's own values.
        **{name: upc_stub_url for name in (
            "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")},
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
    })
    env.update(env_extra or {})

    proc = None
    try:
        # A taken port makes the child exit with "address already in use";
        # try again on a new one, at most _BOOT_ATTEMPTS times.
        for attempt in range(1, _BOOT_ATTEMPTS + 1):
            port = _free_port()
            proc = subprocess.Popen(
                [
                    sys.executable, "-m", "uvicorn",
                    target,
                    "--host", "127.0.0.1",
                    "--port", str(port),
                    "--log-level", "info",
                    "--workers", "1",
                    # Production parity: entrypoint.sh starts uvicorn this way, and the
                    # app does the forwarded-header walk itself (D10).
                    "--no-proxy-headers",
                    # route.fetch() runs in Playwright's own client. It can reuse a
                    # connection just as uvicorn closes it at its default 5 s: the
                    # likely cause of one "socket hang up" on GitHub.
                    "--timeout-keep-alive", "120",
                ],
                cwd=str(APP_DIR),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            output = _OutputCapture(proc.stdout)
            origin = f"http://127.0.0.1:{port}"
            base_url = origin + mount
            try:
                _wait_for_server(f"{base_url}/health", output=output, proc=proc)
                break
            except _PortClash:
                if attempt == _BOOT_ATTEMPTS:
                    raise
                _stop_process(proc)
        yield {"url": base_url, "origin": origin, "data_dir": data_dir, "port": port, "output": output}
    finally:
        if proc is not None:
            _stop_process(proc)
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)


@pytest.fixture(scope="session")
def live_server(upc_stub):
    """Start a uvicorn process with a temp DB; yield the base URL.

    Clears only `SHELF_I18N` and otherwise keeps the whole parent environment,
    then applies the fixed E2E values.
    """
    # The translated UI is on by default. SHELF_I18N is cleared so a developer
    # shell cannot turn it off, and Playwright sends en-US, so every test except
    # test_language.py and the locale-context tests stays English.
    with _boot_server(None, clear_env=("SHELF_I18N",), upc_stub_url=upc_stub["url"]) as server:
        yield server


@pytest.fixture
def server_factory(upc_stub):
    """Boot throwaway servers with caller-supplied env, torn down per test.

    Function-scoped, unlike `live_server`, so a test can drive several
    configurations without imposing any of them on the other 126 E2E tests.
    Call it more than once in a test if you need more than one server.

    Every factory server starts with **no integration overrides**. Copying
    `os.environ` is not an unconfigured baseline: `SECRET_ENV_VARS` values beat
    the DB row, so on a host that exports ABS_URL/ABS_TOKEN a nominally plain
    server renders Audiobookshelf as configured and a configuration-matrix test
    fails for the host's state. A caller opts back in through `env_extra`.
    `_boot_server` runs uvicorn with `--no-proxy-headers` and strips
    `SHELF_TRUST_PROXY`, `SHELF_TRUSTED_PROXY_AUTH`, `SHELF_PROXY_AUTH_HEADER`
    and `SHELF_PROXY_AUTH_ADMINS` from every baseline, so a host's proxy trust
    or proxy sign-in setting never leaks in. `FORWARDED_ALLOW_IPS` is still
    cleared, though uvicorn no longer reads it. So is
    `SHELF_I18N`: a developer shell that turns the translated UI off must not
    reach a factory server.

    Iterate `.values()` — SECRET_ENV_VARS is settings-key -> ENV_NAME, and
    `for name in SECRET_ENV_VARS` would yield 'abs_url' and clear nothing, a
    silent no-op. `tests/conftest.py` carries the same trap for the unit suite.

    The import is function-local on purpose: this module drives the app as a
    subprocess and imports nothing from `app` at module level (G14's neighbours
    live here too).
    """
    from app.config import SECRET_ENV_VARS

    with contextlib.ExitStack() as stack:
        def factory(env_extra: "dict[str, str] | None" = None) -> dict:
            return stack.enter_context(
                _boot_server(
                    env_extra,
                    clear_env=(*SECRET_ENV_VARS.values(), "FORWARDED_ALLOW_IPS", "SHELF_I18N"),
                    upc_stub_url=upc_stub["url"],
                )
            )
        yield factory


def wait_for_video_ready(page, selector: str, timeout_ms: int = 15_000) -> None:
    """Block until `selector`'s video element reports `readyState >= 2`.

    Polled from Python rather than via `page.wait_for_function`: Playwright
    runs that predicate through `eval()` inside the page, and the app's CSP
    ("script-src \'self\'", no \'unsafe-eval\') refuses it on /store. A bare
    `page.evaluate` expression goes through Runtime.evaluate instead and is
    unaffected.
    """
    expr = (
        f"document.querySelector({selector!r}) && "
        f"document.querySelector({selector!r}).readyState >= 2"
    )
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if page.evaluate(expr):
            return
        page.wait_for_timeout(100)
    raise AssertionError(
        f"{selector} never reached readyState >= 2 within {timeout_ms}ms "
        "- the camera stream did not start"
    )


def template_env():
    """A standalone Jinja environment carrying the app's globals and filters.

    Several tests here render one fragment in isolation rather than driving a
    request, and a bare `Environment(loader=FileSystemLoader("app/templates"))`
    has none of what `app/main.py` registers on `templates.env`. A template
    that reads a global then raises `UndefinedError` in these tests only —
    invisible to the unit suite, which goes through the app.

    The globals are **copied from the app's own environment**, not re-listed,
    so a global added there cannot drift out of step with this one. Import is
    inside the function per G14: `app.main` at module level runs at collection,
    before the data-dir fixtures redirect anything.
    """
    from jinja2 import Environment, FileSystemLoader

    from app.main import templates

    env = Environment(loader=FileSystemLoader("app/templates"), autoescape=True)
    env.globals.update(templates.env.globals)
    env.filters.update(templates.env.filters)
    return env


@pytest.fixture(scope="session")
def playwright_instance():
    with sync_playwright() as pw:
        yield pw


# A message is on the page twice for a moment: where it is shown, and in the hidden
# region a screen reader reads (static/js/announce.js). `get_by_text(message)` would
# find one or both, by chance, so nothing is spoken here. test_announce.py turns it on.
_NOT_SPOKEN = "Object.defineProperty(window, 'shelfAnnounce', {value: () => {}, writable: false})"


def dark_by_default(browser):
    """`browser`, whose new contexts report a dark device unless a test asks for light.

    Playwright reports a light one, and Shelf follows the device, while the tests
    that read a colour read the dark theme's. Every launched browser goes through
    here; a test of the light theme passes `color_scheme="light"`.
    """
    plain = browser.new_context

    def new_context(**kwargs):
        kwargs.setdefault("color_scheme", "dark")
        ctx = plain(**kwargs)
        if not getattr(browser, "speaks", False):
            ctx.add_init_script(_NOT_SPOKEN)
        return ctx

    browser.new_context = new_context
    return browser


# The engine the suite runs in: E2E_BROWSER=firefox, or Chromium when it is not set.
# Firefox runs the tests marked `firefox` (`make test-e2e-firefox`). Both engines get
# a camera that needs no permission and shows a made-up picture, so the camera-path
# tests can start a stream. Inert for every test that never calls getUserMedia.
# Headless Firefox also reports no mouse, and Shelf asks which pointer a device has:
# 6 is a fine pointer that can hover, as on a desktop and in headless Chromium. It
# loads no tab icon, as headless Chromium: Playwright leaves that request out of its
# idle count only when the address ends in /favicon.ico, and with any other name a
# wait for `networkidle` sometimes never ended.
_ENGINES = {
    "chromium": {
        "args": [
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream",
        ],
    },
    "firefox": {
        "firefox_user_prefs": {
            "media.navigator.permission.disabled": True,
            "media.navigator.streams.fake": True,
            "browser.chrome.site_icons": False,
            "ui.primaryPointerCapabilities": 6,
            "ui.allPointerCapabilities": 6,
        },
    },
}


def engine_name(env=os.environ) -> str:
    """The engine E2E_BROWSER names. A misspelt name stops the run: it must not pass in Chromium."""
    name = env.get("E2E_BROWSER") or "chromium"
    if name not in _ENGINES:
        raise pytest.UsageError(f"E2E_BROWSER must be one of {', '.join(_ENGINES)}, not {name!r}")
    return name


@pytest.fixture(scope="session")
def browser(playwright_instance):
    """One headless browser, shared across the session. Its device is dark."""
    name = engine_name()
    b = getattr(playwright_instance, name).launch(headless=True, **_ENGINES[name])
    yield dark_by_default(b)
    b.close()


# ---------------------------------------------------------------------------
# Uncaught-page-error guard (issue #34)
# ---------------------------------------------------------------------------
#
# Alpine's CSP build re-throws a failing template expression asynchronously
# (setTimeout), so a broken guard surfaces as an uncaught page error and
# nothing else: no assertion in any test sees it, and the suite stays green
# over a permanently noisy browser. Measured before the fix: 33 such errors
# across 16 tests, every one of them from a single template expression.
#
# Every Page in this suite is guarded. Call attach_page_guard() immediately
# after each ctx.new_page() (before any navigation), and assert_page_clean()
# before the owning context closes. `grep -rn 'new_page(' tests/e2e/` must
# show no unguarded hit. assert_page_clean() settles for the re-throw itself,
# so a call site needs no wait of its own even when the page has just
# navigated.
#
# Alpine also console.warns the failing expression *by name* just before it
# re-throws, so those warnings are collected too and printed with the failure —
# a bare pageerror reports only "Cannot read property of null or undefined"
# and a minified stack, which names nothing.
#
# No opt-out ships for tests. If a future test must expect an uncaught error,
# design an explicit scoped suppression contract before adding that test.
#
# The guard itself discards one record, in one case only: a `goto` whose own
# same-origin `/static/` file failed with an environment marker
# (`_ENV_FAULT_MARKERS` — Chromium's `net::ERR_NETWORK_CHANGED` when a host
# interface changes mid-run). `_guarded_goto` truncates every recorder back to
# where that `goto` began and navigates once more. That is not a suppression:
# the broken load is redone, its replacement is recorded in full, a second
# hit is kept, and the retry is printed in the run's terminal summary
# (`E2E environment retries`). Nothing else is ever retried — no other
# method, no request after load, no test.

_PAGE_ERRORS_ATTR = "_shelf_page_errors"
_ALPINE_WARNINGS_ATTR = "_shelf_alpine_warnings"
# What a rejected promise held when that was no Error. The browser then names only
# its class in the pageerror ("Object"). Printed below the errors, and never counted.
_REJECTIONS_ATTR = "_shelf_rejections"
_REJECTION_MARK = "[shelf e2e] unhandled rejection: "
_REJECTION_SCRIPT = """(() => {
    const debug = console.debug.bind(console);
    window.addEventListener('unhandledrejection', (event) => {
        let kind = '', text = '';
        try {
            const why = event.reason;
            if (why instanceof Error) return;
            kind = Object.prototype.toString.call(why);
            text = why !== null && typeof why === 'object' ? JSON.stringify(why) : String(why);
        } catch (e) { text += ' (not readable as JSON)'; }
        try { debug(%s + kind + ' ' + String(text).slice(0, 500)); } catch (e) {}
    });
})();""" % json.dumps(_REJECTION_MARK)
# T4 (alpine-component-load-failure): two more recorders, read only on the
# path where assert_page_clean() is about to raise — see _diagnostics_block
# below. Kept as separate lists (rather than folded into the two above) so a
# test can clear exactly the noise it caused (e.g. a login redirect) without
# touching the pageerror/warning lists that are the actual subject under test.
_REQUEST_FAILURES_ATTR = "_shelf_request_failures"
_RESPONSE_ERRORS_ATTR = "_shelf_response_errors"
# #266 (G168): console errors and 5xx responses, recorded from page creation so
# a test that wants "no console error, no 5xx" does not attach its own late
# collectors. Read only by assert_page_quiet(); assert_page_clean() ignores them.
_CONSOLE_ERRORS_ATTR = "_shelf_console_errors"
_SERVER_ERRORS_ATTR = "_shelf_server_errors"
# Mutating requests (anything but GET/HEAD/OPTIONS) as (url, display line),
# the display naming the status, the failure, or "no response". Printed in a
# failed test's page record, and a retry veto: a `goto` during which this list
# grew is never redone (`_guarded_goto`), so no write is ever sent twice.
_API_WRITES_ATTR = "_shelf_api_writes"
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# Every recorder list the guard stashes on a page. `_guarded_goto` snapshots
# and truncates exactly these, so a new recorder joins the retry by being
# named here.
_RECORDER_ATTRS = (
    _PAGE_ERRORS_ATTR,
    _ALPINE_WARNINGS_ATTR,
    _REJECTIONS_ATTR,
    _REQUEST_FAILURES_ATTR,
    _RESPONSE_ERRORS_ATTR,
    _CONSOLE_ERRORS_ATTR,
    _SERVER_ERRORS_ATTR,
    _API_WRITES_ATTR,
)

# Failure text that names the host, not the app. Read at call time by
# `_env_faults` (a module-global lookup), so a self-test can widen it with
# monkeypatch — `route.abort()` cannot produce ERR_NETWORK_CHANGED itself.
_ENV_FAULT_MARKERS = ("net::ERR_NETWORK_CHANGED",)
# Per page: one record per retry `_guarded_goto` made —
# {"target", "marker", "failed_url", "hit_again"}.
_ENV_RETRIES_ATTR = "_shelf_env_retries"

# Pages guarded since the current test's setup began (R7): reset by
# `pytest_runtest_setup`, appended by `attach_page_guard`. A page a session
# fixture builds belongs to the test whose setup built it.
_TEST_PAGES: list = []


def _env_faults(pg) -> list[tuple[str, str, str]]:
    """Recorded request failures whose failure text carries an environment
    marker, as `(url, marker, display line)`."""
    found = []
    for url, display in getattr(pg, _REQUEST_FAILURES_ATTR, []):
        for marker in _ENV_FAULT_MARKERS:
            # The failure text ends the display line, and the URL before it
            # may carry any text — match the end only (codex-B2).
            if display.endswith(marker):
                found.append((url, marker, display))
                break
    return found


def _is_same_origin_static(url, origin) -> bool:
    """`url` is served by `origin` (scheme + netloc) from a `/static/` path.

    `in`, not `startswith`: under SHELF_BASE_PATH the files sit at
    `<base>/static/` (test_base_path.py). No fixture's base path itself
    contains `/static/`."""
    try:
        parts = urlsplit(url)
        return (f"{parts.scheme}://{parts.netloc}" == origin
                and "/static/" in parts.path)
    except Exception:
        return False


def _env_retry_line(nodeid: str, record: dict) -> str:
    """The terminal-summary line for one retry `_guarded_goto` made."""
    line = (f"{nodeid}: goto {record['target']} retried after "
            f"{record['marker']} on {record['failed_url']}")
    if record.get("hit_again"):
        line += " — the retry hit it again"
    return line


def _static_env_fault_since(pg, start: int, origin: str):
    """First `(url, marker)` past index `start` of the request-failure record
    that is an environment fault on a same-origin `/static/` file, else None."""
    failures = getattr(pg, _REQUEST_FAILURES_ATTR, [])
    for url, display in failures[start:]:
        if not _is_same_origin_static(url, origin):
            continue
        for marker in _ENV_FAULT_MARKERS:
            if display.endswith(marker):
                return url, marker
    return None


def _install_guarded_goto(pg):
    """Replace `pg.goto` with one that re-navigates once when that navigation
    lost a same-origin `/static/` file to an environment marker.

    Only `goto` is wrapped. What `goto` itself raises propagates unchanged
    (the document request is never retried), and a second hit is kept on the
    record — never a third call. A navigation that sent a write (the
    `_API_WRITES_ATTR` list grew) is never redone: it keeps every record and
    fails with its `ENVIRONMENT FAULT` label instead."""
    real_goto = pg.goto

    def _guarded_goto(*args, **kwargs):
        lists = [getattr(pg, a) for a in _RECORDER_ATTRS]
        marks = [len(lst) for lst in lists]
        failures_mark = len(getattr(pg, _REQUEST_FAILURES_ATTR))
        try:
            target = args[0] if args else kwargs.get("url")
            parts = urlsplit(urljoin(pg.url, target))
            origin = f"{parts.scheme}://{parts.netloc}"
        except Exception:
            target, origin = None, None
        resp = real_goto(*args, **kwargs)
        try:
            if origin is None:
                return resp
            hit = _static_env_fault_since(pg, failures_mark, origin)
            if hit is None:
                return resp
            # Sync Playwright dispatches page events only while a call is in
            # flight: drain the broken load's queued pageerrors (Alpine
            # re-throws through setTimeout) before truncating, or they land
            # after the truncation and the redone page still reads red.
            pg.wait_for_timeout(250)
            # Checked after the drain, so a write sent during it also counts:
            # a load that wrote is never redone, whatever the write's answer.
            writes = getattr(pg, _API_WRITES_ATTR)
            if len(writes) > marks[_RECORDER_ATTRS.index(_API_WRITES_ATTR)]:
                return resp
            # In place: the listeners close over these list objects.
            for lst, n in zip(lists, marks):
                del lst[n:]
            record = {"target": target, "marker": hit[1],
                      "failed_url": hit[0], "hit_again": False}
            getattr(pg, _ENV_RETRIES_ATTR).append(record)
        except Exception:
            return resp
        resp = real_goto(*args, **kwargs)
        try:
            if _static_env_fault_since(pg, failures_mark, origin) is not None:
                record["hit_again"] = True
        except Exception:
            pass
        return resp

    pg.goto = _guarded_goto


def attach_page_guard(pg):
    """Start recording uncaught errors on `pg`; returns `pg`.

    Written to wrap the constructor at the call site:
    `pg = attach_page_guard(ctx.new_page())`.

    The guard records from page creation. `assert_page_clean` asserts uncaught
    page errors only; `assert_page_quiet` is the opt-in assertion for console
    errors and 5xx responses (G168).
    """
    errors: list[str] = []
    warnings: list[str] = []
    rejections: list[str] = []
    request_failures: list[str] = []
    response_errors: list[str] = []
    console_errors: list[str] = []
    server_errors: list[tuple[str, int]] = []
    api_writes: list[list[str]] = []
    # Playwright request -> its api_writes entry, for writes not yet answered.
    # Keyed by the request object itself (Playwright hands every event the
    # same instance), so two same-URL writes answered out of order each get
    # their own outcome (codex-M1).
    pending_writes: dict = {}

    def _settle_write(request, outcome):
        try:
            entry = pending_writes.pop(request, None)
            if entry is not None:
                entry[1] = f"{request.method} {request.url} {outcome}"
        except Exception:
            pass

    def _on_request(request):
        try:
            if request.method in _READ_METHODS:
                return
            entry = [request.url, f"{request.method} {request.url} — no response"]
            api_writes.append(entry)
            pending_writes[request] = entry
        except Exception:
            pass

    def _on_console(msg):
        text = msg.text
        if text.startswith(_REJECTION_MARK):
            rejections.append(text[len(_REJECTION_MARK):])
            return
        if "Alpine Expression Error" in text:
            warnings.append(text)
        try:
            if msg.type == "error":
                console_errors.append(text)
        except Exception:
            pass

    # Each entry is (url, display line). The url is kept separately because
    # _diagnostics_block() TRIGGERS on `.js` only, and re-parsing a URL back
    # out of a formatted line is exactly the fragility that would let the
    # trigger widen again by accident.
    def _on_request_failed(request):
        # Never raise: a listener exception inside Playwright's event loop
        # would be worse than the missing diagnostic.
        try:
            request_failures.append(
                (request.url,
                 f"{request.method} {request.url} — {request.failure}")
            )
        except Exception:
            pass
        _settle_write(request, f"— {request.failure}")

    def _on_response(response):
        try:
            _settle_write(response.request, f"→ {response.status}")
        except Exception:
            pass
        try:
            status = response.status
            if status >= 500:
                server_errors.append((response.url, status))
            if (200 <= status < 300) or status == 304:
                return
            response_errors.append((response.url, f"{status} {response.url}"))
        except Exception:
            pass

    try:
        pg.add_init_script(_REJECTION_SCRIPT)
    except Exception:
        pass  # the errors are still recorded, only without this detail
    pg.on("pageerror", lambda err: errors.append(str(err)))
    pg.on("console", _on_console)
    pg.on("requestfailed", _on_request_failed)
    pg.on("response", _on_response)
    pg.on("request", _on_request)
    setattr(pg, _PAGE_ERRORS_ATTR, errors)
    setattr(pg, _ALPINE_WARNINGS_ATTR, warnings)
    setattr(pg, _REJECTIONS_ATTR, rejections)
    setattr(pg, _REQUEST_FAILURES_ATTR, request_failures)
    setattr(pg, _RESPONSE_ERRORS_ATTR, response_errors)
    setattr(pg, _CONSOLE_ERRORS_ATTR, console_errors)
    setattr(pg, _SERVER_ERRORS_ATTR, server_errors)
    setattr(pg, _API_WRITES_ATTR, api_writes)
    setattr(pg, _ENV_RETRIES_ATTR, [])
    _install_guarded_goto(pg)
    _TEST_PAGES.append(pg)
    return pg


# Read once, only from _diagnostics_block(), only on the path about to raise.
# Builds the component-registration verdict from T1's two read-only globals
# (static/js/component-load-guard.js) rather than restating the declaration
# here. An earlier revision of this plan probed all 29 declared names on
# `window`; 25 of them are anonymous Alpine.data factories that are never
# globals on *any* page, so that made this block's "something to say" test
# true on every healthy page. The fix is the `present` filter below: a
# declared name counts only when its owning script tag is actually in
# document.scripts, and `typeof window[name]` is read only for the four
# page-scoped names (browsePage, scanPage, intakePage, coverDrop).
_DIAGNOSTICS_JS = """
() => {
    var scripts = [];
    try {
        var tags = document.scripts;
        for (var i = 0; i < tags.length; i++) {
            scripts.push({
                src: tags[i].src,
                defer: !!tags[i].defer,
                async: !!tags[i].async
            });
        }
    } catch (e) {}

    var jsResources = [];
    try {
        var entries = performance.getEntriesByType('resource');
        for (var j = 0; j < entries.length; j++) {
            var r = entries[j];
            if (!r.name || r.name.indexOf('.js') === -1) continue;
            jsResources.push({
                name: r.name,
                responseStatus: (typeof r.responseStatus === 'number') ? r.responseStatus : null,
                duration: r.duration
            });
        }
    } catch (e) {}

    var components;
    try {
        if (typeof window.__shelfComponentScripts === 'undefined' ||
            typeof window.__shelfRecordedComponents === 'undefined') {
            components = { missingGlobals: true };
        } else {
            var declared = window.__shelfComponentScripts;
            var recorded = window.__shelfRecordedComponents;
            var present = {};
            for (var k = 0; k < scripts.length; k++) {
                var src = scripts[k].src || '';
                var base = src.split('/').pop().split('?')[0];
                if (base) present[base] = true;
            }
            var pageScoped = {
                browsePage: true, scanPage: true, intakePage: true, coverDrop: true
            };
            var failing = [];
            var names = Object.keys(declared);
            for (var m = 0; m < names.length; m++) {
                var name = names[m];
                var script = declared[name];
                if (!present[script]) continue;
                if (recorded.indexOf(name) !== -1) continue;
                var entry = { name: name, script: script };
                if (pageScoped[name]) {
                    try { entry.typeofWindow = typeof window[name]; }
                    catch (e) { entry.typeofWindow = 'unknown'; }
                }
                failing.push(entry);
            }
            components = { missingGlobals: false, failing: failing };
        }
    } catch (e) {
        components = { error: String(e) };
    }

    return { scripts: scripts, jsResources: jsResources, components: components };
}
"""


def _is_js_url(url) -> bool:
    """A script URL — the only kind of request or response failure this block
    exists to explain. Query strings and fragments are ignored, so a cache-
    busted `.js?v=3` still counts."""
    try:
        return urlsplit(url).path.endswith(".js")
    except Exception:
        return False


def _diagnostics_block(pg):
    """Extra context for a failing assert_page_clean(), gathered only here —
    never on the passing path. Returns "" when there is nothing beyond the
    base message to say: a failed or non-2xx/304 `.js` request, a present
    script whose component is missing from the recorded set, or an absent
    guard global. Otherwise assert_page_clean()'s message must be
    byte-identical to what it was before this block existed.

    The `.js` narrowing is the trigger, not the output. A page that took a
    404 cover and then failed for an unrelated reason must get the message it
    got before this block existed — but once a lost script HAS fired the
    block, the other requests are context worth printing.
    """
    request_failures = getattr(pg, _REQUEST_FAILURES_ATTR, [])
    response_errors = getattr(pg, _RESPONSE_ERRORS_ATTR, [])
    js_request_failures = any(_is_js_url(u) for u, _ in request_failures)
    js_response_errors = any(_is_js_url(u) for u, _ in response_errors)

    try:
        state = pg.evaluate(_DIAGNOSTICS_JS)
    except Exception as e:
        # A page that has navigated or closed must not turn an assertion
        # into an error of its own.
        return f"\n\ndiagnostics unavailable: {e}"

    components = state.get("components") or {}
    missing_globals = components.get("missingGlobals")
    comp_error = components.get("error")
    failing = components.get("failing", [])

    if not (js_request_failures or js_response_errors
            or missing_globals or comp_error or failing):
        return ""

    lines = ["", "", "Diagnostics:"]

    if request_failures:
        lines.append("Failed requests:")
        lines.extend(f"  - {f}" for _, f in request_failures)

    if response_errors:
        lines.append("Non-2xx/304 responses:")
        lines.extend(f"  - {r}" for _, r in response_errors)

    if comp_error:
        lines.append(f"component verdict unavailable: {comp_error}")
    elif missing_globals:
        lines.append(
            "component load guard globals are absent "
            "(__shelfComponentScripts / __shelfRecordedComponents) — "
            "static/js/component-load-guard.js may not have run"
        )
    elif failing:
        lines.append("Components whose script loaded but did not register:")
        for entry in failing:
            piece = f"  - {entry['name']} ({entry['script']})"
            if "typeofWindow" in entry:
                piece += (
                    f' — typeof window.{entry["name"]} is '
                    f'"{entry["typeofWindow"]}"'
                )
            lines.append(piece)

    scripts = state.get("scripts") or []
    if scripts:
        lines.append("")
        lines.append("document.scripts:")
        for s in scripts:
            attrs = [a for a, v in (("defer", s.get("defer")), ("async", s.get("async"))) if v]
            suffix = f" [{', '.join(attrs)}]" if attrs else ""
            lines.append(f"  - {s.get('src')}{suffix}")

    js_resources = state.get("jsResources") or []
    if js_resources:
        lines.append("")
        lines.append(".js resource timing:")
        for r in js_resources:
            status = r.get("responseStatus")
            status_str = status if status is not None else "unknown"
            duration = r.get("duration") or 0
            lines.append(
                f"  - {r.get('name')} status={status_str} duration={duration:.1f}ms"
            )

    return "\n".join(lines)


def _env_fault_label(pg) -> str:
    """`ENVIRONMENT FAULT: <marker> on <first url>` (+N more), or "" when the
    page's request record carries no environment marker."""
    try:
        faults = _env_faults(pg)
    except Exception:
        return ""
    if not faults:
        return ""
    url, marker, _ = faults[0]
    label = f"ENVIRONMENT FAULT: {marker} on {url}"
    if len(faults) > 1:
        label += f" (+{len(faults) - 1} more)"
    return label


_EMPTY_PAGE_RECORD = "no failed request, no non-2xx response, no console error"


def _page_record_sections(pages) -> list[tuple[str, str]]:
    """One `(title, body)` report section per page: the environment label,
    then each non-empty recorder list. Reads only the recorder lists and
    `pg.url` — never `pg.evaluate`, since teardown may have closed the page.
    Prints console errors and 5xx; asserts nothing (G168)."""
    sections = []
    for pg in pages:
        try:
            try:
                url = pg.url
            except Exception:
                url = "(page closed)"
            failures = getattr(pg, _REQUEST_FAILURES_ATTR, [])
            responses = getattr(pg, _RESPONSE_ERRORS_ATTR, [])
            server = getattr(pg, _SERVER_ERRORS_ATTR, [])
            console = getattr(pg, _CONSOLE_ERRORS_ATTR, [])
            writes = getattr(pg, _API_WRITES_ATTR, [])
            lines = []
            label = _env_fault_label(pg)
            if label:
                lines.append(label)
            if failures:
                lines.append("Failed requests:")
                lines.extend(f"  - {d}" for _, d in failures)
            if responses:
                lines.append("Non-2xx/304 responses:")
                lines.extend(f"  - {d}" for _, d in responses)
            if server:
                lines.append("5xx responses:")
                lines.extend(f"  - {status} {u}" for u, status in server)
            if console:
                lines.append("Console errors:")
                lines.extend(f"  - {c}" for c in console)
            if not (failures or responses or server or console):
                lines.append(_EMPTY_PAGE_RECORD)
            if writes:
                lines.append("API writes:")
                lines.extend(f"  - {d}" for _, d in writes)
            sections.append((f"e2e page record: {url}", "\n".join(lines)))
        except Exception:
            continue
    return sections


def assert_page_clean(pg):
    """Fail if the page left any uncaught error behind. Safe to call twice."""
    errors = getattr(pg, _PAGE_ERRORS_ATTR, None)
    if errors is None:
        raise AssertionError(
            "assert_page_clean() on an unguarded page — call "
            "attach_page_guard() immediately after ctx.new_page()."
        )
    # Alpine re-throws a failing expression through setTimeout, so a call that
    # follows a bare goto()/wait_for_url() reads an empty list and passes over
    # a page that is throwing. Settling here rather than at the call site is
    # what makes the guard hold for a test whose last act is a navigation.
    pg.wait_for_timeout(250)
    if not errors:
        return
    warnings = getattr(pg, _ALPINE_WARNINGS_ATTR, [])
    detail = "\n".join(f"  - {e}" for e in errors)
    if warnings:
        detail += "\n\nAlpine expression warnings (these name the failing expression):\n"
        detail += "\n".join(f"  - {w}" for w in warnings)
    rejections = getattr(pg, _REJECTIONS_ATTR, [])
    if rejections:
        detail += "\n\nUnhandled promise rejections that held no Error:\n"
        detail += "\n".join(f"  - {r}" for r in rejections)
    message = f"{len(errors)} uncaught page error(s) on {pg.url}:\n{detail}"
    message += _diagnostics_block(pg)
    label = _env_fault_label(pg)
    if label:
        message = label + "\n" + message
    raise AssertionError(message)


def assert_page_quiet(pg):
    """Fail if the page logged a console error or answered a 5xx since creation (G168).

    Opt-in and stricter than `assert_page_clean`, which it does not replace.
    An *expected* 4xx is a console error too ("Failed to load resource"), so
    check an expected miss with `context.request.get(url)`, not `page.goto`.
    """
    console_errors = getattr(pg, _CONSOLE_ERRORS_ATTR, None)
    server_errors = getattr(pg, _SERVER_ERRORS_ATTR, None)
    if console_errors is None or server_errors is None:
        raise AssertionError(
            "assert_page_quiet() on an unguarded page — call "
            "attach_page_guard() immediately after ctx.new_page()."
        )
    pg.wait_for_timeout(250)
    if not console_errors and not server_errors:
        return
    lines = []
    if console_errors:
        lines.append(f"{len(console_errors)} console error(s):")
        lines += [f"  - {e}" for e in console_errors]
    if server_errors:
        lines.append(f"{len(server_errors)} 5xx response(s):")
        lines += [f"  - {status} {url}" for url, status in server_errors]
    lines.append(
        "(An expected 4xx is a console error too — see G168's converse trap.)"
    )
    raise AssertionError(f"page not quiet on {pg.url}:\n" + "\n".join(lines))


# ---------------------------------------------------------------------------
# Report hooks: environment retries and per-page request records
# ---------------------------------------------------------------------------
#
# A module list here would live in each xdist worker, and the controller's
# terminal summary would print nothing. So each retry travels on its test's
# teardown report (`user_properties`), which xdist ships to the controller;
# `pytest_runtest_logreport` runs there (in-process when serial) and collects
# the lines on `config.stash`. Every hook body is wrapped: a hook that raised
# would turn every test red.

_ENV_RETRY_PROPERTY = "e2e_env_retry"
_ENV_RETRY_LINES_KEY = pytest.StashKey[list]()
_RECORD_ATTACHED_KEY = pytest.StashKey[bool]()
_CONFIG: list = []  # the session's config, set by pytest_configure
# Playwright's own waits end after 30 seconds, so a healthy test this long is a
# chain of waits. A CI slice has 60 minutes: a hang is named long before that.
_STILL_RUNNING_AFTER = 300


def pytest_configure(config):
    engine_name()  # a wrong E2E_BROWSER stops the run here, before any test
    _CONFIG[:] = [config]
    config.stash[_ENV_RETRY_LINES_KEY] = []
    still_running.register(config, _STILL_RUNNING_AFTER, lambda: _TEST_PAGES)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    _TEST_PAGES.clear()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    try:
        if report.when == "teardown":
            for pg in _TEST_PAGES:
                for record in getattr(pg, _ENV_RETRIES_ATTR, []):
                    report.user_properties.append(
                        (_ENV_RETRY_PROPERTY, _env_retry_line(item.nodeid, record))
                    )
    except Exception:
        pass
    try:
        # The first failing report of a test, whichever phase: authed_page's
        # own assert_page_clean fails in fixture teardown.
        if report.failed and not item.stash.get(_RECORD_ATTACHED_KEY, False):
            item.stash[_RECORD_ATTACHED_KEY] = True
            report.sections.extend(_page_record_sections(_TEST_PAGES))
    except Exception:
        pass
    return report


def pytest_runtest_logreport(report):
    try:
        if not _CONFIG:
            return
        lines = _CONFIG[0].stash.setdefault(_ENV_RETRY_LINES_KEY, [])
        for prop in report.user_properties or ():
            name, value = prop
            if name == _ENV_RETRY_PROPERTY:
                lines.append(value)
    except Exception:
        pass


def pytest_terminal_summary(terminalreporter):
    try:
        lines = terminalreporter.config.stash.get(_ENV_RETRY_LINES_KEY, [])
        if not lines:
            return
        terminalreporter.write_sep("=", "E2E environment retries")
        for line in lines:
            terminalreporter.write_line(line)
    except Exception:
        pass


def _run_setup_wizard(browser, base_url: str, profile: str = "everything") -> dict:
    """Run the setup wizard against `base_url`; return the credentials dict.

    The body `setup_admin` used to inline, so a test driving a throwaway
    `server_factory` server can reach it without a session fixture.

    `profile` defaults to Everything, not the form's Standard, so the session
    server and every `server_factory` caller keep the all-on baseline the
    suite was written against. A test that means a smaller install passes it.

    G44: `attach_page_guard(ctx.new_page())` on one line — the lint requires
    both calls on the same line, and this is a Page construction site like any
    other. `assert_page_clean` runs at the end of the body, never in a
    `finally:`, where it would mask the real failure.
    """
    ctx = browser.new_context()
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{base_url}/setup")
    page.fill("input[name=username]", ADMIN_USERNAME)
    page.fill("input[name=display_name]", ADMIN_DISPLAY)
    page.fill("input[name=password]", ADMIN_PASSWORD)
    page.fill("input[name=password_confirm]", ADMIN_PASSWORD)
    page.fill("input[name=library_name]", "E2E Library")
    page.check(f'input[name=profile][value="{profile}"]')
    page.click("button[type=submit]")
    page.wait_for_url(f"{base_url}/", timeout=10_000)
    assert_page_clean(page)
    ctx.close()
    return {"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD, "display_name": ADMIN_DISPLAY}


@pytest.fixture(scope="session")
def setup_admin(live_server, browser):
    """
    Run the setup wizard once per session; return credentials dict.
    Uses a dedicated browser context so cookies don't leak.
    """
    return _run_setup_wizard(browser, live_server["url"])


def _get_auth_cookies(live_server, browser, credentials: dict) -> dict:
    """Log in and return all cookie values as a dict."""
    ctx = browser.new_context()
    page = attach_page_guard(ctx.new_page())
    page.goto(f"{live_server['url']}/login")
    page.fill("input[name=username]", credentials["username"])
    page.fill("input[name=password]", credentials["password"])
    page.click("button[type=submit]")
    page.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    cookies = {c["name"]: c["value"] for c in ctx.cookies()}
    assert_page_clean(page)
    ctx.close()
    return cookies


# ---------------------------------------------------------------------------
# Function-scoped fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def authed_page(live_server, browser, setup_admin):
    """New page authenticated via real browser login flow.

    Logs in through the UI so the browser picks up all cookies (auth, CSRF,
    etc.) automatically — no manual cookie-setting required.
    """
    ctx = browser.new_context()
    pg = attach_page_guard(ctx.new_page())
    pg.goto(f"{live_server['url']}/login")
    pg.fill("input[name=username]", setup_admin["username"])
    pg.fill("input[name=password]", setup_admin["password"])
    pg.click("button[type=submit]")
    pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
    yield pg
    assert_page_clean(pg)
    ctx.close()


@pytest.fixture
def page(live_server, browser, setup_admin):
    """New unauthenticated page (setup has already run so login page shows)."""
    ctx = browser.new_context()
    pg = attach_page_guard(ctx.new_page())
    yield pg
    assert_page_clean(pg)
    ctx.close()


def open_bulk_actions(pg):
    """Open Browse's bulk actions, where a press on Actions is needed to see them.

    From 1024 px (`lg`) the bar shows every control as soon as something is
    selected, so there is nothing to do. Safe to call with the panel open.
    """
    if pg.viewport_size["width"] >= 1024:
        return
    actions = pg.get_by_test_id("bulk-actions")
    expect(actions).to_be_enabled()
    if actions.get_attribute("aria-expanded") != "true":
        actions.click()
    expect(actions).to_have_attribute("aria-expanded", "true")


def _wait_held(pg, held, n=1):
    for _ in range(100):
        if len(held) >= n:
            return
        pg.wait_for_timeout(50)
    raise AssertionError(f"expected {n} held request(s), saw {len(held)}")


# ---------------------------------------------------------------------------
# DB helper
# ---------------------------------------------------------------------------


def keep_filters_open(pg) -> None:
    """Load every page as a reader who left Browse's filter panel open.

    It starts folded at every width; browse.js remembers the choice in this key.
    """
    pg.add_init_script("localStorage.setItem('shelf-filters-open', '1')")


def insert_read(data_dir: Path, item_id: int, count: int = 1, user_id: int | None = None,
                outcome: str = "finished", started: str = "2026-01-01",
                ended: str = "2026-01-15") -> None:
    """Insert `count` closed reads of an item in the E2E SQLite DB, owned by
    `user_id` (default: the lowest-id user). Each is dated `started` →
    `ended`. A raw seed: no summary is written beside it, so the item's
    status is whatever the test sets."""
    db_path = data_dir / "shelf.db"
    conn = sqlite3.connect(str(db_path))
    try:
        if user_id is None:
            user_id = _lowest_user_id(conn)
        for _ in range(count):
            conn.execute(
                "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_id, item_id, started, ended, outcome),
            )
        conn.commit()
    finally:
        conn.close()


def insert_entry(data_dir: Path, read_id: int, entered_on: str = "2026-01-05",
                 progress: int | None = None, progress_unit: str | None = None,
                 kind: str = "note", body: str | None = None,
                 quote_ref: str | None = None) -> int:
    """Insert one reading-journal entry on a read in the E2E SQLite DB; return
    its id. A raw seed: nothing is validated, so the caller keeps `progress`
    and `progress_unit` paired. Clean up by deleting `reading_entries` before
    the read (a raw connection has foreign keys off, so nothing cascades)."""
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        cur = conn.execute(
            "INSERT INTO reading_entries "
            "(read_id, entered_on, progress, progress_unit, kind, body, quote_ref) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (read_id, entered_on, progress, progress_unit, kind, body, quote_ref),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


# Derived, never a literal: a personal column missing here would be seeded
# into the frozen `items` column, which `items_live` never reads.
from app.household import PERSONAL_ITEM_COLUMNS as _PERSONAL  # noqa: E402


def _lowest_user_id(conn) -> int | None:
    row = conn.execute("SELECT MIN(id) FROM users").fetchone()
    return row[0] if row else None


def insert_item(data_dir: Path, wishlisted: bool = False, state_user: int | None = None, **kwargs) -> int:
    """Insert a test item directly into the E2E SQLite DB; return its id.

    `wishlisted=True` adds wishlist membership after the INSERT, on this
    same connection; it is a keyword of this helper, not a column, so it
    never reaches the statement. `owned=0` alone is a legal "neither" state
    — pass `wishlisted=True` explicitly for a wishlist seed.

    Personal kwargs (`reading_status`, `date_started`, `date_finished`,
    `hardcover_user_book_id`, `rating`) are one reader's state: they land in
    `user_item_state` for `state_user`, default the lowest-id user. Seed after
    the page has signed in (the setup wizard creates the first user).
    The frozen physical columns on `items` are never written.
    """
    db_path = data_dir / "shelf.db"
    fields = {
        "title": "Test Book",
        "media_type": "book",
        "source": "test",
        **kwargs,
    }
    personal = {k: fields.pop(k) for k in _PERSONAL if k in fields}
    personal = {k: v for k, v in personal.items() if v is not None}
    cols = ", ".join(fields.keys())
    placeholders = ", ".join("?" for _ in fields)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        if personal and state_user is None:
            state_user = _lowest_user_id(conn)
            if state_user is None:
                raise AssertionError(
                    "insert_item was given reading state (%s) but the E2E database has no user "
                    "to own it: sign in (authed_page) before seeding, or pass state_user=<id>."
                    % ", ".join(sorted(personal))
                )
        cur = conn.execute(f"INSERT INTO items ({cols}) VALUES ({placeholders})", list(fields.values()))
        if personal:
            conn.execute(
                f"INSERT INTO user_item_state (user_id, item_id, {', '.join(personal)}) "
                f"VALUES (?, ?, {', '.join('?' for _ in personal)})",
                [state_user, cur.lastrowid, *personal.values()],
            )
        if wishlisted:
            conn.execute(
                "INSERT OR IGNORE INTO list_items (list_id, item_id) "
                "SELECT id, ? FROM lists WHERE slug = 'wishlist'",
                (cur.lastrowid,),
            )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def personal_state(data_dir: Path, item_id: int, user_id: int | None = None) -> dict | None:
    """One user's four personal values for an item (default: the lowest-id user).

    Read from `user_item_state`; no row for that user reads all None. None
    when the item does not exist.
    """
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    conn.row_factory = sqlite3.Row
    try:
        if not conn.execute("SELECT 1 FROM items WHERE id = ?", (item_id,)).fetchone():
            return None
        if user_id is None:
            user_id = _lowest_user_id(conn)
        row = conn.execute(
            f"SELECT {', '.join(_PERSONAL)} FROM user_item_state "
            "WHERE user_id = ? AND item_id = ?", (user_id, item_id)
        ).fetchone()
        return dict(row) if row else dict.fromkeys(_PERSONAL)
    finally:
        conn.close()


def scoped_connect(db_path, household_id: int = 1, user_id: int | None = None):
    """A raw connection to the server's database, scoped to one household.

    For seed helpers that call an app service directly (author_index), which
    reads through the household scope like the routes do (Households 1a).
    `get_db()` gives every app connection a TEMP `_scope`; a bare
    `sqlite3.connect` has none, so the service would see nothing. Pass
    `user_id` when the service reads or writes personal state (Households 2b).
    A seed helper sees every item, private ones included (`sees_private = 1`,
    row 14d), as a background task does.
    """
    from app import household

    conn = sqlite3.connect(str(db_path))
    # The app's own DDL, so a column added to the scope (managed readers'
    # `actor_id`) reaches this table too. The INSERT names three columns:
    # `actor_id` stays NULL and `household.ACTOR_SQL` falls back to `user_id`.
    conn.execute(household._SCOPE_DDL)
    conn.execute(
        "INSERT INTO temp._scope (household_id, user_id, sees_private) VALUES (?, ?, 1)",
        (household_id, user_id),
    )
    conn.commit()
    return conn


# Mirrors app.nav.HIDEABLE_KEYS — kept literal here so a change to that set
# is a visible diff in this test rather than a silent behavior change.
HIDEABLE_KEYS = (
    "scan", "intake", "store", "series", "discover", "stats", "logs",
    "music", "periodicals", "shelf-fill", "trash", "labels", "audits", "duplicates",
    "borrow_requests", "gifts", "journal", "trip",
)


def _csrf_headers(page):
    return {"X-CSRF-Token": page.evaluate("() => window.csrfToken()")}


def _reset_nav_baseline(live_server, page):
    """Known-clean nav state: no vision provider, no Hardcover token, nothing
    manually hidden. Goes through the real settings endpoints so the
    server-side nav cache is invalidated, not the sqlite file directly."""
    base = live_server["url"]
    headers = _csrf_headers(page)
    resp = page.request.post(
        f"{base}/api/settings",
        form={"hardcover_token": "", "clear_hardcover_token": "on"},
        headers=headers,
    )
    assert resp.status in (200, 303)
    resp = page.request.post(
        f"{base}/api/settings/vision", form={"vision_provider": ""}, headers=headers
    )
    assert resp.status in (200, 303)
    # Every hideable key present+checked => nav_hidden_tabs ends up empty.
    resp = page.request.post(
        f"{base}/api/settings/nav", form={k: "on" for k in HIDEABLE_KEYS}, headers=headers
    )
    assert resp.status in (200, 303)


@pytest.fixture
def nav_page(live_server, authed_page):
    """authed_page with nav-relevant settings forced to a known baseline
    before the test, and restored to that same baseline after — regardless
    of what the test did in between."""
    _reset_nav_baseline(live_server, authed_page)
    yield authed_page
    _reset_nav_baseline(live_server, authed_page)
