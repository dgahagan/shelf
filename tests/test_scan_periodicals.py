"""A 977 scan in Add and Wishlist opens the periodical confirm card.

977 is GS1's ISSN prefix, so the barcode decides whatever the Media Type hint
says (G57). The dispatch sits ahead of the bare-legacy stop and the UPC branch
in `_scan_isbn_inner`; existing-item modes are deliberately untouched.
"""

import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.features import FEATURES
from app.services import item_write
from app.services import locations as location_svc
from app.services import periodical_records, provider_result
from tests.conftest import _insert_item, _insert_location
from tests.test_features_gate import off
from tests.test_periodical_assisted import _Forms

ISSN_13 = "9772280147904"           # camera read, no add-on
ISSN_15 = "977016173700805"         # 13 + 2-digit add-on
ISSN_18 = "977228014790460066"      # 13 + 5-digit add-on (#155's code)
BAD_CHECK = "9771617370080"         # 977 prefix, bad check digit -> UPC path

SHAPES = [
    (ISSN_13, "2280-1472", None),
    (ISSN_15, "0161-7370", "05"),
    (ISSN_18, "2280-1472", "60066"),
]


def _found(issn, client):
    return provider_result.found("issn_portal", {"title": "Internazionale"})


@pytest.fixture
def portal():
    """Stub the ISSN portal where `periodical_scan` calls through it (G37)."""
    fake = AsyncMock(side_effect=_found)
    with patch("app.services.issn_portal.lookup", new=fake):
        yield fake


@pytest.fixture
def upc():
    """UPC Item DB must not be asked about a valid 977."""
    fake = AsyncMock(return_value=provider_result.no_match("upcitemdb"))
    with patch("app.services.upcitemdb.lookup", new=fake):
        yield fake


def _scan(client, code, *, mode="add", media_type="auto", url="/api/scan", **extra):
    return client.post(url, data={"isbn": code, "mode": mode, "media_type": media_type, **extra})


def _confirm(client, code, **extra):
    data = {"raw_barcode": code, "publication_title": "Internazionale", "issue_number": "1"}
    data.update(extra)
    return client.post("/api/periodicals/confirm", data=data)


@pytest.mark.usefixtures("portal")
class TestA977ScanOpensTheConfirmCard:
    @pytest.mark.parametrize("code,issn,addon", SHAPES)
    @pytest.mark.parametrize("mode", ["add", "wishlist"])
    @pytest.mark.parametrize("media_type", ["auto", "book", "dvd", "magazine"])
    def test_every_shape_mode_and_hint(self, editor_client, upc, code, issn, addon, mode, media_type):
        resp = _scan(editor_client, code, mode=mode, media_type=media_type)

        assert resp.status_code == 200
        assert 'data-scan-status="periodical_confirm"' in resp.text
        assert issn in resp.text
        if addon:
            assert f"+ {addon}" in resp.text
        upc.assert_not_awaited()

    def test_wishlist_mode_is_carried_into_the_card(self, editor_client):
        resp = _scan(editor_client, ISSN_18, mode="wishlist")

        assert 'name="mode" value="wishlist"' in resp.text

    def test_with_every_feature_off_the_card_still_opens(self, editor_client, upc):
        off(*FEATURES)

        resp = _scan(editor_client, ISSN_18)

        assert 'data-scan-status="periodical_confirm"' in resp.text
        upc.assert_not_awaited()

    @pytest.mark.parametrize("mode", ["add", "wishlist"])
    def test_the_scan_is_logged_as_periodical_confirm(self, editor_client, db, mode):
        _scan(editor_client, ISSN_18, mode=mode)

        db.commit()  # G48: read a fresh snapshot
        row = db.execute(
            "SELECT isbn, media_type, result, item_id, mode FROM scan_log ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert dict(row) == {
            "isbn": ISSN_18, "media_type": "magazine", "result": "periodical_confirm",
            "item_id": None, "mode": mode,
        }


@pytest.mark.usefixtures("portal")
class TestOtherCodesKeepTodaysOutcome:
    def test_a_977_with_a_bad_check_digit_takes_the_upc_path(self, editor_client, upc):
        resp = _scan(editor_client, BAD_CHECK)

        upc.assert_awaited()
        assert "periodical_confirm" not in resp.text

    @pytest.mark.parametrize("code", ["978016173700805", "978228014790460066"])
    def test_a_non_977_long_code_is_still_invalid(self, editor_client, upc, code):
        resp = _scan(editor_client, code)

        assert 'data-scan-status="error"' in resp.text
        assert "Invalid ISBN" in resp.text
        assert "periodical_confirm" not in resp.text


@pytest.mark.usefixtures("portal")
class TestAnOwnedIssueRescanned:
    def test_rescanning_its_full_code_gives_the_duplicate_card(self, editor_client, db, upc):
        assert 'data-scan-status="added"' in _confirm(editor_client, ISSN_18).text
        db.commit()
        item_id = db.execute("SELECT id FROM items_live").fetchone()["id"]

        resp = _scan(editor_client, ISSN_18)

        assert 'data-scan-status="duplicate"' in resp.text
        assert f"/item/{item_id}" in resp.text
        upc.assert_not_awaited()
        db.commit()
        row = db.execute("SELECT result, item_id FROM scan_log ORDER BY id DESC LIMIT 1").fetchone()
        assert (row["result"], row["item_id"]) == ("duplicate", item_id)


@pytest.mark.usefixtures("portal")
class TestExistingItemModesAreUnchanged:
    """977 in lookup/move/inventory answers what it answered before this plan:
    `_find_item_by_barcode` cannot see a magazine, so nothing is found."""

    @pytest.mark.parametrize("mode", ["lookup", "move", "inventory"])
    @pytest.mark.parametrize("code", [ISSN_13, ISSN_18])
    def test_no_periodical_card_in_existing_item_modes(self, editor_client, db, upc, mode, code):
        loc = db.execute("INSERT INTO locations (name) VALUES ('Shelf')").lastrowid
        db.commit()

        resp = _scan(editor_client, code, mode=mode, location_id=loc)

        assert resp.status_code == 200
        assert "periodical_confirm" not in resp.text
        assert 'data-scan-status="not_owned"' in resp.text
        upc.assert_not_awaited()


@pytest.mark.usefixtures("portal")
class TestShelfFillAndA977:
    """Decision 4: Shelf Fill renders the card for a new issue and files
    nothing; an owned issue rescanned with its add-on is placed."""

    @pytest.fixture
    def shelf(self, db):
        room = location_svc.create_location(db, "Room")
        shelf = location_svc.create_location(db, "Shelf 9", parent_id=room)
        db.commit()
        return shelf

    def test_a_new_977_renders_the_card_and_files_nothing(self, editor_client, db, upc, shelf):
        resp = _scan(editor_client, ISSN_18, url="/api/shelf-fill/scan", location_id=shelf)

        assert resp.status_code == 200
        assert 'data-scan-status="periodical_confirm"' in resp.text
        db.commit()
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
        upc.assert_not_awaited()

    def test_an_owned_issue_is_placed_on_the_shelf(self, editor_client, db, shelf):
        assert 'data-scan-status="added"' in _confirm(editor_client, ISSN_18).text
        db.commit()
        item_id = db.execute("SELECT id FROM items_live").fetchone()["id"]

        resp = _scan(editor_client, ISSN_18, url="/api/shelf-fill/scan", location_id=shelf)

        assert resp.status_code == 200
        assert 'data-testid="shelf-fill-position"' in resp.text
        db.commit()
        copy = db.execute(
            "SELECT location_id, position_order FROM item_copies WHERE item_id = ? AND is_primary = 1",
            (item_id,),
        ).fetchone()
        assert copy["location_id"] == shelf
        assert copy["position_order"] is not None


@pytest.mark.usefixtures("portal")
class TestTheConsumersClassifyItAsInfo:
    """`periodical_confirm` is a report awaiting the user, not an error: every
    consumer that classifies a status must list it as info (G62, G65, G128)."""

    ROOT = Path(__file__).resolve().parents[1]

    def _src(self, *parts):
        return self.ROOT.joinpath(*parts).read_text()

    def test_the_recent_scans_row_is_blue_never_red(self, editor_client):
        _scan(editor_client, ISSN_18)

        resp = editor_client.get("/api/recent-scans?mode=add")

        assert resp.status_code == 200
        assert "to confirm" in resp.text
        i = resp.text.rindex("to confirm")
        marker = resp.text[max(0, i - 400):i + 30]
        assert "bg-blue-500/20" in marker
        assert "bg-shelf-error" not in marker

    def test_the_card_carries_the_reader_attributes(self, editor_client):
        html = _scan(editor_client, ISSN_18).text

        for attr in ("data-scan-badge", "data-scan-title", "data-scan-detail"):
            assert attr in html
        assert "data-scan-error" not in html
        assert "Confirm the issue below" in html

    def test_the_info_set_lists_it(self):
        js = self._src("static", "js", "app.js")
        assert re.search(r"SCAN_INFO_STATUSES\s*=\s*\[[^\]]*'periodical_confirm'", js)

    def test_scan_js_copies_info_into_the_overlay_state(self):
        js = self._src("static", "js", "scan.js")
        assert "info: outcome.info" in js
        assert "info: false" in js

    def test_shelf_fill_copies_info_and_renders_a_blue_arm(self):
        js = self._src("static", "js", "shelf-fill.js")
        assert "info: outcome && outcome.info" in js
        tpl = self._src("app", "templates", "shelf_fill.html")
        assert "scanResult.info" in tpl
        assert "bg-shelf-success/30" in tpl and "scanResult.ok ?" in tpl
        for line in tpl.splitlines():
            if "bg-shelf-success/30" in line:
                assert "scanResult.ok" in line, "no unconditional green pill"


# --- what the confirm answers -------------------------------------------------

HELD = "Held issue with a title that is longer than a toast shows"
NEW = "Internazionale \u2014 No. 1"


def test_non_sorting_marks_reach_neither_the_card_nor_the_library(editor_client, db):
    # Stub the HTTP fetch only, so the real `issn_portal.lookup` reads the record.
    record = {"identifier": "2280-1472", "mainTitle": "\x98The \x9cNew Yorker.",
              "publisher": "\x98The \x9cPress"}
    fetch = AsyncMock(return_value=httpx.Response(200, json=record))
    with patch("app.services.issn_portal.outbound.fetch", new=fetch):
        card = _scan(editor_client, ISSN_18).text

    assert not re.search("[\x80-\x9f]", card)
    attrs, fields = _Forms(card).forms[-1]
    assert (fields["publication_title"], fields["publisher"]) == ("The New Yorker.", "The Press")

    # Post what the card rendered, unchanged (G36).
    filed = editor_client.post(attrs["hx-post"], data=fields)

    assert 'data-scan-status="added"' in filed.text
    db.commit()  # G48: read a fresh snapshot
    [item] = db.execute("SELECT title FROM items_live").fetchall()
    [publication] = db.execute("SELECT title, publisher FROM periodical_publications").fetchall()
    assert not re.search("[\x80-\x9f]", item["title"])
    assert item["title"].startswith("The New Yorker.")
    assert tuple(publication) == ("The New Yorker.", "The Press")


def _hold(db, *, owned=0, wished=False, trashed=False):
    """An issue of "Held Weekly" that has the barcode ISSN_18: (item id, publication id)."""
    item_id = _insert_item(db, title=HELD, media_type="magazine", isbn=None,
                           owned=owned, wishlisted=wished)
    publication_id = periodical_records.upsert_publication(db, title="Held Weekly")
    periodical_records.link_issue(db, item_id=item_id, publication_id=publication_id,
                                  barcode_ean=ISSN_18[:13], barcode_supplement=ISSN_18[13:])
    if trashed:
        item_write.trash_item(db, item_id)
    db.commit()
    return item_id, publication_id


def _log(db):
    db.commit()  # G48: read a fresh snapshot
    return [dict(r) for r in db.execute(
        "SELECT isbn, media_type, result, item_id, mode FROM scan_log ORDER BY id")]


def _toast(resp):
    return json.loads(resp.headers["HX-Trigger"])


def _reason(resp):
    [reason] = re.findall(r'<p[^>]*role="alert" data-scan-error>(.*?)</p>', resp.text)
    return reason


OWNED, WISHED, NEITHER = {"owned": 1}, {"wished": True}, {}
IN_TRASH = {"trashed": True}

ANSWERS = [
    ("add", None, "added", f"Added: {NEW}", "success"),
    ("add", OWNED, "duplicate", f"Already in Shelf: {HELD[:50]}", "warning"),
    ("add", NEITHER, "duplicate", f"Already in Shelf: {HELD[:50]}", "warning"),
    ("add", WISHED, "promoted", f"Now owned: {HELD[:50]}", "success"),
    ("add", WISHED | IN_TRASH, "promoted", f"Now owned: {HELD[:50]}", "success"),
    ("add", OWNED | IN_TRASH, "restored", f"Restored from Trash: {HELD[:50]}", "success"),
    ("add", NEITHER | IN_TRASH, "restored", f"Restored from Trash: {HELD[:50]}", "success"),
    ("wishlist", None, "wishlisted", f"Added to wishlist: {NEW}", "success"),
    ("wishlist", OWNED, "duplicate", f"Already in Shelf: {HELD[:50]}", "warning"),
    ("wishlist", WISHED, "duplicate", f"Already in Shelf: {HELD[:50]}", "warning"),
    ("wishlist", OWNED | IN_TRASH, "restored", f"Restored from Trash: {HELD[:50]}", "success"),
    ("wishlist", WISHED | IN_TRASH, "restored", f"Restored from Trash: {HELD[:50]}", "success"),
]


class TestAConfirmAnswersInItsOwnCard:
    @pytest.mark.parametrize(
        "mode,held,status,text,kind", ANSWERS,
        ids=[f"{mode}-{'-'.join(held) or 'neither' if held is not None else 'new'}"
             for mode, held, *_ in ANSWERS])
    def test_every_answer(self, editor_client, db, mode, held, status, text, kind):
        ids = _hold(db, **held) if held is not None else None

        resp = _confirm(editor_client, ISSN_18, mode=mode)

        assert resp.status_code == 200
        assert f'data-scan-status="{status}"' in resp.text
        assert _toast(resp) == {"showToast": {"message": text, "type": kind}}
        [logged] = _log(db)
        if ids is None:
            ids = tuple(db.execute("SELECT item_id, publication_id FROM periodical_issues").fetchone())
        item_id, publication_id = ids
        title, publication = (NEW, "Internazionale") if held is None else (HELD, "Held Weekly")
        assert re.search(rf'<a href="/item/{item_id}"[^>]*>{title}</a>', resp.text)
        # An issue already there belongs to its own publication, not to the typed one.
        assert re.search(rf'<a href="/periodicals/{publication_id}" data-testid="scan-publication"'
                         rf'[^>]*>All issues of {publication}</a>', resp.text)
        assert logged == {"isbn": ISSN_18, "media_type": "magazine", "result": status,
                          "item_id": item_id, "mode": mode}
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM periodical_publications").fetchone()[0] == 1

    def test_a_new_issue_says_what_it_is_and_waits_for_its_cover(self, editor_client, db):
        cover_url = "https://books.google.com/selected.jpg"
        with patch("app.routers.periodicals.cover_queue.enqueue") as enqueue:
            with_cover = _confirm(editor_client, ISSN_18, cover_url=cover_url)
            without = _confirm(editor_client, ISSN_18[:13] + "60067", issue_number="2")

        assert "Magazine via ISSN" in with_cover.text
        assert "data-cover-pending" in with_cover.text
        assert "data-cover-pending" not in without.text
        enqueue.assert_called_once()

    def test_another_copy_goes_to_the_location_of_either_page(self, editor_client, db):
        _hold(db, owned=1)

        page = _confirm(editor_client, ISSN_18).text

        [form] = re.findall(r'<form hx-post="/api/items/\d+/scan-copy"[^>]*>', page)
        assert 'hx-include="#location, #shelf-fill-location, #scan-mode"' in form

    def test_a_deleted_location_does_not_refuse_an_issue_already_there(self, editor_client, db):
        _hold(db, owned=1)

        resp = _confirm(editor_client, ISSN_18, location_id="9999")

        assert 'data-scan-status="duplicate"' in resp.text


NEEDED = "A valid periodical barcode and publication title are required"
GONE = "Selected location no longer exists"
CONFIRM_AGAIN = "Confirm again to add the issue without a location, or scan it again with another one."

#: What is wrong, the reason, and what the card hands back when that is not what was sent.
REFUSALS = {
    "empty title": ({"publication_title": ""}, NEEDED, {}),
    "blank title": ({"publication_title": "   "}, NEEDED, {"publication_title": ""}),
    "invalid barcode": ({"raw_barcode": BAD_CHECK}, NEEDED, {}),
    "wrong ISSN": ({"publication_issn": "2049-3631"}, "ISSN check digit is invalid", {}),
    "gone location": ({"location_id": "9999"}, GONE, {"location_id": ""}),
    "gone location and wrong ISSN": (
        {"location_id": "9999", "publication_issn": "2049-3631"},
        f"ISSN check digit is invalid · {GONE}", {"location_id": ""}),
}


class TestARefusedConfirmKeepsWhatWasTyped:
    @pytest.fixture
    def sent(self, db):
        """Every field of the form, as a person would send it."""
        shelf = _insert_location(db, "Rack")
        db.commit()
        return {
            "raw_barcode": ISSN_18, "publisher": "Internazionale spa", "language": "it",
            "cover_url": "https://books.google.com/selected.jpg", "location_id": str(shelf),
            "mode": "add", "publication_title": "Internazionale", "publication_issn": "",
            "volume": "33", "issue_number": "1600", "issue_date": "2026-03-01",
            "cover_date_label": "1/7 marzo",
        }

    @pytest.mark.parametrize("mode", ["add", "wishlist"])
    @pytest.mark.parametrize("wrong,reason,handed_back", REFUSALS.values(), ids=REFUSALS)
    def test_nothing_is_filed_and_the_corrected_card_files_one_issue(
            self, editor_client, db, sent, mode, wrong, reason, handed_back):
        sent = sent | {"mode": mode}

        refused = editor_client.post("/api/periodicals/confirm", data=sent | wrong)

        assert refused.status_code == 200
        assert 'data-scan-status="periodical_confirm"' in refused.text
        assert _reason(refused) == reason
        assert _toast(refused) == {"showToast": {"message": reason, "type": "error"}}
        assert (CONFIRM_AGAIN in refused.text) is (GONE in reason)
        attrs, fields = _Forms(refused.text).forms[-1]
        assert fields == sent | wrong | handed_back
        assert _log(db) == []
        for table in ("items", "periodical_publications", "periodical_issues"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0

        # The person corrects what was wrong; a deleted location is corrected already.
        corrected = fields | {key: sent[key] for key in wrong if key != "location_id"}
        with patch("app.routers.periodicals.cover_queue.enqueue") as enqueue:
            filed = editor_client.post(attrs["hx-post"], data=corrected)

        assert f'data-scan-status="{"added" if mode == "add" else "wishlisted"}"' in filed.text
        db.commit()
        [issue] = db.execute(
            "SELECT i.id, i.location_id, pi.volume, pi.issue_number, pi.issue_date, pi.cover_date_label "
            "FROM periodical_issues pi JOIN items_live i ON i.id = pi.item_id").fetchall()
        location = None if GONE in reason else int(sent["location_id"])
        assert tuple(issue)[1:] == (location, "33", "1600", "2026-03-01", "1/7 marzo")
        enqueue.assert_called_once_with(
            issue["id"], hints={"cover_url": sent["cover_url"], "skip_title_search": True})

    @pytest.mark.usefixtures("portal")
    def test_a_refused_card_keeps_the_owner_of_the_first_one(self, editor_client, sent):
        first = _Forms(_scan(editor_client, ISSN_18).text).forms
        address = first[-1][0]["hx-post"]

        refused = editor_client.post(address, data=sent | {"publication_title": ""})

        search, form = _Forms(refused.text).forms
        assert form[0]["hx-post"] == address
        assert search[1]["page_owner"] == first[0][1]["page_owner"] != ""

    def test_a_first_card_shows_no_refusal(self, editor_client, portal):
        page = _scan(editor_client, ISSN_18).text

        assert "data-scan-error" not in page and 'role="alert"' not in page
        assert CONFIRM_AGAIN not in page

    def test_a_typed_title_is_escaped_in_both_cards(self, editor_client, sent):
        sent = sent | {"publication_title": "<b>x</b>"}

        refused = editor_client.post(
            "/api/periodicals/confirm", data=sent | {"publication_issn": "2049-3631"})
        added = editor_client.post("/api/periodicals/confirm", data=sent)

        assert "<b>" not in refused.text and "<b>" not in added.text
        assert 'value="&lt;b&gt;x&lt;/b&gt;"' in refused.text
        assert "All issues of &lt;b&gt;x&lt;/b&gt;</a>" in added.text
