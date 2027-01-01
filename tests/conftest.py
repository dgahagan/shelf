import os
import re
import sys
import time
from contextlib import contextmanager
from pathlib import Path

# The suite runs in UTC whatever the machine's zone, so a stamp seeded at
# midnight on the 1st is in that month. A test about zones sets its own
# (`set_zone`). At import, so module constants, xdist workers and the browser
# suite's server see it too.
os.environ["TZ"] = "UTC"
time.tzset()

import pytest
from fastapi.testclient import TestClient

from tests.offline import pytest_runtest_setup, pytest_runtest_teardown  # noqa: F401 — hooks
from tests.shard import in_shard, parse_shard


_LONGEST_NAMED_VALUE = 200


def pytest_make_parametrize_id(config, val, argname):
    """Name a long text or bytes parameter by its length, e.g. `body-10485763`.

    pytest puts the whole value in the test's name, and prints that name in
    every listing. `None` keeps pytest's own name; an explicit `id=` never
    reaches this hook.
    """
    if isinstance(val, (str, bytes)) and len(val) > _LONGEST_NAMED_VALUE:
        return f"{argname}-{len(val)}"
    return None


def pytest_addoption(parser):
    parser.addoption("--shard", metavar="I/N", help="run slice I of N of the suite, in whole files (CI)")


# trylast: -m must drop its tests first, or the slices are cut from the wrong list.
@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    value = config.getoption("--shard", default=None)
    if value is None:
        return
    try:
        index, total = parse_shard(value)
    except ValueError as exc:
        raise pytest.UsageError(f"--shard: {exc}") from exc
    keep = in_shard([item.nodeid.split("::")[0] for item in items], index, total)
    dropped = [item for item, kept in zip(items, keep, strict=True) if not kept]
    items[:] = [item for item, kept in zip(items, keep, strict=True) if kept]
    config.hook.pytest_deselected(items=dropped)


def _redirect_stale_path_constants(monkeypatch, data_dir, db_path, covers_dir):
    """Point every already-imported app module's copy of a config path at tmp.

    `from app.config import COVERS_DIR` freezes the value at import time, so
    patching app.config alone leaves those modules writing to the real /data
    — app.services.covers did exactly that, and a manual add with an ISBN
    tried to mkdir /data/covers from the unit suite.

    The bindings are discovered rather than listed so that a module gaining
    one later is covered without anyone remembering to update this file. Any
    app-module attribute with one of these three names is that config
    constant by construction; the Path check keeps an unrelated same-named
    value (a string, a mock) from being clobbered.
    """
    targets = {"DATA_DIR": data_dir, "DATABASE_PATH": db_path, "COVERS_DIR": covers_dir}
    for name, module in list(sys.modules.items()):
        if module is None or not (name == "app" or name.startswith("app.")):
            continue
        for attr, value in targets.items():
            current = getattr(module, attr, None)
            if isinstance(current, Path) and current != value:
                monkeypatch.setattr(module, attr, value, raising=False)


@pytest.fixture(autouse=True)
def musicbrainz_barcode_calls(monkeypatch):
    """Keep the unit suite offline for MusicBrainz barcode search (plan issue-251).

    `musicbrainz.search_by_barcode` had no caller before plan issue-251; from
    its T3 every Auto scan of an unknown barcode calls it, which would make a
    live request. This stub answers `no_match` and records each barcode in the
    returned list. A test wanting an answer patches over it with
    `monkeypatch.setattr(musicbrainz, "search_by_barcode", ...)`.
    """
    from app.services import musicbrainz, provider_result

    calls: list[str] = []

    async def _stub(barcode, client, **kwargs):
        calls.append(barcode)
        return provider_result.no_match("musicbrainz")

    monkeypatch.setattr(musicbrainz, "search_by_barcode", _stub)
    return calls


@pytest.fixture
def no_cover_art(monkeypatch):
    """The Cover Art Archive has no picture of any release, for a test that adds or
    saves one and is about something else. Returns the releases it was asked for."""
    from app.services import musicbrainz, provider_result

    asked = []

    async def cover_art(release_id, client):
        asked.append(release_id)
        return provider_result.found("coverartarchive", [], status=404)

    monkeypatch.setattr(musicbrainz, "cover_art", cover_art)
    return asked


@pytest.fixture(autouse=True)
def tmdb_details_calls(monkeypatch):
    """Keep the unit suite offline for TMDb film details (plan issue-252).

    Answers `no_match` and records each `tmdb_id` in the returned list. A test
    wanting an answer patches over it with
    `monkeypatch.setattr(tmdb, "movie_details", ...)`.
    """
    from app.services import provider_result, tmdb

    calls: list = []

    async def _stub(tmdb_id, api_key, client, **kwargs):
        calls.append(tmdb_id)
        return provider_result.no_match("tmdb")

    monkeypatch.setattr(tmdb, "movie_details", _stub)
    return calls


@pytest.fixture(autouse=True)
def tmdb_tv_calls(monkeypatch):
    """Keep the unit suite offline for TMDb TV lookups (plan tmdb-tv-and-identity).

    Stubs `search_tv`, `tv_details` and `season_details` to answer `no_match`
    and records `(name, args)` in the returned list. A test wanting an answer
    patches over it with `monkeypatch.setattr(tmdb, "search_tv", ...)`; the
    real functions are bound at import in `tests/test_tmdb_tv.py`.
    """
    from app.services import provider_result, tmdb

    calls: list = []

    def _make(name):
        async def _stub(*args, **kwargs):
            calls.append((name, args))
            return provider_result.no_match("tmdb")
        return _stub

    for name in ("search_tv", "tv_details", "season_details"):
        monkeypatch.setattr(tmdb, name, _make(name))
    return calls


@pytest.fixture(autouse=True)
def midday(monkeypatch):
    """Loan reminders wait for 08:00 on the server's clock, and the suite may run
    at night. A test of that rule patches `local_hour` itself."""
    from app.services import loan_reminders

    monkeypatch.setattr(loan_reminders, "local_hour", lambda: 12)


@pytest.fixture(autouse=True)
def update_check_calls(monkeypatch):
    """Keep the unit suite offline for the update check.

    Answers 404 and records each request in the returned list. A test wanting
    an answer patches over it with `monkeypatch.setattr(update_check, "_ask", ...)`;
    the real function is bound at import in `tests/test_update_check.py`.
    """
    from app.services import update_check

    calls: list = []

    async def _stub():
        calls.append(True)
        return 404, b""

    monkeypatch.setattr(update_check, "_ask", _stub)
    return calls


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    """Redirect all DB and filesystem operations to a temp directory."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    covers_dir = data_dir / "covers"
    covers_dir.mkdir()
    db_path = data_dir / "shelf.db"

    # app.config is the source of truth: modules imported *after* this point
    # read these values, and so does anything that resolves them at call time.
    monkeypatch.setattr("app.config.DATA_DIR", data_dir)
    monkeypatch.setattr("app.config.DATABASE_PATH", db_path)
    monkeypatch.setattr("app.config.COVERS_DIR", covers_dir)

    # URL sub-path (#165): a developer shell that exports SHELF_BASE_PATH must
    # not turn the unit suite into a prefixed run (G13). `with_base_path` is the
    # one place a test flips it.
    monkeypatch.setattr("app.config.BASE_PATH", "")
    if "app.main" in sys.modules:
        monkeypatch.setitem(sys.modules["app.main"].templates.env.globals, "base_path", "")
        # The backoff of the scheduled syncs is module state; a failure in one test
        # must not make the next test's poll wait. Never import app.main here (G14).
        main = sys.modules["app.main"]
        monkeypatch.setattr(main, "_server_backoffs", main.Backoffs())
        monkeypatch.setattr(main, "_hardcover_backoffs", main.Backoffs())
        monkeypatch.setattr(main, "_loan_backoffs", main.Backoffs())

    # Modules already imported that did `from app.config import COVERS_DIR`
    # bound the real /data path at import time and never see the line above
    # (app.services.archive documents the same trap), so redirect their
    # copies too.
    _redirect_stale_path_constants(monkeypatch, data_dir, db_path, covers_dir)

    # Clear every secret-credential env var so a developer's or CI runner's
    # shell can't leak a real credential into a settings-render test. Iterate
    # .values() — SECRET_ENV_VARS is settings-key -> ENV_NAME, and the two
    # collide in exactly the way that makes this easy to get backwards:
    # app/routers/pages.py iterates the *keys* (is_env_override takes a
    # settings key), this fixture needs the *values* (actual shell variable
    # names). `for env_name in SECRET_ENV_VARS` would yield 'tmdb_api_key'
    # etc. and clear nothing — a silent no-op.
    from app.config import SECRET_ENV_VARS
    for env_name in SECRET_ENV_VARS.values():
        monkeypatch.delenv(env_name, raising=False)

    # A developer shell that exports the E2E stub URL must not reach the unit suite.
    monkeypatch.delenv("SHELF_UPC_LOOKUP_URL", raising=False)
    monkeypatch.delenv("SHELF_ISSN_PORTAL_URL", raising=False)
    monkeypatch.delenv("SHELF_MUSICBRAINZ_URL", raising=False)
    monkeypatch.delenv("SHELF_COVERART_URL", raising=False)
    monkeypatch.delenv("SHELF_TMDB_URL", raising=False)
    monkeypatch.delenv("SHELF_UPDATE_CHECK_URL", raising=False)
    # Nor one that sets the translated UI: a shell exporting `off` would fail
    # tests/test_i18n.py, which proves the default.
    monkeypatch.delenv("SHELF_I18N", raising=False)
    # The unit client sends no Accept-Language, so every request resolves to
    # the default language: a shell exporting this would turn the suite German.
    monkeypatch.delenv("SHELF_DEFAULT_LANGUAGE", raising=False)

    # Reset cached secret key so each test gets a fresh one
    import app.auth as auth_mod
    monkeypatch.setattr(auth_mod, "_cached_secret_key", None)

    # Reset cached encryption key — each test's key file lives in its own tmp dir
    import app.crypto as crypto_mod
    monkeypatch.setattr(crypto_mod, "_cached_encryption_key", None)
    # The /api/v1 schema is built once per process; BASE_PATH can differ per test.
    import app.routers.api_v1 as api_v1_mod
    monkeypatch.setattr(api_v1_mod, "_SCHEMA", None)
    # decrypt_value warns once per setting key per process; without this reset
    # the first test to see an undecryptable value silences every later one.
    monkeypatch.setattr(crypto_mod, "_warned_undecryptable", set())

    # Reset the version read from the changelog (G13).
    import app.version as version_mod
    monkeypatch.setattr(version_mod, "_build", None)

    # Reset the nav settings cache — it would otherwise carry one test's
    # integration config (and hidden-tab set) into the next test's nav.
    import app.nav as nav_mod
    monkeypatch.setattr(nav_mod, "_cached_settings", None)
    # The scan-log prune timer is per household; one test's prune must not
    # hold off the next test's.
    import app.routers.items_common as items_common_mod
    monkeypatch.setattr(items_common_mod, "_scan_log_pruned_at", {})

    # Reset the feature-flag cache (G13) — one test's disabled feature would
    # otherwise stay disabled in the next test's routes, nav and jobs.
    import app.features as features_mod
    monkeypatch.setattr(features_mod, "_cached_flags", None)
    monkeypatch.setattr(features_mod, "_generation", 0)

    # Reset the currency cache — otherwise one test's display currency
    # leaks into the next test's money formatting.
    import app.currency as currency_mod
    monkeypatch.setattr(currency_mod, "_cached_currency", None)

    # Reset the item_copies column cache. It holds PRAGMA table_info output,
    # which is the same for every test database, so nothing leaks today — but
    # G13's rule is unconditional for a module cache read at request time, and
    # a schema-by-hand test would otherwise inherit the previous shape.
    import app.services.item_copies as item_copies_mod
    item_copies_mod.reset_column_cache()

    # Reset the Trash expired-count cache — one test's trashed rows and
    # retention setting would otherwise answer the next test's count (G13).
    import app.services.trash as trash_mod
    monkeypatch.setattr(trash_mod, "_cache", {})

    # Reset the LibraryThing related-ISBN cache (G13) — it is keyed by ISBN
    # and reset only when the token changes, so two tests using the same
    # token would share one test's cached answers.
    import app.services.librarything as librarything_mod
    librarything_mod.reset_cache()

    # Reset the body-limit ceiling table (G13). It holds module constants, so
    # it only leaks to a test that patches one of them after the table built.
    import app.body_limit as body_limit_mod
    body_limit_mod.reset_cache()

    # Reset the parsed SHELF_TRUST_PROXY memo (G13), and clear the proxy
    # settings a developer shell might export: the unit suite proves the
    # defaults, and a host value would change who may forward headers.
    import app.proxy_trust as proxy_trust_mod
    proxy_trust_mod.reset_cache()
    proxy_trust_mod.reset_refusals()
    for env_name in ("SHELF_TRUST_PROXY", "SHELF_TRUSTED_PROXY_AUTH",
                     "SHELF_PROXY_AUTH_HEADER", "SHELF_PROXY_AUTH_ADMINS"):
        monkeypatch.delenv(env_name, raising=False)

    # Reset the IGDB token cache — otherwise one test's cached OAuth token
    # leaks into the next test's credential pair.
    import app.services.igdb as igdb_mod
    monkeypatch.setattr(igdb_mod, "_token_cache", {})

    # Reset the per-host rate limiter registry. Its asyncio.Locks bind to the
    # loop they are first awaited on, and each test runs its own loop, so a
    # carried-over registry would hand a test a lock from a dead loop.
    import app.services.outbound as outbound_mod
    outbound_mod.reset()

    # Reset which libraries run a series lookup and where one stopped (G13):
    # a run left open in one test would refuse or re-order the next test's.
    import app.routers.hardcover as hardcover_router_mod
    monkeypatch.setattr(hardcover_router_mod, "_series_running", set())
    monkeypatch.setattr(hardcover_router_mod, "_series_resume", {})

    # Reset the cover enrichment queue. Its asyncio.Queue binds to the loop
    # it is created on, and the counters are process-global, so a carried-over
    # queue leaks depth and gave-up counts into unrelated tests.
    import app.services.cover_queue as cover_queue_mod
    cover_queue_mod.reset()

    # Initialize schema
    from app.database import init_db
    init_db()

    # Pre-seed and cache the secret key so get_secret_key() never opens a
    # second connection while a test's db fixture connection is already open.
    from app.auth import get_secret_key
    get_secret_key()

    # Households 1a, decision 7: the suite runs with an ambient household 1,
    # so the direct get_db() uses across the unit tests keep their meaning.
    # AuthMiddleware resets the scope as its first statement, so this value
    # never reaches a route. Reset by token at teardown (G13). Tests that
    # prove isolation clear or replace it themselves.
    # Households 2b: the user is reset to None and no default is set — a fresh
    # test database has no users, and the /setup tests depend on that.
    from app import household
    token = household.current_household.set(1)
    user_token = household.current_user.set(None)
    public_token = household.current_public.set(False)
    yield
    household.current_public.reset(public_token)
    household.current_user.reset(user_token)
    household.current_household.reset(token)


@pytest.fixture
def with_base_path(monkeypatch):
    """Serve this test's pages as if under the sub-path /ingress/test (#165).

    `app.main` is imported *before* the value flips: the header-rewrite stage
    is installed at import when a base path is set, and an import made here
    with the value already set would install it for the rest of this xdist
    worker (triage R3). Templates and cookies read the value at call time.
    """
    import app.main as main_mod
    monkeypatch.setattr("app.config.BASE_PATH", "/ingress/test")
    monkeypatch.setitem(main_mod.templates.env.globals, "base_path", "/ingress/test")
    return "/ingress/test"


@pytest.fixture
def set_zone():
    """`set_zone("Etc/GMT+12")` moves the process clock to a zone; the old one
    is restored after. Call it before opening a connection."""
    old = os.environ.get("TZ")

    def move(name):
        os.environ["TZ"] = name
        time.tzset()

    yield move
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


@pytest.fixture
def db():
    """Yield a database connection for direct queries in tests."""
    from app.database import get_db
    with get_db() as conn:
        yield conn


_TEST_CSRF_TOKEN = "test-csrf-token-fixed"


@pytest.fixture
def client(monkeypatch):
    """FastAPI TestClient with rate limiting disabled and CSRF pre-seeded."""
    monkeypatch.setenv("SHELF_DISABLE_RATE_LIMIT", "1")
    monkeypatch.setenv("SHELF_DISABLE_COVER_ENRICH", "1")  # no network from import tests
    monkeypatch.setenv("SHELF_DISABLE_PRICE_ALERTS", "1")  # no ISBNdb pass from the lifespan loop
    monkeypatch.setenv("SHELF_DISABLE_RELEASE_RADAR", "1")  # no Hardcover pass from the lifespan loop
    from app.main import app
    c = TestClient(app, base_url="https://testserver")
    c.cookies.set("csrf_token", _TEST_CSRF_TOKEN)
    c.headers.update({"X-CSRF-Token": _TEST_CSRF_TOKEN})
    return c


PROXY_PEER = "10.0.0.5"


@pytest.fixture
def proxied_client(monkeypatch):
    """A TestClient whose socket peer is the trusted proxy, with proxy sign-in on.

    Its **own** TestClient, never the shared `client` object (G173), so a test
    can hold a cookie session there and a header identity here. The same
    switches as `client`, plus `SHELF_TRUST_PROXY=10.0.0.5` and
    `SHELF_TRUSTED_PROXY_AUTH=1`. No CSRF cookie is pre-seeded: header sign-in
    must top one up itself. Send the identity header per request.
    """
    monkeypatch.setenv("SHELF_DISABLE_RATE_LIMIT", "1")
    monkeypatch.setenv("SHELF_DISABLE_COVER_ENRICH", "1")
    monkeypatch.setenv("SHELF_DISABLE_PRICE_ALERTS", "1")
    monkeypatch.setenv("SHELF_DISABLE_RELEASE_RADAR", "1")
    monkeypatch.setenv("SHELF_TRUST_PROXY", PROXY_PEER)
    monkeypatch.setenv("SHELF_TRUSTED_PROXY_AUTH", "1")
    from app.main import app
    return TestClient(app, base_url="https://testserver", client=(PROXY_PEER, 40000))


from app.household import GATE_TO_MEMBER as _MEMBER_ROLE  # noqa: E402  (the one declaration)


def _add_member(db, user_id, household_id=1, role="owner"):
    """Give a raw-inserted user a household membership (Households 1a).

    A user with no membership is refused on every authenticated request, so
    any test that inserts a user with raw SQL and then sends a request as that
    user needs this.
    """
    db.execute(
        "INSERT OR IGNORE INTO household_members (household_id, user_id, role) "
        "VALUES (?, ?, ?)",
        (household_id, user_id, role),
    )


def _create_user(username, password, display_name, role):
    """Create a user using its own committed connection."""
    from app.auth import hash_password
    from app.database import get_db
    with get_db() as conn:
        conn.execute(
            "INSERT INTO users (username, password, display_name, role, is_server_admin) "
            "VALUES (?, ?, ?, ?, ?)",
            (username, hash_password(password), display_name, role, int(role == "admin")),
        )
        user_id = conn.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone()["id"]
        _add_member(conn, user_id, role=_MEMBER_ROLE.get(role, "viewer"))
        row = conn.execute(
            "SELECT id, username, role, display_name FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        return dict(row)


READER_PASSWORD = "reader-password-123"


def _create_reader(display_name, household_id=1, guardians=(), *, password=READER_PASSWORD):
    """A managed reader (`users.managed = 1`) on its own committed connection.

    A raw insert with the internal `~reader-` username and a **valid** bcrypt
    hash of `password` (so a sign-in test can prove the refusal comes before
    the hash is checked), a `viewer` membership of `household_id`, and one
    `reader_guardians` row per id in `guardians`, in that library. The
    household and the guardians must already exist. Returns the reader's id.
    """
    import secrets

    from app.auth import hash_password
    from app.database import get_db
    username = "~reader-" + secrets.token_hex(8)
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO users (username, password, display_name, role, managed) "
            "VALUES (?, ?, ?, 'viewer', 1)",
            (username, hash_password(password), display_name),
        )
        reader_id = cur.lastrowid
        _add_member(conn, reader_id, household_id=household_id, role="viewer")
        for guardian_id in guardians:
            conn.execute(
                "INSERT INTO reader_guardians (reader_id, guardian_id, household_id) "
                "VALUES (?, ?, ?)",
                (reader_id, guardian_id, household_id),
            )
    return reader_id


@pytest.fixture
def admin_user():
    """Create an admin user (committed) and return their info dict."""
    return _create_user("admin", "password123", "Admin User", "admin")


@pytest.fixture
def admin_client(client, admin_user):
    """TestClient with a valid admin session cookie."""
    from app.auth import create_token
    token = create_token(admin_user["id"], admin_user["username"], admin_user["role"], admin_user["display_name"])
    client.cookies.set("access_token", token)
    return client


@pytest.fixture
def german(admin_client):
    """`admin_client`, whose account reads Shelf in German."""
    assert admin_client.post("/api/account/language", data={"language": "de"}).json()["ok"]
    return admin_client


@contextmanager
def in_language(locale):
    """Run a service call as if inside a request of a reader of `locale`."""
    from app import i18n
    token = i18n.current_locale.set(locale)
    try:
        yield
    finally:
        i18n.current_locale.reset(token)


@pytest.fixture
def editor_user():
    """Create an editor user (committed) and return their info dict."""
    return _create_user("editor", "password123", "Editor User", "editor")


@pytest.fixture
def viewer_user():
    """Create a viewer user (committed) and return their info dict."""
    return _create_user("viewer", "password123", "Viewer User", "viewer")


@pytest.fixture
def editor_client(client, editor_user):
    """TestClient with a valid editor session cookie."""
    from app.auth import create_token
    token = create_token(editor_user["id"], editor_user["username"], editor_user["role"], editor_user["display_name"])
    client.cookies.set("access_token", token)
    return client


@pytest.fixture
def viewer_client(client, viewer_user):
    """TestClient with a valid viewer session cookie."""
    from app.auth import create_token
    token = create_token(viewer_user["id"], viewer_user["username"], viewer_user["role"], viewer_user["display_name"])
    client.cookies.set("access_token", token)
    return client


def _principal(username, gate_role, *, server_admin):
    """A user whose library role and server-admin flag are set independently
    (Households 2a): `gate_role` is the gate word of their household-1 role."""
    from app.database import get_db
    user = _create_user(username, "password123", username.title(), gate_role)
    with get_db() as db:
        db.execute("UPDATE users SET is_server_admin = ? WHERE id = ?", (int(server_admin), user["id"]))
    return user


def signed_in(client, user):
    """Re-mint `client`'s session cookie for `user` (G120: the token carries
    the token_version the row holds now)."""
    from app.auth import create_token
    from app.database import get_db
    with get_db() as db:
        tv = db.execute("SELECT token_version FROM users WHERE id = ?", (user["id"],)).fetchone()[0]
    client.cookies.set("access_token", create_token(user["id"], user["username"], user.get("role", "viewer"),
                                                    user["display_name"], tv))
    return client


@pytest.fixture
def owner_only():
    """Owner of household 1 who is NOT a server admin."""
    return _principal("owneronly", "admin", server_admin=False)


@pytest.fixture
def server_admin_viewer():
    """Server admin who is only a VIEWER of household 1."""
    return _principal("adminviewer", "viewer", server_admin=True)


@pytest.fixture
def owner_only_client(client, owner_only):
    return signed_in(client, owner_only)


@pytest.fixture
def server_admin_viewer_client(client, server_admin_viewer):
    return signed_in(client, server_admin_viewer)


@pytest.fixture
def ghost_user(monkeypatch):
    """Arm "this user is deleted after auth, before the route's write".

    Call it with the user dict to sign in as (sign the client in first). It
    patches `app.auth.identify` on the module, which AuthMiddleware and
    `join._session` both re-resolve per request (G37, G186). The wrapper runs
    the real `identify`, and when it resolves that user it deletes their row
    on a `get_db()` connection, so the foreign-key cascades fire (G149), then
    hands back the identity. The middleware and `require_role` therefore admit
    the request on the resolved dict, and the route's write meets a missing
    user. The deletion happens once: a later request by the same session is
    anonymous. `monkeypatch` undoes the patch at teardown; the row stays gone.
    """
    import app.auth as auth_mod
    from app.database import get_db

    real_identify = auth_mod.identify
    armed: set[int] = set()

    def _identify(request):
        identity = real_identify(request)
        user = identity.user
        if user and user["id"] in armed:
            armed.discard(user["id"])
            with get_db() as db:
                db.execute("DELETE FROM users WHERE id = ?", (user["id"],))
        return identity

    monkeypatch.setattr(auth_mod, "identify", _identify)

    def _arm(user):
        armed.add(user["id"])
        return user

    return _arm


@pytest.fixture
def removed_member(monkeypatch):
    """Arm "this user is removed from their library after auth, before the
    route's write".

    Used as `ghost_user`, and patched in the same place. It deletes the
    user's membership of the library the request resolved to, once, and keeps
    the `users` row and any other membership. So the request is admitted, and
    `require_live_user` passes. Arm a viewer or an editor, so that the library
    keeps an owner.
    """
    import app.auth as auth_mod
    from app.database import get_db

    real_identify = auth_mod.identify
    armed: set[int] = set()

    def _identify(request):
        identity = real_identify(request)
        user = identity.user
        if user and user["id"] in armed:
            armed.discard(user["id"])
            with get_db() as db:
                gone = db.execute(
                    "DELETE FROM household_members WHERE household_id = ? AND user_id = ?",
                    (user["household_id"], user["id"]))
                assert gone.rowcount == 1
        return identity

    monkeypatch.setattr(auth_mod, "identify", _identify)

    def _arm(user):
        armed.add(user["id"])
        return user

    return _arm


def has_bare_attribute(html: str, name: str) -> bool:
    """Is `name` an attribute in its own right, and not merely the prefix of a
    longer one?

    `assert "data-manual-add" in html` is satisfied by `data-manual-add-title`
    alone. Removing the bare hook that the click listener actually selects on
    therefore left every claiming test green while the button went inert —
    caught by mutation, not by the suite. Match the name followed by an
    attribute boundary (whitespace, `=`, `>` or `/`), never by `-` or another
    word character.
    """
    return re.search(re.escape(name) + r"(?![-\w])", html) is not None


#: The four columns that move to `user_item_state` (Households 2b, decision 2).
#: Read from the one declaration so a fifth cannot be forgotten here.
from app.household import PERSONAL_ITEM_COLUMNS as _PERSONAL  # noqa: E402


def _lowest_user_id(db):
    """The lowest-id user, or None on a database with no users."""
    row = db.execute("SELECT MIN(id) FROM users").fetchone()
    return row[0] if row else None


def _insert_item(db, title="Test Book", isbn="9780000000026", media_type="book", wishlisted=False,
                 state_user=None, with_read=True, **kwargs):
    """Insert a test item and return its ID.

    `wishlisted=True` adds the row to the wishlist after the INSERT; it is a
    keyword of this helper, not a column, so it never reaches the statement.
    `owned=0` alone is a legal "neither" state — pass `wishlisted=True`
    explicitly for a wishlist seed.

    Personal kwargs (`reading_status`, `date_started`, `date_finished`,
    `hardcover_user_book_id`, `rating`) are one reader's state, so they land in
    `user_item_state` for `state_user` — default the lowest-id user. A test
    that acts as another user (the second user in a two-user test, the bearer
    token's owner) names that user here. With no user in the database the
    helper raises: request `reader`, or a client fixture, before seeding.
    The frozen physical columns on `items` are never written.

    A `reading_status` also seeds the read behind it (`reading.fit_to_summary`):
    the app never leaves a status without that read, and Stats counts reads.
    `with_read=False` is for a test about exactly the bare-summary state.
    """
    fields = {"title": title, "isbn": isbn, "media_type": media_type, "source": "test"}
    fields.update(kwargs)
    personal = {k: fields.pop(k) for k in _PERSONAL if k in fields}
    personal = {k: v for k, v in personal.items() if v is not None}
    if personal and state_user is None:
        state_user = _lowest_user_id(db)
        if state_user is None:
            raise AssertionError(
                "_insert_item was given reading state (%s) but the database has no user "
                "to own it: request the `reader` fixture (or a client fixture) before `db`, "
                "or pass state_user=<id>." % ", ".join(sorted(personal))
            )
    cols = ", ".join(fields.keys())
    placeholders = ", ".join("?" for _ in fields)
    cursor = db.execute(f"INSERT INTO items ({cols}) VALUES ({placeholders})", list(fields.values()))
    if personal:
        _write_state(db, state_user, cursor.lastrowid, personal)
        if with_read and personal.get("reading_status"):
            from app.services import reading

            reading.fit_to_summary(db, state_user, cursor.lastrowid)
    if wishlisted:
        from app.services import lists

        lists.add(db, lists.WISHLIST, cursor.lastrowid)
    return cursor.lastrowid


COVER_BYTES = b"\xff\xd8\xff\xe0" + b"\x03" * 3000


def cover_download(*results):
    """A stand-in for a cover download (`covers.download_cover` and the like).

    Answers each result in turn, a path or None, and the last one again after
    that. With a path it also fills the caller's `into`, as the real download
    does: a path without an image stores no cover.
    """
    from unittest.mock import AsyncMock

    left = list(results)

    async def answer(*args, into=None, **kwargs):
        result = left.pop(0) if len(left) > 1 else left[0]
        if result and into is not None:
            into.content = COVER_BYTES
        return result

    return AsyncMock(side_effect=answer)


def _write_state(db, user_id, item_id, values):
    """Upsert `values` (a dict of personal columns) into one user's state row."""
    cols = list(values)
    db.execute(
        f"INSERT INTO user_item_state (user_id, item_id, {', '.join(cols)}) "
        f"VALUES (?, ?, {', '.join('?' for _ in cols)}) "
        f"ON CONFLICT(user_id, item_id) DO UPDATE SET "
        + ", ".join(f"{c} = excluded.{c}" for c in cols),
        [user_id, item_id, *values.values()],
    )


def personal_state(db, item_id, user_id=None):
    """One user's personal values for an item, as a dict.

    `user_id` defaults to the lowest-id user. Read from `user_item_state`;
    an item with no row for that user reads all None. None when the item does
    not exist.
    """
    if not db.execute("SELECT 1 FROM items WHERE id = ?", (item_id,)).fetchone():
        return None
    if user_id is None:
        user_id = _lowest_user_id(db)
    row = db.execute(
        f"SELECT {', '.join(_PERSONAL)} FROM user_item_state "
        "WHERE user_id = ? AND item_id = ?", (user_id, item_id)
    ).fetchone()
    return dict(row) if row else dict.fromkeys(_PERSONAL)


def hardcover_bound(user_id=None, hc_id=1):
    """Bind a reader to Hardcover account `hc_id`; return the keywords
    `_import_single_book_metadata` requires (`user_id`, `hc_id`).

    `user_id` defaults to the lowest-id user, creating one on a database
    with none. Written and committed on its own connection, so call it only
    after the test has committed its own seed (G48).
    """
    from app.database import get_db
    from app.services import user_settings
    if user_id is None:
        with get_db() as conn:
            user_id = _lowest_user_id(conn)
        if user_id is None:
            user_id = _create_user("hc-reader", "password123", "HC Reader", "editor")["id"]
    with get_db() as conn:
        user_settings.put(conn, user_id, "hardcover_account_id", str(hc_id))
    return {"user_id": user_id, "hc_id": hc_id}


@pytest.fixture
def reader():
    """A member of household 1 whose id is the ambient `current_user`.

    Request it before `db` in any test that drives the funnel or a reader
    service on the bare `db` fixture: the connection fixes its scope user when
    it opens (G174). Returns the user's info dict.
    """
    from app import household
    user = _create_user("reader", "password123", "Reader", "editor")
    token = household.current_user.set(user["id"])
    yield user
    household.current_user.reset(token)


def _assert_ownership_partition(db):
    """Assert no item is both owned and a wishlist member.

    `owned = 1` must never coexist with wishlist membership — the one
    coupling that survives the ownership/wishlist split. `owned = 0` with no
    membership is a legal "neither" state and this check does not touch it.
    Raw-SQL test seeds bypass the app's write funnel, so this is a fixture
    sanity check, not app-code coverage.
    """
    from app.services.lists import WISHLISTED_SQL

    rows = db.execute(
        f"SELECT i.id, i.title, i.owned FROM items i "
        f"WHERE i.owned = 1 AND {WISHLISTED_SQL}"
    ).fetchall()
    assert not rows, (
        "owned items found on the wishlist: "
        + ", ".join(f"#{r['id']} {r['title']!r} (owned={r['owned']})" for r in rows)
    )


def _insert_borrower(db, name="Test Borrower", user_id=None):
    """Insert a test borrower and return their ID.

    `user_id` links the row to an account at insertion, the one way a
    borrower is ever linked (borrow requests, design fork 4).
    """
    cursor = db.execute(
        "INSERT INTO borrowers (name, user_id) VALUES (?, ?)", (name, user_id)
    )
    return cursor.lastrowid


def _insert_borrow_request(db, item_id, requester_id, status="pending", note=None,
                           household_id=1, **kwargs):
    """Insert a borrow request and return its ID.

    `household_id` must be the item's library. Extra kwargs (`reply`,
    `decided_by`, `decided_at`, `checkout_id`) are columns.
    """
    fields = {"household_id": household_id, "item_id": item_id,
              "requester_id": requester_id, "status": status, "note": note, **kwargs}
    cursor = db.execute(
        f"INSERT INTO borrow_requests ({', '.join(fields)}) "
        f"VALUES ({', '.join('?' for _ in fields)})",
        list(fields.values()),
    )
    return cursor.lastrowid


def _insert_location(db, name="Test Location"):
    """Insert a test location and return its ID."""
    cursor = db.execute("INSERT INTO locations (name) VALUES (?)", (name,))
    return cursor.lastrowid


def _insert_foreign_location(db, name="Theirs"):
    """A location of library 2, which library 1 does not have. Returns its ID.

    The copy funnels refuse it, so a test files it on a copy with a plain
    UPDATE, as a row saved before 0.154.1 holds it.
    """
    db.execute("INSERT OR IGNORE INTO households (id, name) VALUES (2, 'Second')")
    return db.execute(
        "INSERT INTO locations (name, label, household_id) VALUES (?, ?, 2)", (name, name)
    ).lastrowid


#: Matches the ALTER statements in MIGRATIONS, so `bootstrap_sql_before` can
#: work out which columns a given cutoff has not reached yet.
_ALTER_COLUMN = re.compile(r"ALTER TABLE (\w+) ADD COLUMN (\w+)", re.I)
_CREATE_INDEX = re.compile(
    r"CREATE (?:UNIQUE )?INDEX IF NOT EXISTS (\w+)", re.I
)


def replay_entry(conn, sql) -> None:
    """Replay one MIGRATIONS entry on a raw fixture connection.

    An entry is SQL or, since Households 1b, a Python step taking the
    connection. A raw `sqlite3.connect` has foreign keys off and no TEMP
    views, so a rebuild step runs on it as it would inside the migration
    envelope. Callers keep their own `except sqlite3.OperationalError`.
    """
    if callable(sql):
        sql(conn)
    else:
        conn.execute(sql)


def bootstrap_sql_before(up_to: int) -> str:
    """`MIGRATION_TABLES` as it stood *before* migration ``up_to + 1`` (G98).

    A legacy-database fixture must be built from the bootstrap schema as it
    was before the migration under test — never from the current
    `MIGRATION_TABLES`. Running the current one first creates each table
    complete, so the numbered entry the fixture exists to exercise becomes a
    no-op and the test passes with that entry deleted.

    For a *table* the fixture simply omits the CREATE. For a *column* the trap
    is quieter and only opened up at migration 39. `_is_benign_migration_error`
    forgives `duplicate column name` for versions <= `_PRE_ATOMIC_MAX_VERSION`
    (21), and every column added to a MIGRATION_TABLES-managed table before
    that — 16-19 on `series_meta` — sat under the amnesty, so a fixture could
    run the current CREATE and the redundant ALTER was waved through. Migration
    39 (`tags.media_type`) is the first one above the line, and there the same
    fixture raises instead.

    So this strips every column added by a migration **above** `up_to`,
    derived from `MIGRATIONS` rather than listed by hand: migration 40 strips
    itself and no fixture has to be revisited.
    """
    from app.database import KEY_SPECS, MIGRATION_TABLES, MIGRATIONS

    sql = MIGRATION_TABLES
    # Households 1b: a Python step above `up_to` may have edited a
    # MIGRATION_TABLES copy (a per-household key). Reverse those first, while
    # the copy still names every column, then strip the columns below. Read
    # from the steps themselves, never a hand-kept list (decision 6).
    for version, _description, statement in MIGRATIONS:
        if version <= up_to or isinstance(statement, str):
            continue
        edit = getattr(statement, "copy_edit", None)
        table = getattr(statement, "table", None)
        if edit is None and table is not None and KEY_SPECS[table].copy_new:
            edit = (KEY_SPECS[table].copy_old, KEY_SPECS[table].copy_new)
        if edit is None:
            continue
        old, new = edit
        # Exactly once: an empty `new` is "in" any string and would replace
        # between every character, and a repeated one would put `old` back
        # twice (a retired table's marker, migration 119).
        assert new and sql.count(new) == 1, (
            f"bootstrap_sql_before({up_to}): migration {version}'s copy edit is "
            f"not in MIGRATION_TABLES exactly once, so the fixture would keep "
            f"the new key (G98)."
        )
        sql = sql.replace(new, old)
    stripped: set[str] = set()
    for version, _description, statement in MIGRATIONS:
        if version <= up_to:
            continue
        if not isinstance(statement, str):
            continue  # a Python step (a key rebuild); its reversal is below
        match = _ALTER_COLUMN.search(statement or "")
        if not match:
            continue
        table, column = match.group(1), match.group(2)
        # Only touch the column inside that table's own CREATE, so a column
        # name two tables share cannot be stripped from the wrong one.
        create = re.search(
            rf"(CREATE TABLE IF NOT EXISTS {table} \()(.*?)(\n\);)",
            sql,
            flags=re.S,
        )
        if not create:
            continue  # the table is not one MIGRATION_TABLES creates
        # A column the CREATE never carried needs no stripping: that is the
        # MIGRATIONS-only pattern (31's item_copies.position_order, 37 and
        # 38's deleted_at), where a copy in the CREATE would make the ALTER
        # raise on the fresh path instead. Only a column that IS in the body
        # has to come out.
        if not re.search(rf"\n\s*{column}\s", create.group(2)):
            continue
        # Two shapes, because the last column in a CREATE carries no trailing
        # comma: strip `\n  col ...,` normally, and `,\n  col ...` when the
        # column is last. Missing the second silently leaves the column in
        # place and the fixture stops being a legacy one at all.
        body, hits = re.subn(
            rf"\n\s*{column}\s+[^,\n]+,", "", create.group(2), count=1
        )
        if not hits:
            body, hits = re.subn(
                rf",\n\s*{column}\s+[^,\n]+(?=\n|$)", "", create.group(2), count=1
            )
        assert hits, (
            f"bootstrap_sql_before({up_to}) found {table}.{column} in its "
            f"CREATE but could not strip it, so the fixture it builds would "
            f"already have a column migration {version} is supposed to add — "
            f"the test would be vacuously green (G98)."
        )
        sql = sql[: create.start(2)] + body + sql[create.end(2) :]
        stripped.add(column)
    # An index a migration above the cutoff creates did not exist at the
    # cutoff, so its MIGRATION_TABLES line goes too — whether or not it names
    # a column just stripped (codex-M2). Kept, an index-only migration's
    # upgrade test would pass with its CREATE INDEX deleted (G98).
    for version, _description, statement in MIGRATIONS:
        if version <= up_to or not isinstance(statement, str):
            continue
        index = _CREATE_INDEX.search(statement)
        if not index:
            continue
        line = re.search(
            rf"^CREATE (?:UNIQUE )?INDEX IF NOT EXISTS {index.group(1)}\b[^\n]*\n",
            sql,
            flags=re.M,
        )
        if line:
            sql = sql[: line.start()] + sql[line.end() :]
    return sql


#: Every marker string the `two_households` fixture writes into household 1.
#: A household-2 response carrying any of them is a leak.
H1_MARKERS = (
    "MARKH1ITEM", "MARKH1LOC", "MARKH1TAG", "MARKH1BOR", "MARKH1SERIES",
    "MARKH1AUTHOR", "MARKH1PUB", "MARKH1NOTE", "MARKH1LINK", "MARKH1AUDIT",
    "MARKH1KOMGA", "MARKH1ROMM", "MARKH1MBID", "MARKH1INVITE", "MARKH1REQ",
    "MARKH1ENTRY", "MARKH1SEARCH", "MARKH1FILL", "MARKH1FILLSHELF", "MARKH1FILLCODE",
    "MARKH1BC",  # a copy barcode; seeded since 09188b4a, never in the census
    "MARKH1LENDER",  # who lent the library an item (#368)
    "MARKH1ARTICLE",  # an article of an issue (#312)
    "MARKH1READER",  # a managed reader's name (managed readers, T9)
)


@pytest.fixture
def two_households(client):
    """Household 2 with an admin of its own, and one row of every tenant kind
    in each household (Households 1a, T14).

    Distinct ISBNs, UPCs and names throughout, so each assertion reads one row.
    Everything is committed before the first request (G48), and created before
    any cookie is cleared: the client fixtures share one TestClient (G173).
    Returns `{"client": <household-2 admin client>, "h1": {kind: id}, "h2": ...}`;
    each `{kind: id}` carries its own library's id as `"library"` (Households 2a).
    """
    from app import household as household_mod
    from app.auth import create_token
    from app.database import get_db
    from app.services import covers as covers_mod

    ids = {}
    with household_mod.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        for hid, tag in ((1, "H1"), (2, "H2")):
            n = hid * 10
            k = {"library": hid}
            k["location"] = db.execute(
                "INSERT INTO locations (name, label, household_id) VALUES (?, ?, ?) RETURNING id",
                (f"MARK{tag}LOC", f"MARK{tag}LOC", hid)).fetchone()[0]
            k["item"] = db.execute(
                "INSERT INTO items (title, isbn, authors, series_name, notes, location_id, "
                "media_type, household_id) VALUES (?, ?, ?, ?, ?, ?, 'book', ?) RETURNING id",
                (f"MARK{tag}ITEM", f"97890007000{n:02d}", f"MARK{tag}AUTHOR", f"MARK{tag}SERIES",
                 f"MARK{tag}NOTE", k["location"], hid)).fetchone()[0]
            k["other_item"] = db.execute(
                "INSERT INTO items (title, upc, household_id) VALUES (?, ?, ?) RETURNING id",
                (f"MARK{tag}LINK", f"0000007000{n:02d}", hid)).fetchone()[0]
            k["copy"] = db.execute(
                "INSERT INTO item_copies (item_id, copy_number, is_primary, location_id, copy_barcode) "
                "VALUES (?, 1, 1, ?, ?) RETURNING id",
                (k["item"], k["location"], f"MARK{tag}BC")).fetchone()[0]
            k["tag"] = db.execute(
                "INSERT INTO tags (name, household_id) VALUES (?, ?) RETURNING id",
                (f"MARK{tag}TAG", hid)).fetchone()[0]
            db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (k["item"], k["tag"]))
            db.execute("INSERT INTO series_tags (household_id, series_name, tag_id) VALUES (?, ?, ?)",
                       (hid, f"MARK{tag}SERIES", k["tag"]))
            k["borrower"] = db.execute(
                "INSERT INTO borrowers (name, household_id) VALUES (?, ?) RETURNING id",
                (f"MARK{tag}BOR", hid)).fetchone()[0]
            k["checkout"] = db.execute(
                "INSERT INTO checkouts (item_id, borrower_id, due_date) "
                "VALUES (?, ?, date('now', '-60 days')) RETURNING id",
                (k["item"], k["borrower"])).fetchone()[0]
            k["borrowing"] = db.execute(
                "INSERT INTO borrowings (item_id, lender, borrowed_on, due_date) "
                "VALUES (?, ?, date('now'), date('now', '+300 days')) RETURNING id",
                (k["other_item"], f"MARK{tag}LENDER")).fetchone()[0]
            db.execute("INSERT INTO series_meta (name, description, household_id) VALUES (?, ?, ?)",
                       (f"MARK{tag}SERIES", f"MARK{tag}NOTE", hid))
            k["watch"] = db.execute(
                "INSERT INTO release_watches (series_name, household_id) VALUES (?, ?) RETURNING id",
                (f"MARK{tag}SERIES", hid)).fetchone()[0]
            k["release"] = db.execute(
                "INSERT INTO upcoming_releases (watch_id, hc_book_id, title) VALUES (?, ?, ?) RETURNING id",
                (k["watch"], 9000 + n, f"MARK{tag}ITEM upcoming")).fetchone()[0]
            k["audit"] = db.execute(
                "INSERT INTO audit_sessions (scope, location_name, notes, location_id, household_id) "
                "VALUES ('location', ?, ?, ?, ?) RETURNING id",
                (f"MARK{tag}LOC", f"MARK{tag}AUDIT", k["location"], hid)).fetchone()[0]
            db.execute("INSERT INTO valuation_history (total_value, priced_count, household_id) "
                       "VALUES (?, 1, ?)", (7000 + n, hid))
            db.execute("INSERT INTO scan_log (isbn, result, item_id, household_id) VALUES (?, 'added', ?, ?)",
                       (f"97890007000{n:02d}", k["item"], hid))
            k["link"] = db.execute(
                "INSERT INTO share_links (token, scope, label, household_id) VALUES (?, 'collection', ?, ?) RETURNING id",
                (f"tok-{tag}", f"MARK{tag}NOTE", hid)).fetchone()[0]
            author = db.execute("INSERT INTO authors (name, name_key) VALUES (?, ?) RETURNING id",
                                (f"MARK{tag}AUTHOR", f"mark{tag.lower()}author")).fetchone()[0]
            db.execute("INSERT INTO item_authors (item_id, author_id, position) VALUES (?, ?, 0)",
                       (k["item"], author))
            k["publication"] = db.execute(
                "INSERT INTO periodical_publications (title, household_id) VALUES (?, ?) RETURNING id",
                (f"MARK{tag}PUB", hid)).fetchone()[0]
            mag = db.execute(
                "INSERT INTO items (title, media_type, household_id) VALUES (?, 'magazine', ?) RETURNING id",
                (f"MARK{tag}PUB issue", hid)).fetchone()[0]
            db.execute("INSERT INTO periodical_issues (item_id, publication_id) VALUES (?, ?)",
                       (mag, k["publication"]))
            # Integrations configured, so their handlers reach the holding
            # rather than short-circuiting on "not set up" (diff review M2).
            path = covers_mod.store_cover(f"{k['item']}.jpg", b"\xff\xd8\xff\xe0" + b"\x02" * 3000)
            db.execute("UPDATE items SET cover_path = ? WHERE id = ?", (path, k["item"]))
            db.execute("INSERT INTO komga_records (komga_id, item_id, library_id, kind) "
                       "VALUES (?, ?, 'lib', 'comic')", (f"MARK{tag}KOMGA", k["item"]))
            db.execute("INSERT INTO kavita_records (chapter_id, item_id, library_id, series_id) "
                       "VALUES (?, ?, 1, 1)", (hid, k["item"]))
            db.execute("INSERT INTO romm_records (romm_id, item_id, platform_id) VALUES (?, ?, 'snes')",
                       (f"MARK{tag}ROMM", k["item"]))
            db.execute("INSERT INTO music_releases (item_id, musicbrainz_release_id) VALUES (?, ?)",
                       (k["item"], f"MARK{tag}MBID"))
            # An unused invite per library (T10), labelled so a leak shows.
            k["invite"] = db.execute(
                "INSERT INTO household_invites (household_id, token_hash, role, label, expires_at) "
                "VALUES (?, ?, 'member', ?, datetime('now', '+5 days')) RETURNING id",
                (hid, f"census-hash-{tag}", f"MARK{tag}INVITE")).fetchone()[0]
            ids[hid] = k
        for key, value in (("komga_url", "https://komga.example"),
                           ("kavita_url", "https://kavita.example"), ("romm_url", "https://romm.example")):
            db.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                       "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
    admin = _create_user("h1admin", "password123", "H1 Admin", "admin")
    second = _create_user("h2admin", "password123", "H2 Admin", "admin")
    with get_db() as db:
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (second["id"],))
    client.cookies.set("access_token", create_token(
        second["id"], second["username"], second["role"], second["display_name"]))
    # Each library's member id (T10): its own admin, who sits in it alone.
    ids[1]["member"], ids[2]["member"] = admin["id"], second["id"]
    # A read belongs to its reader (Households 2b), and the users are made
    # only now, after the library rows above.
    with get_db() as db:
        for hid, user, tag in ((1, admin, "H1"), (2, second, "H2")):
            # A read of its item, owned by that library's admin: the read
            # routes' {read_id} (codex-R6). Closed, so it leaves the open-read
            # index free for anything a census request opens.
            ids[hid]["read"] = db.execute(
                "INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
                "VALUES (?, ?, '2020-01-01', '2020-02-01', 'finished') RETURNING id",
                (user["id"], ids[hid]["item"])).fetchone()[0]
            # A journal entry on that read: the entry routes' {entry_id}
            # (reading journal, plan R2). Physical, as the read above is.
            ids[hid]["entry"] = db.execute(
                "INSERT INTO reading_entries (read_id, entered_on, body) "
                "VALUES (?, '2020-01-15', ?) RETURNING id",
                (ids[hid]["read"], f"MARK{tag}ENTRY")).fetchone()[0]
            # One queue row per library: its marker item, its member, so
            # every census test sees the table (Up Next).
            db.execute(
                "INSERT INTO user_up_next (user_id, item_id, position) VALUES (?, ?, 1)",
                (user["id"], ids[hid]["item"]))
            # The library's packing list: its marker item, packed.
            db.execute("INSERT INTO trip_items (item_id, household_id, packed) VALUES (?, ?, 1)",
                       (ids[hid]["item"], hid))
            # One article in the contents of its marker item (`{article_id}`).
            ids[hid]["article"] = db.execute(
                "INSERT INTO item_contents (household_id, item_id, position, title, search_text) "
                "VALUES (?, ?, 1, ?, ?) RETURNING id",
                (hid, ids[hid]["item"], f"MARK{tag}ARTICLE", f" mark{tag.lower()}article ")).fetchone()[0]
            # One saved search per library, owned by that library's admin:
            # the search routes' {search_id}.
            ids[hid]["search"] = db.execute(
                "INSERT INTO saved_searches (household_id, user_id, name, query) "
                "VALUES (?, ?, ?, 'q=census&sort=newest') RETURNING id",
                (hid, user["id"], f"MARK{tag}SEARCH")).fetchone()[0]
            # One Shelf Fill session per library with a put-aside entry: the
            # session routes' {session_id} and {fill_entry_id}.
            ids[hid]["fill_session"] = db.execute(
                "INSERT INTO fill_sessions (household_id, name, location_name, started_by) "
                "VALUES (?, ?, ?, ?) RETURNING id",
                (hid, f"MARK{tag}FILL", f"MARK{tag}FILLSHELF", user["id"])).fetchone()[0]
            ids[hid]["fill_entry"] = db.execute(
                "INSERT INTO fill_entries (household_id, session_id, request_key, barcode, "
                "result, scanned_by) VALUES (?, ?, ?, ?, 'deferred', ?) RETURNING id",
                (hid, ids[hid]["fill_session"], f"census-key-{tag}-aaaa", f"MARK{tag}FILLCODE",
                 user["id"])).fetchone()[0]
    # A managed reader per library, guarded by that library's admin: the
    # reader routes' {reader_id} (managed readers, T9). Named with a marker,
    # so a Readers card that showed another library's reader would leak it.
    for hid, user, tag in ((1, admin, "H1"), (2, second, "H2")):
        ids[hid]["reader"] = _create_reader(f"MARK{tag}READER", household_id=hid,
                                            guardians=(user["id"],))
    # A pending borrow request per library, each from a viewer of that library
    # alone. Not either admin, and not a member of both: /borrowing shows a
    # requester their own rows from every library, which the walk would read
    # as a leak.
    requesters = {hid: _create_user(f"h{hid}req", "password123", f"H{hid} Requester", "viewer")
                  for hid in (1, 2)}
    with household_mod.household_scope(None), get_db() as db:
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?",
                   (requesters[2]["id"],))
        for hid, tag in ((1, "H1"), (2, "H2")):
            ids[hid]["borrow_request"] = _insert_borrow_request(
                db, ids[hid]["item"], requesters[hid]["id"], note=f"MARK{tag}REQ", household_id=hid)
    return {"client": client, "h1": ids[1], "h2": ids[2], "h1_admin": admin}


#: What household 1 holds in the `shared_keys` fixture: one of each keyed thing.
SHARED = {
    "isbn": "9789000800018",
    "upc": "012345678905",
    "location": "SharedShelf",
    "tag": "SharedTag",
    "borrower": "Shared Pat",
    "series": "Shared Saga",
    "watch": "Shared Watch Saga",
    "periodical": "977016173700805",
    "copy_barcode": "SHARED-COPY-1",
    "mbid": "shared-mb-release-1",
    "secret": "SharedSecretTitle",
}


@pytest.fixture
def shared_keys(client):
    """Household 2 with an admin of its own, and household 1 holding one of
    each keyed thing (Households 1b, T11): an ISBN, a UPC, a location, a tag,
    a borrower, a series with metadata, a release watch and a periodical ISSN,
    plus a copy barcode and a MusicBrainz release (both still global).

    Household 2 owns a plain item, a book in each watched/described series and
    nothing else. Everything is committed before the first request (G48) and
    created before any cookie is cleared (G173). Returns the SHARED values plus
    `client` (household 2's admin) and `h2_item` (its plain item id).
    """
    from app import household as household_mod
    from app.auth import create_token
    from app.database import get_db
    from app.services import periodicals as periodicals_svc
    from app.services import upc as upc_svc

    s = SHARED
    serial = periodicals_svc.parse_barcode(s["periodical"])
    with household_mod.household_scope(None), get_db() as db:
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        db.execute(
            "INSERT INTO items (title, isbn, media_type, household_id) VALUES (?, ?, 'book', 1)",
            (s["secret"] + " isbn", s["isbn"]))
        db.execute(
            "INSERT INTO items (title, upc, media_type, household_id) VALUES (?, ?, 'dvd', 1)",
            (s["secret"] + " upc", upc_svc.normalize_upc(s["upc"])))
        db.execute("INSERT INTO locations (name, label, household_id) VALUES (?, ?, 1)",
                   (s["location"], s["location"]))
        db.execute("INSERT INTO tags (name, household_id) VALUES (?, 1)", (s["tag"],))
        db.execute("INSERT INTO borrowers (name, household_id) VALUES (?, 1)", (s["borrower"],))
        db.execute("INSERT INTO series_meta (name, description, household_id) VALUES (?, ?, 1)",
                   (s["series"], s["secret"] + " description"))
        db.execute("INSERT INTO release_watches (series_name, household_id) VALUES (?, 1)",
                   (s["watch"],))
        db.execute("INSERT INTO periodical_publications (title, issn, household_id) VALUES (?, ?, 1)",
                   (s["secret"] + " pub", serial.issn))
        holder = db.execute(
            "INSERT INTO items (title, household_id) VALUES (?, 1) RETURNING id",
            (s["secret"] + " holder",)).fetchone()[0]
        db.execute("INSERT INTO item_copies (item_id, copy_number, is_primary, copy_barcode) "
                   "VALUES (?, 1, 1, ?)", (holder, s["copy_barcode"]))
        db.execute("INSERT INTO music_releases (item_id, musicbrainz_release_id) VALUES (?, ?)",
                   (holder, s["mbid"]))
        h2_item = db.execute(
            "INSERT INTO items (title, household_id) VALUES ('H2 plain', 2) RETURNING id").fetchone()[0]
        for series in (s["series"], s["watch"]):
            db.execute("INSERT INTO items (title, series_name, household_id) VALUES (?, ?, 2)",
                       (f"H2 {series}", series))
    second = _create_user("sharedadmin2", "password123", "H2 Admin", "admin")
    with get_db() as db:
        db.execute("UPDATE household_members SET household_id = 2 WHERE user_id = ?", (second["id"],))
    client.cookies.set("access_token", create_token(
        second["id"], second["username"], second["role"], second["display_name"]))
    return {**s, "client": client, "h2_item": h2_item, "holder": holder}
