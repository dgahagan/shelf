"""The household never sees a gift claim (gift wishlists, T11; design contract 1).

A gifter (a viewer of library 1 whose owner allowed them to see gift ideas)
claims a wishlisted item. Then the owner and a member walk every surface they
can reach, and no claim shows anywhere:

1. **The walk.** Every parameterless GET in the route table, every GET keyed
   only by `item_id` (filled with the claimed item), the CSV export, the
   archive export (each file of the zip), API v1 under the owner's token and
   the wishlist share page. The gifter's display name is a marker no other
   text carries, so "absent" means the claim did not reach the page. Two
   surfaces list every member by name, so the marker is there before any
   claim: `/library/sharing` and `/api/users`. Each is compared before and
   after the claim instead, and must not change.
2. Owner and member get the unknown-path 404 on `/gifts` and both POSTs.
3. **The census.** Only `app/database.py` (the schema and the view) and
   `app/services/gifts.py` name the claims table or view in `app/`. A new
   reader must come through `gifts.py`, which serves gifters only.
4. **The log.** No `log_entries` row written by the claim names the gifter or
   the item. The `app` logger runs at INFO for that test (G170), and a control
   line proves an INFO row does land.

**Exempt from the walk, and why:**

- `/api/settings/backup`: the raw database file, for a server admin. It holds
  every table, the claims table included. That is the documented residual
  (T12, `docs/upgrading-and-backups.md`), not an app read surface.
- `*/stream` routes: long-running job streams (sync, backfill, valuation).
  They read no claims; the census (3) is what proves that, structurally.

One `TestClient` (G173): users are created first and each request re-signs.
Seeds commit before the first request (G48). English with `SHELF_I18N=off`
(G166). `app` is imported inside functions only (G14).
"""

import ast
import io
import logging
import re
import zipfile
from pathlib import Path

import pytest
import respx

from app import household
from app.database import get_db
from app.services import api_tokens
from tests.conftest import _create_user, _insert_item, signed_in

#: The gifter's display name: text no other row or page carries.
MARKER = "Zebulon Giftwright"
CLAIM_TEXT = "Claimed by"
TITLE = "Quodlibet Teakettle Almanac"

#: Surfaces that list every member by name. Compared before and after.
COMPARED = {
    "/library/sharing": "the members card names every member",
    "/api/users": "the server's user list names every user (codex-R9)",
}
#: Surfaces never walked (see the module docstring).
EXEMPT = {"/api/settings/backup"}

SHELF = Path(__file__).resolve().parent.parent
HX = {"HX-Request": "true"}


@pytest.fixture(autouse=True)
def _english(monkeypatch):
    monkeypatch.setenv("SHELF_I18N", "off")


@pytest.fixture
def world(client, db):
    people = {
        "owner": _create_user("owner", "password123", "Owner Person", "admin"),
        "member": _create_user("member", "password123", "Member Person", "editor"),
        "gifter": _create_user("gifter", "password123", MARKER, "viewer"),
    }
    item = _insert_item(db, title=TITLE, isbn="9780000000111", owned=0, wishlisted=True)
    token = api_tokens.create(db, people["owner"]["id"], "script", household_id=1)["token"]
    db.commit()
    with household.household_scope(None), get_db() as conn:
        conn.execute("UPDATE household_members SET can_see_wishlist = 1 "
                     "WHERE household_id = 1 AND user_id = ?", (people["gifter"]["id"],))
        conn.commit()
    return {"people": people, "item": item, "bearer": {"Authorization": f"Bearer {token}"}}


def _as(client, world, who):
    client.cookies.delete("access_token")  # keep the pre-seeded CSRF cookie
    return signed_in(client, world["people"][who])


def _claim(client, world):
    resp = _as(client, world, "gifter").post(
        f"/api/gifts/{world['item']}/claim", headers=HX, follow_redirects=False)
    assert resp.status_code == 200 and f"{CLAIM_TEXT} you" in resp.text
    with household.household_scope(None), get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM wishlist_claims").fetchone()[0] == 1


# --- 1. the walk --------------------------------------------------------------


def _gets():
    """(path, keyed) for every GET the walk reaches: parameterless, or keyed
    only by `item_id`."""
    from app.main import app

    for route in app.routes:
        if getattr(route, "endpoint", None) is None or "GET" not in (route.methods or ()):
            continue
        path = route.path
        params = {p.split(":")[0] for p in re.findall(r"\{([^}]+)\}", path)}
        if path in EXEMPT or path.endswith("/stream"):
            continue
        if not params:
            yield path
        elif params == {"item_id"}:
            yield path


def _texts(resp):
    """The response's text; a zip yields the text of every file in it."""
    if resp.headers.get("content-type", "").startswith("application/zip"):
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            return "\n".join(zf.read(n).decode("utf-8", "replace") for n in zf.namelist())
    return resp.text


def _walk(client, world, who):
    """{surface: text} for every surface `who` can reach, network mocked off."""
    seen = {}
    with respx.mock(assert_all_called=False) as mock:
        mock.route().respond(503)
        _as(client, world, who)
        for path in _gets():
            url = path.replace("{item_id}", str(world["item"]))
            seen[url] = (lambda r: (r.status_code, _texts(r)))(client.get(url, follow_redirects=False))
        if who == "owner":
            for url in ("/api/v1/items", f"/api/v1/items/{world['item']}"):
                r = client.get(url, headers=world["bearer"], follow_redirects=False)
                seen[f"token {url}"] = (r.status_code, r.text)
    return seen


def _share_page(client, world):
    _as(client, world, "owner")
    resp = client.post("/api/share", data={"scope": "wishlist", "label": "Wishes"},
                       follow_redirects=False)
    assert resp.status_code == 303
    with household.household_scope(None), get_db() as db:
        token = db.execute("SELECT token FROM share_links ORDER BY id DESC LIMIT 1").fetchone()[0]
    client.cookies.delete("access_token")
    page = client.get(f"/share/{token}")
    assert page.status_code == 200 and TITLE in page.text  # the control: the wish is listed
    return page.text


def test_the_owner_and_a_member_see_no_claim_anywhere(client, world):
    before = {who: _walk(client, world, who) for who in ("owner", "member")}
    _claim(client, world)
    after = {who: _walk(client, world, who) for who in ("owner", "member")}

    # The controls: the walk reached the surfaces it names, the item is on
    # some of them, and the archive and CSV were read as an owner.
    owner = after["owner"]
    assert len(owner) > 60, len(owner)
    assert owner["/api/export/archive"][0] == 200 and TITLE in owner["/api/export/archive"][1]
    assert owner["/api/export/csv"][0] == 200 and TITLE in owner["/api/export/csv"][1]
    assert owner["token /api/v1/items"][0] == 200 and TITLE in owner["token /api/v1/items"][1]
    assert owner[f"/item/{world['item']}"][0] == 200 and TITLE in owner[f"/item/{world['item']}"][1]
    assert owner["/logs"][0] == 200  # the owner is also the server admin
    for path in COMPARED:
        assert MARKER in before["owner"][path][1], f"control: {path} names the gifter"

    problems = []
    for who, seen in after.items():
        for url, (status, text) in seen.items():
            if url in COMPARED:
                if (status, text) != before[who][url]:
                    problems.append(f"{who} {url}: changed after the claim")
            elif MARKER in text or CLAIM_TEXT in text:
                problems.append(f"{who} {url} ({status}): shows the claim")
    share = _share_page(client, world)
    if MARKER in share or CLAIM_TEXT in share:
        problems.append("share page: shows the claim")
    assert not problems, "\n".join(problems)


# --- 2. the gift routes are an unknown path to the household --------------------


@pytest.mark.parametrize("who", ["owner", "member"])
def test_the_gift_routes_are_an_unknown_path_to_the_household(client, world, who):
    _claim(client, world)
    _as(client, world, who)
    unknown = client.get("/no-such-page-anywhere")
    answers = [client.get("/gifts")] + [
        client.post(f"/api/gifts/{world['item']}/{action}", headers=HX, follow_redirects=False)
        for action in ("claim", "release")]
    for resp in answers:
        assert (resp.status_code, resp.text) == (404, unknown.text)


# --- 3. the census ----------------------------------------------------------------


def _code_strings(source):
    """Every string literal in a module except docstrings and comments: the
    text a query can be built from."""
    tree = ast.parse(source)
    docs = {id(n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
            and isinstance(n.value, str) and id(n) not in docs]


def test_only_the_gift_service_and_the_schema_name_the_claims():
    """Prose may mention the table (`live_user.py`, the gift router's
    docstring); only code that can build a query counts."""
    hits = set()
    for f in (SHELF / "app").rglob("*"):
        if "__pycache__" in f.parts:
            continue
        if f.suffix == ".py":
            texts = _code_strings(f.read_text(encoding="utf-8"))
        elif f.suffix == ".html":
            texts = [f.read_text(encoding="utf-8")]
        else:
            continue
        if any("wishlist_claims" in t for t in texts):
            hits.add(str(f.relative_to(SHELF)))
    assert hits == {"app/database.py", "app/services/gifts.py"}, sorted(hits)


# --- 4. the log -------------------------------------------------------------------


def test_a_claim_writes_no_log_line_naming_the_gifter_or_the_item(client, world, caplog):
    caplog.set_level(logging.INFO, logger="app")
    with household.household_scope(None), get_db() as db:
        last = db.execute("SELECT COALESCE(MAX(id), 0) FROM log_entries").fetchone()[0]

    _claim(client, world)
    # The control: an INFO line does reach log_entries in this test (G170).
    logging.getLogger("app.gift_secrecy_control").info("control line")

    with household.household_scope(None), get_db() as db:
        rows = [r[0] for r in db.execute(
            "SELECT message FROM log_entries WHERE id > ? ORDER BY id", (last,))]
    assert "control line" in rows, rows
    leaked = [m for m in rows if MARKER in m or TITLE in m or "gifter" in m]
    assert not leaked, leaked
