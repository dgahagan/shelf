"""The rules for recording, correcting and undoing a departure.

`app/services/copy_departures.py`: what is refused, what is asked, and that a
refusal writes nothing. The stored effects of a departure are in
`tests/test_copy_departures.py`.
"""

from datetime import date, timedelta

import pytest

from app import household
from app.database import get_db
from app.services import copy_departures as rules
from app.services import item_copies, lists
from tests.conftest import _insert_borrower, _insert_item, _insert_location

FORM = {"on": "2026-12-20", "reason": "donated", "note": "To the school fair"}


def _item(db, item_id):
    return dict(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())


def _copies(db, item_id):
    return [dict(r) for r in db.execute(
        "SELECT * FROM item_copies WHERE item_id = ? ORDER BY id", (item_id,))]


def _dump(db):
    return {t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY rowid")]
            for t in ("item_copies", "items", "list_items", "checkouts")}


def _lend(db, item_id):
    db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)",
               (item_id, _insert_borrower(db, f"Reader {item_id}")))


def _refused(db, code, call, *args, **kwargs):
    """`call` is refused with `code` and leaves every table as it was."""
    before = _dump(db)
    with pytest.raises(rules.DepartureRefused) as caught:
        call(db, *args, **kwargs)
    assert caught.value.code == code
    assert _dump(db) == before
    return str(caught.value)


@pytest.fixture
def only(db):
    """An owned item whose one copy is in the study."""
    study = _insert_location(db, "Study")
    item = _insert_item(db, title="One Copy", owned=1)
    copy = item_copies.add_copy(db, item, {"location_id": study})
    db.commit()
    return {"study": study, "item": item, "copy": copy}


@pytest.fixture
def bare(db):
    """An owned item at a location, with no copy row."""
    den = _insert_location(db, "Den")
    item = _insert_item(db, title="No Copy", isbn="9780000010025", owned=1, location_id=den)
    assert _copies(db, item) == []
    db.commit()
    return {"den": den, "item": item}


class TestParsers:
    def test_a_real_day_passes_and_today_is_not_the_future(self):
        today = date(2026, 12, 21)
        assert rules.parse_date("2026-12-21", today=today) == "2026-12-21"
        assert rules.parse_date("2024-02-29") == "2024-02-29"

    def test_tomorrow_is_refused_only_against_a_today(self):
        with pytest.raises(rules.DepartureRefused) as caught:
            rules.parse_date("2026-12-22", today=date(2026, 12, 21))
        assert caught.value.code == "date_future"
        assert str(caught.value) == "The date cannot be in the future."
        assert rules.parse_date("2026-12-22") == "2026-12-22"

    @pytest.mark.parametrize("value", [
        "2026-02-30", "20261220", "2026-12", "2026-W51-7", "2026-1-2", "", " ",
        "2026-12-20\n", "2026-12-20T00:00", "0000-01-01", "２０２６-12-20",
        None, 20261220, date(2026, 12, 20),
    ])
    def test_anything_but_a_padded_day_is_refused(self, value):
        with pytest.raises(rules.DepartureRefused) as caught:
            rules.parse_date(value)
        assert (caught.value.code, str(caught.value)) == ("date", "Enter a valid date.")

    @pytest.mark.parametrize("value", ["", "stolen", "Donated", None, 1, ["donated"]])
    def test_an_unknown_reason_is_refused(self, value):
        with pytest.raises(rules.DepartureRefused) as caught:
            rules.parse_reason(value)
        assert (caught.value.code, str(caught.value)) == ("reason", "Choose why it left.")

    def test_the_note_limit_counts_a_line_break_once(self):
        assert rules.parse_note("x" * 500) == "x" * 500
        exactly = "a\r\n" * 249 + "bc"
        assert len(rules.parse_note(exactly)) == 500
        for long in ("x" * 501, exactly + "d"):
            with pytest.raises(rules.DepartureRefused) as caught:
                rules.parse_note(long)
            assert caught.value.code == "note"
            assert str(caught.value) == "The note is too long (500 characters at most)."

    def test_a_blank_note_is_none_and_a_non_string_is_refused(self):
        assert [rules.parse_note(v) for v in (None, "", " \r\n ")] == [None] * 3
        assert rules.parse_note("  kept \r\n too ") == "kept \n too"
        for value in (5, ["a"], {"x": 1}):
            with pytest.raises(rules.DepartureRefused):
                rules.parse_note(value)

    def test_every_reason_has_its_sentence(self):
        assert [rules.sentence(r, 2, "2026-12-20") for r in rules.REASONS] == [
            "Copy #2 was donated on 2026-12-20",
            "Copy #2 was sold on 2026-12-20",
            "Copy #2 was given as a gift on 2026-12-20",
            "Copy #2 was replaced on 2026-12-20",
            "Copy #2 was recorded as lost on 2026-12-20",
        ]


class TestRecord:
    @pytest.mark.parametrize("change, code", [
        ({"on": "2026-02-30"}, "date"),
        ({"on": "tomorrow"}, "date_future"),
        ({"reason": ""}, "reason"),
        ({"note": "x" * 501}, "note"),
        ({"ownership": None}, "ownership"),
        ({"ownership": ""}, "ownership"),
        ({"ownership": "yes"}, "ownership"),
    ])
    def test_a_refusal_writes_nothing(self, db, only, bare, change, code):
        if change.get("on") == "tomorrow":
            change = {"on": (date.today() + timedelta(days=1)).isoformat()}
        form = {**FORM, "ownership": "gone", **change}
        _refused(db, code, rules.record, _item(db, only["item"]), only["copy"], **form)
        _refused(db, code, rules.record_without_copy, _item(db, bare["item"]), **form)

    def test_today_is_accepted(self, db, only):
        form = {**FORM, "on": date.today().isoformat()}
        assert rules.record(
            db, _item(db, only["item"]), only["copy"], **form, ownership="kept")

    def test_a_loan_is_reported_before_the_ownership_question(self, db, only, bare):
        for item_id in (only["item"], bare["item"]):
            _lend(db, item_id)
        for ownership in (None, "gone", "kept"):
            message = _refused(db, "on_loan", rules.record, _item(db, only["item"]),
                               only["copy"], **FORM, ownership=ownership)
            assert message == "This item is on loan. Check it in first."
            _refused(db, "on_loan", rules.record_without_copy,
                     _item(db, bare["item"]), **FORM, ownership=ownership)

    def test_a_returned_loan_does_not_refuse(self, db, only):
        _lend(db, only["item"])
        db.execute("UPDATE checkouts SET checked_in = '2026-12-01'")
        assert rules.record(
            db, _item(db, only["item"]), only["copy"], **FORM, ownership="kept")

    def test_gone_ends_ownership_and_wishes_for_nothing(self, db, only):
        result = rules.record(
            db, _item(db, only["item"]), only["copy"], **FORM, ownership="gone")

        assert (result["became_unowned"], result["copy_id"], result["copy_number"],
                result["remaining"]) == (True, only["copy"], 1, 0)
        item = _item(db, only["item"])
        assert (item["owned"], item["location_id"]) == (0, None)
        assert not lists.is_member(db, lists.WISHLIST, only["item"])
        assert _copies(db, only["item"])[0]["left_note"] == "To the school fair"

    def test_kept_stays_owned_with_no_copy_and_no_location(self, db, only):
        result = rules.record(
            db, _item(db, only["item"]), only["copy"], **FORM, ownership="kept")

        assert result["became_unowned"] is False
        item = _item(db, only["item"])
        assert (item["owned"], item["location_id"]) == (1, None)
        assert item_copies.copies_for_item(db, only["item"]) == []

    def test_an_unowned_last_copy_asks_nothing_but_the_loan_rule_holds(self, db, only):
        db.execute("UPDATE items SET owned = 0 WHERE id = ?", (only["item"],))
        _lend(db, only["item"])
        item = _item(db, only["item"])
        assert rules.asks_ownership(db, item, only["copy"]) is False
        _refused(db, "on_loan", rules.record, item, only["copy"], **FORM, ownership=None)

        db.execute("UPDATE checkouts SET checked_in = '2026-12-01'")
        result = rules.record(db, item, only["copy"], **FORM, ownership=None)
        assert result["became_unowned"] is False

    def test_with_another_copy_left_a_stale_gone_and_a_loan_change_nothing(self, db, only):
        second = item_copies.add_copy(db, only["item"], {"location_id": only["study"]})
        _lend(db, only["item"])
        loans = _dump(db)["checkouts"]
        item = _item(db, only["item"])
        assert rules.asks_ownership(db, item, only["copy"]) is False

        result = rules.record(db, item, only["copy"], **FORM, ownership="gone")

        assert (result["became_unowned"], result["promoted_copy_id"]) == (False, second)
        assert _item(db, only["item"])["owned"] == 1
        assert _dump(db)["checkouts"] == loans
        # The one that is left is now the last, so the question comes back.
        assert rules.asks_ownership(db, item, second) is True
        _refused(db, "on_loan", rules.record, item, second, **FORM, ownership="gone")

    def test_a_copy_that_is_not_live_here_is_none_before_any_value(self, db, only, bare):
        nonsense = {"on": "", "reason": "", "note": 5, "ownership": ""}
        before = _dump(db)
        assert rules.record(db, _item(db, bare["item"]), only["copy"], **nonsense) is None
        assert rules.record(db, _item(db, only["item"]), 999999, **nonsense) is None
        assert _dump(db) == before

        item = _item(db, only["item"])
        rules.record(db, item, only["copy"], **FORM, ownership="kept")
        after = _dump(db)
        assert rules.record(db, item, only["copy"], **nonsense) is None
        assert _dump(db) == after


class TestRecordWithoutCopy:
    @pytest.mark.parametrize("located", [True, False])
    def test_leaves_one_departed_copy_at_the_old_location(self, db, bare, located):
        if not located:
            db.execute("UPDATE items SET location_id = NULL WHERE id = ?", (bare["item"],))
        item = _item(db, bare["item"])
        assert rules.can_record_without_copy(db, item) is True
        assert rules.asks_ownership(db, item) is True

        result = rules.record_without_copy(db, item, **FORM, ownership="gone")

        (copy,) = _copies(db, bare["item"])
        assert (copy["id"], copy["copy_number"]) == (result["copy_id"], 1)
        assert copy["location_id"] == (bare["den"] if located else None)
        assert (copy["left_on"], copy["left_reason"], copy["left_note"],
                copy["is_primary"]) == ("2026-12-20", "donated", "To the school fair", 0)
        after = _item(db, bare["item"])
        assert (after["owned"], after["location_id"]) == (0, None)
        assert not lists.is_member(db, lists.WISHLIST, bare["item"])

    def test_kept_is_not_offered_twice(self, db, bare):
        rules.record_without_copy(db, _item(db, bare["item"]), **FORM, ownership="kept")
        item = _item(db, bare["item"])
        assert item["owned"] == 1
        assert rules.can_record_without_copy(db, item) is False
        message = _refused(
            db, "no_copy", rules.record_without_copy, item, **FORM, ownership="gone")
        assert message == "This item has no physical copy to record."

    @pytest.mark.parametrize("fields", [
        {"media_type": "ebook"},
        {"media_type": "audiobook", "abs_id": "li_1"},
        {"owned": 0},
    ])
    def test_nothing_physical_to_record(self, db, fields):
        item_id = _insert_item(db, **{"title": "No Object", "owned": 1, **fields})
        item = _item(db, item_id)
        assert rules.can_record_without_copy(db, item) is False
        _refused(db, "no_copy", rules.record_without_copy, item, **FORM, ownership="gone")

    def test_an_item_that_has_a_copy_now(self, db, only):
        message = _refused(db, "has_copy", rules.record_without_copy,
                           _item(db, only["item"]), **FORM, ownership="gone")
        assert message == "This item has a copy now. Use Edit on that copy."


class TestCorrectAndPutBack:
    def test_corrects_a_departure_and_refuses_a_bad_value(self, db, only):
        rules.record(db, _item(db, only["item"]), only["copy"], **FORM, ownership="kept")

        assert rules.correct(db, only["item"], only["copy"],
                             on="2026-12-19", reason="sold", note=" ") is True
        (copy,) = _copies(db, only["item"])
        assert (copy["left_on"], copy["left_reason"], copy["left_note"]) == (
            "2026-12-19", "sold", None)
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        _refused(db, "date_future", rules.correct, only["item"], only["copy"],
                 **{**FORM, "on": tomorrow})

    def test_a_live_copy_or_the_wrong_item_is_judged_by_id_first(self, db, only, bare):
        nonsense = {"on": "", "reason": "", "note": 5}
        assert rules.correct(db, only["item"], only["copy"], **nonsense) is False
        assert rules.put_back(db, only["item"], only["copy"]) is None
        rules.record(db, _item(db, only["item"]), only["copy"], **FORM, ownership="kept")
        before = _dump(db)
        assert rules.correct(db, bare["item"], only["copy"], **nonsense) is False
        assert rules.put_back(db, bare["item"], only["copy"]) is None
        assert _dump(db) == before

    @pytest.mark.parametrize("ownership", ["gone", "kept"])
    def test_put_back_says_whether_the_item_became_owned(self, db, only, ownership):
        rules.record(db, _item(db, only["item"]), only["copy"], **FORM, ownership=ownership)

        result = rules.put_back(db, only["item"], only["copy"])

        assert (result["copy_number"], result["became_owned"]) == (1, ownership == "gone")
        item = _item(db, only["item"])
        assert (item["owned"], item["location_id"]) == (1, only["study"])
        assert rules.put_back(db, only["item"], only["copy"]) is None


class TestBlockContext:
    def test_only_an_editor_gets_the_note(self, db, only):
        rules.record(db, _item(db, only["item"]), only["copy"], **FORM, ownership="kept")
        item = _item(db, only["item"])

        shown = rules.block_context(db, item, editor=True)
        assert shown == {"can_record_without_copy": False, "departed_copies": [{
            "id": only["copy"], "copy_number": 1, "left_on": "2026-12-20",
            "left_reason": "donated", "reason_label": "Donated",
            "left_note": "To the school fair"}]}
        assert "school fair" not in repr(rules.block_context(db, item, editor=False))

    def test_only_an_editor_is_offered_the_form_without_a_copy(self, db, bare):
        item = _item(db, bare["item"])
        assert [rules.block_context(db, item, editor=e) for e in (True, False)] == [
            {"departed_copies": [], "can_record_without_copy": True},
            {"departed_copies": [], "can_record_without_copy": False},
        ]


def test_another_librarys_copy_is_not_there(db, only):
    item = _item(db, only["item"])
    cur = db.execute("INSERT INTO households (name) VALUES ('Elsewhere')")
    db.commit()
    before = _dump(db)
    with household.household_scope(cur.lastrowid), get_db() as other:
        assert rules.record(other, item, only["copy"], **FORM, ownership="gone") is None
        assert rules.block_context(other, item, editor=True)["departed_copies"] == []
    assert _dump(db) == before
