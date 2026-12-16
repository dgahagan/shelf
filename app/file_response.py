"""A `FileResponse` for a temporary file that belongs to one request."""
from pathlib import Path

from fastapi.responses import FileResponse


class SelfRemovingFileResponse(FileResponse):
    """A FileResponse that unlinks its file once the response ends, however
    it ends: sent in full, refused with 416 or 400 on a bad Range, or cut
    short by a client that went away. A `BackgroundTask` runs only after a
    full send, so it misses the last two (G199). The `pathsend` extension is
    withheld because it hands the server a path to read *after* this call
    returns, when the file is already gone."""

    async def __call__(self, scope, receive, send):
        extensions = scope.get("extensions") or {}
        if "http.response.pathsend" in extensions:
            scope = {**scope, "extensions": {
                k: v for k, v in extensions.items() if k != "http.response.pathsend"}}
        try:
            await super().__call__(scope, receive, send)
        finally:
            Path(self.path).unlink(missing_ok=True)
