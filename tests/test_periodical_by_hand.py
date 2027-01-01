"""An issue of a magazine or a journal, added and edited by hand (#312)."""

import json
import re
from unittest.mock import AsyncMock, patch

import pytest

from app.services import item_merge, item_write, periodical_records, provider_result, upc
from app.services.periodical_issues import Issue, file_issue, title_of
from tests.conftest import _insert_item, _insert_location
from tests.test_features_gate import off

ADD = "/api/periodicals/issues"
JOURNAL = "Journal of Shelves"
ISSN = "2280-1472"
CODE = "977228014790460066"  # the carrier of ISSN, with an add-on


def _add(client, **fields):
    return client.post(ADD, data={"publication_title": JOURNAL, **fields})


def _status(resp):
    found = re.search(r'data-scan-status="(\w+)"', resp.text)
    return found and found[1]


def _refusal(resp):
    """The reason a form was refused, which must go to the form's own place."""
    assert resp.status_code == 200
    assert resp.headers["HX-Retarget"] == "find [data-issue-message]"
    assert "HX-Trigger" not in resp.headers
    return re.search(r'<p role="alert"[^>]*>(.*?)(?: <a|</p>)', resp.text)[1]


def _issues(db):
    db.commit()  # G48
    return [dict(r) for r in db.execute(
        "SELECT i.id, i.title, i.subtitle, i.publisher, i.publish_year, i.location_id, i.owned, i.source, "
        "pi.publication_id, pi.volume, pi.issue_number, pi.issue_date, pi.cover_date_label, "
        "pi.barcode_ean, pi.barcode_supplement "
        "FROM periodical_issues pi JOIN items_live i ON i.id = pi.item_id ORDER BY i.id")]


def _publications(db):
    db.commit()
    return [tuple(r) for r in db.execute(
        "SELECT title, issn, publisher FROM periodical_publications_live ORDER BY id")]


# --- adding -------------------------------------------------------------------


@pytest.mark.parametrize("fields, title, year", [
    ({"volume": "2", "issue_number": "1"}, "Vol. 2 No. 1", None),
    ({"volume": "2"}, "Vol. 2", None),
    ({"issue_number": "7"}, "No. 7", None),
    ({"issue_date": "2024-05-03"}, "2024-05-03", 2024),
    ({"cover_date_label": "May 2024"}, "May 2024", 2024),
    ({"cover_date_label": "2024"}, "2024", 2024),
    ({"cover_date_label": "Spring 2024"}, "Spring 2024", 2024),
    ({"volume": "3", "cover_date_label": "Winter 2023/2024"}, "Vol. 3, Winter 2023/2024", 2024),
])
def test_one_part_is_enough_and_names_the_item(editor_client, db, fields, title, year):
    resp = _add(editor_client, **fields)

    assert _status(resp) == "added"
    assert json.loads(resp.headers["HX-Trigger"])["issue-saved"] is True
    [issue] = _issues(db)
    assert (issue["title"], issue["publish_year"]) == (f"{JOURNAL} — {title}", year)
    assert {k: issue[k] for k in fields} == fields
    assert (issue["owned"], issue["source"], issue["barcode_ean"]) == (1, "manual", None)


def test_everything_typed_is_kept(editor_client, db):
    shelf = _insert_location(db, "Rack")
    db.commit()

    _add(editor_client, publication_issn="22801472", publisher="Shelf Press", volume="2",
         issue_number="1", theme="Folding <chairs>", location_id=str(shelf), tags="Research")

    [issue] = _issues(db)
    assert (issue["subtitle"], issue["publisher"], issue["location_id"]) == ("Folding <chairs>", "Shelf Press", shelf)
    assert _publications(db) == [(JOURNAL, ISSN, "Shelf Press")]
    assert db.execute("SELECT COUNT(*) FROM item_tags WHERE item_id = ?", (issue["id"],)).fetchone()[0] == 1
    assert db.execute("SELECT location_id FROM copies_live WHERE item_id = ?", (issue["id"],)).fetchone()[0] == shelf
    page = editor_client.get(f"/periodicals/{issue['publication_id']}").text
    assert "Folding &lt;chairs&gt;" in page


def test_a_long_title_keeps_its_issue_in_the_card_and_the_toast(editor_client):
    name = "International Journal of the History of Folding Furniture"
    resp = _add(editor_client, publication_title=name, volume="2", issue_number="1")
    toast = json.loads(resp.headers["HX-Trigger"])["showToast"]["message"]
    assert toast.startswith("Added: International Journal of the") and toast.endswith("… — Vol. 2 No. 1")
    assert '<p class="font-medium" data-scan-title>' in resp.text


def test_a_wish(editor_client, db):
    assert _status(_add(editor_client, volume="2", issue_number="1", mode="wishlist")) == "wishlisted"
    [issue] = _issues(db)
    assert issue["owned"] == 0
    # Bought: the same issue, typed again in the collection.
    assert _status(_add(editor_client, volume="2", issue_number="1")) == "promoted"
    assert [i["owned"] for i in _issues(db)] == [1]


@pytest.mark.parametrize("fields", [{"cover_date_label": "Spring 2024"}, {"volume": "2"}, {"issue_number": "7"}])
def test_a_wish_is_not_bought_when_nothing_precise_agrees(editor_client, db, fields):
    _add(editor_client, mode="wishlist", **fields)
    assert _status(_add(editor_client, mode="wishlist", **fields)) == "duplicate"
    assert _status(_add(editor_client, **fields)) == "added"
    assert [i["owned"] for i in _issues(db)] == [0, 1]


@pytest.mark.parametrize("fields, reason", [
    ({}, "Enter a volume, an issue number or a date."),
    ({"theme": "Chairs", "volume": "  "}, "Enter a volume, an issue number or a date."),
    ({"publication_title": " ", "volume": "2"}, "Enter the title of the publication."),
    ({"volume": "2", "publication_issn": "2280-1473"}, "ISSN check digit is invalid"),
    ({"issue_date": "Spring 2024"}, "The issue date is not a valid date."),
    ({"issue_date": "2024-02-31"}, "The issue date is not a valid date."),
    ({"issue_date": "275760-06-15"}, "The issue date is not a valid date."),
    ({"issue_date": "2757-06-15"}, "The year of the issue date cannot be right: 2757."),
    ({"issue_date": "0202-06-15"}, "The year of the issue date cannot be right: 202."),
    ({"volume": "2", "location_id": "9999"}, "Selected location no longer exists"),
])
def test_a_refusal_files_nothing(editor_client, db, fields, reason):
    assert _refusal(_add(editor_client, **fields)) == reason
    assert _issues(db) == [] and _publications(db) == []


def test_a_known_publication_is_used_and_not_renamed(editor_client, db):
    _add(editor_client, volume="1", publication_issn=ISSN)
    _add(editor_client, volume="2", publication_title=JOURNAL.lower(), publisher="Shelf Press")
    _add(editor_client, volume="3", publication_title=f"{JOURNAL.upper()}.", publication_issn=ISSN)

    assert _publications(db) == [(JOURNAL, ISSN, "Shelf Press")]
    assert [i["title"] for i in _issues(db)] == [f"{JOURNAL} — Vol. {n}" for n in (1, 2, 3)]
    # An issue with no publisher typed takes the publication's.
    assert _issues(db)[2]["publisher"] == "Shelf Press"


def test_a_title_and_the_issn_of_another_publication_are_refused(editor_client, db):
    _add(editor_client, volume="1", publication_issn=ISSN)
    resp = _add(editor_client, volume="50", publication_title="Alpha <1>", publication_issn=ISSN)
    assert _refusal(resp) == f"The ISSN {ISSN} belongs to “{JOURNAL}”. Correct the ISSN or the title."
    assert len(_issues(db)) == 1 and len(_publications(db)) == 1
    assert _status(_add(editor_client, volume="50", publication_title="Alpha <1>")) == "added"
    assert [p[0] for p in _publications(db)] == [JOURNAL, "Alpha <1>"]


@pytest.mark.parametrize("issn", ["abc", "-"])
def test_an_issn_without_a_digit_is_refused_and_not_ignored(editor_client, db, issn):
    reason = "ISSN must contain seven digits and a valid check character"
    assert _refusal(_add(editor_client, volume="1", publication_issn=issn)) == reason
    assert reason in _look_up(editor_client, issn).text
    _add(editor_client, volume="1")
    assert _refusal(_edit(editor_client, _issues(db)[0]["id"], volume="2", publication_issn=issn)) == reason


@pytest.mark.parametrize("volume, number, kept", [
    ("Vol. 2", "No. 1", ("2", "1")), ("vol.2", "#1", ("2", "1")), ("Volume 2", "Nr 1", ("2", "1")),
    ("Bd. 2", "Heft 1", ("2", "1")), ("Vol. II", "n° 1", ("II", "1")),
    # A name, not a figure behind a word.
    ("Volta", "Issue Zero", ("Volta", "Issue Zero")), ("Vol. A", "Nova", ("Vol. A", "Nova")),
])
def test_the_word_before_a_volume_or_number_is_taken_away(editor_client, db, volume, number, kept):
    _add(editor_client, volume=volume, issue_number=number)
    [issue] = _issues(db)
    assert (issue["volume"], issue["issue_number"]) == kept
    assert issue["title"] == f"{JOURNAL} — Vol. {kept[0]} No. {kept[1]}"


def test_two_publications_of_one_title_need_the_issn(editor_client, db):
    for issn in ("1059-1028", "1357-0978"):
        periodical_records.upsert_publication(db, title="Wired", issn=issn)
    db.commit()

    assert _refusal(_add(editor_client, publication_title="Wired", volume="1")).startswith("Several publications")
    assert _status(_add(editor_client, publication_title="Wired", volume="1",
                        publication_issn="1357-0978")) == "added"


@pytest.mark.parametrize("first, again, status", [
    ({"volume": "2", "issue_number": "1"}, {"volume": "2", "issue_number": "1"}, "duplicate"),
    ({"volume": "2", "issue_number": "1"}, {"volume": "02", "issue_number": "01"}, "duplicate"),
    ({"cover_date_label": "Spring 2024"}, {"cover_date_label": "spring  2024"}, "duplicate"),
    ({"volume": "2"}, {"volume": "2"}, "duplicate"),
    ({"issue_date": "2024-05-03"}, {"issue_date": "2024-05-03", "issue_number": "4"}, "duplicate"),
    ({"volume": "2", "issue_number": "1"}, {"volume": "2", "issue_number": "2"}, "added"),
    ({"volume": "2", "issue_number": "1"}, {"volume": "2"}, "added"),
    ({"volume": "3", "issue_number": "1"}, {"volume": "III", "issue_number": "1"}, "duplicate"),
    ({"volume": "IV"}, {"volume": "6"}, "added"),
    ({"volume": "100"}, {"volume": "C"}, "added"),  # a letter
    ({"volume": "110"}, {"volume": "CX"}, "duplicate"),
    ({"issue_number": "5", "volume": "2", "cover_date_label": "2024"},
     {"issue_number": "5", "issue_date": "2024-05-03"}, "duplicate"),
    # A label or a year alone is not precise, and one without a year names no issue.
    ({"cover_date_label": "2024"}, {"volume": "2", "issue_number": "5", "cover_date_label": "2024"}, "added"),
    ({"cover_date_label": "September 2026"}, {"issue_number": "37", "cover_date_label": "September 2026"}, "added"),
    ({"issue_number": "7"}, {"issue_number": "7", "cover_date_label": "2024"}, "added"),
    ({"cover_date_label": "Summer Special"}, {"cover_date_label": "Summer Special"}, "added"),
    # One date on two issues, and numbers that start again each year.
    ({"issue_number": "1", "cover_date_label": "2024"}, {"issue_number": "2", "cover_date_label": "2024"}, "added"),
    ({"issue_number": "1", "cover_date_label": "2023"}, {"issue_number": "1", "cover_date_label": "2024"}, "added"),
    ({"issue_number": "1", "cover_date_label": "2023/24"}, {"issue_number": "1", "cover_date_label": "2024"}, "duplicate"),
    ({"cover_date_label": "2024", "theme": "Chairs"}, {"cover_date_label": "2024", "theme": "Tables"}, "added"),
])
def test_what_is_the_same_issue(editor_client, db, first, again, status):
    _add(editor_client, **first)
    resp = _add(editor_client, **again)

    assert _status(resp) == status
    assert len(_issues(db)) == (1 if status == "duplicate" else 2)
    if status == "duplicate":
        [issue] = _issues(db)
        assert f'<a href="/item/{issue["id"]}"' in resp.text  # named, with a link
        assert f'hx-post="/api/items/{issue["id"]}/scan-copy"' in resp.text  # a second copy
        assert "issue-saved" not in json.loads(resp.headers["HX-Trigger"])


def test_an_issue_in_trash_comes_back(editor_client, db):
    _add(editor_client, volume="2", issue_number="1")
    [issue] = _issues(db)
    item_write.trash_item(db, issue["id"])
    db.commit()

    assert _status(_add(editor_client, volume="2", issue_number="1")) == "restored"
    assert [i["id"] for i in _issues(db)] == [issue["id"]]


def test_the_newest_issue_comes_first(editor_client, db):
    for volume, number, label in (("1", "4", "2023"), ("2", "10", "2024"), ("2", "9", "2024"), ("2", "1", "")):
        _add(editor_client, volume=volume, issue_number=number, cover_date_label=label)
    [publication] = {i["publication_id"] for i in _issues(db)}
    assert [(i["volume"], i["issue_number"]) for i in periodical_records.issues_for_publication(db, publication)] \
        == [("2", "10"), ("2", "9"), ("1", "4"), ("2", "1")]


# --- who may, and where the form is ---------------------------------------------


def test_a_viewer_cannot_add_or_edit(viewer_client, db):
    item_id = _insert_item(db, title="Mag", isbn=None, media_type="magazine")
    publication = periodical_records.upsert_publication(db, title=JOURNAL)
    db.commit()

    assert viewer_client.post(ADD, data={"publication_title": JOURNAL, "volume": "1"}).status_code == 403
    assert viewer_client.post(f"{ADD}/{item_id}", data={"publication_title": JOURNAL, "volume": "1"}).status_code == 403
    for page in ("/periodicals/add", f"/periodicals/issue/{item_id}"):
        assert viewer_client.get(page, follow_redirects=False).status_code == 303
    for page in ("/periodicals", f"/periodicals/{publication}", f"/item/{item_id}"):
        text = viewer_client.get(page).text
        assert "/periodicals/add" not in text and "/periodicals/issue/" not in text
    assert _issues(db) == []


@pytest.mark.parametrize("edit", [False, True])
@pytest.mark.parametrize("lost", ["role", "membership"])
def test_the_role_is_read_again_under_the_lock(client, editor_user, db, monkeypatch, edit, lost):
    """The role is lowered after the request was let in and before it writes."""
    import app.auth as auth_mod
    from app.database import get_db
    from tests.conftest import signed_in

    item_id = _insert_item(db, title="Mag", isbn=None, media_type="magazine")
    db.commit()
    signed_in(client, editor_user)
    real = auth_mod.identify

    def identify(request):
        identity = real(request)
        with get_db() as conn:
            conn.execute("UPDATE household_members SET role = 'viewer' WHERE user_id = ?" if lost == "role"
                         else "DELETE FROM household_members WHERE user_id = ?", (editor_user["id"],))
        return identity

    monkeypatch.setattr(auth_mod, "identify", identify)
    resp = client.post(f"{ADD}/{item_id}" if edit else ADD, data={"publication_title": JOURNAL, "volume": "1"})

    assert resp.status_code == 403
    assert _issues(db) == [] and _publications(db) == []


def test_with_the_feature_off_nothing_offers_or_takes_it(editor_client, db):
    item_id = _insert_item(db, title="Mag", isbn=None, media_type="magazine")
    db.commit()
    assert "data-issue-form" in editor_client.get("/scan?add=manual").text
    off("periodicals")

    assert "data-issue-form" not in editor_client.get("/scan?add=manual").text
    assert "/periodicals/" not in editor_client.get(f"/item/{item_id}").text
    for address in (ADD, f"{ADD}/{item_id}"):
        assert editor_client.post(address, data={"publication_title": JOURNAL, "volume": "1"}).status_code == 403
    assert editor_client.get("/api/periodicals/publication?publication_issn=" + ISSN).status_code == 403
    for page in ("/periodicals/add", f"/periodicals/issue/{item_id}"):
        assert "data-issue-form" not in editor_client.get(page).text
    assert _issues(db) == []


def _typed(html):
    return re.search(r'name="publication_title"[^>]*?value="([^"]*)"', html, re.S)[1]


def test_the_form_opens_with_the_publication_it_came_from(editor_client, db, with_base_path):
    _add(editor_client, volume="1", publication_issn=ISSN)
    [issue] = _issues(db)
    publication = issue["publication_id"]
    base = with_base_path

    assert f'href="{base}/periodicals/add?publication={publication}"' in editor_client.get(f"/periodicals/{publication}").text
    assert f'href="{base}/periodicals/add"' in editor_client.get("/periodicals").text
    page = editor_client.get(f"/periodicals/add?publication={publication}").text
    assert _typed(page) == JOURNAL and f'value="{ISSN}"' in page
    assert f'hx-post="{base}{ADD}"' in page
    assert f'<option value="{JOURNAL}">ISSN {ISSN}</option>' in page
    # "Add another like this" on an issue, and an address that names nothing.
    assert _typed(editor_client.get(f"/scan?add=manual&from={issue['id']}").text) == JOURNAL
    for wrong in ("999", "x", "-1", ""):
        assert _typed(editor_client.get(f"/periodicals/add?publication={wrong}").text) == ""


# --- the ISSN lookup --------------------------------------------------------------


@pytest.fixture
def lookup():
    fake = AsyncMock(return_value=provider_result.found(
        "issn_portal", {"title": "Found & Co", "publisher": "The Press", "language": "en"}))
    with patch("app.services.issn_portal.lookup", new=fake):
        yield fake


def _look_up(client, issn, **more):
    return client.get("/api/periodicals/publication", params={"publication_issn": issn, **more})


def test_a_lookup_fills_the_publication(editor_client, lookup):
    resp = _look_up(editor_client, "22801472", publication_title="Typed")
    assert _typed(resp.text) == "Found &amp; Co"
    assert f'value="{ISSN}"' in resp.text and 'value="The Press"' in resp.text
    assert lookup.await_args.args[0] == ISSN


def test_a_known_issn_and_a_wrong_one_ask_nobody(editor_client, db, lookup):
    periodical_records.upsert_publication(db, title=JOURNAL, issn=ISSN)
    db.commit()
    assert _typed(_look_up(editor_client, ISSN).text) == JOURNAL
    assert "ISSN check digit is invalid" in _look_up(editor_client, "2280-1473").text
    assert "Enter an ISSN first." in _look_up(editor_client, "").text
    lookup.assert_not_awaited()


@pytest.mark.parametrize("answer, words", [
    (provider_result.no_match("issn_portal"), "No publication was found"),
    (provider_result.rate_limited("issn_portal"), "is limiting requests"),
    (provider_result.transport_failed("issn_portal"), "could not be reached"),
])
def test_a_failed_lookup_says_why_and_keeps_what_was_typed(editor_client, lookup, answer, words):
    lookup.return_value = answer
    page = _look_up(editor_client, ISSN, publication_title="Typed", publisher="Mine").text
    assert words in page
    assert _typed(page) == "Typed" and 'value="Mine"' in page


# --- editing ------------------------------------------------------------------------


def _edit(client, item_id, **fields):
    return client.post(f"{ADD}/{item_id}", data={"publication_title": JOURNAL, **fields})


@pytest.mark.parametrize("title, after", [
    (JOURNAL, f"{JOURNAL} — Vol. 2 No. 1"),  # the bare name says less than the issue does
    ("My own words", "My own words"),
])
def test_a_plain_magazine_gets_its_publication(editor_client, db, title, after):
    item_id = _insert_item(db, title=title, isbn=None, media_type="magazine", publisher="Shelf Press")
    db.commit()
    assert "item-publication" not in editor_client.get(f"/item/{item_id}").text
    assert f'href="/periodicals/issue/{item_id}"' in editor_client.get(f"/item/{item_id}").text

    resp = _edit(editor_client, item_id, volume="2", issue_number="1", cover_date_label="Spring 2024")

    assert resp.headers["HX-Redirect"] == f"/item/{item_id}"
    [issue] = _issues(db)
    assert (issue["title"], issue["volume"], issue["publish_year"]) == (after, "2", 2024)
    assert _publications(db) == [(JOURNAL, None, "Shelf Press")]
    page = editor_client.get(f"/item/{item_id}").text
    assert "item-publication" in page and "Spring 2024" in page


def test_a_scanned_issue_can_be_edited_and_keeps_its_barcode(editor_client, db):
    editor_client.post("/api/periodicals/confirm", data={
        "raw_barcode": CODE, "publication_title": "Jurnal", "issue_number": "1"})
    [before] = _issues(db)
    page = editor_client.get(f"/periodicals/issue/{before['id']}").text
    assert _typed(page) == "Jurnal" and CODE in page

    _edit(editor_client, before["id"], publication_issn=ISSN, publication_title="Jurnal",
          volume="4", issue_number="2", theme="Chairs")

    [after] = _issues(db)
    assert (after["title"], after["subtitle"]) == ("Jurnal — Vol. 4 No. 2", "Chairs")
    assert after["barcode_ean"] + after["barcode_supplement"] == CODE


def test_a_title_from_before_the_volume_was_in_it_follows_too(editor_client, db):
    _add(editor_client, volume="4", issue_number="2")
    [issue] = _issues(db)
    db.execute("UPDATE items SET title = ? WHERE id = ?", (f"{JOURNAL} — No. 2", issue["id"]))
    db.commit()
    _edit(editor_client, issue["id"], volume="4", issue_number="3")
    assert _issues(db)[0]["title"] == f"{JOURNAL} — Vol. 4 No. 3"


def test_another_publication_leaves_no_empty_one(editor_client, db):
    for n in ("1", "2"):
        _add(editor_client, volume=n, publication_title="Jurnal")
    one, two = _issues(db)
    _add(editor_client, volume="9")
    _edit(editor_client, one["id"], volume="1")
    assert [p[0] for p in _publications(db)] == ["Jurnal", JOURNAL]
    assert _issues(db)[0]["title"] == f"{JOURNAL} — Vol. 1"
    _edit(editor_client, two["id"], volume="2")
    assert [p[0] for p in _publications(db)] == [JOURNAL]


def _page_titles(db):
    return [i["title"] for i in _issues(db)]


@pytest.mark.parametrize("own, typed", [
    (None, None), (ISSN, ISSN),
    (None, ISSN),  # corrected with Look up title
])
def test_a_corrected_title_changes_the_publication_for_all_its_issues(editor_client, db, own, typed):
    for volume in ("1", "2", "3"):
        _add(editor_client, volume=volume, publication_title="jurnal", publication_issn=own or "")
    one, two, three = _issues(db)
    db.execute("UPDATE items SET title = 'My own words' WHERE id = ?", (three["id"],))
    db.commit()
    assert "changes the publication for all its issues" in editor_client.get(f"/periodicals/issue/{one['id']}").text

    for title in ("Jurnal", JOURNAL):  # capitals count
        resp = _edit(editor_client, one["id"], volume="1", publication_title=title, publication_issn=typed or "")
        assert "HX-Redirect" in resp.headers
        assert _publications(db) == [(title, typed, None)]
        assert _page_titles(db) == [f"{title} — Vol. 1", f"{title} — Vol. 2", "My own words"]


def test_a_title_that_is_here_already_takes_only_this_issue(editor_client, db):
    _add(editor_client, volume="1", publication_issn=ISSN)
    _add(editor_client, volume="1", publication_title="Other", publication_issn="1059-1028")
    _add(editor_client, volume="2", publication_title="Other")
    moving = _issues(db)[2]["id"]

    _edit(editor_client, moving, volume="2", publication_issn="1059-1028")

    assert [p[:2] for p in _publications(db)] == [(JOURNAL, ISSN), ("Other", "1059-1028")]
    assert _page_titles(db) == [f"{JOURNAL} — Vol. 1", "Other — Vol. 1", f"{JOURNAL} — Vol. 2"]
    # The ISSN of one and the title of the other.
    assert "belongs to" in _refusal(_edit(editor_client, moving, volume="2", publication_issn="1059-1028"))


def test_an_emptied_issn_is_a_correction_too(editor_client, db):
    _add(editor_client, volume="1", publication_issn=ISSN)
    _add(editor_client, volume="2")
    one, _two = _issues(db)
    _edit(editor_client, one["id"], volume="1")
    assert _publications(db) == [(JOURNAL, None, None)]


def test_a_refused_edit_does_not_rename(editor_client, db):
    _add(editor_client, volume="1")
    _add(editor_client, volume="2")
    before = _issues(db)
    _refusal(_edit(editor_client, before[1]["id"], volume="1", publication_title="New name"))
    assert _issues(db) == before and _publications(db) == [(JOURNAL, None, None)]


def test_the_year_follows_the_dates(editor_client, db):
    _add(editor_client, cover_date_label="Spring 2023")
    item_id = _issues(db)[0]["id"]
    for fields, year in (({"volume": "1"}, None), ({"cover_date_label": "Autumn 2022"}, 2022)):
        _edit(editor_client, item_id, **fields)
        assert _issues(db)[0]["publish_year"] == year
    db.execute("UPDATE items SET publish_year = 1999 WHERE id = ?", (item_id,))  # typed by somebody
    db.commit()
    _edit(editor_client, item_id, cover_date_label="2021")
    assert _issues(db)[0]["publish_year"] == 1999


def test_an_edit_into_another_issue_is_refused(editor_client, db):
    _add(editor_client, volume="1")
    _add(editor_client, volume="2")
    one, two = _issues(db)

    resp = _edit(editor_client, two["id"], volume="1")

    assert _refusal(resp) == "Another item is already this issue."
    assert f'href="/item/{one["id"]}"' in resp.text
    assert _issues(db) == [one, two]
    # Saved unchanged, it is not its own duplicate.
    assert "HX-Redirect" in _edit(editor_client, two["id"], volume="2").headers


def test_only_a_live_magazine_can_be_edited(editor_client, db):
    book = _insert_item(db, title="Book")
    gone = _insert_item(db, title="Gone", isbn=None, media_type="magazine")
    item_write.trash_item(db, gone)
    db.commit()
    for item_id in (book, gone, 999):
        assert _refusal(_edit(editor_client, item_id, volume="1")) == "This magazine is no longer here."
        assert editor_client.get(f"/periodicals/issue/{item_id}", follow_redirects=False).status_code == 303
    assert _issues(db) == [] and _publications(db) == []


def test_another_library_and_its_publications_stay_apart(two_households, db):
    from app import household
    from app.database import get_db

    client = two_households["client"]  # library 2
    ours = _insert_item(db, title="Mag", isbn=None, media_type="magazine")
    periodical_records.upsert_publication(db, title=JOURNAL, issn=ISSN)
    before = _issues(db)  # the fixture's own

    assert _refusal(_edit(client, ours, volume="1")) == "This magazine is no longer here."
    assert JOURNAL not in client.get("/periodicals/add").text
    assert _status(_add(client, volume="1", publication_issn=ISSN)) == "added"
    with household.household_scope(2), get_db() as theirs:
        assert (JOURNAL, ISSN, None) in _publications(theirs)
        assert len([i for i in _issues(theirs) if i["title"].startswith(JOURNAL)]) == 1
    assert _issues(db) == before


# --- a later scan --------------------------------------------------------------------


def _confirm(client, **fields):
    return client.post("/api/periodicals/confirm", data={
        "raw_barcode": CODE, "publication_title": JOURNAL, "publication_issn": ISSN, **fields})


def test_a_scan_with_the_same_number_joins_and_is_found_next_time(editor_client, db):
    _add(editor_client, volume="2", issue_number="1")

    resp = _confirm(editor_client, volume="2", issue_number="1", cover_date_label="Spring 2024")

    assert _status(resp) == "duplicate" and "scan-barcode-joined" in resp.text
    [issue] = _issues(db)
    assert issue["barcode_ean"] + issue["barcode_supplement"] == CODE
    assert issue["cover_date_label"] == "Spring 2024"  # what the form had left out
    assert _publications(db) == [(JOURNAL, ISSN, None)]
    again = editor_client.post("/api/scan", data={"isbn": CODE, "mode": "add", "media_type": "auto"})
    assert _status(again) == "duplicate"
    assert "scan-barcode-joined" not in _confirm(editor_client, volume="2", issue_number="1").text


def _choices(card):
    """The answers under "Is it one of these issues?": value -> text, in order."""
    return dict(re.findall(r'<input type="radio" name="join" value="(\w+)"[^>]*>\s*<span[^>]*>([^<]*)</span>', card))


def test_the_answer_survives_a_refusal(editor_client, db):
    """The card comes back with what was chosen, and nothing else is."""
    _add(editor_client, issue_number="5")
    [old] = _issues(db)
    for answer in ("new", str(old["id"])):
        card = _confirm(editor_client, raw_barcode=CARRIER, issue_number="5", publication_issn="1", join=answer)
        assert _status(card) == "periodical_confirm"
        assert list(_choices(card.text)) == ["new", str(old["id"])]
        assert re.findall(r'value="(\w+)"[^>]* checked', card.text) == [answer]


def test_a_scan_that_could_be_a_typed_issue_asks(editor_client, db, lookup):
    lookup.return_value = provider_result.found("issn_portal", {"title": f"{JOURNAL} (Online)"})
    _add(editor_client, cover_date_label="Spring 2024")
    [issue] = _issues(db)

    # The register's title is longer, and the question is on the first card already.
    card = editor_client.post("/api/scan", data={"isbn": CODE, "mode": "add", "media_type": "auto"}).text
    assert list(_choices(card)) == ["new", str(issue["id"])] and " checked" not in card

    asked = _confirm(editor_client, issue_number="1")
    assert _status(asked) == "periodical_confirm" and "Say below whether" in asked.text
    assert len(_issues(db)) == 1

    joined = _confirm(editor_client, issue_number="1", join=str(issue["id"]))
    assert _status(joined) == "duplicate"
    [after] = _issues(db)
    assert (after["id"], after["issue_number"], after["barcode_ean"]) == (issue["id"], "1", CODE[:13])


@pytest.mark.parametrize("fields", [{"join": "new"}, {"volume": "3"}, {"cover_date_label": "2021"}])
def test_a_scan_that_is_another_issue_is_filed(editor_client, db, fields):
    _add(editor_client, volume="2", cover_date_label="Spring 2024")
    assert _status(_confirm(editor_client, **fields)) == "added"
    assert [bool(i["barcode_ean"]) for i in _issues(db)] == [False, True]


@pytest.mark.parametrize("typed", [
    {"volume": "2", "cover_date_label": "2024"}, {"volume": "2", "issue_number": "5"}])
def test_no_it_is_another_issue_is_obeyed(editor_client, db, typed):
    _add(editor_client, **typed)
    resp = _confirm(editor_client, volume="2", issue_number="5", cover_date_label="2024", join="new")
    assert _status(resp) == "added"
    old, new = _issues(db)
    assert (old["barcode_ean"], old["issue_number"]) == (None, typed.get("issue_number"))
    assert new["barcode_ean"] + new["barcode_supplement"] == CODE
    # The very barcode is the same issue, whatever the answer.
    assert _status(_confirm(editor_client, volume="2", issue_number="5", join="new")) == "duplicate"
    assert len(_issues(db)) == 2


@pytest.mark.parametrize("fields", [
    {"cover_date_label": "Spring 2024"}, {"volume": "2"}, {"issue_number": "7"}])
def test_a_scan_asks_when_nothing_precise_agrees(editor_client, db, fields):
    _add(editor_client, mode="wishlist", **fields)
    before = _issues(db)
    assert "Say below whether" in _confirm(editor_client, **fields).text
    assert _issues(db) == before


CARRIER = CODE[:13]  # names the publication only


@pytest.mark.parametrize("first, again", [
    ((CARRIER, {"issue_number": "205", "cover_date_label": "February 2026"}), (CARRIER, {"issue_number": "205"})),
    ((CARRIER, {"issue_number": "205"}), (CARRIER, {"issue_number": "205", "cover_date_label": "February 2026"})),
    ((CARRIER, {"cover_date_label": "September 2026"}), (CARRIER, {"cover_date_label": "September 2026"})),
    ((CARRIER, {"volume": "2", "issue_number": "5"}), (CARRIER, {"volume": "II"})),
    # One of the two scans had the add-on.
    ((CARRIER, {"issue_number": "205", "issue_date": "2026-02-01"}), (CODE, {"issue_number": "205"})),
    ((CODE, {"issue_number": "205", "cover_date_label": "February 2026"}), (CARRIER, {"issue_number": "205"})),
])
@pytest.mark.parametrize("answer", ["yes", "no"])
def test_a_second_scan_with_something_in_common_asks(editor_client, db, first, again, answer):
    shelf = _insert_location(db, "Rack 7")
    db.commit()
    _confirm(editor_client, raw_barcode=first[0], location_id=str(shelf), **first[1])
    [old] = _issues(db)

    asked = _confirm(editor_client, raw_barcode=again[0], **again[1])
    assert _status(asked) == "periodical_confirm" and "Say below whether" in asked.text
    option = _choices(asked.text)[str(old["id"])]
    parts = first[1]
    name = " ".join(filter(None, (
        f"Vol. {parts['volume']}" if "volume" in parts else "",
        f"No. {parts['issue_number']}" if "issue_number" in parts else "")))
    day = parts.get("cover_date_label") or parts.get("issue_date")
    assert option == " · ".join(filter(None, (name, day, "Rack 7", JOURNAL)))
    assert _issues(db) == [old]

    resp = _confirm(editor_client, raw_barcode=again[0], **again[1], join=str(old["id"]) if answer == "yes" else "new")
    after = _issues(db)
    if answer == "no":
        assert _status(resp) == "added" and len(after) == 2 and after[0] == old
        return
    assert _status(resp) == "duplicate"
    [issue] = after
    assert issue["barcode_supplement"] == (CODE[13:] if CODE in (first[0], again[0]) else None)
    parts = ("volume", "issue_number", "issue_date", "cover_date_label")
    assert {f: issue[f] for f in parts} == {f: first[1].get(f) or again[1].get(f) for f in parts}


@pytest.mark.parametrize("first, again", [
    ((CARRIER, {"issue_number": "205"}), (CARRIER, {"issue_number": "206"})),
    ((CARRIER, {"issue_number": "5", "cover_date_label": "2026"}), (CARRIER, {"issue_number": "5", "cover_date_label": "2027"})),
    ((CARRIER, {"issue_number": "205"}), (CARRIER, {"cover_date_label": "May 2026"})),  # nothing agrees
    ((CARRIER, {}), (CARRIER, {})),
    ((CODE, {"issue_number": "5"}), (CARRIER + "60067", {"issue_number": "5"})),  # two add-ons
])
def test_a_second_scan_that_is_surely_or_likely_another_asks_nothing(editor_client, db, first, again):
    for code, fields in (first, again):
        assert _status(_confirm(editor_client, raw_barcode=code, **fields)) == "added"
    assert len(_issues(db)) == 2


@pytest.mark.parametrize("check", ["", "1"])  # Check before adding
def test_an_issue_scanned_without_its_add_on_always_ends_in_the_card(editor_client, editor_user, db, lookup, check):
    from app.services import api_tokens

    lookup.return_value = provider_result.found("issn_portal", {"title": JOURNAL})
    _confirm(editor_client, raw_barcode=CARRIER, issue_number="205", cover_date_label="May 2026")
    before = _issues(db)
    card = editor_client.post("/api/scan", data={
        "isbn": CARRIER, "mode": "add", "media_type": "auto", "check": check})
    assert _status(card) == "periodical_confirm"
    assert "Say below whether" in _confirm(editor_client, raw_barcode=CARRIER, issue_number="205").text

    raw = api_tokens.create(db, editor_user["id"], "app", household_id=1, can_write=True)["token"]
    db.commit()
    editor_client.cookies.clear()
    answer = editor_client.post("/api/v1/scan", json={"code": CARRIER, "mode": "add"},
                                headers={"Authorization": f"Bearer {raw}"}).json()
    assert answer["status"] == "needs_choice"
    assert _issues(db) == before


def test_yes_buys_a_wish_that_was_scanned(editor_client, db):
    _confirm(editor_client, raw_barcode=CARRIER, issue_number="5", mode="wishlist")
    [wish] = _issues(db)
    assert "Say below whether" in _confirm(editor_client, raw_barcode=CARRIER, issue_number="5").text
    assert _status(_confirm(editor_client, raw_barcode=CARRIER, issue_number="5", join=str(wish["id"]))) == "promoted"
    assert [(i["id"], i["owned"]) for i in _issues(db)] == [(wish["id"], 1)]


def test_a_scan_keeps_a_corrected_title(editor_client, db, lookup):
    lookup.return_value = provider_result.found("issn_portal", {"title": "Der Spiegel (Hamburg)"})
    _confirm(editor_client, publication_title="Der Spiegel (Hamburg)", issue_number="1")
    [one] = _issues(db)
    _edit(editor_client, one["id"], publication_title="Der Spiegel", publication_issn=ISSN, issue_number="1")

    third = CARRIER + "60067"
    card = editor_client.post("/api/scan", data={"isbn": third, "mode": "add", "media_type": "auto"}).text
    assert _typed(card) == "Der Spiegel"
    # A card from before the rename: neither the title nor the ISSN is dropped.
    old_card = _confirm(editor_client, raw_barcode=third, publication_title="Der Spiegel (Hamburg)", issue_number="3")
    assert "belongs to “Der Spiegel”" in old_card.text and _status(old_card) == "periodical_confirm"
    _confirm(editor_client, raw_barcode=third, publication_title="DER SPIEGEL", issue_number="3")
    assert _publications(db) == [("Der Spiegel", ISSN, None)]
    assert _page_titles(db) == ["Der Spiegel — No. 1", "Der Spiegel — No. 3"]


def test_an_old_form_does_not_undo_a_rename(editor_client, db):
    for volume in ("1", "2"):
        _add(editor_client, volume=volume, publication_title="Jurnal")
    one, two = _issues(db)
    page = editor_client.get(f"/periodicals/issue/{one['id']}").text
    drawn = {n: re.search(rf'name="{n}" value="([^"]*)"', page)[1] for n in ("drawn_title", "drawn_issn")}
    assert drawn == {"drawn_title": "Jurnal", "drawn_issn": ""}
    _edit(editor_client, two["id"], volume="2", publication_issn=ISSN)  # somebody else

    _edit(editor_client, one["id"], publication_title="Jurnal", volume="1", cover_date_label="2024", **drawn)
    assert _publications(db) == [(JOURNAL, ISSN, None)]
    assert _issues(db)[0]["cover_date_label"] == "2024"
    # Changed in the form, it is saved.
    _edit(editor_client, one["id"], publication_title="Journal", volume="1", **drawn)
    assert _publications(db) == [("Journal", ISSN, None)]


def test_an_issue_in_trash_follows_a_rename(editor_client, db):
    for volume in ("1", "2", "3"):
        _add(editor_client, volume=volume, publication_title="Jurnal")
    one, two, three = _issues(db)
    db.execute("UPDATE items SET title = 'Mine' WHERE id = ?", (three["id"],))
    for issue in (two, three):
        item_write.trash_item(db, issue["id"])
    db.commit()
    _edit(editor_client, one["id"], volume="1")
    db.commit()
    for issue in (two, three):
        item_write.restore_item(db, issue["id"])
    assert _page_titles(db) == [f"{JOURNAL} — Vol. 1", f"{JOURNAL} — Vol. 2", "Mine"]


def test_the_title_and_year_follow_a_join(editor_client, db):
    _add(editor_client, cover_date_label="Spring")
    item_id = _issues(db)[0]["id"]
    _confirm(editor_client, volume="2", issue_number="1", issue_date="2024-04-01", join=str(item_id))
    [issue] = _issues(db)
    assert (issue["title"], issue["publish_year"]) == (f"{JOURNAL} — Vol. 2 No. 1", 2024)
    _edit(editor_client, item_id, volume="2", issue_number="2", publication_issn=ISSN)
    assert _issues(db)[0]["title"] == f"{JOURNAL} — Vol. 2 No. 2"


def test_a_pick_that_is_no_choice_is_refused(editor_client, db):
    other = _insert_item(db, title="Other", isbn=None, media_type="magazine")
    db.commit()
    for join in (str(other), "999", "x"):
        resp = _confirm(editor_client, issue_number="1", join=join)
        assert "The issue you chose does not fit" in resp.text and 'name="join"' not in resp.text
    assert _issues(db) == []

    _add(editor_client, volume="2")
    before = _issues(db)
    resp = _confirm(editor_client, issue_number="1", join=str(other))
    assert "That issue is no longer a choice. Choose again." in resp.text and 'name="join"' in resp.text
    assert _issues(db) == before


def test_a_pick_that_no_longer_fits_is_said_once(editor_client, db):
    _confirm(editor_client, raw_barcode=CARRIER, issue_number="205")
    [old] = _issues(db)
    resp = _confirm(editor_client, raw_barcode=CARRIER, issue_number="206", join=str(old["id"]))
    assert "Press the button again" in resp.text and "Choose again" not in resp.text
    assert _issues(db) == [old]
    assert _status(_confirm(editor_client, raw_barcode=CARRIER, issue_number="206")) == "added"


def test_no_issue_is_offered_while_the_issn_is_anothers(editor_client, db):
    _confirm(editor_client, publication_title="Der Spiegel", issue_number="1")
    _add(editor_client, issue_number="3")
    before = _issues(db)
    typed = {"raw_barcode": CARRIER, "issue_number": "3"}

    for issn in (ISSN, ""):
        resp = _confirm(editor_client, publication_issn=issn, **typed)
        assert "belongs to “Der Spiegel”" in resp.text
        assert 'name="join"' not in resp.text and "Rack" not in resp.text
        assert f'value="{JOURNAL}"' in resp.text
    assert _issues(db) == before

    # The way out of the guide: the issue gets the publication on its own page first.
    _edit(editor_client, before[1]["id"], publication_title="Der Spiegel", issue_number="3")
    asked = _confirm(editor_client, publication_title="Der Spiegel", **typed)
    assert str(before[1]["id"]) in _choices(asked.text)
    joined = _confirm(editor_client, publication_title="Der Spiegel", join=str(before[1]["id"]), **typed)
    assert _status(joined) == "duplicate"
    assert _issues(db)[1]["barcode_ean"] == CARRIER and len(_issues(db)) == 2


def test_the_list_says_which_issue_is_a_wish(editor_client, db):
    _add(editor_client, issue_number="5", cover_date_label="May 2024", theme="Chairs", mode="wishlist")
    _add(editor_client, issue_number="6")
    text = _confirm(editor_client, raw_barcode=CARRIER, volume="1").text
    assert list(_choices(text).values()) == [
        "No, it is another issue", f"No. 5 · May 2024 · On your wishlist · {JOURNAL}: Chairs", f"No. 6 · {JOURNAL}"]


@pytest.mark.parametrize("by_hand", [True, False])
@pytest.mark.parametrize("answer", ["yes", "no"])
def test_an_issue_in_trash_is_asked_about(editor_client, db, by_hand, answer):
    shelf = _insert_location(db, "Rack 7")
    db.commit()
    typed = {"issue_number": "5", "cover_date_label": "May 2024", "location_id": str(shelf)}
    if by_hand:
        _add(editor_client, **typed)
    else:
        _confirm(editor_client, raw_barcode=CARRIER, **typed)
    [old] = _issues(db)
    item_write.trash_item(db, old["id"])
    db.commit()

    asked = _confirm(editor_client, raw_barcode=CARRIER, issue_number="5")
    assert "Say below whether" in asked.text and _issues(db) == []
    assert _choices(asked.text)[str(old["id"])] == f"No. 5 · May 2024 · in Trash · Rack 7 · {JOURNAL}"

    resp = _confirm(editor_client, raw_barcode=CARRIER, issue_number="5",
                    join=str(old["id"]) if answer == "yes" else "new")
    [issue] = _issues(db)
    if answer == "yes":
        assert _status(resp) == "restored"
        assert issue == {**old, "barcode_ean": CARRIER}
        assert db.execute("SELECT location_id FROM copies_live WHERE item_id = ?", (old["id"],)).fetchone()[0] == shelf
    else:
        assert _status(resp) == "added" and issue["id"] != old["id"]


@pytest.mark.parametrize("again", [{"issue_number": "6"}, {"volume": "1"}, {}])
def test_an_issue_in_trash_with_nothing_in_common_is_not_asked_about(editor_client, db, again):
    _add(editor_client, issue_number="5", cover_date_label="May 2024")
    item_write.trash_item(db, _issues(db)[0]["id"])
    db.commit()
    assert _status(_confirm(editor_client, raw_barcode=CARRIER, **again)) == "added"


def test_an_issue_in_the_trash_of_another_library_is_not_asked_about(two_households, db):
    from app import household
    from app.database import get_db

    client = two_households["client"]  # library 2
    with household.household_scope(1), get_db() as theirs:
        theirs.execute("BEGIN IMMEDIATE")
        filed = file_issue(theirs, Issue(issue_number="5", cover_date_label="May 2024"), title=JOURNAL, issn=None,
                           publisher=None, language=None, owned=True, location_id=None, source="manual")
        item_write.trash_item(theirs, filed.item_id)
    assert _status(_confirm(client, raw_barcode=CARRIER, issue_number="5")) == "added"


def test_a_scan_buys_a_wish_that_was_typed(editor_client, db):
    _add(editor_client, volume="2", mode="wishlist")
    [issue] = _issues(db)
    assert _status(_confirm(editor_client, join=str(issue["id"]))) == "promoted"
    assert [(i["id"], i["owned"], i["barcode_ean"]) for i in _issues(db)] == [(issue["id"], 1, CODE[:13])]


def test_a_stored_barcode_is_never_replaced(editor_client, db):
    _confirm(editor_client, issue_number="1")
    other = CODE[:13] + "60067"
    assert _status(editor_client.post("/api/periodicals/confirm", data={
        "raw_barcode": other, "publication_title": JOURNAL, "issue_number": "1"})) == "added"
    # A read without the add-on, then one with it: the add-on is filled in.
    db.execute("UPDATE periodical_issues SET barcode_supplement = NULL WHERE barcode_supplement = '60067'")
    db.commit()
    [first, second] = _issues(db)
    assert periodical_records.attach_barcode(
        db, second["id"], issn=None, barcode_ean=CODE[:13], barcode_supplement="60067")
    assert not periodical_records.attach_barcode(
        db, first["id"], issn=None, barcode_ean=CODE[:13], barcode_supplement="60067")


# --- the rest of the app -----------------------------------------------------------------


def test_a_merge_keeps_the_issue(editor_client, db):
    plain = _insert_item(db, title="Plain", isbn=None, media_type="magazine")
    book = _insert_item(db, title="Book")
    db.commit()
    _add(editor_client, volume="2", issue_number="1")
    typed = _issues(db)[0]["id"]
    item_merge.merge_into(db, plain, typed)
    [issue] = _issues(db)
    assert (issue["id"], issue["volume"], issue["issue_number"]) == (plain, "2", "1")

    # Entered by hand and scanned: the kept one takes the barcode.
    # The two contradict each other, so nothing else is taken.
    _confirm(editor_client, issue_number="9", cover_date_label="2020", join="new")
    scanned = _issues(db)[-1]["id"]
    item_merge.merge_into(db, plain, scanned)
    [issue] = _issues(db)
    assert (issue["issue_number"], issue["barcode_ean"]) == ("1", CODE[:13])
    assert issue["cover_date_label"] is None

    item_merge.merge_into(db, book, plain)
    assert _issues(db) == []


def test_a_merge_fills_what_the_kept_issue_lacks(editor_client, db):
    _add(editor_client, cover_date_label="Spring 2024")
    _confirm(editor_client, volume="2", issue_number="1", join="new")
    kept, other = _issues(db)
    item_merge.merge_into(db, kept["id"], other["id"])
    [issue] = _issues(db)
    assert issue["id"] == kept["id"]
    assert (issue["volume"], issue["issue_number"], issue["cover_date_label"]) == ("2", "1", "Spring 2024")
    assert issue["barcode_ean"] + issue["barcode_supplement"] == CODE
    assert issue["title"] == f"{JOURNAL} — Vol. 2 No. 1"


def test_old_and_new_issues_sort_together(editor_client, db):
    """0.182.0 took no year from a label, and only some issues have a full date."""
    from app.services import location_order

    shelf = _insert_location(db, "Rack")
    db.commit()
    for number, date, label in (("35", "", "August 2026"), ("36", "", "September 2026"), ("37", "", "October 2026"),
                                ("38", "2026-11-01", ""), ("39", "", "2027")):
        _add(editor_client, issue_number=number, issue_date=date, cover_date_label=label, location_id=str(shelf))
    db.execute("UPDATE items SET publish_year = NULL WHERE title LIKE '%No. 35' OR title LIKE '%No. 36'")
    db.commit()
    location_order.auto_order_copies(db, shelf, "issue")
    expected = ["35", "36", "37", "38", "39"]
    assert [r["title"][-2:] for r in location_order.direct_copies(db, shelf)] == expected
    publication = _issues(db)[0]["publication_id"]
    assert [i["issue_number"] for i in periodical_records.issues_for_publication(db, publication)] == expected[::-1]


@pytest.mark.parametrize("issues, expected", [
    # Running numbers: the volume was typed for one only.
    ([("", "36"), ("9", "37"), ("", "28"), ("", "38")], ["28", "36", "37", "38"]),
    ([("", "36"), ("9", "37"), ("10", "38"), ("", "39")], ["36", "37", "38", "39"]),
    # Numbers that start again: the volume decides.
    ([("10", "1"), ("9", "11"), ("9", "12"), ("10", "2")], ["11", "12", "1", "2"]),
])
def test_an_issue_with_a_volume_among_others_without(editor_client, db, issues, expected):
    from app.services import location_order

    shelf = _insert_location(db, "Rack")
    db.commit()
    for volume, number in issues:
        _add(editor_client, volume=volume, issue_number=number, cover_date_label="2026", location_id=str(shelf))
    location_order.auto_order_copies(db, shelf, "issue")
    assert [r["title"].split()[-1] for r in location_order.direct_copies(db, shelf)] == expected
    publication = _issues(db)[0]["publication_id"]
    assert [i["issue_number"] for i in periodical_records.issues_for_publication(db, publication)] == expected[::-1]


def test_browse_finds_it_by_theme_and_volume(editor_client, db):
    _add(editor_client, volume="2", issue_number="1", theme="Folding chairs")
    for words in ("folding chairs", "shelves vol 2"):
        assert f"{JOURNAL} — Vol. 2 No. 1" in editor_client.get("/api/search", params={"q": words}).text


def test_a_shelf_is_arranged_by_volume_then_number(editor_client, db):
    from app.services import location_order

    shelf = _insert_location(db, "Rack")
    db.commit()
    for volume, number in (("2", "1"), ("1", "4"), ("1", "3")):
        _add(editor_client, volume=volume, issue_number=number, location_id=str(shelf))
    location_order.auto_order_copies(db, shelf, "issue")
    assert [r["title"] for r in location_order.direct_copies(db, shelf)] == [
        title_of(JOURNAL, Issue(v, n)) for v, n in (("1", "3"), ("1", "4"), ("2", "1"))]


# --- a barcode in a part of the issue (a scanner types where the cursor is) -----

def _not_a_part(code):
    return (f"{code} is a barcode or an ISBN, not a part of this issue. Remove it, and scan it in the barcode field. "
            "If it is the real number of this issue, put a hyphen in it.")


def test_a_hyphen_gets_a_real_number_through():
    """As the message says: 2023001234 is an ISBN-10 by chance."""
    assert upc.code_at_the_end("2023001234") == "2023001234"
    assert upc.code_at_the_end("2023-001234") is None


@pytest.mark.parametrize("part, value, code", [
    ("volume", "9780306406157", "9780306406157"),
    ("volume", "129780306406157", "9780306406157"),
    ("issue_number", "No. 5 078073003501", "078073003501"),
    ("issue_number", CODE, CODE),
    ("cover_date_label", "May 2024 0306406152", "0306406152"),
    ("issue_date", "9780306406157", "9780306406157"),
])
def test_a_barcode_is_no_part_of_an_issue(editor_client, db, part, value, code):
    assert _refusal(_add(editor_client, **{part: value})) == _not_a_part(code)
    card = _confirm(editor_client, **{part: value})
    assert _status(card) == "periodical_confirm" and _not_a_part(code) in card.text
    assert _issues(db) == [] and _publications(db) == []


def test_a_scanned_issue_has_a_possible_date(editor_client, db):
    for day, reason in (("275760-06-15", "The issue date is not a valid date."),
                        ("2757-06-15", "The year of the issue date cannot be right: 2757.")):
        card = _confirm(editor_client, issue_date=day)
        assert _status(card) == "periodical_confirm" and reason in card.text
    assert _issues(db) == []


@pytest.mark.parametrize("value", [
    "20270101", "2027010112", "202701010001", "2023-2024", "100001-100010", "15230", "1234567890",
    "9780306406158", "S0140-6736(23)01234-5", "e2401.01234", "2024/1-2", "No. 1 (5230)", "XLII"])
def test_a_long_issue_number_is_a_number(editor_client, db, value):
    assert _status(_add(editor_client, issue_number=value)) == "added"
    assert _status(_confirm(editor_client, volume="1", cover_date_label=value, join="new")) == "added"


def test_an_edit_keeps_what_was_stored_before(editor_client, db):
    """An issue from before this rule can be corrected, and its other parts saved."""
    _add(editor_client, volume="1")
    [issue] = _issues(db)
    db.execute("UPDATE periodical_issues SET volume = '129780306406157' WHERE item_id = ?", (issue["id"],))
    db.commit()
    _edit(editor_client, issue["id"], volume="129780306406157", issue_number="4")
    assert _issues(db)[0]["issue_number"] == "4"
    assert _refusal(_edit(editor_client, issue["id"], volume="99780306406157", issue_number="4")) == _not_a_part(
        "9780306406157")
    _edit(editor_client, issue["id"], volume="12", issue_number="4")
    assert _issues(db)[0]["volume"] == "12"


def test_the_issues_to_choose_from_are_newest_first(editor_client, db):
    for number in ("1", "10", "11", "2"):
        _add(editor_client, issue_number=number, publication_issn=ISSN)
    _add(editor_client, issue_number="3", cover_date_label="2025", publication_issn=ISSN)
    _add(editor_client, issue_number="12", cover_date_label="2024", publication_issn=ISSN)
    names = [text.split(" · ")[0] for text in _choices(_confirm(editor_client).text).values()]
    assert names == ["No, it is another issue", "No. 3", "No. 12", "No. 11", "No. 10", "No. 2", "No. 1"]
