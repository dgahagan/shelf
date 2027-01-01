"""E2E tests: portable archive export/import through the Settings UI.

Drives the real "Portable archive" card (Settings -> Data tab): downloads
the export zip via the plain <a href> link, then re-imports that same file
through the card's two-step preview flow (choose file/mode -> "Preview
import" -> review the plan and toggle what to include -> "Import N items"
-> confirm/apply) in skip mode, update mode, and a fresh-instance restore
with a deselected facet. The fresh-instance restore/merge matrix itself
(verdict classification, drift, cover semantics) is covered at unit level
in tests/test_archive.py — this only proves the UI wiring end to end,
including that /plan writes nothing and /apply honors selection toggles.
"""
import json
import re
import sqlite3
import zipfile

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    _boot_server,
    _run_setup_wizard,
    assert_page_clean,
    assert_page_quiet,
    insert_item,
    scoped_connect,
)
from tests.e2e.test_up_next import _login

pytestmark = pytest.mark.e2e


# This module gets its OWN server and admin, overriding the session-wide ones
# for its tests only. It exports the whole library and asserts exact counts,
# then wipes every item for its restore test — both are only safe against a
# database no other file seeds or reads. On the shared session server that held
# only while this file happened to run first; under `pytest -n` other files
# share the worker's server, the counts were off (2 extra imports, 6 reading-log
# rows for 3) and the wipe deleted rows later files on that worker had seeded.
# Same environment as conftest's `live_server`.
@pytest.fixture(scope="module")
def live_server(upc_stub):
    with _boot_server(None, clear_env=("SHELF_I18N",), upc_stub_url=upc_stub["url"]) as server:
        yield server


@pytest.fixture(scope="module")
def setup_admin(live_server, browser):
    return _run_setup_wizard(browser, live_server["url"])

# Minimal valid JPEG-signature bytes, well above covers.MIN_COVER_SIZE (100
# bytes) and under MAX_COVER_SIZE — same convention as tests/test_archive.py.
_JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200

_PANEL = "[x-data='archivePanel']"


def _seed_item_with_cover(live_server, **kwargs) -> int:
    """Insert an item and plant a matching cover file directly on disk (no
    network fetch), then point cover_path at it — mirrors what
    save_uploaded_cover/download_cover normally do."""
    item_id = insert_item(live_server["data_dir"], **kwargs)

    covers_dir = live_server["data_dir"] / "covers"
    covers_dir.mkdir(exist_ok=True)
    (covers_dir / f"{item_id}.jpg").write_bytes(_JPEG)

    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        conn.execute(
            "UPDATE items SET cover_path = ? WHERE id = ?",
            (f"covers/{item_id}.jpg", item_id),
        )
        conn.commit()
    finally:
        conn.close()
    return item_id


def _seed_reads(live_server, item_id: int, count: int = 1) -> None:
    """Insert `count` finished reads against an already-seeded item."""
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        for _ in range(count):
            conn.execute(
                "INSERT INTO user_reads (item_id, started_at, ended_at, outcome, user_id) "
                "VALUES (?, '2026-01-01', '2026-01-15', 'finished', (SELECT MIN(id) FROM users))",
                (item_id,),
            )
        conn.commit()
    finally:
        conn.close()


def _wipe_library(live_server) -> None:
    """Delete every item (and its dependent entries/reads/checkouts rows) to
    put the target instance in the fresh-instance state a restore-style
    import expects — same harness convention as _seed_item_with_cover,
    reaching the DB directly via sqlite3 rather than through the app. The
    children go first and by name: a raw connection has foreign keys off,
    so no cascade fires (G149)."""
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        conn.execute("DELETE FROM reading_entries")  # before its reads
        conn.execute("DELETE FROM user_reads")
        conn.execute("DELETE FROM checkouts")
        conn.execute("DELETE FROM items")
        conn.commit()
    finally:
        conn.close()


def _item_count(live_server) -> int:
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        return conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    finally:
        conn.close()


def _reads_count(live_server) -> int:
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        return conn.execute("SELECT COUNT(*) FROM user_reads").fetchone()[0]
    finally:
        conn.close()


def _open_data_tab(page, live_server):
    page.goto(f"{live_server['url']}/settings")
    page.wait_for_load_state("networkidle")
    page.get_by_test_id("tab-data").click()


def _result_text(page) -> str:
    # Scoped to the archive panel — the CSV import card above it also has a
    # "p:has-text('Imported:')" result line, so an unscoped locator would be
    # ambiguous (Playwright's strict mode rejects multi-element matches).
    return page.locator(f"{_PANEL} p:has-text('Imported:')").inner_text()


def _download_archive(page) -> str:
    with page.expect_download() as download_info:
        page.get_by_role("link", name="Export Archive").click()
    zip_path = download_info.value.path()
    assert zip_path is not None
    return zip_path


def test_archive_export_download_contains_expected_entries(live_server, authed_page):
    """The Export Archive link downloads a zip with manifest.json,
    library.json, and at least one covers/... entry."""
    _seed_item_with_cover(
        live_server,
        title="Archive E2E Book",
        media_type="book",
        isbn="9780007776665",
    )

    _open_data_tab(authed_page, live_server)

    zip_path = _download_archive(authed_page)

    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert "manifest.json" in names, names
        assert "library.json" in names, names
        cover_entries = [n for n in names if n.startswith("covers/") and n.endswith(".jpg")]
        assert cover_entries, f"expected at least one covers/*.jpg entry, got: {names}"

        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["format"] == "shelf-archive"
        library = json.loads(zf.read("library.json"))
        assert any(i["title"] == "Archive E2E Book" for i in library["items"]), library["items"]


def test_archive_reimport_skip_then_update(live_server, authed_page):
    """Downloading the archive and re-importing it immediately (nothing in
    the library changed in between) must dedupe every item through the
    two-step preview flow: skip mode previews+confirms with everything
    skipped and nothing imported; "Start over" then a fresh preview under
    update mode reports an update for the same items — and, per the 0.7.0
    cover-default flip, does not replace the item's existing cover since
    "Replace existing covers" is off by default."""
    _seed_item_with_cover(
        live_server,
        title="Archive Reimport Book",
        media_type="book",
        isbn="9780007777778",
    )

    _open_data_tab(authed_page, live_server)

    zip_path = _download_archive(authed_page)

    file_input = authed_page.locator("input[type=file][accept='.zip']")
    expect(file_input).to_be_visible()
    form = file_input.locator("xpath=ancestor::form")
    preview_btn = form.locator("button[type=submit], input[type=submit]").first
    # Regex anchored on "Import " (capital I) rather than a plain substring
    # match: the step-1 submit button's own label, "Preview import", also
    # contains "import" case-insensitively and would otherwise tie a
    # has_text="Import" locator into a false-positive match on step 1,
    # before the plan panel even renders.
    apply_btn = authed_page.locator(_PANEL).get_by_role("button", name=re.compile(r"^Import \d"))
    # "Start over" appears in both the step-2 and step-3 markup (the step-3
    # copy stays in the DOM, just hidden, via x-show rather than x-if) —
    # :visible picks out whichever one is actually on screen.
    start_over_btn = authed_page.locator(f"{_PANEL} button:visible", has_text="Start over")

    # --- skip mode (default): preview -----------------------------------
    file_input.set_input_files(str(zip_path))
    with authed_page.expect_response("**/api/import/archive/plan") as resp_info:
        preview_btn.click()
    plan_result = resp_info.value.json()
    assert plan_result.get("error") is None, plan_result
    assert plan_result["plan"]["mode"] == "skip", plan_result
    assert plan_result["plan"]["summary"]["skip"] >= 1, plan_result

    # step 2 is showing — confirm the skip-mode plan.
    expect(apply_btn).to_be_visible()

    # --- skip mode: confirm ----------------------------------------------
    with authed_page.expect_response("**/api/import/archive/apply") as resp_info:
        apply_btn.click()
    skip_result = resp_info.value.json()
    assert skip_result.get("error") is None, skip_result
    assert skip_result["imported"] == 0, skip_result
    assert skip_result["skipped"] >= 1, skip_result

    result_line = _result_text(authed_page)
    m = re.search(r"Skipped:\s*(\d+)", result_line)
    assert m and int(m.group(1)) >= 1, result_line
    m = re.search(r"Imported:\s*(\d+)", result_line)
    assert m and int(m.group(1)) == 0, result_line

    # --- update mode: start over, re-select the file, preview again ------
    # Each import consumes the staged upload, so update mode needs its own
    # fresh preview rather than reusing the skip-mode one.
    start_over_btn.click()
    expect(file_input).to_be_visible()

    file_input.set_input_files(str(zip_path))
    form.locator("select[name=mode]").select_option("update")
    with authed_page.expect_response("**/api/import/archive/plan") as resp_info:
        preview_btn.click()
    plan_result = resp_info.value.json()
    assert plan_result.get("error") is None, plan_result
    assert plan_result["plan"]["mode"] == "update", plan_result
    assert plan_result["plan"]["summary"]["update"] >= 1, plan_result

    expect(apply_btn).to_be_visible()

    with authed_page.expect_response("**/api/import/archive/apply") as resp_info:
        apply_btn.click()
    update_result = resp_info.value.json()
    assert update_result.get("error") is None, update_result
    assert update_result["imported"] == 0, update_result
    assert update_result["updated"] >= 1, update_result
    # 0.7.0 behavior change: updated items keep their existing cover unless
    # "Replace existing covers" is opted into — it's off by default here.
    assert update_result.get("covers_replaced", 0) == 0, update_result

    result_line = _result_text(authed_page)
    m = re.search(r"Updated:\s*(\d+)", result_line)
    assert m and int(m.group(1)) >= 1, result_line


def test_archive_preview_deselect_reads(live_server, authed_page):
    """The design plan's preview scenario: seed items with reads,
    export, restore into a fresh-instance target, preview the import,
    untick the reads checkbox, and confirm. The items land but their
    reads don't, and both the apply response and the on-screen
    report say so. Also proves /plan itself writes nothing to the DB."""
    item_a = _seed_item_with_cover(
        live_server,
        title="Reads Book A",
        media_type="book",
        isbn="9780007778010",
    )
    item_b = _seed_item_with_cover(
        live_server,
        title="Reads Book B",
        media_type="book",
        isbn="9780007778027",
    )
    _seed_reads(live_server, item_a, count=2)
    _seed_reads(live_server, item_b, count=1)
    total_reads = 3

    _open_data_tab(authed_page, live_server)
    zip_path = _download_archive(authed_page)

    # live_server is this module's own server, so the archive just
    # downloaded carries what the earlier tests in this file left behind
    # and nothing else. Read the exact item count out of the zip itself
    # rather than assuming this test's 2 items are the only ones in it.
    with zipfile.ZipFile(zip_path) as zf:
        archive_items = json.loads(zf.read("library.json"))["items"]
    expected_item_count = len(archive_items)
    assert expected_item_count >= 2, archive_items

    # Restore target: a fresh instance with nothing in it. Safe because
    # the server is this module's own — no other file reads it.
    _wipe_library(live_server)
    assert _item_count(live_server) == 0

    file_input = authed_page.locator("input[type=file][accept='.zip']")
    expect(file_input).to_be_visible()
    form = file_input.locator("xpath=ancestor::form")
    preview_btn = form.locator("button[type=submit], input[type=submit]").first
    apply_btn = authed_page.locator(_PANEL).get_by_role("button", name=re.compile(r"^Import \d"))

    file_input.set_input_files(str(zip_path))
    with authed_page.expect_response("**/api/import/archive/plan") as resp_info:
        preview_btn.click()
    plan_result = resp_info.value.json()
    assert plan_result.get("error") is None, plan_result
    plan = plan_result["plan"]
    # The target is empty, so every archived item classifies as a create
    # regardless of mode.
    assert plan["summary"]["create"] == expected_item_count, plan
    assert plan["summary"]["reading_log"] == total_reads, plan

    # Step 2 is showing (the plan panel rendered) — /plan must not have
    # written anything to the library yet.
    expect(apply_btn).to_be_visible()
    assert _item_count(live_server) == 0

    reads_checkbox = authed_page.locator(
        f"{_PANEL} label:has-text(' reads') input[type=checkbox]"
    )
    expect(reads_checkbox).to_be_checked()
    reads_checkbox.uncheck()

    with authed_page.expect_response("**/api/import/archive/apply") as resp_info:
        apply_btn.click()
    apply_result = resp_info.value.json()
    assert apply_result.get("error") is None, apply_result
    assert apply_result["imported"] == expected_item_count, apply_result
    assert apply_result["deselected"]["reading_log"] == total_reads, apply_result

    # Items are present (including specifically the two seeded here), but
    # no reads came in with them.
    assert _item_count(live_server) == expected_item_count
    assert _reads_count(live_server) == 0
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        titles = {row[0] for row in conn.execute("SELECT title FROM items")}
    finally:
        conn.close()
    assert "Reads Book A" in titles, titles
    assert "Reads Book B" in titles, titles

    deselected_lines = authed_page.locator(f"{_PANEL} li").all_inner_texts()
    assert any(
        "reads not imported" in line and str(total_reads) in line
        for line in deselected_lines
    ), deselected_lines


def test_archive_import_failure_reports_without_throwing(live_server, authed_page):
    """A network-level failure of /apply is the one state that reaches
    archivePanel's catch, which sets `importResult = {error: 'Import failed'}`
    — an object with **no** `errors` key — and then shows step 3.

    Step 3's error-list guard dereferences `importResult.errors`, so under the
    CSP build (which evaluates both sides of `&&` and throws on a null object)
    a `&&`-shaped guard, or a ternary rooted at `importResult` itself, would
    evaluate `undefined.length` right here and throw. This is the only path
    that exercises that state, which is why it exists: the visible report is
    half the assertion, and the page-error guard is the other half.
    """
    _seed_item_with_cover(
        live_server,
        title="Archive Failure Book",
        media_type="book",
        isbn="9780007778881",
    )

    _open_data_tab(authed_page, live_server)
    zip_path = _download_archive(authed_page)

    file_input = authed_page.locator("input[type=file][accept='.zip']")
    expect(file_input).to_be_visible()
    form = file_input.locator("xpath=ancestor::form")
    preview_btn = form.locator("button[type=submit], input[type=submit]").first
    apply_btn = authed_page.locator(_PANEL).get_by_role("button", name=re.compile(r"^Import \d"))

    file_input.set_input_files(str(zip_path))
    with authed_page.expect_response("**/api/import/archive/plan") as resp_info:
        preview_btn.click()
    assert resp_info.value.json().get("error") is None, resp_info.value.json()
    expect(apply_btn).to_be_visible()

    # Kill the apply request at the network level so the client-side catch
    # runs — the server's own refusal payloads always carry `errors: []`, so
    # this is the only way to reach the no-`errors`-key shape.
    authed_page.route("**/api/import/archive/apply", lambda route: route.abort())
    apply_btn.click()

    # Anchored on the x-text binding, not the colour class: the panel's
    # generic `errorMessage` paragraph carries text-shelf-error too.
    report = authed_page.locator(f"{_PANEL} p[x-text='importResult.error']")
    expect(report).to_contain_text("Import failed")
    # No "Imported: ..." summary line — this is the failure branch, not a
    # zero-count success.
    expect(authed_page.locator(f"{_PANEL} p:has-text('Imported:')")).to_have_count(0)

    assert_page_clean(authed_page)


def test_archive_reimport_restores_trashed_twin(live_server, authed_page):
    """Export an archive while an item is live, trash that item through the
    app's own delete route, then re-import the same archive: the preview
    classifies the trashed twin as `restore` (not `create`) and says so, and
    applying it brings the item back live — plan_soft_delete_export T8."""
    item_id = _seed_item_with_cover(
        live_server,
        title="Restore From Trash Book",
        media_type="book",
        isbn="9780007779000",
    )

    _open_data_tab(authed_page, live_server)
    zip_path = _download_archive(authed_page)

    # Trash the item through the app's own delete route via the UI (G13) —
    # never a raw DB write, since the archive's twin has to actually land in
    # Trash for the restore path to be exercised.
    authed_page.goto(f"{live_server['url']}/item/{item_id}")
    authed_page.wait_for_load_state("networkidle")
    messages = []
    authed_page.once("dialog", lambda d: (messages.append(d.message), d.accept()))
    delete_btn = authed_page.locator(
        "button:has-text('Delete'), a:has-text('Delete'), [hx-delete], [data-testid='delete-btn']"
    ).first
    # The DELETE answers 200 with a body, and app.js drives a *second*,
    # JS-triggered navigation to /browse (data-after-request="goto-browse") —
    # wait for that, not the response (G83).
    with authed_page.expect_navigation():
        delete_btn.click()
    assert messages == ["Move 'Restore From Trash Book' to Trash?"], messages

    # A trashed item's detail page redirects to /browse (app/routers/pages.py
    # reads items_live).
    authed_page.goto(f"{live_server['url']}/item/{item_id}")
    authed_page.wait_for_load_state("networkidle")
    assert authed_page.url.rstrip("/").endswith("/browse"), authed_page.url

    # --- re-import the same archive: preview should offer a restore -------
    _open_data_tab(authed_page, live_server)

    file_input = authed_page.locator("input[type=file][accept='.zip']")
    expect(file_input).to_be_visible()
    form = file_input.locator("xpath=ancestor::form")
    preview_btn = form.locator("button[type=submit], input[type=submit]").first
    apply_btn = authed_page.locator(_PANEL).get_by_role("button", name=re.compile(r"^Import \d"))

    file_input.set_input_files(str(zip_path))
    with authed_page.expect_response("**/api/import/archive/plan") as resp_info:
        preview_btn.click()
    plan_result = resp_info.value.json()
    assert plan_result.get("error") is None, plan_result
    plan = plan_result["plan"]
    assert plan["summary"]["restore"] >= 1, plan

    expect(apply_btn).to_be_visible()
    verdict_line = authed_page.locator(f"{_PANEL} p", has_text="This archive holds")
    expect(verdict_line).to_contain_text("to restore from Trash")

    # --- apply: the restore is included by default (selCreates) -----------
    with authed_page.expect_response("**/api/import/archive/apply") as resp_info:
        apply_btn.click()
    apply_result = resp_info.value.json()
    assert apply_result.get("error") is None, apply_result
    assert apply_result["restored"] >= 1, apply_result

    result_line = _result_text(authed_page)
    m = re.search(r"Restored:\s*(\d+)", result_line)
    assert m and int(m.group(1)) >= 1, result_line

    # --- the item is live again ---------------------------------------------
    authed_page.goto(f"{live_server['url']}/item/{item_id}")
    authed_page.wait_for_load_state("networkidle")
    assert authed_page.url.rstrip("/").endswith(f"/item/{item_id}"), authed_page.url
    expect(authed_page.locator("body")).to_contain_text("Restore From Trash Book")

    assert_page_clean(authed_page)


_CONSOLE_PROBE = """
window.__cspViolations = [];
document.addEventListener('securitypolicyviolation', function(e) {
    window.__cspViolations.push(
        e.violatedDirective + ' <- ' + (e.blockedURI || e.sourceFile || 'inline')
    );
});
"""


def test_archive_preview_names_refused_platform_and_full_error_count(
    live_server, authed_page, tmp_path
):
    """A v2-shaped archive (no `game_platforms` key) of 21 games on a platform
    this server lacks: the preview names the slug and counts all 21 refusals,
    not the 20-message sample. Console errors and CSP violations are collected
    and asserted empty — assert_page_clean sees only uncaught page errors
    (G168)."""
    zip_path = tmp_path / "unknown-platform.zip"
    items = [
        {"id": i, "title": f"Refused Game {i:02d}", "media_type": "video_game",
         "platform": "zz-unknown"}
        for i in range(1, 22)
    ]
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps({
            "format": "shelf-archive", "version": 2,
            "exported_at": "2026-08-18T00:00:00Z", "app_version": None, "counts": {},
        }))
        zf.writestr("library.json", json.dumps({"items": items}))

    console_errors: list[str] = []
    authed_page.add_init_script(_CONSOLE_PROBE)
    authed_page.on(
        "console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None
    )

    _open_data_tab(authed_page, live_server)
    file_input = authed_page.locator("input[type=file][accept='.zip']")
    expect(file_input).to_be_visible()
    form = file_input.locator("xpath=ancestor::form")
    preview_btn = form.locator("button[type=submit], input[type=submit]").first
    file_input.set_input_files(str(zip_path))
    with authed_page.expect_response("**/api/import/archive/plan") as resp_info:
        preview_btn.click()
    assert resp_info.value.json().get("error") is None, resp_info.value.json()

    panel = authed_page.locator(_PANEL)
    expect(panel).to_contain_text("These games are skipped because this server lacks their platform")
    expect(panel).to_contain_text("zz-unknown")
    expect(panel).to_contain_text("21 item(s) can't be imported")
    expect(panel).not_to_contain_text("20 item(s) can't be imported")
    # Each with its reason, as the result page lists them: the first 20, and how many more.
    reasons = panel.get_by_test_id("archive-plan-errors").locator("li")
    expect(reasons).to_have_count(21)
    expect(reasons.last).to_have_text("and 1 more")
    expect(reasons.first).to_have_text("Archive item 1 ('Refused Game 01'): unknown game platform 'zz-unknown'")

    with authed_page.expect_response("**/api/import/archive/apply"):
        panel.get_by_role("button", name="Import").last.click()
    expect(panel.locator("ul.text-shelf-error:visible li")).to_have_count(21)
    expect(panel.locator("ul.text-shelf-error:visible li").last).to_have_text("and 1 more")

    assert authed_page.evaluate("window.__cspViolations") == []
    assert console_errors == []
    assert_page_clean(authed_page)


def test_archive_preview_names_new_platforms_and_follows_the_creates_toggle(
    live_server, authed_page, tmp_path
):
    """A v3 archive, previewed by the server admin: a game on a platform the
    archive lists is shown as a new platform, and the line follows the
    "Include" toggle for new items. Beside it, a game on a platform the
    archive does not list is refused, and the two sentences stay two."""
    zip_path = tmp_path / "new-platform.zip"
    items = [
        {"id": 1, "title": "Custom Platform Game", "media_type": "video_game",
         "platform": "zz-e2e-custom"},
        {"id": 2, "title": "Missing Platform Game", "media_type": "video_game",
         "platform": "zz-e2e-missing"},
    ]
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps({
            "format": "shelf-archive", "version": 3,
            "exported_at": "2026-12-02T00:00:00Z", "app_version": None, "counts": {},
        }))
        zf.writestr("library.json", json.dumps({
            "items": items,
            "game_platforms": [{"slug": "zz-e2e-custom", "name": "E2E Custom",
                                "sort_order": 0}],
        }))

    _open_data_tab(authed_page, live_server)
    file_input = authed_page.locator("input[type=file][accept='.zip']")
    expect(file_input).to_be_visible()
    form = file_input.locator("xpath=ancestor::form")
    preview_btn = form.locator("button[type=submit], input[type=submit]").first
    file_input.set_input_files(str(zip_path))
    with authed_page.expect_response("**/api/import/archive/plan") as resp_info:
        preview_btn.click()
    summary = resp_info.value.json()["plan"]["summary"]
    assert summary["platforms_create"] == {"create": ["zz-e2e-custom"], "update": []}

    refused = ("These games are skipped because this server lacks their platform"
               " — a server admin must add it: zz-e2e-missing.")
    note = authed_page.locator(f"{_PANEL} p[x-text='platformsNote()']")
    expect(note).to_have_text(f"{refused} New game platforms: zz-e2e-custom.")

    authed_page.locator(f"{_PANEL} input[type=checkbox][x-model='selCreates']").uncheck()
    expect(note).to_have_text(refused)
    authed_page.locator(f"{_PANEL} input[type=checkbox][x-model='selCreates']").check()
    expect(note).to_have_text(f"{refused} New game platforms: zz-e2e-custom.")
    assert_page_clean(authed_page)


_SOURCE_LIBRARY = "[data-testid=archive-source-library]"


def _preview_archive(page, live_server, zip_path) -> None:
    _open_data_tab(page, live_server)
    file_input = page.locator("input[type=file][accept='.zip']")
    expect(file_input).to_be_visible()
    form = file_input.locator("xpath=ancestor::form")
    preview_btn = form.locator("button[type=submit], input[type=submit]").first
    file_input.set_input_files(str(zip_path))
    with page.expect_response("**/api/import/archive/plan") as resp_info:
        preview_btn.click()
    assert resp_info.value.json().get("error") is None, resp_info.value.json()
    # By what it is bound to: the words depend on the language.
    expect(page.locator(_PANEL).locator('[x-text="plan.summary.items_total"]')).to_be_visible()


def _hand_built_archive(path, library=None, items=None):
    manifest = {
        "format": "shelf-archive", "version": 3,
        "exported_at": "2026-12-03T00:00:00Z", "app_version": None, "counts": {},
    }
    if library is not None:
        manifest["library"] = library
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("library.json", json.dumps({"items": items or [
            {"id": 1, "title": "Source Label Book", "media_type": "book"}]}))
    return path


def test_archive_preview_shows_source_library_name(live_server, authed_page):
    """An archive exported through the page, previewed again, names the
    library it came from — read from the database, not hard-coded. Console
    errors and 5xx responses are collected and asserted empty (G168)."""
    _seed_item_with_cover(
        live_server, title="Source Library Book", media_type="book",
        isbn="9780007779999",
    )
    conn = scoped_connect(live_server["data_dir"] / "shelf.db", household_id=1)
    try:
        lib_name = conn.execute("SELECT name FROM households WHERE id = 1").fetchone()[0]
    finally:
        conn.close()

    console_errors: list[str] = []
    bad_responses: list[str] = []
    authed_page.on(
        "console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None
    )
    authed_page.on(
        "response", lambda r: bad_responses.append(f"{r.status} {r.url}") if r.status >= 500 else None
    )

    _open_data_tab(authed_page, live_server)
    zip_path = _download_archive(authed_page)
    _preview_archive(authed_page, live_server, zip_path)

    label = authed_page.locator(f"{_PANEL} {_SOURCE_LIBRARY}")
    expect(label).to_be_visible()
    expect(label).to_contain_text(lib_name)

    assert console_errors == []
    assert bad_responses == []
    assert_page_clean(authed_page)


def test_archive_preview_hides_source_library_when_manifest_has_none(
    live_server, authed_page, tmp_path
):
    zip_path = _hand_built_archive(tmp_path / "no-library.zip")
    _preview_archive(authed_page, live_server, zip_path)
    expect(authed_page.locator(f"{_PANEL} {_SOURCE_LIBRARY}")).to_be_hidden()
    assert_page_clean(authed_page)


@pytest.mark.parametrize("viewport", [
    pytest.param({"width": 390, "height": 844}, id="mobile"),
    pytest.param({"width": 1280, "height": 800}, id="desktop"),
])
def test_archive_preview_long_source_library_does_not_overflow(
    live_server, authed_page, tmp_path, viewport
):
    """G195: a 100-character unbroken library name must wrap, not widen the page."""
    zip_path = _hand_built_archive(tmp_path / "long-library.zip", library="W" * 100)
    authed_page.set_viewport_size(viewport)
    _preview_archive(authed_page, live_server, zip_path)
    expect(authed_page.locator(f"{_PANEL} {_SOURCE_LIBRARY}")).to_be_visible()
    widths = authed_page.evaluate(
        "[document.documentElement.scrollWidth, document.documentElement.clientWidth]"
    )
    assert widths[0] <= widths[1], widths
    assert_page_clean(authed_page)


@pytest.fixture
def empty_library(live_server):
    """No item before the page opens, so it asks for no cover that is gone, and
    none afterwards."""
    _wipe_library(live_server)
    yield
    _wipe_library(live_server)


def _twins(live_server, title):
    for year in (2001, 2019):
        insert_item(live_server["data_dir"], title=title, authors="A", media_type="book",
                    isbn=None, publish_year=year)


_PLAN_LIST = "[data-testid=archive-plan-set-aside]"
_REPORT_LIST = "[data-testid=archive-import-set-aside]"


@pytest.mark.parametrize("width", [390, 1280])
def test_archive_names_the_items_left_out(
        live_server, empty_library, authed_page, tmp_path, width):
    """The preview and the report name the same item, in full, and neither
    counts it as one the library already has."""
    title = "W" * 900
    _twins(live_server, title)
    zip_path = _hand_built_archive(tmp_path / "twins.zip", items=[
        {"id": 1, "title": title, "authors": "A", "media_type": "book", "publish_year": 1990},
        {"id": 2, "title": title, "authors": "A", "media_type": "book", "publish_year": 2001}])
    authed_page.set_viewport_size({"width": width, "height": 844})
    _preview_archive(authed_page, live_server, zip_path)
    panel = authed_page.locator(_PANEL)
    reason = "it could be one of several items with this title"

    def check(testid):
        listed = panel.locator(testid)
        expect(listed.locator("p")).to_have_text("Items not imported: 1")
        expect(listed.locator("li span:visible")).to_have_text([title, reason])
        widths = authed_page.evaluate(
            "[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        assert widths[0] <= widths[1], widths

    check(_PLAN_LIST)
    expect(panel).to_contain_text(
        "0 new, 1 already in your library (skipped), 1 not imported.")
    expect(panel.get_by_text("either way")).to_have_text("1 item already in your library is skipped either way.")

    with authed_page.expect_response("**/api/import/archive/apply") as resp_info:
        panel.get_by_role("button", name="Import").last.click()
    assert resp_info.value.json()["set_aside_count"] == 1
    check(_REPORT_LIST)
    assert _item_count(live_server) == 2
    assert_page_quiet(authed_page)


@pytest.mark.parametrize("width", [390, 1280])
def test_the_preview_says_why_a_record_cannot_be_imported(
        live_server, empty_library, authed_page, tmp_path, width):
    """A title is shown as text, also one long word or one with markup in it. The
    report names the same reasons, and a preview with none shows no list."""
    word, markup = "W" * 900, "<img src=x onerror=alert(1)><b>Bold</b>"
    zip_path = _hand_built_archive(tmp_path / "refused.zip", items=[
        {"id": 1, "title": "Good", "media_type": "book"},
        {"id": 2, "title": " ", "media_type": "book"},
        {"id": 3, "title": word, "media_type": "video_game", "platform": "zz-unknown"},
        {"id": 4, "title": markup, "media_type": "video_game", "platform": "zz-unknown"}])
    authed_page.set_viewport_size({"width": width, "height": 844})
    _preview_archive(authed_page, live_server, zip_path)
    panel = authed_page.locator(_PANEL)
    lines = ["Archive item 2: missing title",
             f"Archive item 3 ('{word}'): unknown game platform 'zz-unknown'",
             f"Archive item 4 ('{markup}'): unknown game platform 'zz-unknown'"]

    def fits():
        widths = authed_page.evaluate(
            "[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        assert widths[0] <= widths[1], widths

    expect(panel).to_contain_text("3 item(s) can't be imported")
    expect(panel.get_by_test_id("archive-plan-errors").locator("li")).to_have_text(lines)
    fits()
    with authed_page.expect_response("**/api/import/archive/apply"):
        panel.get_by_role("button", name="Import").last.click()
    expect(panel.locator("li.text-shelf-error, ul.text-shelf-error li")).to_have_text(lines)
    fits()

    _preview_archive(authed_page, live_server, _hand_built_archive(tmp_path / "fine.zip"))
    expect(panel.get_by_test_id("archive-plan-errors")).to_be_hidden()
    assert_page_quiet(authed_page)


def test_archive_with_only_items_left_out_calls_none_of_them_yours(
        live_server, empty_library, authed_page, tmp_path):
    _twins(live_server, "Twin")
    zip_path = _hand_built_archive(tmp_path / "one.zip", items=[
        {"id": 1, "title": "Twin", "authors": "A", "media_type": "book",
         "publish_year": 1990}])
    _preview_archive(authed_page, live_server, zip_path)
    panel = authed_page.locator(_PANEL)
    expect(panel.locator(_PLAN_LIST)).to_be_visible()
    expect(panel).to_contain_text("0 new, 1 not imported.")
    expect(panel.get_by_text("already in your library")).to_be_hidden()
    assert_page_quiet(authed_page)


def test_archive_card_reads_answers_without_the_newer_keys(
        live_server, empty_library, authed_page, tmp_path):
    """A preview and a report from an older server have no such list."""
    # In the page, because a routed request loses the bytes of an upload.
    authed_page.add_init_script("""
        const json = Response.prototype.json;
        Response.prototype.json = async function () {
            const body = await json.call(this);
            for (const part of [body, body.plan && body.plan.summary]) {
                if (!part) continue;
                if ('set_aside' in part) window.olderAnswers = (window.olderAnswers || 0) + 1;
                delete part.set_aside;
                delete part.set_aside_count;
            }
            return body;
        };""")
    _twins(live_server, "Twin")
    zip_path = _hand_built_archive(tmp_path / "old.zip", items=[
        {"id": 1, "title": "Twin", "authors": "A", "media_type": "book",
         "publish_year": 2001}])
    _preview_archive(authed_page, live_server, zip_path)
    panel = authed_page.locator(_PANEL)
    expect(panel).to_contain_text("0 new, 1 already in your library (skipped).")
    with authed_page.expect_response("**/api/import/archive/apply"):
        panel.get_by_role("button", name="Import").last.click()
    expect(panel).to_contain_text("Skipped: 1")
    expect(panel.locator(_REPORT_LIST)).to_have_count(0)
    assert authed_page.evaluate("window.olderAnswers") == 2
    assert_page_quiet(authed_page)


@pytest.mark.parametrize("locale, again", [("en-US", "Start over"), ("de-DE", "Neu beginnen")])
def test_the_preview_buttons_stay_on_the_card_of_a_narrow_phone(
    live_server, browser, setup_admin, tmp_path, locale, again
):
    zip_path = _hand_built_archive(tmp_path / "narrow.zip")
    ctx, page = _login(browser, live_server, setup_admin,
                       {"viewport": {"width": 320, "height": 800}, "locale": locale})
    try:
        _preview_archive(page, live_server, zip_path)
        panel = page.locator(_PANEL)
        buttons = [panel.locator(r'button[\@click="doApply"]'),
                   panel.get_by_role("button", name=again, exact=True).filter(visible=True)]
        card = panel.bounding_box()
        for button in buttons:
            expect(button).to_be_visible()
            box = button.bounding_box()
            assert card["x"] <= box["x"] and box["x"] + box["width"] <= card["x"] + card["width"], box
        assert page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
        assert_page_clean(page)
    finally:
        ctx.close()
