"""E2E coverage for shelf audits: the Scan-page strip, resuming and joining an
open session, the report after Finish, Mark missing / Found, and Delete.

Every test audits a location it created (G34): `live_server` is shared, so a
whole-library audit would count other files' rows. Each test finishes the
audits it starts, so the shared server's open-session list stays empty."""
import re
import sqlite3
import uuid

import pytest
from playwright.sync_api import expect

from app import household
from app.database import get_db
from app.services import audits
from tests.e2e.conftest import _run_setup_wizard, assert_page_clean, attach_page_guard, insert_item
from tests.e2e.test_up_next import _login

pytestmark = pytest.mark.e2e

DELETE_CONFIRM = ("Delete this audit? Its scans are removed; the copies it "
                  "marked missing stay marked.")


def _insert_location(data_dir, name: str) -> int:
    conn = sqlite3.connect(str(data_dir / "shelf.db"))
    try:
        cur = conn.execute("INSERT INTO locations (name) VALUES (?)", (name,))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _seed_item_with_copy(data_dir, title, isbn, location_id, barcode):
    from app.services.item_copies import insert_copy

    item_id = insert_item(data_dir, title=title, media_type="book", isbn=isbn,
                          location_id=location_id)
    with household.household_scope(1), get_db(data_dir / "shelf.db") as conn:
        insert_copy(conn, {"item_id": item_id, "copy_number": 1,
                           "location_id": location_id, "is_primary": 1,
                           "copy_barcode": barcode})
        row = conn.execute(
            "SELECT id FROM item_copies WHERE item_id = ?", (item_id,)).fetchone()
        return item_id, row[0]


def _seed(data_dir, tag):
    """A shelf with two books (one will be found, one stays missing)."""
    n = uuid.uuid4().hex[:6].upper()
    loc_name = f"Audit Shelf {tag} {n}"
    loc = _insert_location(data_dir, loc_name)
    _seed_item_with_copy(data_dir, f"Audit Found {tag} {n}",
                         None, loc, f"TSTAUD-{n}F")
    missing = _seed_item_with_copy(data_dir, f"Audit Missing {tag} {n}",
                                   None, loc, f"TSTAUD-{n}M")
    return {"loc": loc, "loc_name": loc_name, "n": n,
            "found_code": f"TSTAUD-{n}F", "missing_item": missing[0],
            "missing_copy": missing[1], "unknown_code": f"TSTAUD-{n}X"}


def _open_inventory(pg, base_url):
    pg.goto(f"{base_url}/scan")
    button = pg.get_by_role("button", name="Inventory", exact=True)
    expect(button).to_be_visible(timeout=5_000)
    with pg.expect_response(lambda r: "/api/audits/summary" in r.url and r.ok):
        button.click()
    expect(pg.get_by_test_id("audit-strip-body")).to_be_visible(timeout=10_000)


def _scan_code(pg, code):
    pg.fill("#isbn-input", code)
    with pg.expect_response(lambda r: "/api/audits/summary" in r.url and r.ok):
        pg.press("#isbn-input", "Enter")


def _summary(pg, key):
    return pg.locator(f'[data-audit-summary="{key}"]')


def _section(pg, key):
    return pg.locator(f'[data-audit-section="{key}"]')


def _start_location_audit(pg, loc):
    pg.select_option("#location", str(loc))
    with pg.expect_response(
            lambda r: "/api/audits" in r.url and r.request.method == "POST" and r.ok):
        pg.get_by_test_id("audit-start-location").click()
    expect(pg.get_by_test_id("audit-strip-title")).to_be_visible(timeout=10_000)
    return pg.get_by_test_id("audit-strip-body").get_attribute("data-audit-id")


@pytest.mark.parametrize("size", [(1280, 800), (390, 844)], ids=["desktop", "phone"])
def test_scan_resume_and_finish_to_a_report(live_server, authed_page, size):
    data_dir = live_server["data_dir"]
    base = live_server["url"]
    s = _seed(data_dir, f"R{size[0]}")
    pg = authed_page
    pg.set_viewport_size({"width": size[0], "height": size[1]})

    _open_inventory(pg, base)
    audit_id = _start_location_audit(pg, s["loc"])
    assert audit_id

    # 1. A typed copy label confirms exactly that copy.
    _scan_code(pg, s["found_code"])
    expect(_summary(pg, "found")).to_have_text("1", timeout=10_000)

    # 2. Reload mid-audit: the same session comes back from localStorage.
    with pg.expect_response(lambda r: "/api/audits/summary" in r.url and r.ok):
        pg.reload()
    expect(pg.get_by_test_id("audit-strip-body")).to_have_attribute(
        "data-audit-id", audit_id, timeout=10_000)
    expect(_summary(pg, "found")).to_have_text("1")

    # An unknown code is recorded as unexpected.
    _scan_code(pg, s["unknown_code"])
    expect(_summary(pg, "unexpected")).to_have_text("1", timeout=10_000)

    # 4. Finish lands on the report with the three counts.
    with pg.expect_navigation(url=re.compile(rf"/audits/{audit_id}$"), timeout=10_000):
        pg.get_by_test_id("audit-finish").click()
    expect(_section(pg, "found")).to_have_attribute("data-audit-count", "1")
    expect(_section(pg, "missing")).to_have_attribute("data-audit-count", "1")
    expect(_section(pg, "unexpected")).to_have_attribute("data-audit-count", "1")
    assert_page_clean(pg)


def test_join_mark_missing_found_and_delete(live_server, browser, setup_admin, authed_page):
    data_dir = live_server["data_dir"]
    base = live_server["url"]
    s = _seed(data_dir, "J")
    pg = authed_page
    pg.set_viewport_size({"width": 1280, "height": 800})

    _open_inventory(pg, base)
    audit_id = _start_location_audit(pg, s["loc"])
    _scan_code(pg, s["found_code"])
    expect(_summary(pg, "found")).to_have_text("1", timeout=10_000)

    # 3. A second login (G52) joins the open audit from the start view.
    ctx2 = browser.new_context(viewport={"width": 1280, "height": 800})
    pg2 = attach_page_guard(ctx2.new_page())
    pg2.goto(f"{base}/login")
    pg2.fill("input[name=username]", setup_admin["username"])
    pg2.fill("input[name=password]", setup_admin["password"])
    pg2.click("button[type=submit]")
    pg2.wait_for_url(f"{base}/", timeout=10_000)
    _open_inventory(pg2, base)
    with pg2.expect_response(lambda r: "/api/audits/summary" in r.url and r.ok):
        pg2.get_by_test_id(f"audit-join-{audit_id}").click()
    expect(pg2.get_by_test_id("audit-strip-body")).to_have_attribute(
        "data-audit-id", audit_id, timeout=10_000)
    _scan_code(pg2, s["unknown_code"])
    expect(_summary(pg2, "unexpected")).to_have_text("1", timeout=10_000)

    # The scan from the second device lands in the same session.
    with pg.expect_response(lambda r: "/api/audits/summary" in r.url and r.ok):
        pg.reload()
    expect(pg.get_by_test_id("audit-strip-body")).to_have_attribute(
        "data-audit-id", audit_id, timeout=10_000)
    expect(_summary(pg, "unexpected")).to_have_text("1")
    assert_page_clean(pg2)
    ctx2.close()

    with pg.expect_navigation(url=re.compile(rf"/audits/{audit_id}$"), timeout=10_000):
        pg.get_by_test_id("audit-finish").click()
    expect(_section(pg, "found")).to_have_attribute("data-audit-count", "1")
    expect(_section(pg, "missing")).to_have_attribute("data-audit-count", "1")
    expect(_section(pg, "unexpected")).to_have_attribute("data-audit-count", "1")

    # 5. Mark missing, see the mark, then clear it with Found.
    item_id, copy_id = s["missing_item"], s["missing_copy"]
    with pg.expect_response(lambda r: f"/api/audits/{audit_id}/missing" in r.url and r.ok):
        pg.get_by_test_id(f"audit-mark-missing-{item_id}-{s['loc']}").click()
    expect(_section(pg, "missing")).to_contain_text("missing since", timeout=10_000)

    pg.goto(f"{base}/item/{item_id}")
    expect(pg.get_by_test_id(f"copy-missing-{copy_id}")).to_be_visible()
    with pg.expect_response(lambda r: f"/copies/{copy_id}/found" in r.url and r.ok):
        pg.get_by_test_id(f"copy-found-{copy_id}").click()
    expect(pg.get_by_test_id(f"copy-missing-{copy_id}")).to_have_count(0)

    # 6. Admin Delete accepts the exact confirm text and lands on /audits.
    pg.goto(f"{base}/audits/{audit_id}")
    messages = []

    def _accept(dialog):
        messages.append(dialog.message)
        dialog.accept()

    pg.on("dialog", _accept)
    with pg.expect_navigation(url=re.compile(r"/audits/?$"), timeout=10_000):
        pg.get_by_test_id("audit-delete").click()
    assert messages == [DELETE_CONFIRM]
    assert_page_clean(pg)


def test_whole_library_strip_follows_the_location_selector(live_server, authed_page):
    """QA audit-sessions Obs 1: every whole-library scan files the book at the
    selected location, so the strip names it and follows the selector."""
    data_dir = live_server["data_dir"]
    n = uuid.uuid4().hex[:6].upper()
    first = _insert_location(data_dir, f"Lib Room A {n}")
    second = _insert_location(data_dir, f"Lib Room B {n}")
    pg = authed_page
    pg.set_viewport_size({"width": 1280, "height": 800})
    _open_inventory(pg, live_server["url"])
    pg.select_option("#location", str(first))
    with pg.expect_response(
            lambda r: "/api/audits" in r.url and r.request.method == "POST" and r.ok):
        pg.get_by_test_id("audit-start-library").click()
    where = pg.get_by_test_id("audit-scan-location")
    expect(where).to_contain_text(f"Lib Room A {n}", timeout=10_000)
    pg.select_option("#location", str(second))
    expect(where).to_contain_text(f"Lib Room B {n}")
    audit_id = pg.get_by_test_id("audit-strip-body").get_attribute("data-audit-id")
    with pg.expect_navigation(url=re.compile(rf"/audits/{audit_id}$"), timeout=10_000):
        pg.get_by_test_id("audit-finish").click()
    assert_page_clean(pg)


_LONG_PLACES = ("Living room shelf by the window", "Box 12 in the attic behind the stairs")


@pytest.fixture(scope="module")
def full_report(live_server, setup_admin):
    """A finished audit with a line in every section, all with long names.

    It is written to the database, not scanned: the page test needs each kind
    of line at once. Every row it makes is removed after the module (G253)."""
    n = uuid.uuid4().hex[:6].upper()
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    conn.execute("PRAGMA foreign_keys = ON")

    def add(table, **values):
        return conn.execute(
            f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
            list(values.values())).lastrowid

    here = add("locations", name=f"Den {n}")
    away = [add("locations", name=f"{place} {n}") for place in _LONG_PLACES]
    items = []

    def item(title, *places, **more):
        item_id = add("items", title=f"{title} {n}", authors="Ann Author, Bee Coauthor",
                      media_type="book", source="test", **more)
        items.append(item_id)
        return item_id, [
            add("item_copies", item_id=item_id, copy_number=i, location_id=place,
                is_primary=int(i == 1))
            for i, place in enumerate(places, 1)]

    found = item("Found Book With A Fairly Long Title", here)
    moved = item("Moved Book With A Fairly Long Title", here)
    elsewhere = item("The Left Hand of Darkness and Other Stories", *away)
    loan = item("Lent Book With A Fairly Long Title", here)
    item("Missing Book With A Fairly Long Title", here)
    trashed = item("Trashed Book With A Fairly Long Title", deleted_at="2026-01-01 00:00:00")
    borrower = add("borrowers", name=f"Audit Borrower {n}")
    add("checkouts", item_id=loan[0], borrower_id=borrower)
    audit = add("audit_sessions", scope="location", location_id=here,
                location_name=f"Den {n}", finished_at="2026-01-02 00:00:00")

    def entry(code, result, item_id=None, copy_id=None):
        return add("audit_entries", session_id=audit, item_id=item_id, copy_id=copy_id,
                   location_id=here, raw_code=code, result=result,
                   copy_specific=int(copy_id is not None))

    entry("9780000004101", "confirmed", found[0], found[1][0])
    entry("9780000004102", "relocated", moved[0], moved[1][0])
    entry("9780000004103", "elsewhere", elsewhere[0])
    entry("9780000004104", "not_owned")
    entry("9780000004105", "in_trash", trashed[0])
    conn.commit()
    try:
        yield {"n": n, "audit": audit, "here": here, "away": away,
               "elsewhere": elsewhere[0], "copies": elsewhere[1], "conn": conn}
    finally:
        conn.rollback()
        conn.execute("DELETE FROM audit_sessions WHERE id = ?", (audit,))
        conn.execute("DELETE FROM checkouts WHERE borrower_id = ?", (borrower,))
        conn.execute("DELETE FROM borrowers WHERE id = ?", (borrower,))
        conn.executemany("DELETE FROM items WHERE id = ?", [(i,) for i in items])
        conn.executemany("DELETE FROM locations WHERE id = ?", [(i,) for i in (here, *away)])
        conn.commit()
        conn.close()


_REPORT_LAYOUT = """() => {
    const cut = e => e.scrollWidth > e.clientWidth || e.scrollHeight > e.clientHeight + 1;
    const words = e => e.textContent.replace(/\\s+/g, ' ').trim();
    const page = document.documentElement;
    return {
        page: [page.scrollWidth, page.clientWidth],
        rows: Array.from(document.querySelectorAll('#audit-report [data-audit-row]')).map(row => {
            const [title, detail] = row.querySelectorAll('p');
            const text = [title, detail].map(e => e.getBoundingClientRect());
            const actions = row.querySelector('[data-audit-actions]')?.getBoundingClientRect();
            const section = row.closest('[data-audit-section]');
            const card = section.getBoundingClientRect();
            return {
                section: section.dataset.auditSection,
                title: words(title),
                detail: words(detail),
                width: text[0].width,
                actions: !actions ? null : actions.top >= text[1].bottom ? 'below'
                    : actions.left >= text[1].right && actions.top < text[1].bottom ? 'beside' : 'mixed',
                cut: [cut(title), cut(detail)],
                buttons: Array.from(row.querySelectorAll('button, a[data-testid]')).map(b => {
                    const box = b.getBoundingClientRect();
                    return {id: b.dataset.testid, cut: cut(b),
                            inside: box.width > 0 && box.left >= card.left && box.right <= card.right};
                }),
            };
        }),
    };
}"""


# What the report says in words, per language: a copy, a copy at a place, a code
# nobody owns, a code in Trash.
_REPORT_WORDS = {
    "en": ("Copy {}", "Copy {} at {}", "not in the collection", "(in Trash)"),
    "de": ("Exemplar {}", "Exemplar {} in {}", "nicht in der Sammlung", "(im Papierkorb)"),
}


def _report_rows(n, lang):
    """(section, title, detail) of all seven rows of `full_report`, in full."""
    copy, copy_at, not_owned, in_trash = _REPORT_WORDS[lang]
    by, one = "Ann Author, Bee Coauthor", copy.format(1)
    places = ", ".join(copy_at.format(i, f"{place} {n}") for i, place in enumerate(_LONG_PLACES, 1))
    return [
        ("found", f"Found Book With A Fairly Long Title {n}", f"{by} · {one}"),
        ("moved", f"Moved Book With A Fairly Long Title {n}", f"{by} · {one} · 9780000004102"),
        ("elsewhere", f"The Left Hand of Darkness and Other Stories {n}",
         f"{by} · 9780000004103 · {places}"),
        ("loan", f"Lent Book With A Fairly Long Title {n}", f"{by} · {one}"),
        ("missing", f"Missing Book With A Fairly Long Title {n}", f"{by} · {one}"),
        ("unexpected", "9780000004104", f"· 9780000004104 · {not_owned}"),
        ("unexpected", "9780000004105", f"· 9780000004105 · {in_trash}"),
    ]


@pytest.mark.parametrize("locale, lang", [("en-US", "en"), ("de-DE", "de")], ids=["en", "de"])
def test_nothing_in_a_report_is_cut_at_any_width(
        live_server, browser, setup_admin, full_report, locale, lang):
    ctx = browser.new_context(locale=locale)
    pg = attach_page_guard(ctx.new_page())
    try:
        pg.goto(f"{live_server['url']}/login")
        pg.fill("input[name=username]", setup_admin["username"])
        pg.fill("input[name=password]", setup_admin["password"])
        pg.click("button[type=submit]")
        pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
        pg.goto(f"{live_server['url']}/audits/{full_report['audit']}")
        expect(pg.locator("html")).to_have_attribute("lang", lang)
        # The words first: a shortened title fits any width (G284).
        said = [(row["section"], row["title"], row["detail"]) for row in pg.evaluate(_REPORT_LAYOUT)["rows"]]
        assert said == _report_rows(full_report["n"], lang)

        faults = []
        for width in (320, 390, 640, 768, 1024, 1280):
            pg.set_viewport_size({"width": width, "height": 800})
            seen = pg.evaluate(_REPORT_LAYOUT)
            if seen["page"][0] > seen["page"][1]:
                faults.append(f"{width}: the page scrolls sideways {seen['page']}")
            for row in seen["rows"]:
                if any(row["cut"]):
                    faults.append(f"{width}: {row['section']} cut (title, detail) {row['cut']}")
                if row["width"] < 200:
                    faults.append(f"{width}: the {row['section']} title has {row['width']:.0f}px")
                # Buttons that name a place are always below the text, the short
                # ones only on a phone.
                if row["buttons"]:
                    place = "below" if row["section"] == "elsewhere" or width < 640 else "beside"
                    if row["actions"] != place:
                        faults.append(f"{width}: {row['section']} buttons {row['actions']}, not {place}")
                faults += [f"{width}: {b}" for b in row["buttons"] if b["cut"] or not b["inside"]]
            # Both copies, Mark missing, Add and Open Trash.
            assert sum(len(row["buttons"]) for row in seen["rows"]) == 5, seen["rows"]
        assert not faults, "\n".join(faults)
        assert_page_clean(pg)
    finally:
        ctx.close()


@pytest.mark.parametrize("pressed", [0, 1], ids=["first", "second"])
def test_it_was_this_one_moves_its_own_copy_on_a_phone(
        live_server, authed_page, full_report, pressed):
    conn, copies, away = full_report["conn"], full_report["copies"], full_report["away"]
    pg = authed_page
    pg.set_viewport_size({"width": 320, "height": 800})
    try:
        pg.goto(f"{live_server['url']}/audits/{full_report['audit']}")
        with pg.expect_response(lambda r: r.url.endswith("/resolve") and r.ok):
            pg.get_by_test_id(f"audit-resolve-{copies[pressed]}").click()
        expect(_section(pg, "elsewhere")).to_have_attribute("data-audit-count", "0")
        places = [conn.execute("SELECT location_id FROM item_copies WHERE id = ?",
                               (copy,)).fetchone()[0] for copy in copies]
        expected = list(away)
        expected[pressed] = full_report["here"]
        assert places == expected
        assert_page_clean(pg)
    finally:
        # As it was, for the next case.
        conn.execute("DELETE FROM audit_entries WHERE session_id = ? AND item_id = ? "
                     "AND result = 'relocated'", (full_report["audit"], full_report["elsewhere"]))
        conn.executemany("UPDATE item_copies SET location_id = ? WHERE id = ?",
                         list(zip(away, copies)))
        conn.execute("UPDATE items SET location_id = NULL WHERE id = ?", (full_report["elsewhere"],))
        conn.commit()


# --- the focus stays in the report ---------------------------------------------


@pytest.fixture
def desk_report(server_factory, browser):
    """An audit of Desk on a server of its own: three books seen here and filed in
    the Attic, the first of them scanned again last, and three missing ones."""
    server = server_factory()
    credentials = _run_setup_wizard(browser, server["url"])
    db_path = server["data_dir"] / "shelf.db"
    desk, attic = (_insert_location(server["data_dir"], name) for name in ("Desk", "Attic"))
    seen = [_seed_item_with_copy(server["data_dir"], f"Seen {n}", None, attic, f"SEEN-{n}") for n in range(3)]
    missing = [_seed_item_with_copy(server["data_dir"], f"Missing {n}", None, desk, f"MISS-{n}") for n in range(3)]
    with household.household_scope(1), get_db(db_path) as conn:
        audit = audits.create_session(conn, scope="location", location_id=desk)
        entries = [audits.add_entry(conn, audit, item_id=item, copy_id=None, location_id=desk,
                                    raw_code=f"seen-{item}", result="elsewhere")
                   for item, _copy in (*seen, seen[0])]
    context, page = _login(browser, server, credentials, {"viewport": {"width": 1280, "height": 500}})
    page.goto(f"{server['url']}/audits/{audit}")
    yield {"page": page, "desk": desk, "seen": seen, "missing": missing, "entries": entries}
    context.close()


def _tab_to(page, locator):
    """Tab to a control as a person would (G288)."""
    for _ in range(120):
        if locator.evaluate("el => el === document.activeElement"):
            break
        page.keyboard.press("Tab")
    expect(locator).to_be_focused()


def _press_by_keyboard(page, locator, answer):
    _tab_to(page, locator)
    with page.expect_response(lambda r: r.url.endswith(answer)):
        page.keyboard.press("Enter")


def _focus_in_sight(page, element_id):
    """It has the focus, inside the window and not under the top bar."""
    expect(page.locator(f"#{element_id}")).to_be_focused()
    top, bottom, bar, height = page.evaluate("""() => {
        const box = document.activeElement.getBoundingClientRect(), bar = document.querySelector('[data-top-bar]');
        return [box.top, box.bottom, bar ? bar.getBoundingClientRect().bottom : 0, innerHeight]; }""")
    assert bar - 1 <= top and bottom <= height + 1, (top, bottom, bar, height)


def test_marking_books_missing_keeps_the_focus_on_the_button(desk_report):
    page, desk = desk_report["page"], desk_report["desk"]
    item = desk_report["missing"][1][0]
    button = page.locator(f"#audit-missing-{item}-{desk}")
    _press_by_keyboard(page, button, "/missing")
    expect(_section(page, "missing")).to_contain_text("missing since")
    _focus_in_sight(page, f"audit-missing-{item}-{desk}")
    page.evaluate("document.activeElement.blur()")
    _press_by_keyboard(page, page.locator("#audit-mark-all"), "/missing")
    expect(_section(page, "missing").get_by_text("missing since")).to_have_count(3)
    _focus_in_sight(page, "audit-mark-all")
    assert_page_clean(page)


def test_it_was_this_one_hands_the_focus_on_and_then_to_the_heading(desk_report):
    page = desk_report["page"]
    (_first, second, third, first), seen = desk_report["entries"], desk_report["seen"]
    ids = [f"audit-resolve-{entry}-{copy}" for entry, (_item, copy) in zip((first, second, third), seen)]
    # From the middle to the line below, from the last to the first one left.
    for pressed, following, left in ((1, ids[2], 2), (2, ids[0], 1), (0, "audit-head-elsewhere", 0)):
        _press_by_keyboard(page, page.locator(f"#{ids[pressed]}"), "/resolve")
        expect(_section(page, "elsewhere")).to_have_attribute("data-audit-count", str(left))
        _focus_in_sight(page, following)
    assert_page_clean(page)


@pytest.mark.parametrize("place", ["outside", "in the report"])
@pytest.mark.parametrize("answer", ["resolve", "missing"])
def test_a_focus_moved_while_the_answer_is_out_stays(desk_report, answer, place):
    page = desk_report["page"]
    held = []
    page.route(f"**/{answer}", lambda route: held.append(route))
    first = f"audit-resolve-{desk_report['entries'][3]}-{desk_report['seen'][0][1]}"
    button = page.locator(f"#{first}" if answer == "resolve" else "#audit-mark-all")
    button.focus()
    with page.expect_request(f"**/{answer}"):
        page.keyboard.press("Enter")
    if place == "outside":  # a link of the top bar
        elsewhere = page.locator("[data-top-bar] a").first
        elsewhere.focus()
    else:  # a book that is still there after the swap, reached by Tab
        elsewhere = page.get_by_role("link", name=re.compile("^Missing 1"))
        _tab_to(page, elsewhere)
    page.evaluate("""document.body.addEventListener('htmx:afterSettle',
        () => setTimeout(() => { document.body.dataset.settled = '1'; }), {once: true})""")
    with page.expect_response(f"**/{answer}"):
        held[0].continue_()
    expect(page.locator("body[data-settled]")).to_be_attached()
    expect(elsewhere).to_be_focused()
    assert_page_clean(page)
