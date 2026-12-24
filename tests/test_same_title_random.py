"""Random groups of same-title items and rows, through the real imports.

Each file is imported twice into a small library. The second import must change
nothing, every row must be matched, added or named, and where there is a choice
of items no stored detail may be replaced unless another one agrees. What the
pairing expected the import to write must be what is stored afterwards. A
failure there is a writer that changed without its projection:
`csv_pairs._written` or `archive_pairs._written`.
"""

import io
import json
import random
import zipfile

import pytest

from app.services import import_pairs, item_write
from tests.conftest import _insert_item, _insert_location
from tests.test_archive import _write_zip
from tests.test_audible_import_route import _cli_tsv
from tests.test_csv_roundtrip import _export, _import, _wipe_library

GROUPS, FIRST_SEED = 150, 0
KINDS = ("archive", "own", "hand", "audible")
BAD = ("9780441013590", "9780441013591")
DETAILS = ("publish_year", "publisher", "page_count", "narrator")
OTHERS = {"language": ("en", "de"), "series_name": ("S1", "S2"), "subtitle": ("T1", "T2"),
          "manual_value": (5, 9), "digitization": ("done", "skipped"), "location": ("Den", "Attic"),
          "series_position": (1, 2)}
UPCS = ("5012345678900", "012569803121", "4006381333931", "0012569803121")
#: What else can tie a row to its item.
TIES = (*DETAILS, "subtitle", "platform", "disc_format", "isbn", "upc")


def _side(rng, media):
    """One to three items. Two never hold the same refused ISBN: that is one
    item stored twice, and the unique key forbids it."""
    texts, codes = list(BAD), rng.sample(UPCS, 3)
    out = []
    for _ in range(rng.randint(1, 3)):
        d = {}
        if rng.random() < .6:
            d["publish_year"] = rng.choice((2001, 2010, 2019))
        if rng.random() < .6:
            d["publisher"] = rng.choice(("P1", "P2"))
        if rng.random() < .2:
            d["page_count"] = rng.choice((100, 200))
        if rng.random() < .3:
            d["owned"] = rng.choice((0, 1))
        if d.get("owned") == 0 and rng.random() < .3:
            d["wishlisted"] = True
        if rng.random() < .15:
            d["isbn"] = texts.pop(rng.randrange(len(texts))) if texts else None
        if rng.random() < .25:
            d["trashed"] = True
        if rng.random() < .2:
            d["source"] = rng.choice(("manual", "openlibrary"))
        for name, values in OTHERS.items():
            if rng.random() < .12 and (name != "digitization" or media == "dvd"):
                d[name] = rng.choice(values)
        if "series_position" in d and rng.random() < .4:
            d["series_label"] = f"{d['series_position']}a"
        if d.get("digitization") and rng.random() < .4:
            d["digitization_note"] = "N1"
        if codes and rng.random() < .2:
            d["upc"] = codes.pop()
        if media == "dvd" and rng.random() < .5:
            d["disc_format"] = rng.choice(("dvd", "bluray"))
        if media == "video_game" and rng.random() < .5:
            d["platform"] = rng.choice(("ps4", "switch"))
        out.append(d)
    return out


def _seed(db, items, media):
    for d in items:
        d = {"title": "Twin", "authors": "A", "isbn": None, "media_type": media, "owned": 1, **d}
        trashed, location = d.pop("trashed", False), d.pop("location", None)
        if location:
            row = db.execute("SELECT id FROM locations WHERE name = ?", (location,)).fetchone()
            d["location_id"] = row["id"] if row else _insert_location(db, location)
        item_id = _insert_item(db, **d)
        if trashed:
            item_write.trash_item(db, item_id)
    db.commit()


def _table(db):
    rows = db.execute(
        "SELECT i.*, (SELECT COUNT(*) FROM item_copies c WHERE c.item_id = i.id) AS copies, "
        "(SELECT COUNT(*) FROM list_items l WHERE l.item_id = i.id) AS lists "
        "FROM items i ORDER BY id").fetchall()
    return {r["id"]: {k: r[k] for k in r.keys() if k != "updated_at"} for r in rows}


def _audible(rows):
    return _cli_tsv(*({
        "asin": f"B0AAAAAAA{n}", "title": "Twin", "authors": "A", "subtitle": "",
        "narrators": d.get("publisher", ""), "runtime_length_min": "",
        "release_date": f"{d['publish_year']}-01-01" if "publish_year" in d else "",
        "extended_product_description": "", "series_title": "",
        "series_sequence": str(d.get("series_position", "")),
    } for n, d in enumerate(rows)))


def _import_archive(client, content, mode):
    """Preview and apply, which must say the same. The answer in a CSV's words."""
    plan = client.post("/api/import/archive/plan", data={"mode": mode}, files={
        "file": ("a.zip", content, "application/zip")}).json()
    resp = client.post("/api/import/archive/apply", data={
        "mode": mode, "upload_id": plan["upload_id"]})
    assert resp.status_code == 200, resp.text
    result, summary = resp.json(), plan["plan"]["summary"]
    assert result["drifted"] == 0
    assert result["set_aside"] == summary["set_aside"]
    # A refused ISBN is reported among the errors; its record is still imported.
    errors = [e for e in result["errors"] if "imported without its ISBN" not in e]
    # A record matched to a live item, with its barcode on an item in Trash, is
    # refused by name.
    refused = [e for e in errors if "Trash" in e]
    assert result["updated"] + result["skipped"] + len(refused) == (
        summary["update"] + summary["skip"])
    return {**result, "errors": [e for e in errors if e not in refused], "refused": len(refused),
            "imported": result["imported"] + result["updated"]}


def _stored(db, ids):
    items = import_pairs.read_library(db).items
    return [_facts(items[i]) for i in sorted(ids)]


def _facts(item):
    return item.says, item.trashed, item.refused, item.barcode


def _tie(item, name):
    """One barcode has a 12-digit and a 13-digit form."""
    return item[name].zfill(13) if name == "upc" and item[name] else item[name]


def _unexpected(db, landed, before, after):
    """Where the items the pairing expected differ from the stored ones."""
    old = [i for i in landed[0] if i.id in before]
    new = [i for i in landed[0] if i.id not in before]
    fresh = sorted(after.keys() - before.keys())
    if len(new) != len(fresh):
        fresh, new = [], []  # a new item that a barcode settled is not in the list
    return [(a, b) for ids, items in ((sorted(i.id for i in old), old), (fresh, new))
            for a, b in zip(map(_facts, items), _stored(db, ids)) if a != b]


@pytest.fixture
def landed(monkeypatch):
    """What the pairing expects the import to leave, first import first."""
    out = []
    real = import_pairs.FilePairs._land

    def spy(*args):
        result = real(*args)
        out.append(result[0])
        return result
    monkeypatch.setattr(import_pairs.FilePairs, "_land", spy)
    return out


def _run(client, db, seed, landed):
    """One group. The faults found, as words, and how many rows were named."""
    rng = random.Random(seed)
    kind, mode = rng.choice(KINDS), rng.choice(("update", "update", "skip"))
    media = "audiobook" if kind == "audible" else rng.choice(
        ("book", "audiobook", "dvd", "video_game"))
    items, rows = _side(rng, media), _side(rng, media)
    _wipe_library(db)
    if kind == "audible":
        content = _audible(rows)
        for d in items:
            if "publisher" in d:
                d["narrator"] = d.pop("publisher")
            if d.get("isbn") and rng.random() < .5:
                d["isbn"] = "9780441013593"
    else:
        _seed(db, rows, media)
        content = (client.get("/api/export/archive").content if kind == "archive"
                   else _export(client))
        if kind == "hand":
            content = content.replace(",source,", ",notes,", 1)
        _wipe_library(db)
    try:
        _seed(db, items, media)
    except Exception:  # two items drew one valid ISBN
        db.rollback()
        return [], 0

    before = _table(db)
    run = _import_archive if kind == "archive" else _import
    landed.clear()
    first = run(client, content, mode)
    after = _table(db)
    wrong = []
    if landed and not first.get("refused") and not any(e["reason"] == "unsure" for e in first["set_aside"]):
        wrong = _unexpected(db, landed, before, after)
    second = run(client, content, mode)
    named = first["set_aside_count"] + first.get("refused", 0)
    faults = []
    if kind == "archive" and first["restored"]:
        # A restored item keeps its own details until the next Update.
        if _table(db).keys() != after.keys() or second["restored"]:
            faults.append("the second import added or restored something")
    elif _table(db) != after:
        faults.append("the second import changed something")
    if wrong:
        faults.append(f"expected, then stored: {wrong}")
    if first["errors"] or second["errors"]:
        faults.append(f"errors {first['errors']} {second['errors']}")
    if second["set_aside"] != first["set_aside"]:
        faults.append(f"named {first['set_aside']} then {second['set_aside']}")
    if sum(first[k] for k in ("imported", "skipped", "restored", "trashed")) + (
            first.get("refused", 0)) != len(rows):
        faults.append("the counts do not add up")
    if kind != "hand" and len(after) < len(rows) - named:
        faults.append("a row was neither matched, added nor named")
    # An item with a refused ISBN is not one that a row without it could be.
    if len(rows) <= 1 and len(items) <= 1 and not any(i.get("isbn") for i in items) and (
            first["set_aside_count"]):
        faults.append("an only row and an only item were not called a match")
    if mode == "skip" and len(after) - len(before) != first["imported"] + first["trashed"]:
        faults.append("the counts are not what was written")
    # One row and one item it could be are a match, whatever they say. An item
    # with a refused ISBN is only for a row with the same text.
    held = {i.get("isbn") for i in items} - {None}
    free_items = [i for i in items if not i.get("trashed") and not i.get("isbn")]
    free_rows = [r for r in rows if not r.get("trashed") and r.get("isbn") not in held]
    one_each = len(items) == len(rows) == 1 or (
        len(free_items) <= 1 and (len(free_rows) <= 1 or kind == "hand"))
    if not one_each:
        faults += [f"item {i} lost its {name}" for i, old in before.items() for name in DETAILS
                   if old[name] is not None and after[i][name] != old[name]
                   and all(old[n] is None or _tie(after[i], n) != _tie(old, n) for n in TIES)]
    if faults:
        faults.append(f"{kind} {mode} {media}: {items} {rows}")
    return faults, named


def test_random_groups_of_one_title(admin_client, db, landed):
    bad, named = {}, 0
    for seed in range(FIRST_SEED, FIRST_SEED + GROUPS):
        faults, n = _run(admin_client, db, seed, landed)
        named += bool(n)
        if faults:
            bad[seed] = faults
    assert not bad, f"{len(bad)} of {GROUPS}: {dict(list(bad.items())[:5])}"
    # Some groups are set aside, or the check has nothing to say about them.
    assert 0 < named < GROUPS / 2


def _own_file(client, db, seed):
    """A library's own file, in the order it was written or the other way
    round. The faults of an import into that library, and into an empty one."""
    rng = random.Random(seed)
    kind, mode = rng.choice(("archive", "own")), rng.choice(("update", "update", "skip"))
    media = rng.choice(("book", "audiobook", "dvd", "video_game"))
    items = _side(rng, media)
    if rng.random() < .5:  # told apart by their number, their source, or nothing
        one = {k: v for k, v in items[0].items() if k not in ("isbn", "upc", "series_label")}
        items = [{**one, "series_position": n} if rng.random() < .7 else dict(one)
                 for n in range(1, len(items) + 1)]
    for d in items:
        d["source"] = rng.choice(("manual", "openlibrary", "csv_import"))
        d["title"] = rng.choice(("Twin", "Twin", "twin")) if kind == "own" else "Twin"
    _wipe_library(db)
    _seed(db, items, media)
    run = _import_archive if kind == "archive" else _import
    content = (client.get("/api/export/archive").content if kind == "archive" else _export(client))
    if rng.random() < .5:
        content = _reversed(content)
    before, faults = _table(db), []
    result = run(client, content, mode)
    # A seeded item has no copy, and a row's location makes its first one.
    after = {i: {**r, "copies": before.get(i, r)["copies"]} for i, r in _table(db).items()}
    if after != before or result["errors"]:
        faults.append(f"its own file changed the library: {result}")
    if result["set_aside"]:
        faults.append(f"into its own library: {result['set_aside']}")
    _wipe_library(db)
    for _ in range(2):
        result = run(client, content, mode)
        if len(_table(db)) != len(items) or result["set_aside"] or result["errors"]:
            faults.append(f"into an empty library: {result}")
    return [*faults, f"{kind} {mode} {media}: {items}"] if faults else []


def _reversed(content):
    if isinstance(content, str):
        head, *rows = content.splitlines()
        return "\n".join([head, *rows[::-1]])
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            data = old.read(name)
            if name == "library.json":
                library = json.loads(data)
                library["items"].reverse()
                data = json.dumps(library).encode()
            new.writestr(name, data)
    return out.getvalue()


def test_a_random_library_takes_its_own_file_back(admin_client, db):
    seeds = range(FIRST_SEED, FIRST_SEED + GROUPS)
    bad = {s: faults for s in seeds if (faults := _own_file(admin_client, db, s))}
    assert not bad, f"{len(bad)} of {GROUPS}: {dict(list(bad.items())[:5])}"


HEAD = "title,authors,media_type,publish_year,owned\n"


@pytest.mark.parametrize("live, content, stored", [
    # The one live item keeps its year, with another of the title in Trash.
    ({"publish_year": 2001}, HEAD + "Twin,A,audiobook,2010,\n", (2001, 1, 0)),
    # An Audible row is sure of its edition, so its year is written.
    ({"publish_year": 2001}, _audible([{"publish_year": 2010}]), (2010, 1, 0)),
    # A file that says owned, and nothing of the wish, ends the wish.
    ({"owned": 0, "wishlisted": True}, HEAD + "Twin,A,audiobook,2010,1\n", (2010, 1, 0)),
])
def test_what_an_update_leaves_is_what_was_expected(
        admin_client, db, landed, live, content, stored):
    """Too rare in the random groups to count on."""
    _seed(db, [live, {"publish_year": 2005, "publisher": "P2", "trashed": True}], "audiobook")
    before = _table(db)
    result = _import(admin_client, content, "update")
    after = _table(db)
    assert (result["imported"], result["errors"], result["set_aside"]) == (1, [], [])
    assert _unexpected(db, landed, before, after) == []
    item = after[min(after)]
    assert (item["publish_year"], item["owned"], item["lists"]) == stored


TRASHED = {"publish_year": 2005, "publisher": "P2", "trashed": True}
CODE, SAME_CODE, OTHER_CODE = "0012569803121", "012569803121", "5012345678900"


@pytest.mark.parametrize("media, items, record, stored", [
    # Another release may be meant, so neither the format nor the barcode.
    ("dvd", [{"disc_format": "dvd", "upc": CODE}, TRASHED],
     {"disc_format": "bluray", "upc": OTHER_CODE, "publish_year": 2010},
     {"disc_format": "dvd", "upc": CODE, "publish_year": 2010}),
    # One barcode in its two forms: one release, and its state and note are
    # written whole.
    ("dvd", [{"upc": CODE, "digitization": "done", "digitization_note": "N1"}, TRASHED],
     {"upc": SAME_CODE, "digitization": "skipped"},
     {"upc": SAME_CODE, "digitization": "skipped", "digitization_note": None}),
    ("book", [{"location": "Den"}, TRASHED], {"location": "Attic", "language": "de"},
     {"location": "Den", "language": "de"}),
    ("book", [{}, TRASHED], {"location": "Attic"}, {"location": "Attic"}),
    ("book", [{"owned": 0, "wishlisted": True}, TRASHED], {"owned": 1},
     {"owned": 1, "lists": 0}),
    # A restore moves ownership toward owned only, and keeps the rest.
    ("book", [{**TRASHED, "owned": 0, "wishlisted": True}, {"publish_year": 1990}],
     {"publish_year": 2005, "publisher": "P2", "language": "de"},
     {"owned": 1, "lists": 0, "language": None}),
    ("book", [{**TRASHED, "owned": 0}, {"publish_year": 1990}],
     {"publish_year": 2005, "publisher": "P2", "owned": 0, "wishlisted": True},
     {"owned": 0, "lists": 1}),
    ("book", [{**TRASHED, "owned": 1}, {"publish_year": 1990}],
     {"publish_year": 2005, "publisher": "P2", "owned": 0, "wishlisted": True},
     {"owned": 1, "lists": 0}),
])
def test_what_an_archive_leaves_is_what_was_expected(
        admin_client, db, tmp_path, landed, media, items, record, stored):
    _seed(db, items, media)
    before = _table(db)
    path = _write_zip(tmp_path / "a.zip", [], library=json.dumps({
        "locations": [{"name": "Attic"}],
        "items": [{"id": 1, "title": "Twin", "authors": "A", "media_type": media, **record}]}))
    result = _import_archive(admin_client, path.read_bytes(), "update")
    after = _table(db)
    assert (result["errors"], result["set_aside"]) == ([], [])
    assert _unexpected(db, landed, before, after) == []
    item = after[min(after)]
    if "location" in stored:
        item["location"] = db.execute("SELECT name FROM locations WHERE id = ?",
                                      (item["location_id"],)).fetchone()["name"]
    assert {k: item[k] for k in stored} == stored
