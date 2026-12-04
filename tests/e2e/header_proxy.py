"""A header-injecting forwarding hop for the proxy sign-in E2E tests (G9).

Stands in for an authenticating reverse proxy (Authelia, authentik, oauth2-proxy
behind nginx). It listens on `127.0.0.1:<free port>` and forwards every request
to Shelf from the source address `127.0.0.2`, so on one machine the hop and a
browser talking to Shelf directly have different socket peers — which is the
property `SHELF_TRUST_PROXY=127.0.0.2` keys on.

Per request it:
- drops any inbound copy of the identity header, so the browser cannot sign
  itself in through the hop;
- sets the identity header from `state["user"]` (none when it is `None`);
- drops the hop-by-hop headers and keeps `Host`, so Shelf's same-origin checks
  see the origin the browser used;
- appends the browser's address to `X-Forwarded-For`;
- never follows a redirect, and passes every `Set-Cookie` line through as its
  own header.

The server side speaks HTTP/1.0 and closes each connection after the answer, so
a response with no `Content-Length` (a stream) is passed through as it arrives,
close-delimited, rather than buffered until the upstream ends it.

Imports nothing from `app` (G14's neighbours).
"""
import contextlib
import http.client
import http.server
import threading

# RFC 7230 §6.1 plus the proxy-only pair; never forwarded in either direction.
_HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "proxy-connection", "te", "trailer", "trailers", "transfer-encoding", "upgrade",
}


class _HopHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def _forward(self):
        hop = self.server.hop
        identity = hop["header"].lower()

        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None

        headers = []
        prior_xff = None
        for name, value in self.headers.items():
            low = name.lower()
            if low in _HOP_BY_HOP or low == identity or low == "content-length":
                continue
            if low == "x-forwarded-for":
                prior_xff = value if prior_xff is None else f"{prior_xff}, {value}"
                continue
            headers.append((name, value))
        client = self.client_address[0]
        headers.append(("X-Forwarded-For", f"{prior_xff}, {client}" if prior_xff else client))
        user = hop["state"]["user"]
        if user is not None:
            headers.append((hop["header"], user))
        if body is not None:
            headers.append(("Content-Length", str(len(body))))

        conn = http.client.HTTPConnection(
            "127.0.0.1", hop["upstream_port"], timeout=30,
            source_address=(hop["source"], 0),
        )
        try:
            conn.putrequest(self.command, self.path, skip_host=True, skip_accept_encoding=True)
            for name, value in headers:
                conn.putheader(name, value)
            conn.endheaders(body)
            resp = conn.getresponse()
            hop["requests"].append((self.command, self.path, resp.status))

            self.send_response_only(resp.status, resp.reason)
            # getheaders() keeps repeated names, so each Set-Cookie stays its own line.
            for name, value in resp.getheaders():
                if name.lower() in _HOP_BY_HOP:
                    continue
                self.send_header(name, value)
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                while True:
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser went away mid-answer (a closed stream)
        finally:
            conn.close()

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _forward

    def log_message(self, *args):
        """Drop the stdlib's per-request stderr chatter."""


@contextlib.contextmanager
def header_proxy(upstream_port: int, *, header: str = "Remote-User", source: str = "127.0.0.2"):
    """Run the hop in a thread; yield {"url", "state", "requests"}.

    Set `state["user"]` to the name the proxy should assert, or `None` for a
    request that arrives with no identity. `requests` records
    (method, path, upstream status) for every forwarded request.
    """
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HopHandler)
    server.daemon_threads = True
    state = {"user": None}
    requests: list[tuple[str, str, int]] = []
    server.hop = {
        "upstream_port": upstream_port, "header": header, "source": source,
        "state": state, "requests": requests,
    }
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {
            "url": f"http://127.0.0.1:{server.server_address[1]}",
            "state": state,
            "requests": requests,
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
