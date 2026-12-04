"""Staged-upload lifecycle for the import preview flow (plan/apply).

Holds an uploaded portable-archive zip plus its computed plan between a
``POST /api/import/archive/plan`` request and a later ``/apply`` request,
so the apply step can re-read the exact bytes that were previewed and
detect drift against the plan the user actually reviewed.

Layout: ``DATA_DIR / "import_staging" / "<upload_id>.zip"`` and
``<upload_id>.plan.json``, where ``upload_id`` is a
``secrets.token_urlsafe(32)`` value minted by :func:`stage`.

**One preview per person per library.** :func:`stage` evicts only the
earlier upload staged by the same ``(household_id, user_id)`` pair before
writing the new one. Another pair's upload — another library's, or another
owner's of the same library — is left alone, so two people previewing at
once never race each other. A file this module cannot attribute (an
unreadable plan file, a pre-upgrade bare plan, a zip with no plan file) is
left for the TTL sweep.

**Bound to library and user.** ``<upload_id>.plan.json`` is an envelope,
``{"owner": {"household_id": h, "user_id": u}, "plan": <plan or null>}``,
written by :func:`stage` and filled by :func:`save_plan`. Both reads
(:func:`staged_path`, :func:`load_plan`) take the asking pair and return
``None`` unless it equals the recorded one; a ``None`` on either side never
matches. A mismatch reads exactly like an absent or expired upload, so a
second user cannot learn that someone else's preview exists, and the
person who switched library is told to preview again. A pre-upgrade plan
file (a bare plan, no ``"owner"``) reads as expired.

**TTL.** Staged files expire 30 minutes after they were written (mtime
based). There is no background sweeper — callers (the plan/apply routers)
are expected to call :func:`sweep_expired` opportunistically on every
request. Independent of that, every read in this module
(:func:`staged_path`, :func:`load_plan`) also checks the TTL itself and
treats an expired file as absent, so a caller that forgets to sweep still
never gets served stale data — sweeping only affects when the bytes are
actually reclaimed from disk, not whether stale data can leak out.

**Untrusted ``upload_id``.** The client supplies ``upload_id`` on
``/apply``, so every function that takes one validates it against
``^[A-Za-z0-9_-]+$`` before deriving any path — the id is never joined onto
a path unchecked, and a malformed id can never resolve outside the staging
dir (the regex forbids ``/`` and ``.`` entirely, so traversal segments like
``..`` can't appear even incidentally). **Convention: every function that
takes an ``upload_id`` treats a malformed one as a clean "not there" result
rather than raising** — :func:`staged_path` and :func:`load_plan` return
``None``; :func:`save_plan` and :func:`consume` silently do nothing. This
is deliberate and uniform across the module so callers never need to catch
an exception just to handle a bad or forged id the same way they'd handle
an expired one.
"""
import json
import re
import secrets
import time
from pathlib import Path

from app import config

TTL_SECONDS = 30 * 60

_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _staging_dir() -> Path:
    """DATA_DIR / "import_staging", resolved at call time (not import
    time) so tests that monkeypatch app.config.DATA_DIR see it — a frozen
    module-level constant would bind to whatever DATA_DIR was at first
    import and stay stale for the rest of the process (app/services/
    archive_tmp.py resolves its paths the same way, G134)."""
    return config.DATA_DIR / "import_staging"


def _valid_token(upload_id: str) -> bool:
    """True if upload_id is a non-empty string matching the token charset
    used by secrets.token_urlsafe — no '/', '.', or other path-meaningful
    characters, so it can never traverse outside the staging dir."""
    return isinstance(upload_id, str) and bool(_TOKEN_RE.fullmatch(upload_id))


def _zip_path(upload_id: str) -> Path:
    return _staging_dir() / f"{upload_id}.zip"


def _plan_path(upload_id: str) -> Path:
    return _staging_dir() / f"{upload_id}.plan.json"


def _is_expired(path: Path) -> bool:
    try:
        age = time.time() - path.stat().st_mtime
    except OSError:
        return True
    return age > TTL_SECONDS


def _read_envelope(upload_id: str) -> dict | None:
    """The plan file's envelope for upload_id, or None if the id is
    malformed, the file is missing or past the TTL, or it is not a JSON
    object carrying a dict ``owner`` (a pre-upgrade bare plan reads as
    None)."""
    if not _valid_token(upload_id):
        return None
    path = _plan_path(upload_id)
    if not path.is_file() or _is_expired(path):
        return None
    try:
        envelope = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(envelope, dict) or not isinstance(envelope.get("owner"), dict):
        return None
    return envelope


def _owned_by(envelope: dict, household_id: int | None, user_id: int | None) -> bool:
    """True only if both requested ids are set and equal the recorded ones.
    A recorded None never matches, nor does a requested one."""
    if household_id is None or user_id is None:
        return False
    owner = envelope["owner"]
    recorded_h = owner.get("household_id")
    recorded_u = owner.get("user_id")
    if recorded_h is None or recorded_u is None:
        return False
    return recorded_h == household_id and recorded_u == user_id


def _write_envelope(upload_id: str, owner: dict, plan: dict | None) -> None:
    _plan_path(upload_id).write_text(json.dumps({"owner": owner, "plan": plan}))


def stage(content: bytes, household_id: int | None, user_id: int | None) -> str:
    """Stage a new upload's raw zip bytes for the (household_id, user_id)
    pair and return its upload_id.

    Evicts the pair's own earlier upload first (one preview per person per
    library), regardless of age. Nobody else's upload is touched, and a
    file whose owner cannot be read is left for :func:`sweep_expired`.
    Writes the zip and an envelope recording the pair with ``"plan": null``;
    :func:`save_plan` fills the plan in."""
    dir_ = _staging_dir()
    dir_.mkdir(parents=True, exist_ok=True)
    for existing in dir_.glob("*.plan.json"):
        old_id = existing.name[: -len(".plan.json")]
        envelope = _read_envelope(old_id)
        if envelope is not None and _owned_by(envelope, household_id, user_id):
            consume(old_id)

    upload_id = secrets.token_urlsafe(32)
    _zip_path(upload_id).write_bytes(content)
    _write_envelope(
        upload_id, {"household_id": household_id, "user_id": user_id}, None
    )
    return upload_id


def save_plan(upload_id: str, plan: dict) -> None:
    """Persist plan into the envelope beside the staged zip for upload_id,
    keeping the recorded owner.

    Silently does nothing if upload_id is malformed or has no readable
    envelope (see module docstring convention) — in normal operation this
    is only ever called with an id just returned by stage(), so either
    signals a caller bug, not a recoverable client condition."""
    envelope = _read_envelope(upload_id)
    if envelope is None:
        return
    _write_envelope(upload_id, envelope["owner"], plan)


def load_plan(upload_id: str, household_id: int | None, user_id: int | None) -> dict | None:
    """Return the persisted plan dict for upload_id, or None if the id is
    malformed, nothing is staged under it, the plan file is missing or
    unreadable, it has exceeded the 30-minute TTL (checked here directly,
    independent of whether sweep_expired() has run), it is not owned by
    the (household_id, user_id) pair, or no plan has been saved yet."""
    envelope = _read_envelope(upload_id)
    if envelope is None or not _owned_by(envelope, household_id, user_id):
        return None
    plan = envelope.get("plan")
    return plan if isinstance(plan, dict) else None


def staged_path(upload_id: str, household_id: int | None, user_id: int | None) -> Path | None:
    """Return the Path to the staged zip for upload_id, or None if the id
    is malformed, nothing is staged under it, it has exceeded the
    30-minute TTL, or its envelope is not owned by the (household_id,
    user_id) pair. Never builds or returns a path outside the staging dir
    — a malformed id is rejected by regex before any path is derived."""
    if not _valid_token(upload_id):
        return None
    path = _zip_path(upload_id)
    if not path.is_file() or _is_expired(path):
        return None
    envelope = _read_envelope(upload_id)
    if envelope is None or not _owned_by(envelope, household_id, user_id):
        return None
    return path


def sweep_expired() -> None:
    """Delete any staged file (zip or plan json) whose mtime is older than
    the 30-minute TTL. No-op if the staging dir doesn't exist. There is no
    background task — callers (the plan/apply routers) run this
    opportunistically on every request. This is the actual disk reclaim;
    staged_path()/load_plan() already refuse to serve expired data
    regardless of whether this has been called."""
    dir_ = _staging_dir()
    if not dir_.is_dir():
        return
    for f in dir_.iterdir():
        if f.is_file() and _is_expired(f):
            f.unlink(missing_ok=True)


def consume(upload_id: str) -> None:
    """Delete both the staged zip and plan json for upload_id, if present.
    Silently does nothing if upload_id is malformed. Unlike the read
    functions, this does not gate on TTL — a caller with a valid
    (non-expired-per-load_plan) upload_id in hand should always be able to
    clean it up. Nor does it check the owner: its callers are stage()'s
    eviction, which already matched the pair, and /apply, which reaches it
    only after the bound staged_path()/load_plan() lookups succeeded."""
    if not _valid_token(upload_id):
        return
    _zip_path(upload_id).unlink(missing_ok=True)
    _plan_path(upload_id).unlink(missing_ok=True)
