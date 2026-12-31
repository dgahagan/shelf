"""Turning finished sharing on changes one page for owners and members, and
nothing for anyone else (finished-by, T7; design contracts 4 and 5).

A person whose display name is a marker has finished an item. Every surface is
read twice, then they turn sharing on, and every surface is read again:

1. **The walk.** Every parameterless GET in the route table and every GET keyed
   only by `item_id`, as a page load and as an htmx request, with the CSV and
   each file of the archive among them. As an owner, a member and the sharer,
   only the item page may change, and for the sharer their Account page. As a
   viewer, on the share pages and with an owner's API token, nothing may.
2. **The census.** In `app/`, only `app/database.py` (the view) and
   `app/services/membership.py` name `finished_by_live`, and only
   `app/routers/pages.py` calls `finished_by`. The walk cannot fill in every
   route's parameters, so this is what covers the rest: a new reader is red.
3. **The log.** Turning it on writes no row that names the person or the item.

**Surfaces that change by themselves** (a random pick, the log) differ between
the two walks before the switch. Those are compared on how often they show the
marker and "Finished by", and the surfaces that matter most are asserted not to
be among them. Known clock fields are removed first, because two walks within
one second would hide them.

**Exempt:** `/api/settings/backup`, the raw database for a server admin, which
holds every table, and `*/stream` routes, long-running jobs that the census
covers. Both as in `test_gift_secrecy.py`, the model for this file.

One `TestClient` (G173); seeds commit first (G48); English with
`SHELF_I18N=off` (G166); `app.main` is imported inside functions (G14).
"""

import ast
import io
import json
import logging
import re
import zipfile
from pathlib import Path

import pytest
import respx

from app import config, household
from app.database import get_db
from app.services import api_tokens
from tests.conftest import _create_user, _insert_item, signed_in

#: The sharer's display name: text no other row or page carries.
MARKER = "Zebulon Bookfinisher"
LINE = "Finished by"
TITLE = "Quodlibet Teakettle Almanac"
SWITCH = "/api/account/share-finished/1"

EXEMPT = {"/api/settings/backup"}
#: Answers with a whole-second time in them, and the field that holds it.
CLOCKS = {"/api/store/data": "generated_at", "/api/v1/stats": "generated_at"}

COVER = b"\xff\xd8\xff\xe0 a cover"

SHELF = Path(__file__).resolve().parent.parent
HX = {"HX-Request": "true"}


@pytest.fixture(autouse=True)
def _english(monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "off")


@pytest.fixture(autouse=True)
def _no_waits(monkeypatch):
    """The cover searches back off after each mocked 503; do not wait for it."""
    async def no_sleep(_seconds):
        return None
    monkeypatch.setattr("app.services.outbound._sleep", no_sleep)


@pytest.fixture
def world(client, db):
    people = {
        "owner": _create_user("owner", "password123", "Owner Person", "admin"),
        "member": _create_user("member", "password123", "Member Person", "editor"),
        "viewer": _create_user("viewer", "password123", "Viewer Person", "viewer"),
        "sharer": _create_user("zebulon", "password123", MARKER, "editor"),
    }
    item = _insert_item(db, title=TITLE, isbn="9780000000111", owned=1, wishlisted=False,
                        authors="Ada Writer", series_name="Teakettles", series_position=1)
    wish = _insert_item(db, title=f"{TITLE} II", isbn="9780000000128", owned=0, wishlisted=True)
    db.execute("UPDATE items SET cover_path = ? WHERE id = ?", (f"covers/{item}.jpg", item))
    config.COVERS_DIR.mkdir(parents=True, exist_ok=True)
    (config.COVERS_DIR / f"{item}.jpg").write_bytes(COVER)
    token = api_tokens.create(db, people["owner"]["id"], "script", household_id=1)["token"]
    db.commit()
    world = {"people": people, "item": item, "wish": wish,
             "bearer": {"Authorization": f"Bearer {token}"}}
    # Finished before the first walk, so that only the switch comes between.
    for item_id in (item, wish):
        assert _as(client, world, "sharer").post(
            f"/api/items/{item_id}/reading-status", data={"status": "read"}).status_code == 200
    # One link of each scope, made once: another would show on /settings.
    _as(client, world, "owner")
    for scope in ("collection", "wishlist"):
        assert client.post("/api/share", data={"scope": scope, "label": scope},
                           follow_redirects=False).status_code == 303
    with household.household_scope(None), get_db() as conn:
        world["links"] = [f"/share/{r[0]}" for r in conn.execute("SELECT token FROM share_links ORDER BY id")]
    assert len(world["links"]) == 2
    return world


def _as(client, world, who):
    client.cookies.delete("access_token")  # keep the pre-seeded CSRF cookie
    return signed_in(client, world["people"][who])


def _turn_on(client, world):
    assert _as(client, world, "sharer").post(SWITCH, data={"on": "1"}).json()["ok"] is True


# --- 1. the walk ----------------------------------------------------------------


def _gets():
    """Every GET path without parameters, or keyed only by `item_id`."""
    from app.main import app

    for route in app.routes:
        if getattr(route, "endpoint", None) is None or "GET" not in (route.methods or ()):
            continue
        path = route.path
        params = {p.split(":")[0] for p in re.findall(r"\{([^}]+)\}", path)}
        if path in EXEMPT or path.endswith("/stream"):
            continue
        if params <= {"item_id"}:
            yield path


def _text(path, resp):
    """What the answer says, without its clock. A zip is its files' text."""
    if resp.headers.get("content-type", "").startswith("application/zip"):
        files = {}
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            for name in zf.namelist():
                files[name] = zf.read(name).decode("utf-8", "replace")
        manifest = json.loads(files["manifest.json"])
        del manifest["exported_at"]
        files["manifest.json"] = json.dumps(manifest)
        return "\n".join(f"{name}\n{text}" for name, text in files.items())
    if resp.headers.get("content-type", "").startswith("image/"):
        return resp.content.hex()
    if path in CLOCKS and resp.status_code == 200:
        answer = resp.json()
        del answer[CLOCKS[path]]
        return json.dumps(answer)
    return resp.text


def _walk(client, world, who):
    """{surface: (status, text)} for every surface `who` can ask for, with the
    network off. `who` is a person, or None for the share pages and the token."""
    seen = {}

    def read(name, path, url, **kwargs):
        resp = client.get(url, follow_redirects=False, **kwargs)
        seen[name] = (resp.status_code, _text(path, resp))

    with respx.mock(assert_all_called=False) as mock:
        mock.route().respond(503)
        if who is None:
            client.cookies.delete("access_token")
            for n, link in enumerate(world["links"]):
                read(f"share {n}", link, link)
            for path in _gets():
                if path.startswith("/api/v1/"):
                    url = path.replace("{item_id}", str(world["item"]))
                    read(f"token {url}", path, url, headers=world["bearer"])
            # The owner's own browser on a share page is still the public.
            _as(client, world, "owner")
            for n, link in enumerate(world["links"]):
                read(f"owner on share {n}", link, link)
            return seen
        _as(client, world, who)
        for path in _gets():
            url = path.replace("{item_id}", str(world["item"]))
            read(url, path, url)
            read(f"hx {url}", path, url, headers=HX)
    return seen


def _traces(answer):
    return answer[0], answer[1].count(MARKER), answer[1].count(LINE)


WHO = ("owner", "member", "sharer", "viewer", None)


def test_turning_it_on_changes_the_item_page_and_nothing_else(client, world):
    first = {who: _walk(client, world, who) for who in WHO}
    second = {who: _walk(client, world, who) for who in WHO}
    _turn_on(client, world)
    after = {who: _walk(client, world, who) for who in WHO}

    page = f"/item/{world['item']}"
    exports = ("/api/export/csv", "/api/export/archive")

    # The controls: the walk reached what it claims to, and the item is there.
    for who in ("owner", "member", "sharer"):
        assert len(after[who]) > 120, len(after[who])
        for url in (page, "/browse", "/api/store/data"):
            status, text = after[who][url]
            assert status == 200 and TITLE in text, (who, url, status)
    for url in exports:
        status, text = after["owner"][url]
        assert status == 200 and TITLE in text, (url, status)
    assert after["viewer"][page][0] == 200 and TITLE in after["viewer"][page][1]
    v1 = f"token /api/v1/items/{world['item']}"
    with_title = {"token /api/v1/items", v1, "token /api/v1/series", "share 0",
                  "share 1", "owner on share 0", "owner on share 1"}
    without = {f"{v1}/cover", *(f"token /api/v1/{n}" for n in
                                ("stats", "loans", "upcoming", "openapi.json",
                                "locations", "token", "borrowers"))}
    assert with_title | without == set(after[None])
    for name, (status, text) in after[None].items():
        # Borrowers answer a write token only; the walk's token reads.
        expected = 403 if name.endswith("/borrowers") else 200
        assert status == expected and (TITLE in text) == (name in with_title), (name, status)
    assert after[None][f"{v1}/cover"][1] == COVER.hex()

    may_change = {who: {page, f"hx {page}"} for who in ("owner", "member", "sharer")}
    may_change["sharer"] |= {"/account", "hx /account"}
    problems, moving = [], set()
    for who, seen in after.items():
        for url, answer in seen.items():
            before = second[who][url]
            if url in may_change.get(who, ()):
                continue
            if first[who][url] != before:
                moving.add(url)
                if _traces(answer) not in (_traces(before), _traces(first[who][url])):
                    problems.append(f"{who} {url}: shows {_traces(answer)}, was {_traces(before)}")
            elif answer != before:
                problems.append(f"{who} {url}: changed")
    assert not problems, "\n".join(problems)

    # Nothing important was excused as a page that moves by itself.
    important = {page, "/browse", "/api/items/search", "/api/store/data", "/api/v1/stats", "/",
                 "/stats", *exports, *after[None]}
    assert not moving & (important | {f"hx {url}" for url in important}), sorted(moving)
    assert len(moving) < 12, sorted(moving)

    # And the one change is the name, for the people it is meant for.
    for who in ("owner", "member", "sharer"):
        for url in (page, f"hx {page}"):
            assert f"{LINE} {MARKER}" not in second[who][url][1]
            assert f"{LINE} {MARKER}" in after[who][url][1]
    for who in ("viewer", None):
        assert not any(LINE in text for _status, text in after[who].values())


# --- 2. the census --------------------------------------------------------------


def _code_strings(tree):
    """Every string literal except docstrings: what a query can be built from."""
    docs = {id(n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
            and isinstance(n.value, str) and id(n) not in docs]


def _calls(tree, name):
    return sum(1 for n in ast.walk(tree) if isinstance(n, ast.Call)
               and name in (getattr(n.func, "id", None), getattr(n.func, "attr", None)))


def test_one_query_reads_the_view_and_one_route_asks_for_it():
    readers, callers = {}, {}
    for f in sorted((SHELF / "app").rglob("*")):
        if "__pycache__" in f.parts or f.suffix not in (".py", ".html"):
            continue
        rel, source = str(f.relative_to(SHELF)), f.read_text(encoding="utf-8")
        if f.suffix == ".html":
            texts = [re.sub(r"{#.*?#}", "", source, flags=re.S)]  # a comment reads nothing (G53)
        else:
            tree = ast.parse(source)
            texts = _code_strings(tree)
            if count := _calls(tree, "finished_by"):
                callers[rel] = count
        if count := sum(t.count("finished_by_live") for t in texts):
            readers[rel] = count
    # The view itself, and the one query: a second one in either file counts too.
    assert readers == {"app/database.py": 1, "app/services/membership.py": 1}
    assert callers == {"app/routers/pages.py": 1}


# --- 3. the log -------------------------------------------------------------------


def test_the_switch_writes_no_log_line_naming_the_person_or_the_item(client, world, caplog):
    caplog.set_level(logging.INFO, logger="app")
    with household.household_scope(None), get_db() as db:
        last = db.execute("SELECT COALESCE(MAX(id), 0) FROM log_entries").fetchone()[0]
    _turn_on(client, world)
    assert _as(client, world, "sharer").post(SWITCH).json()["ok"] is True
    # The control: an INFO line does reach log_entries in this test (G170).
    logging.getLogger("app.finished_by_control").info("control line")
    with household.household_scope(None), get_db() as db:
        rows = [r[0] for r in db.execute(
            "SELECT message FROM log_entries WHERE id > ? ORDER BY id", (last,))]
    assert "control line" in rows, rows
    assert not [m for m in rows if MARKER in m or TITLE in m or "zebulon" in m], rows
