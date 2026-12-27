"""Every identifier key is unique per household, and the global ones still refuse (Households 1b, T11).

Household 1 holds one of each keyed thing (`shared_keys`). Household 2's admin
adds the same value through the route a user would use: the add succeeds, no
household-1 row changes, and the same add again answers that route's existing
duplicate path. Two keys stay global (a copy barcode, a MusicBrainz release);
both refuse without naming the holder. A census proves the five retired
refusal names are gone from the source tree.
"""

import re
from pathlib import Path

import pytest

from app import household
from app.database import get_db

ROOT = Path(__file__).resolve().parents[1]

#: Tables household 1's rows live in, read raw (scope None) and per household.
_H1_QUERIES = (
    "SELECT * FROM items WHERE household_id = 1 ORDER BY 1",
    "SELECT * FROM locations WHERE household_id = 1 ORDER BY 1",
    "SELECT * FROM tags WHERE household_id = 1 ORDER BY 1",
    "SELECT * FROM item_tags WHERE item_id IN (SELECT id FROM items WHERE household_id = 1) ORDER BY 1, 2",
    "SELECT * FROM borrowers WHERE household_id = 1 ORDER BY 1",
    "SELECT * FROM series_meta WHERE household_id = 1 ORDER BY 1",
    "SELECT * FROM release_watches WHERE household_id = 1 ORDER BY 1",
    "SELECT * FROM periodical_publications WHERE household_id = 1 ORDER BY 1",
    "SELECT * FROM item_copies ORDER BY 1",
    "SELECT * FROM music_releases ORDER BY 1",
)


def _h1():
    with household.household_scope(None), get_db() as db:
        return [[tuple(r) for r in db.execute(q)] for q in _H1_QUERIES]


def _count(sql, params=()):
    with household.household_scope(None), get_db() as db:
        return db.execute(sql, params).fetchone()[0]


def _manual(k, **form):
    return k["client"].post("/api/items/manual", data=form)


def _issn(k):
    from app.services import periodicals

    return periodicals.parse_barcode(k["periodical"]).issn


# Each kind: (add, first_ok, again_ok, mine). `add` posts as household 2's
# admin; `mine` counts household 2's rows of that key (must end at 1).

def _add_isbn(k):
    return _manual(k, title="Mine", isbn=k["isbn"], media_type="book")


def _add_upc(k):
    return _manual(k, title="Mine", isbn=k["upc"], media_type="dvd")


def _add_location(k):
    return k["client"].post("/api/locations", data={"name": k["location"]}, follow_redirects=False)


def _add_tag(k):
    return k["client"].post(f"/api/items/{k['h2_item']}/tags", data={"name": k["tag"]})


def _add_borrower(k):
    return k["client"].post("/api/borrowers", data={"name": k["borrower"]}, follow_redirects=False)


def _add_series(k):
    return k["client"].post(f"/api/series/{k['series']}/description", data={"description": "Mine"})


def _add_watch(k):
    return k["client"].post(f"/api/series/{k['watch']}/watch", data={"watch": "1"})


def _add_periodical(k):
    return k["client"].post("/api/periodicals/confirm", data={
        "raw_barcode": k["periodical"], "publication_title": "Mine Weekly",
        "issue_number": "1", "mode": "add"})


def _status(resp, word):
    assert resp.status_code == 200, resp.text[:300]
    assert word in resp.text.lower()


def _ok_page(resp):
    assert resp.status_code == 303
    assert "error" not in resp.headers["location"]


def _dup_page(resp):
    assert resp.status_code == 303
    assert "location_error=duplicate" in resp.headers["location"]


def _json_ok(resp):
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def _own_publication(resp):
    _status(resp, 'data-scan-status="added"')
    # Household 1's publication is id 1; household 2 gets its own row.
    [publication] = re.findall(r'href="/periodicals/(\d+)" data-testid="scan-publication"', resp.text)
    assert publication != "1"


def _existing_issue(resp):
    _status(resp, 'data-scan-status="duplicate"')
    assert 'href="/item/' in resp.text


KINDS = {
    "isbn": (_add_isbn, lambda r: _status(r, "added"), lambda r: _status(r, "duplicate"),
             lambda k: _count("SELECT COUNT(*) FROM items WHERE household_id = 2 AND isbn = ?",
                              (k["isbn"],))),
    "upc": (_add_upc, lambda r: _status(r, "added"), lambda r: _status(r, "duplicate"),
            lambda k: _count("SELECT COUNT(*) FROM items WHERE household_id = 2 AND upc LIKE ?",
                             ("%" + k["upc"][1:],))),
    "location": (_add_location, _ok_page, _dup_page,
                 lambda k: _count("SELECT COUNT(*) FROM locations WHERE household_id = 2 AND name = ?",
                                  (k["location"],))),
    "tag": (_add_tag, lambda r: _status(r, ""), lambda r: _status(r, ""),
            lambda k: _count("SELECT COUNT(*) FROM tags WHERE household_id = 2 AND name = ?",
                             (k["tag"],))),
    "borrower": (_add_borrower, _ok_page, _ok_page,
                 lambda k: _count("SELECT COUNT(*) FROM borrowers WHERE household_id = 2 AND name = ?",
                                  (k["borrower"],))),
    "series": (_add_series, _json_ok, _json_ok,
               lambda k: _count("SELECT COUNT(*) FROM series_meta WHERE household_id = 2 "
                                "AND name = ? AND description = 'Mine'", (k["series"],))),
    "watch": (_add_watch, _json_ok, _json_ok,
              lambda k: _count("SELECT COUNT(*) FROM release_watches WHERE household_id = 2 "
                               "AND series_name = ?", (k["watch"],))),
    "periodical": (_add_periodical, _own_publication, _existing_issue,
                   lambda k: _count("SELECT COUNT(*) FROM periodical_publications "
                                    "WHERE household_id = 2 AND issn = ?", (_issn(k),))),
}


@pytest.mark.parametrize("kind", list(KINDS))
def test_a_key_household_one_holds_is_an_ordinary_add_for_household_two(shared_keys, kind):
    add, first_ok, again_ok, mine = KINDS[kind]
    k = shared_keys
    before = _h1()
    assert mine(k) == 0

    first = add(k)
    first_ok(first)
    assert mine(k) == 1
    assert _h1() == before
    assert k["secret"] not in first.text

    again = add(k)
    again_ok(again)
    assert mine(k) == 1
    assert _h1() == before
    assert k["secret"] not in again.text


# --- what stays global -------------------------------------------------------

def test_a_copy_barcode_household_one_uses_is_refused_without_naming_the_holder(shared_keys):
    k = shared_keys
    before = _h1()
    resp = k["client"].post(f"/api/items/{k['h2_item']}/copies",
                            data={"copy_barcode": k["copy_barcode"]})
    assert resp.status_code == 400
    assert k["secret"] not in resp.text
    assert str(k["holder"]) not in resp.text
    assert _h1() == before
    assert _count("SELECT COUNT(*) FROM item_copies WHERE copy_barcode = ?", (k["copy_barcode"],)) == 1


def test_a_musicbrainz_release_household_one_holds_answers_the_held_elsewhere_400(shared_keys):
    k = shared_keys
    before = _h1()
    resp = k["client"].post("/api/music/add", data={"release_id": k["mbid"], "media_type": "vinyl"},
                            follow_redirects=False)
    assert resp.status_code == 400
    assert "another library" in resp.text
    assert k["secret"] not in resp.text
    assert str(k["holder"]) not in resp.headers.get("location", "")
    assert _h1() == before


# --- retirement census -------------------------------------------------------

def test_the_retired_cross_household_refusals_are_gone_from_the_source():
    # Built by concatenation so this file never matches its own needles.
    needles = ["IdentifierHeld" + "Elsewhere", "_refuse_held" + "_elsewhere", "TagName" + "Taken",
               "require_" + "available", "_foreign" + "_names"]
    hits = []
    for top in ("app", "static", "scripts"):
        base = ROOT / top
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix in {".pyc", ".mo", ".png", ".jpg", ".woff2"}:
                continue
            try:
                text = path.read_text(errors="ignore")
            except OSError:
                continue
            hits += [f"{path.relative_to(ROOT)}: {n}" for n in needles if n in text]
    assert hits == []


def test_an_anonymous_api_request_is_redirected_not_refused(shared_keys):
    k = shared_keys
    k["client"].cookies.clear()
    resp = k["client"].post("/api/locations", data={"name": "Anon"}, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"].startswith("/login")
