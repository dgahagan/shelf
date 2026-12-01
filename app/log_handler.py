"""Logging plumbing: the SQLite log handler, and the credential-redacting filter."""

import logging
import re
import time
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


LOG_RETENTION_DAYS = 30
LOG_MAX_ROWS = 50_000
_PRUNE_EVERY_EMITS = 1000  # also prune after this many emits, so a flood cannot outrun the hourly check
_emits_since_prune = 0
_last_prune = 0.0
_PRUNE_INTERVAL = 3600  # check once per hour


class SQLiteHandler(logging.Handler):
    """Logging handler that inserts records into the log_entries table.

    Uses its own connection per emit() call to avoid threading/async issues
    with shared connections. Only captures INFO+ by default.

    `log_entries` is instance data, not tenant data, so it needs no
    household scope.
    """

    def emit(self, record: logging.LogRecord) -> None:
        try:
            from app.database import get_db
            msg = self.format(record)
            ts = datetime.fromtimestamp(record.created, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            with get_db() as db:
                db.execute(
                    "INSERT INTO log_entries (timestamp, level, module, message) VALUES (?, ?, ?, ?)",
                    (ts, record.levelname, record.name, msg),
                )
            self._maybe_prune()
        except Exception:
            self.handleError(record)

    def _maybe_prune(self) -> None:
        """Periodically delete old log entries."""
        global _last_prune, _emits_since_prune
        _emits_since_prune += 1
        now = time.monotonic()
        if now - _last_prune < _PRUNE_INTERVAL and _emits_since_prune < _PRUNE_EVERY_EMITS:
            return
        _last_prune = now
        _emits_since_prune = 0
        try:
            from app.database import get_db
            with get_db() as db:
                db.execute(
                    "DELETE FROM log_entries WHERE timestamp < datetime('now', ?)",
                    (f"-{LOG_RETENTION_DAYS} days",),
                )
                # Keep the newest LOG_MAX_ROWS rows by id.
                db.execute(
                    "DELETE FROM log_entries WHERE id <= "
                    "(SELECT id FROM log_entries ORDER BY id DESC LIMIT 1 OFFSET ?)",
                    (LOG_MAX_ROWS,),
                )
        except Exception:
            pass


# Query-string keys whose *value* must never reach a log line. Matched
# case-insensitively. TMDb v3 authentication requires the key in the query
# string, so the transport cannot avoid it — this filter is what keeps it out
# of `docker compose logs`.
REDACT_QUERY_KEYS = {
    "api_key",
    "client_secret",
    "client_id",
    "key",
    "token",
    "access_token",
    "secret",
}


def _redact_url(text: str) -> str:
    """Strip a URL's userinfo and blank its credential-valued query parameters.

    Structural (urlparse/parse_qsl/urlencode), never a regex over the formatted
    message: a regex over prose cannot tell a query value from the rest of the
    line. Returns `text` unchanged when there is nothing to redact, so URLs
    without either are byte-identical afterwards.

    Userinfo goes unconditionally — there is no such thing as a non-secret
    `user:pass@`, and ntfy documents `https://user:pass@host/topic` for an
    authenticated topic.
    """
    parts = urlparse(text)

    netloc = parts.netloc
    if "@" in netloc:
        # Sliced at the last "@" rather than rebuilt from `hostname` and `port`:
        # `.port` raises ValueError on a non-numeric one and this runs inside a
        # logging filter, and the slice keeps IPv6 brackets and the host's
        # original spelling byte-for-byte.
        netloc = netloc.rpartition("@")[2]

    query = parts.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        if any(k.lower() in REDACT_QUERY_KEYS for k, _ in pairs):
            redacted = [
                (k, "***" if k.lower() in REDACT_QUERY_KEYS else v) for k, v in pairs
            ]
            # safe="*" keeps the placeholder readable rather than %2A%2A%2A.
            query = urlencode(redacted, safe="*")

    if netloc == parts.netloc and query == parts.query:
        return text
    return urlunparse(parts._replace(netloc=netloc, query=query))


def _redact_arg(value):
    """Rewrite one logging argument if it is a URL; otherwise return it as-is."""
    text = value if isinstance(value, str) else None
    if text is None:
        # httpx passes an httpx.URL, not a str. Duck-type rather than import
        # httpx here — this module is logging plumbing and is imported by tests
        # that must not drag the app in.
        if type(value).__name__ != "URL":
            return value
        text = str(value)
    if not text.startswith(("http://", "https://")):
        return value
    redacted = _redact_url(text)
    # Unchanged → hand back the original object so the message is untouched.
    return redacted if redacted != text else value


class RedactQueryFilter(logging.Filter):
    """Blank credential query values in the URL arguments of a log record.

    Installed on the `httpx` logger, which logs every outbound request URL at
    INFO. It *edits* records and never drops them, and it never raises: a
    logging filter that throws takes the request down with it.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            args = record.args
            if isinstance(args, tuple):
                record.args = tuple(_redact_arg(a) for a in args)
            elif isinstance(args, dict):
                record.args = {k: _redact_arg(v) for k, v in args.items()}
            elif args is not None:
                record.args = _redact_arg(args)
        except Exception:
            pass
        return True


_TOKEN_PATH_RE = re.compile(r"(?<!/api)(/(?:join|share)/)[^/?#\s\"]+")


def _redact_token_path(value):
    if isinstance(value, str):
        return _TOKEN_PATH_RE.sub("\\1…", value)
    return value


class TokenPathAccessFilter(logging.Filter):
    """Replace the token segment of `/join/<token>` and `/share/<token>` with `…`.

    The path is the credential, and uvicorn's access line prints it. Every
    string argument is rewritten, not only the path slot, so a changed record
    shape cannot let a token through. What follows the token (`/cover/12`, a
    query string) and any base-path prefix stay as they were. It edits records,
    never drops them, and never raises. uvicorn.access does not propagate to
    the `app` logger, so `log_entries` never receives these records.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            args = record.args
            if isinstance(args, tuple):
                record.args = tuple(_redact_token_path(a) for a in args)
            elif isinstance(args, dict):
                record.args = {k: _redact_token_path(v) for k, v in args.items()}
            elif args is not None:
                record.args = _redact_token_path(args)
            record.msg = _redact_token_path(record.msg)
        except Exception:
            pass
        return True


class HealthProbeAccessFilter(logging.Filter):
    """Drop the uvicorn access-log line for a successful `/health` probe.

    Docker probes `/health` every interval, so the line would drown the log.
    Matches the call at uvicorn 0.42.0 `protocols/http/h11_impl.py:480` and
    `httptools_impl.py:483`:
    `access_logger.info('%s - "%s %s HTTP/%s" %d', client_addr, method,
    path_with_query_string, http_version, status)`.

    Drops only a 2xx on `/health` (query string ignored); a 503 still logs.
    Any other shape of record is kept — an unknown shape is never dropped.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if not isinstance(args, tuple) or len(args) != 5:
            return True
        status = args[4]
        if isinstance(status, bool) or not isinstance(status, int):
            return True
        if str(args[2]).split("?", 1)[0] != "/health":
            return True
        return not (200 <= status < 300)
