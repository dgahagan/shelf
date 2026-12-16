"""The app as a server that is about to be upgraded, in one ASGI callable.

The service worker in control right after an upgrade is the previous release's,
so a test of that first page load needs two releases from one address. While
the file named by FLAG_ENV exists, this wrapper plays the old one: `sw.js`
carries another version, the files that Store shares with the main pages end
in OLD_MARK, and the manifest is the one from before the app had a start page.
Delete the file and the next request gets the new release, which is the app
itself.

The old release is made from the working tree and not read from git history:
CI clones are shallow.

Boot with `uvicorn tests.e2e.upgrade_app:app` and FLAG_ENV set to a path.
"""
import importlib
import json
import os
from pathlib import Path

FLAG_ENV = "SHELF_E2E_OLD_RELEASE_FLAG"
OLD_MARK = "/* the old release */"
OLD_CACHE_PREFIX = "shelf-store-old-"
SHARED = ("css/app.css", "js/shelf-url.js", "js/scanner-engine.js")
MANIFEST = "/static/manifest.webmanifest"

STATIC = Path(__file__).resolve().parents[2] / "static"
_TYPES = {".css": b"text/css; charset=utf-8", ".js": b"text/javascript; charset=utf-8"}
_STAMP = "const SW_VERSION = 'v"


def _old_worker() -> bytes:
    source = (STATIC / "sw.js").read_text()
    # Unchanged, the two releases would have one worker between them and every
    # test here would pass without an upgrade.
    if source.count(_STAMP) != 1:
        raise RuntimeError(f"static/sw.js no longer holds {_STAMP!r} exactly once")
    return source.replace(_STAMP, "const SW_VERSION = 'old-").encode()


def _old_manifest() -> bytes:
    """Opens on Store and has no `id`, which is what 0.131.3 and earlier served."""
    manifest = json.loads((STATIC / "manifest.webmanifest").read_text())
    manifest["start_url"] = "../store"
    manifest.pop("id", None)
    return json.dumps(manifest).encode()


def _old_files() -> dict[str, tuple[bytes, bytes]]:
    files = {"/sw.js": (b"application/javascript", _old_worker()),
             MANIFEST: (b"application/manifest+json", _old_manifest())}
    for name in SHARED:
        body = (STATIC / name).read_bytes() + f"\n{OLD_MARK}\n".encode()
        # Both addresses: a main page must get past the browser's own HTTP
        # cache as well as past the worker.
        for mount in ("/static/", "/static/live/"):
            files[mount + name] = (_TYPES[Path(name).suffix], body)
    return files


_OLD = _old_files()
_app = None


def _real_app():
    global _app
    if _app is None:
        # Not a module-level import: G14 forbids importing app.main at the top
        # of any file under tests/.
        _app = importlib.import_module("app.main").app
    return _app


async def app(scope, receive, send):
    old = _OLD.get(scope["path"]) if scope["type"] == "http" else None
    if old is None or not os.path.exists(os.environ[FLAG_ENV]):
        await _real_app()(scope, receive, send)
        return
    content_type, body = old
    await send({"type": "http.response.start", "status": 200, "headers": [
        (b"content-type", content_type),
        (b"content-length", str(len(body)).encode()),
        # As the app serves them, with an ETag the new release does not know:
        # it must answer the revalidation with 200 and its own bytes.
        (b"cache-control", b"no-cache"),
        (b"etag", b'"old-release"'),
    ]})
    await send({"type": "http.response.body", "body": body})
