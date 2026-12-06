"""Contract tests for app.services.series_list.series_list."""
from app.database import get_db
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
