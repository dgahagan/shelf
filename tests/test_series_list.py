"""Contract tests for app.services.series_list.series_list."""
from unittest.mock import patch

from app.database import gc_orphaned_series_meta, get_db
from app.services.item_write import trash_item
from app.services.series_list import find_gaps, series_list
from tests.conftest import _insert_item


def _isbn(n):
    return f"97890000{n:05d}"


def test_empty_library(db):
    db.commit()
    with get_db() as d:
        assert series_list(d) == []


def test_nocase_grouping_uses_majority_spelling(db):
    _insert_item(db, title="A", isbn=_isbn(1), series_name="Dune Saga", series_position=1)
    _insert_item(db, title="B", isbn=_isbn(2), series_name="Dune Saga", series_position=2)
    _insert_item(db, title="C", isbn=_isbn(3), series_name="dune saga", series_position=3)
    db.commit()
    with get_db() as d:
        out = series_list(d)
    assert len(out) == 1
    assert out[0]["name"] == "Dune Saga"
    assert len(out[0]["items"]) == 3


def test_natural_item_order(db):
    _insert_item(db, title="Ten", isbn=_isbn(1), series_name="S", series_position=3.1)
    _insert_item(db, title="Nine", isbn=_isbn(2), series_name="S", series_position=3.9,
                 series_label="3.9")
    _insert_item(db, title="Tenth", isbn=_isbn(3), series_name="S", series_position=3.1,
                 series_label="3.10")
    db.commit()
    with get_db() as d:
        titles = [i["title"] for i in series_list(d)[0]["items"]]
    assert titles.index("Nine") < titles.index("Tenth")


def test_gaps_and_counts(db):
    _insert_item(db, title="One", isbn=_isbn(1), series_name="S", series_position=1)
    _insert_item(db, title="Four", isbn=_isbn(2), series_name="S", series_position=4,
                 owned=0, wishlisted=True)
    db.commit()
    with get_db() as d:
        entry = series_list(d)[0]
    assert entry["gaps"] == find_gaps([1, 4]) == [2, 3]
    assert entry["owned_count"] == 1
    assert entry["wishlist_count"] == 1
    assert entry["watched"] is False
    assert entry["watch_state"] == ""


def test_trashed_item_absent(db):
    keep = _insert_item(db, title="Keep", isbn=_isbn(1), series_name="S", series_position=1)
    gone = _insert_item(db, title="Gone", isbn=_isbn(2), series_name="S", series_position=2)
    trash_item(db, gone)
    db.commit()
    with get_db() as d:
        items = series_list(d)[0]["items"]
    assert [i["id"] for i in items] == [keep]


def test_items_carry_media_type(db):
    _insert_item(db, title="Audio", isbn=_isbn(1), series_name="S", series_position=1,
                 media_type="audiobook")
    db.commit()
    with get_db() as d:
        assert series_list(d)[0]["items"][0]["media_type"] == "audiobook"


def test_name_filter_matches_unfiltered_entry(db):
    _insert_item(db, title="C", isbn=_isbn(1), series_name="Dune Saga", series_position=3)
    _insert_item(db, title="A", isbn=_isbn(2), series_name="Dune Saga", series_position=1)
    _insert_item(db, title="D", isbn=_isbn(3), series_name="dune saga", series_position=5)
    _insert_item(db, title="Other", isbn=_isbn(4), series_name="Other", series_position=1)
    db.commit()
    with get_db() as d:
        full = series_list(d)
        got = series_list(d, name="DUNE SAGA")
    want = [e for e in full if e["name"].casefold() == "dune saga"]
    assert len(got) == 1 and len(want) == 1
    assert got[0] == want[0]
    assert got[0]["gaps"] == [2, 4]


def test_name_filter_unknown_returns_empty(db):
    _insert_item(db, title="A", isbn=_isbn(1), series_name="S", series_position=1)
    db.commit()
    with get_db() as d:
        assert series_list(d, name="Nope") == []


def test_q_filter_substring_any_case(db):
    _insert_item(db, title="A", isbn=_isbn(1), series_name="Harry Potter", series_position=1)
    _insert_item(db, title="B", isbn=_isbn(2), series_name="Brother HARD", series_position=1)
    _insert_item(db, title="C", isbn=_isbn(3), series_name="Dune", series_position=1)
    db.commit()
    with get_db() as d:
        names = {e["name"] for e in series_list(d, q="har")}
    assert names == {"Harry Potter", "Brother HARD"}


def test_q_filter_folds_case_beyond_ascii(db):
    _insert_item(db, title="A", isbn=_isbn(1), series_name="Élan Saga", series_position=1)
    _insert_item(db, title="B", isbn=_isbn(2), series_name="Straße Tales", series_position=1)
    _insert_item(db, title="C", isbn=_isbn(3), series_name="Dune", series_position=1)
    db.commit()
    with get_db() as d:
        for q in ("élan", "ÉLAN", "Élan"):
            assert [e["name"] for e in series_list(d, q=q)] == ["Élan Saga"]
        assert [e["name"] for e in series_list(d, q="STRASSE")] == ["Straße Tales"]


def test_q_filter_matches_wildcards_literally(db):
    _insert_item(db, title="A", isbn=_isbn(1), series_name="50% Off", series_position=1)
    _insert_item(db, title="B", isbn=_isbn(2), series_name="500 Days", series_position=1)
    _insert_item(db, title="C", isbn=_isbn(3), series_name="a_b", series_position=1)
    _insert_item(db, title="D", isbn=_isbn(4), series_name="axb", series_position=1)
    db.commit()
    with get_db() as d:
        assert [e["name"] for e in series_list(d, q="50%")] == ["50% Off"]
        assert [e["name"] for e in series_list(d, q="a_b")] == ["a_b"]


# --- #272: one series is one TRIM + ASCII-NOCASE identity (series_names.key) ---
# NOTE: q="élan" still finds "Élan Saga" (test_q_filter_folds_case_beyond_ascii).


def test_unicode_case_twins_are_two_series(db):
    _insert_item(db, title="A", isbn=_isbn(1), series_name="Élan", series_position=1)
    _insert_item(db, title="B", isbn=_isbn(2), series_name="élan", series_position=1)
    db.commit()
    with get_db() as d:
        assert sorted(e["name"] for e in series_list(d)) == ["Élan", "élan"]


def test_sharp_s_and_strasse_are_two_series(db):
    _insert_item(db, title="A", isbn=_isbn(1), series_name="Straße", series_position=1)
    _insert_item(db, title="B", isbn=_isbn(2), series_name="STRASSE", series_position=1)
    db.commit()
    with get_db() as d:
        assert len(series_list(d)) == 2


def test_padded_and_clean_names_are_one_card_with_a_clean_name(db):
    _insert_item(db, title="A", isbn=_isbn(1), series_name=" Dune Saga ", series_position=1)
    _insert_item(db, title="B", isbn=_isbn(2), series_name="Dune Saga", series_position=2)
    db.commit()
    with get_db() as d:
        out = series_list(d)
    assert len(out) == 1
    assert out[0]["name"] == "Dune Saga"
    assert len(out[0]["items"]) == 2


def test_watch_on_clean_name_marks_padded_items_watched(db):
    _insert_item(db, title="A", isbn=_isbn(1), series_name=" Dune Saga ", series_position=1)
    db.execute("INSERT INTO release_watches (series_name) VALUES ('Dune Saga')")
    db.commit()
    with get_db() as d:
        assert series_list(d)[0]["watched"] is True


def test_meta_row_reaches_a_padded_case_variant(db):
    _insert_item(db, title="A", isbn=_isbn(1), series_name=" dune saga ", series_position=1)
    db.execute("INSERT INTO series_meta (name, hc_total) VALUES ('Dune Saga', 3)")
    db.commit()
    with get_db() as d:
        assert series_list(d)[0]["hc_total"] == 3


def test_moving_a_padded_item_to_the_clean_name_does_not_run_the_gc(editor_client, db):
    item_id = _insert_item(db, title="A", isbn=_isbn(1), series_name=" Dune Saga ")
    other = _insert_item(db, title="B", isbn=_isbn(2), series_name="Arrakis")
    db.commit()
    with patch("app.routers.items.gc_orphaned_series_meta") as gc:
        editor_client.post(f"/api/items/{item_id}", data={"series_name": "Dune Saga"},
                           follow_redirects=False)
        gc.assert_not_called()
        editor_client.post(f"/api/items/{other}", data={"series_name": "Elsewhere"},
                           follow_redirects=False)
        gc.assert_called_once()


def test_editing_the_sole_item_to_a_unicode_case_twin_runs_the_gc(editor_client, db):
    """gemini-F2: `Élan` -> `élan` is a move to another series (NOCASE folds ASCII
    only), so `Élan`'s meta row goes."""
    item_id = _insert_item(db, title="A", isbn=_isbn(1), series_name="Élan")
    db.execute("INSERT INTO series_meta (name, hc_total) VALUES ('Élan', 3)")
    db.commit()
    editor_client.post(f"/api/items/{item_id}", data={"series_name": "élan"},
                       follow_redirects=False)
    assert db.execute("SELECT series_name FROM items WHERE id = ?",
                      (item_id,)).fetchone()[0] == "élan"
    assert [r[0] for r in db.execute("SELECT name FROM series_meta")] == []


def test_gc_deletes_both_unicode_case_twins(db):
    """gemini-F2: the GC's dedupe keys by `series_names.key`, not casefold."""
    db.execute("INSERT INTO series_meta (name, hc_total) VALUES ('Élan', 3)")
    db.execute("INSERT INTO series_meta (name, hc_total) VALUES ('élan', 2)")
    db.commit()
    with get_db() as d:
        gc_orphaned_series_meta(d, "Élan", "élan")
    assert db.execute("SELECT COUNT(*) FROM series_meta").fetchone()[0] == 0


def test_gc_deletes_a_legacy_padded_meta_row_by_its_clean_name(db):
    """gemini-F2: the GC's DELETE trims the stored name."""
    db.execute("INSERT INTO series_meta (name, hc_total) VALUES (' Dune Saga ', 3)")
    db.commit()
    with get_db() as d:
        gc_orphaned_series_meta(d, "Dune Saga")
    assert db.execute("SELECT COUNT(*) FROM series_meta").fetchone()[0] == 0


def test_gc_keeps_meta_while_a_padded_item_still_holds_the_series(db):
    """gemini-R1: the clean item leaves; the padded one keeps the merged card's meta."""
    clean = _insert_item(db, title="A", isbn=_isbn(1), series_name="Dune Saga")
    _insert_item(db, title="B", isbn=_isbn(2), series_name=" Dune Saga ")
    db.execute("INSERT INTO series_meta (name, hc_total) VALUES ('Dune Saga', 3)")
    db.execute("UPDATE items SET series_name = NULL WHERE id = ?", (clean,))
    db.commit()
    with get_db() as d:
        gc_orphaned_series_meta(d, "Dune Saga")
    assert db.execute("SELECT COUNT(*) FROM series_meta").fetchone()[0] == 1
