"""Two records of one magazine issue: what the Duplicates page offers, and what a merge keeps."""

import random
import re
from itertools import combinations

import pytest

from app import household
from app.database import get_db
from app.services import (borrowings, covers, duplicates, item_contents, item_copies, item_write,
                          periodical_records, periodical_twins)
from tests.conftest import _insert_borrower, _insert_item, _insert_location
from tests.test_item_merge import BLUE

ISSN = "2280-1472"
EAN = "9772280147904"


def _issue(db, publication="Kosmos", *, issn=None, publisher=None, volume=None, number=None, date=None,
           label=None, ean=None, supplement=None, title=None, **item):
    known = periodical_records.find_publication(db, title=publication, issn=issn)
    publication_id = known or periodical_records.upsert_publication(
        db, title=publication, issn=issn, publisher=publisher)
    item_id = _insert_item(db, title=title or publication, isbn=None, media_type="magazine", publisher=publisher, **item)
    periodical_records.link_issue(
        db, item_id=item_id, publication_id=publication_id, volume=volume, issue_number=number,
        issue_date=date, cover_date_label=label, barcode_ean=ean, barcode_supplement=supplement)
    return item_id


def _offered(db):
    return [list(g.member_ids) for g in duplicates.issue_groups(db)[0]]


def _merge(client, keep, *others, **more):
    body = client.post("/api/items/merge", json={"keep_id": keep, "merge_ids": list(others), **more}).json()
    assert body == {"ok": True, "merged": len(others)}


SCAN = {"ean": EAN, "supplement": "60066"}


@pytest.mark.parametrize("a, b, offered", [
    # The same issue.
    ({"volume": "2", "number": "1"}, {"volume": "II", "number": "01"}, True),
    ({"number": "5", "label": "May 2024"}, {"number": "No. 5", "date": "2024-05-01"}, True),
    ({"date": "2024-05-01"}, {"date": "2024-05-01", "number": "5"}, True),
    ({"number": "5"}, {"number": "5", "label": "May 2024"}, True),
    ({"number": "5", **SCAN}, {"number": "5"}, True),
    ({"label": "Spring 2024"}, {"label": "spring 2024", "volume": "2", "number": "1"}, True),
    ({"number": "5"}, {"number": "5"}, True),
    ({"label": "May 2024"}, {"label": "May 2024"}, True),
    # A scan asks, so the second one was called another issue.
    ({"label": "May 2024", "source": "issn"}, {"label": "May 2024"}, True),
    (SCAN, SCAN, True),
    (SCAN, {**SCAN, "number": "5"}, True),
    # Two issues, or nothing that says they are one.
    ({}, {}, False),
    ({"number": "5"}, {"number": "6"}, False),
    ({"number": "5", "label": "2023"}, {"number": "5", "label": "2024"}, False),
    ({"volume": "1", "number": "5"}, {"volume": "2", "number": "5"}, False),
    ({"number": "5", "date": "2024-05-01"}, {"number": "5", "date": "2024-05-08"}, False),
    ({"volume": "12"}, {"volume": "12", "number": "3"}, False),
    ({"volume": "12"}, {"volume": "12"}, False),
    ({"label": "2024"}, {"label": "2024"}, False),
    ({"volume": "12", "label": "2023/24"}, {"volume": "12", "label": "2023/24"}, False),
    ({"label": "Summer Special"}, {"label": "Summer Special"}, False),
    ({"label": "May 2024"}, {"label": "May 2024", "source": "issn"}, False),
    ({"label": "May 2024", "number": "5"}, {"label": "May 2024", "source": "issn"}, False),
    ({"volume": "12", "label": "Spring 2024"}, {"volume": "12", "label": "Summer 2024"}, False),
    ({"label": "2024", "number": "3"}, {"label": "2024", "volume": "7"}, False),
    ({"label": "Summer Special"}, {"label": "Summer Special", "number": "3"}, False),
    ({"date": "2024-05-01", "subtitle": "Chairs"}, {"date": "2024-05-01", "subtitle": "Tables"}, False),
    ({"number": "5", "subtitle": "Chairs"}, {"number": "5", "subtitle": "Tables"}, False),
    ({"number": "5", **SCAN}, {"number": "5", "ean": EAN, "supplement": "60067"}, False),
    ({"number": "5", **SCAN}, {"number": "6", **SCAN}, False),
    ({"ean": EAN}, {"ean": EAN}, False),
])
def test_which_pairs_are_offered(db, a, b, offered):
    ids = [_issue(db, **a), _issue(db, **b)]
    assert _offered(db) == ([ids] if offered else [])


@pytest.mark.parametrize("first, second, offered", [
    (("Kosmos", None), ("Kosmos (London)", ISSN), True),
    (("The Lamp", ISSN), ("Lamp", None), True),
    (("Wired", ISSN), ("Wired", "1059-1028"), False),
    (("Time", None), ("Time Out", ISSN), False),
    (("Kosmos", None), ("Nature", None), False),
])
def test_a_publication_that_is_here_under_two_titles(db, first, second, offered):
    ids = [_issue(db, title, issn=issn, number="5", label="2024") for title, issn in (first, second)]
    assert _offered(db) == ([ids] if offered else [])


def test_an_issue_without_a_year_joins_one_of_two_years_only(db):
    old = _issue(db, number="5", label="2023")
    new = _issue(db, number="5", label="2024")
    bare = _issue(db, number="5")
    assert _offered(db) == [[old, bare]]
    duplicates.dismiss(db, [old, bare])
    assert _offered(db) == [[new, bare]]


def test_the_surest_pair_comes_first(db):
    bare = _issue(db, number="5")
    one = _issue(db, number="5", label="May 2024")
    two = _issue(db, number="5", label="2024")
    assert _offered(db) == [[bare, one, two]]
    other_year = _issue(db, number="5", label="2023")
    assert _offered(db) == [[bare, one, two]] and other_year
    duplicates.dismiss(db, [bare, one])
    assert _offered(db) == [[bare, other_year], [one, two]]


def test_a_dismissed_pair_stays_apart_also_with_a_third(admin_client, db):
    a, b = _issue(db, number="5"), _issue(db, number="5")
    db.commit()
    assert admin_client.post("/api/duplicates/dismiss", json={"item_ids": [a, b]}).json()["ok"]
    db.commit()
    assert _offered(db) == []
    c = _issue(db, number="5")
    assert _offered(db) == [[a, c]]
    db.commit()
    page = admin_client.get("/duplicates").text
    assert f'data-pair="{a},{b}"' in page
    admin_client.request("DELETE", "/api/duplicates/dismiss", json={"item_ids": [a, b]})
    db.commit()
    assert _offered(db) == [[a, b, c]]


def test_trash_and_other_libraries_are_left_out(admin_client, db):
    a, b = _issue(db, number="5"), _issue(db, number="5")
    item_write.trash_item(db, b)
    assert _offered(db) == []
    item_write.restore_item(db, b)
    assert _offered(db) == [[a, b]]
    db.commit()
    with household.household_scope(None), get_db() as conn:
        conn.execute("INSERT INTO households (id, name) VALUES (2, 'Other')")
    with household.household_scope(2), get_db() as conn:
        assert _offered(conn) == []


def test_the_list_is_capped_and_says_so(db):
    for n in range(3):
        _issue(db, number=str(n + 1))
        _issue(db, number=str(n + 1))
    groups, hidden = duplicates.issue_groups(db, cap=2)
    assert (len(groups), hidden) == (2, 1)


def test_the_page_shows_the_issue_and_only_when_there_is_a_pair(admin_client, db):
    a = _issue(db, issn=ISSN, volume="2", number="5", **SCAN)
    db.commit()
    assert 'data-dup-list="issue"' not in admin_client.get("/duplicates").text
    b = _issue(db, issn=ISSN, number="5", label="May 2024")
    db.commit()
    page = admin_client.get("/duplicates").text
    section = page.split('data-dup-list="issue"')[1].split('data-dup-list="dismissed"')[0]
    assert f'data-member-ids="{a},{b}"' in section and "Same magazine issue" in section
    fields = set(re.findall(r'data-field="(\w+)"', section))
    assert {"publication", "issn", "volume", "issue_number", "cover_date_label", "issue_barcode"} <= fields
    assert f"{EAN} 60066" in section and "Cover date / label:" in section


# --- the merge ---------------------------------------------------------------------------


PLANNED = ("volume", "issue_number", "issue_date", "cover_date_label", "issn", "publication", "issue_barcode")


@pytest.mark.parametrize("a, b", [
    ({"number": "5"}, {"volume": "2", "number": "5", "label": "May 2024", **SCAN}),
    ({"number": "5", "ean": EAN}, {"number": "5", "date": "2024-05-01", **SCAN}),
    ({"publication": "Lamp", "number": "5"}, {"publication": "The Lamp", "issn": ISSN, "number": "5", **SCAN}),
])
@pytest.mark.parametrize("keep_first", [True, False])
def test_the_marks_are_what_the_merge_takes(admin_client, db, a, b, keep_first):
    ids = [_issue(db, **a), _issue(db, **b)]
    keep, gone = ids if keep_first else ids[::-1]
    db.commit()

    def shown(item_id):
        return dict(periodical_twins.shown_values(periodical_records.issue_of(db, item_id)))

    [group] = duplicates.issue_groups(db)[0]
    plan = next(m for m in group.members if m.id == keep).merge_plan
    before, other = shown(keep), shown(gone)
    marked = [f for f in plan.get(gone, {}).get("copy", []) if f in PLANNED]
    _merge(admin_client, keep, gone)
    db.commit()
    assert shown(keep) == {**before, **{f: other[f] for f in marked}}


@pytest.mark.parametrize("keep_typed", [True, False])
def test_a_second_title_of_the_publication_goes_with_the_merge(admin_client, db, keep_typed):
    typed = _issue(db, "Kosmos", publisher="Star Press", number="5", label="2024", title="Kosmos — No. 5")
    scanned = _issue(db, "Kosmos (London)", issn=ISSN, number="5", label="2024",
                     title="Kosmos (London) — No. 5", **SCAN)
    db.commit()
    keep, gone = (typed, scanned) if keep_typed else (scanned, typed)
    _merge(admin_client, keep, gone)
    db.commit()
    assert [tuple(r) for r in db.execute("SELECT title, issn, publisher FROM periodical_publications_live")] == [
        ("Kosmos (London)", ISSN, "Star Press")]
    issue = periodical_records.issue_of(db, keep)
    assert (issue["barcode_ean"], issue["barcode_supplement"]) == (EAN, "60066")
    assert db.execute("SELECT title FROM items_live WHERE id = ?", (keep,)).fetchone()[0] == "Kosmos (London) — No. 5"


@pytest.mark.parametrize("trashed", [True, False])
def test_a_publication_with_another_issue_stays(admin_client, db, trashed):
    typed, second = (_issue(db, "Kosmos", number=n, label="2024") for n in ("5", "6"))
    scanned = _issue(db, "Kosmos (London)", issn=ISSN, number="5", label="2024")
    if trashed:
        item_write.trash_item(db, second)
    db.commit()
    _merge(admin_client, typed, scanned)
    db.commit()
    assert db.execute("SELECT COUNT(*) FROM periodical_publications_live").fetchone()[0] == 2
    assert periodical_records.issue_of(db, typed)["issn"] == ISSN
    assert db.execute("SELECT 1 FROM periodical_issues WHERE item_id = ?", (second,)).fetchone()


def test_two_magazines_with_an_issn_stay_two(admin_client, db):
    one = _issue(db, "Wired", issn=ISSN, number="5")
    two = _issue(db, "Wired", issn="1059-1028", number="5")
    db.commit()
    _merge(admin_client, one, two)
    db.commit()
    assert periodical_records.issue_of(db, one)["issn"] == ISSN
    assert db.execute("SELECT COUNT(*) FROM periodical_publications_live").fetchone()[0] == 2


@pytest.mark.parametrize("keep_rich", [True, False])
def test_a_merge_loses_nothing(admin_client, admin_user, db, keep_rich):
    """One record has everything an issue can have, the other something of its own of
    what there can be several of. Both ways round, the kept one ends with all of it."""
    user = admin_user["id"]
    shelf, rack = _insert_location(db, "Shelf"), _insert_location(db, "Rack")
    rich = _issue(db, number="5", volume="2", label="May 2024", **SCAN, issn=ISSN, subtitle="Chairs",
                  publisher="Star Press", publish_year=2024, notes="Rich note", language="eng",
                  title="Kosmos — Vol. 2 No. 5")
    poor = _issue(db, number="5", notes="Poor note", title="Kosmos — No. 5")
    for item_id, place in ((rich, shelf), (poor, rack)):
        copy = item_copies.add_copy(db, item_id, {"location_id": place})
        item_copies.update_copy(db, copy, {"condition": "Good"})
        db.execute("INSERT INTO tags (name) VALUES (?)", (f"tag{item_id}",))
        db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, last_insert_rowid())", (item_id,))
        slug = f"list{item_id}"
        db.execute("INSERT INTO lists (slug, name) VALUES (?, ?)", (slug, slug))
        db.execute("INSERT INTO list_items (list_id, item_id) VALUES (last_insert_rowid(), ?)", (item_id,))
        db.execute("INSERT INTO user_reads (user_id, item_id, started_at, ended_at, outcome) "
                   "VALUES (?, ?, ?, ?, 'finished')", (user, item_id, f"2024-06-0{item_id}", f"2024-07-0{item_id}"))
        item_contents.add(db, item_id, [item_contents.article(f"Article {item_id}")])
    borrower = _insert_borrower(db)
    db.execute("INSERT INTO checkouts (item_id, borrower_id, checked_in) VALUES (?, ?, '2024-08-01')", (poor, borrower))
    db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (rich, borrower))
    borrowings.start(db, rich, lender="Library", due_date=None, user_id=user)
    db.execute("UPDATE borrowings SET returned_on = '2024-02-01' WHERE item_id = ?", (rich,))
    db.execute("INSERT INTO user_item_state (user_id, item_id, reading_status, rating) VALUES (?, ?, 'read', 4)",
               (user, rich))
    covers.COVERS_DIR.mkdir(parents=True, exist_ok=True)
    (covers.COVERS_DIR / f"{rich}.jpg").write_bytes(BLUE)
    db.execute("UPDATE items SET cover_path = ? WHERE id = ?", (f"covers/{rich}.jpg", rich))
    db.commit()
    assert _offered(db) == [[rich, poor]]

    keep, gone = (rich, poor) if keep_rich else (poor, rich)
    _merge(admin_client, keep, gone)
    db.commit()

    def column(sql):
        return sorted(r[0] for r in db.execute(sql, (keep,)))

    issue = periodical_records.issue_of(db, keep)
    assert [issue[f] for f in ("volume", "issue_number", "cover_date_label", "barcode_ean", "barcode_supplement",
                               "issn", "theme")] == ["2", "5", "May 2024", EAN, "60066", ISSN, "Chairs"]
    item = db.execute("SELECT * FROM items_live WHERE id = ?", (keep,)).fetchone()
    assert (item["title"], item["publisher"], item["publish_year"], item["language"]) == (
        "Kosmos — Vol. 2 No. 5", "Star Press", 2024, "eng")
    assert sorted(item["notes"].split("\n\n")) == ["Poor note", "Rich note"]
    assert item["cover_path"] == f"covers/{keep}.jpg" and covers.cover_file(item["cover_path"])
    assert column("SELECT location_id FROM copies_live WHERE item_id = ?") == sorted([shelf, rack])
    assert column("SELECT condition FROM copies_live WHERE item_id = ?") == ["Good", "Good"]
    assert {f"tag{rich}", f"tag{poor}"} <= set(column(
        "SELECT t.name FROM item_tags x JOIN tags t ON t.id = x.tag_id WHERE x.item_id = ?"))
    assert {f"list{rich}", f"list{poor}"} <= set(column(
        "SELECT l.name FROM list_items x JOIN lists l ON l.id = x.list_id WHERE x.item_id = ?"))
    assert column("SELECT title FROM item_contents WHERE item_id = ?") == sorted(
        f"Article {i}" for i in (rich, poor))
    assert len(column("SELECT id FROM checkouts WHERE item_id = ?")) == 2
    assert column("SELECT lender FROM borrowings WHERE item_id = ?") == ["Library"]
    assert len(column("SELECT id FROM user_reads WHERE item_id = ?")) == 2
    assert tuple(db.execute("SELECT reading_status, rating FROM user_item_state WHERE item_id = ? AND user_id = ?",
                            (keep, user)).fetchone()) == ("read", 4)
    assert db.execute("SELECT 1 FROM items WHERE id = ?", (gone,)).fetchone() is None


def _random_issues(seed):
    pick = random.Random(seed)
    dates = ["2023-05-01", "2023-05-08", "2024-05-01"]
    labels = ["2023", "2024", "2023/24", "May 2023", "may 2023", "May 2024", "Summer Special"]

    def some(values, often=0.5):
        return pick.choice(values) if pick.random() < often else None

    publications = [("Kosmos", None), ("Kosmos (London)", ISSN), ("The Kosmos", None), ("Kosmos", "1059-1028"),
                    ("Nature", None)]
    for item_id in range(1, 121):
        number = pick.randrange(len(publications))
        title, issn = publications[number]
        ean = some([EAN, "9771059102008"], 0.4)
        yield {"item_id": item_id, "publication_id": number + 1, "publication_title": title, "issn": issn,
               "volume": some(["1", "I", "2", "vol. 2"]), "issue_number": some(["1", "01", "No. 2", "3"], 0.7),
               "issue_date": some(dates, 0.3), "cover_date_label": some(labels), "barcode_ean": ean,
               "barcode_supplement": ean and some(["01", "02"]), "theme": some(["Chairs", "Tables"], 0.2),
               "source": pick.choice(["manual", "issn"])}


@pytest.mark.parametrize("seed", range(12))
def test_the_quick_comparison_finds_what_the_full_one_finds(monkeypatch, seed):
    issues = list(_random_issues(seed))
    met = [(a["item_id"], b["item_id"]) for a, b in periodical_twins._meeting(issues)]
    assert len(met) == len(set(met)) and all(a < b for a, b in met)

    def matches(pairs):
        return {(a["item_id"], b["item_id"]) for a, b in pairs
                if periodical_records.same_publication(a, b) and periodical_records.twin_rank(a, b) is not None}

    full = matches(combinations(issues, 2))
    assert full and matches(periodical_twins._meeting(issues)) == full

    monkeypatch.setattr(periodical_twins, "_live_issues", lambda db: issues)
    quick = periodical_twins.find(None, set())
    monkeypatch.setattr(periodical_twins, "_meeting", lambda issues: combinations(issues, 2))
    assert quick and quick == periodical_twins.find(None, set())


@pytest.mark.parametrize("more", [
    lambda year, n: {"issue_date": f"{year}-{(n - 1) // 5 + 1:02}-{n % 28 + 1:02}"},
    lambda year, n: {"cover_date_label": str(year)},
    lambda year, n: {"volume": str(year)},
])
def test_a_long_run_is_not_compared_each_with_each(more):
    """Forty years of a weekly. 0.189.0 took seconds for it at first, and every other request waited."""
    blank = dict.fromkeys(("volume", "issue_date", "cover_date_label", "barcode_ean", "barcode_supplement"))
    issues = [{**blank, "item_id": year * 100 + n, "publication_id": 1, "publication_title": "Weekly",
               "issue_number": str(n), **more(year, n)} for year in range(1980, 2020) for n in range(1, 53)]
    assert sum(1 for _ in periodical_twins._meeting(issues)) < len(issues)


# --- the answer "No, it is another issue" ---------------------------------------------------


def _scan(client, **fields):
    resp = client.post("/api/periodicals/confirm", data={
        "raw_barcode": EAN, "publication_title": "Kosmos", "publication_issn": ISSN, **fields})
    assert resp.status_code == 200
    return re.search(r'data-scan-status="(\w+)"', resp.text)[1]


def _pairs(db):
    db.commit()
    return [tuple(r) for r in db.execute("SELECT item_a_id, item_b_id FROM duplicate_dismissals ORDER BY 1, 2")]


def test_issues_called_different_at_a_scan_are_not_offered(admin_client, db):
    for n in range(4):
        assert _scan(admin_client, cover_date_label="May 2023", **({"join": "new"} if n else {})) == "added"
    assert _pairs(db) == [] and _offered(db) == []


def test_the_answer_stands_for_the_number_too_and_can_be_undone(admin_client, db):
    other = _issue(db, issn=ISSN, number="6")
    bare = _issue(db, issn=ISSN, number="5")
    gone = _issue(db, issn=ISSN, number="5")
    item_write.trash_item(db, gone)
    db.commit()
    assert _scan(admin_client, issue_number="5", join="new", listed=f"{other},{bare},{gone}") == "added"
    new = db.execute("SELECT MAX(id) FROM items").fetchone()[0]
    assert _pairs(db) == [(bare, new), (gone, new)] and other not in (bare, gone)
    assert _offered(db) == []
    item_write.restore_item(db, gone)
    assert _offered(db) == [[bare, gone]]
    db.commit()
    assert f'data-pair="{bare},{new}"' in admin_client.get("/duplicates").text
    admin_client.request("DELETE", "/api/duplicates/dismiss", json={"item_ids": [bare, new]})
    assert _pairs(db) == [(gone, new)]
    duplicates.dismiss(db, [bare, gone])
    assert _offered(db) == [[bare, new]]


def test_an_issue_that_was_here_already_is_not_kept_apart(admin_client, db):
    a = _issue(db, issn=ISSN, number="5", **SCAN)
    b = _issue(db, issn=ISSN, number="5")
    db.commit()
    resp = admin_client.post("/api/periodicals/confirm", data={
        "raw_barcode": EAN + "60066", "publication_title": "Kosmos", "publication_issn": ISSN,
        "issue_number": "5", "join": "new", "listed": f"{a},{b}"})
    assert 'data-scan-status="duplicate"' in resp.text
    assert _pairs(db) == [] and _offered(db) == [[a, b]]


@pytest.mark.parametrize("listed", ["{seen}", "", "x,,-1,{seen},99999999999999999999"])
def test_the_answer_says_nothing_about_an_issue_the_card_did_not_list(admin_client, db, listed):
    unseen = _issue(db, issn=ISSN, number="6", **SCAN)
    seen = _issue(db, issn=ISSN, number="5")
    db.commit()
    assert _scan(admin_client, issue_number="6", join="new", listed=listed.format(seen=seen)) == "added"
    new = db.execute("SELECT MAX(id) FROM items").fetchone()[0]
    assert _pairs(db) == [] and _offered(db) == [[unseen, new]]


def test_the_card_names_the_issues_it_lists(admin_client, db):
    a, b = _issue(db, issn=ISSN, number="5"), _issue(db, issn=ISSN, number="6")
    db.commit()
    text = admin_client.post("/api/periodicals/confirm", data={
        "raw_barcode": EAN, "publication_title": "Kosmos", "publication_issn": ISSN}).text
    listed = re.search(r'name="listed" value="([\d,]+)"', text)[1]
    assert sorted(map(int, listed.split(","))) == [a, b]
    assert set(re.findall(r'name="join" value="(\d+)"', text)) == {str(a), str(b)}
