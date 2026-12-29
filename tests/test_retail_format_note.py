"""#351: a Book/Add beside an owned digital edition.

The note on the confirmation panel identifies each visible holder by
link, title and format. No particular wording. Only live, owned, ISBN-only
matches in non-print book formats qualify; the examples are eBooks and an
Audiobookshelf-linked audiobook. Wishlist mode keeps the existing refusal.
The retail veto must distinguish these matches from physical reservations;
the general barcode resolver must still find the digital item.
"""

import pytest

from app import database, household
from app.config import MEDIA_TYPES
from app.services import barcode_resolve, item_copies, item_write, lists, retail_book, retail_review
from app.services.retail_book import Match
from tests.conftest import _insert_item

# Existing examples from test_retail_review, test_retail_book and test_barcode_resolve.
UPC, EAN = "036000291452", "0036000291452"
ISBN, TEN, TYPED = "9780306406157", "0306406152", "0-306-40615-2"
REVIEW = "/api/books/retail/review"
CONFIRM = "/api/books/retail/confirm"


def _ticket(client, *, raw=UPC, mode="add"):
    # Start after the product miss. Sign the scan with the editor's own page
    # request, as in test_retail_access. Only 'check' can supply our second receipt.
    page = client.get("/scan")
    assert page.status_code == 200
    scan = retail_review.Scan(raw, mode, None, "", "")
    ticket = retail_review.sign(page.context["request"], scan)
    assert ticket
    return ticket


def _version(db):
    # The routes commit on other connections. Even a scan log entry counts.
    return db.execute("PRAGMA data_version").fetchone()[0]


def _check(client, db, ticket, number=ISBN):
    before = _version(db)
    panel = client.post(REVIEW, data={"ticket": ticket, "step": "check", "isbn": number, "title": "Stone Harbour"})
    assert panel.status_code == 200 and _version(db) == before
    return panel


def _shown(panel, matches):
    for match in matches:
        assert f'href="/item/{match.item_id}"' in panel.text
        assert match.title in panel.text and MEDIA_TYPES[match.media_type] in panel.text


def _confirmation(panel, *notes):
    assert panel.context["stage"] == "confirm" and not panel.context.get("problem")
    assert "data-retail-confirm" in panel.text
    _shown(panel, notes)
    return panel.context["confirmation"]


def _confirm(client, confirmation):
    result = client.post(CONFIRM, data={"ticket": confirmation, "confirm_book": "yes"})
    assert result.status_code == 200
    return result


def _refused(panel, problem, matches):
    assert panel.context["problem"] == problem
    assert "confirmation" not in panel.context and "data-retail-confirm" not in panel.text
    assert panel.context["review"].matches == matches
    if problem == "held":
        _shown(panel, matches)
    if panel.context["stage"] == "conflict":
        assert 'data-scan-status="duplicate"' in panel.text


def _refuse_both(client, db, ticket, earlier, matches, *, number=ISBN, problem="held", hidden=None):
    before = _version(db)
    edit = _check(client, db, ticket, number)
    conflict = _confirm(client, earlier)
    assert (edit.context["stage"], conflict.context["stage"]) == ("edit", "conflict")
    for panel in (edit, conflict):
        _refused(panel, problem, matches)
        if hidden is not None:
            assert "Hidden holder" not in panel.text and f'href="/item/{hidden}"' not in panel.text
    assert _version(db) == before


def _linked(db):
    item = _insert_item(db, title="Linked", media_type="audiobook", abs_id="li_1", isbn=ISBN)
    return Match(item, "Linked", "audiobook", True, False)


@pytest.mark.parametrize("kind,abs_id,stored,number,ten", [
    ("audiobook", "li_1", ISBN, ISBN, TEN),
    ("ebook", None, " ISBN 9-780306406157.", ISBN, TEN),
    ("ebook", "li_1", "080442957x", "9780804429573", "080442957X"),
    ("ebook", None, "979-10-90636-07-1", "9791090636071", None),
])
def test_note_then_one_separate_print(editor_client, db, kind, abs_id, stored, number, ten):
    ticket = _ticket(editor_client)
    item = _insert_item(db, title="Linked", media_type=kind, abs_id=abs_id, isbn=stored, owned=1)
    db.commit()
    original = db.execute("SELECT * FROM items WHERE id = ?", (item,)).fetchone()
    digital = Match(item, "Linked", kind, True, False)
    assert retail_book.review(db, scanned=UPC, isbn=number).matches == (digital,)
    assert barcode_resolve.resolve(number)["id"] == item

    receipt = _confirmation(_check(editor_client, db, ticket, number), digital)
    saved = _confirm(editor_client, receipt)
    assert saved.context["status"] == "added"
    printed = saved.context["item_id"]
    assert printed != item
    rows = db.execute("SELECT id, media_type, owned, isbn, isbn10, upc, abs_id FROM items WHERE id <> ?", (item,))
    assert [tuple(row) for row in rows] == [(printed, "book", 1, number, ten, EAN, None)]
    assert db.execute("SELECT * FROM items WHERE id = ?", (item,)).fetchone() == original
    assert not db.execute("SELECT 1 FROM item_copies WHERE item_id = ?", (item,)).fetchone()
    assert barcode_resolve.resolve(number)["id"] == printed

    # The new print now holds both numbers, but the first match is still visible.
    _refuse_both(editor_client, db, ticket, receipt,
                 (digital, Match(printed, "Stone Harbour", "book", True, True)), number=number)


@pytest.mark.parametrize("kind", ["book", "comic", "manga", "dvd"])
def test_a_digital_first_hit_cannot_hide_an_old_print_or_unrelated_format(editor_client, db, kind):
    ticket = _ticket(editor_client)
    earlier = _confirmation(_check(editor_client, db, ticket))
    audio = _linked(db)
    other = _insert_item(db, title="Already here", media_type=kind, isbn=" ISBN 9-780306406157.")
    db.commit()
    _refuse_both(editor_client, db, ticket, earlier, (audio, Match(other, "Already here", kind, True, False)))


@pytest.mark.parametrize("raw,stored", [(UPC, EAN), (EAN, UPC), ("2928377166533", "2928377166533")])
@pytest.mark.parametrize("same", [True, False])
def test_shop_code_vetoes_on_the_same_or_another_digital_row(editor_client, db, raw, stored, same):
    ticket = _ticket(editor_client, raw=raw)
    earlier = _confirmation(_check(editor_client, db, ticket))
    others = () if same else (_linked(db),)
    shop = _insert_item(db, title="Retail", media_type="ebook", upc=stored, isbn=TEN if same else None)
    db.commit()
    _refuse_both(editor_client, db, ticket, earlier, (*others, Match(shop, "Retail", "ebook", same, True)))


@pytest.mark.parametrize("mode,owned,wished", [("add", 0, True), ("add", 0, False), ("wishlist", 1, False)])
def test_neither_a_wish_nor_an_unowned_row_gets_the_exception(editor_client, db, mode, owned, wished):
    ticket = _ticket(editor_client, mode=mode)
    earlier = _confirmation(_check(editor_client, db, ticket))
    audio = _insert_item(db, title="Spoken edition", media_type="audiobook", abs_id="li_1", isbn=TYPED,
                         owned=owned, wishlisted=wished)
    db.commit()
    _refuse_both(editor_client, db, ticket, earlier, (Match(audio, "Spoken edition", "audiobook", True, False),))
    assert lists.is_member(db, lists.WISHLIST, audio) == wished


@pytest.mark.parametrize("isbn,upc", [(TYPED, None), (None, UPC), (None, EAN)])
def test_trash_still_reserves_either_number_beside_a_live_match(editor_client, db, isbn, upc):
    ticket = _ticket(editor_client)
    earlier = _confirmation(_check(editor_client, db, ticket))
    audio = _linked(db)
    hidden = _insert_item(db, title="Hidden holder", media_type="ebook", deleted_at="2026-08-10", isbn=isbn, upc=upc)
    db.commit()
    _refuse_both(editor_client, db, ticket, earlier, (audio,), problem="reserved", hidden=hidden)


@pytest.mark.parametrize("kind,code", [
    ("label", UPC), ("label", EAN), ("label", TYPED), ("label", TEN), ("label", ISBN),
    ("trashed label", ISBN), ("departed label", TEN), ("own label", ISBN),
])
def test_a_digital_match_cannot_clear_a_copy_label(editor_client, db, kind, code):
    ticket = _ticket(editor_client)
    earlier = _confirmation(_check(editor_client, db, ticket, TYPED))
    audio = _linked(db)
    # Exempting a holder id wholesale would lose a label on its own copy.
    hidden = None if kind == "own label" else _insert_item(db, title="Hidden holder", isbn=None)
    copy = item_copies.insert_copy(db, {"item_id": hidden or audio.item_id, "copy_number": 1,
                                        "is_primary": 1, "copy_barcode": code})
    if kind == "trashed label":
        assert item_copies.trash_copy(db, copy)
    if kind == "departed label":
        assert item_copies.depart_copy(db, copy, on="2026-08-10", reason="sold", note=None) is not None
    db.commit()
    _refuse_both(editor_client, db, ticket, earlier, (audio,), number=TYPED, problem="reserved", hidden=hidden)


@pytest.mark.parametrize("isbn,upc", [(TEN, None), (None, UPC), (None, EAN)])
def test_a_private_holder_changes_only_the_retail_veto(viewer_user, db, isbn, upc):
    # Editors see private items. Use the real viewer scope for these read-only checks.
    audio = _linked(db)
    db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
    _insert_item(db, title="Other library", household_id=2, isbn=TEN, upc=EAN)
    db.commit()
    with household.user_scope(viewer_user["id"]), database.get_db() as conn:
        conn.execute("BEGIN")
        before = retail_book.review(conn, scanned=UPC, isbn=ISBN)
        assert before.matches == (audio,)
        assert barcode_resolve.reserved(conn, ISBN)
        assert not retail_review.reserved(conn, before, ISBN)
    _insert_item(db, title="Private", visibility="private", media_type="ebook", isbn=isbn, upc=upc)
    db.commit()
    with household.user_scope(viewer_user["id"]), database.get_db() as conn:
        conn.execute("BEGIN")
        after = retail_book.review(conn, scanned=UPC, isbn=ISBN)
        assert after == before
        assert retail_review.reserved(conn, after, ISBN)


@pytest.mark.parametrize("change", ["wish", "shop", "print", "trash", "label"])
def test_recheck_the_whole_noted_set_at_the_write_lock(editor_client, db, monkeypatch, change):
    ticket = _ticket(editor_client)
    audio = _linked(db)
    ebook = _insert_item(db, title="Digital", media_type="ebook", isbn=TEN)
    db.commit()
    digital = Match(ebook, "Digital", "ebook", True, False)
    receipt = _confirmation(_check(editor_client, db, ticket), audio, digital)
    expected = [audio, digital]
    execute = database._Connection.execute
    committed = []

    def at_lock(conn, sql, *args):
        # As in test_retail_access, commit just before SQLite grants the lock,
        # so a check made even at the start of the confirm request is too early.
        if sql == "BEGIN IMMEDIATE" and not committed:
            with database.get_db() as rival:
                execute(rival, sql)
                if change == "wish":
                    item_write.update_item_fields(rival, ebook, {"owned": 0, "wishlisted": True})
                elif change == "shop":
                    item_write.update_item_fields(rival, ebook, {"upc": EAN})
                    expected[1] = Match(ebook, "Digital", "ebook", True, True)
                elif change == "print":
                    printed = _insert_item(rival, title="Paper", isbn=TYPED)
                    expected.append(Match(printed, "Paper", "book", True, False))
                elif change == "trash":
                    assert item_write.trash_item(rival, ebook)
                    expected.remove(digital)
                else:
                    item_copies.insert_copy(rival, {"item_id": ebook, "copy_number": 1, "copy_barcode": UPC})
                committed.append(tuple(rival.iterdump()))
        return execute(conn, sql, *args)

    monkeypatch.setattr(database._Connection, "execute", at_lock)
    result = _confirm(editor_client, receipt)
    assert committed == [tuple(db.iterdump())]
    assert result.context["stage"] == "conflict"
    _refused(result, "reserved" if change in ("trash", "label") else "held", tuple(expected))
    if change == "trash":
        assert "Digital" not in result.text and f'href="/item/{ebook}"' not in result.text


@pytest.mark.parametrize("linked,has_copy", [(False, False), (False, True), (True, True)])
def test_a_possible_physical_audiobook_still_blocks_a_print(editor_client, db, linked, has_copy):
    ticket = _ticket(editor_client)
    earlier = _confirmation(_check(editor_client, db, ticket))
    item = _insert_item(db, title="Spoken edition", media_type="audiobook", isbn=ISBN,
                        abs_id="li_1" if linked else None)
    if has_copy:
        item_copies.insert_copy(db, {"item_id": item, "copy_number": 1, "is_primary": 1})
    db.commit()
    _refuse_both(editor_client, db, ticket, earlier, (Match(item, "Spoken edition", "audiobook", True, False),))


def test_membership_alone_vetoes_even_an_owned_digital_row(editor_client, db):
    audio = _linked(db)
    db.commit()
    review = retail_book.review(db, scanned=UPC, isbn=ISBN)
    assert review.matches == (audio,) and not retail_review.reserved(db, review, ISBN)
    # A damaged old list may disagree with owned. Never persist that state.
    db.execute("BEGIN IMMEDIATE")
    try:
        lists.add(db, lists.WISHLIST, audio.item_id)
        assert lists.is_member(db, lists.WISHLIST, audio.item_id)
        assert db.execute("SELECT owned FROM items_live WHERE id = ?", (audio.item_id,)).fetchone()[0] == 1
        assert retail_review.reserved(db, review, ISBN)
    finally:
        db.rollback()
    assert not lists.is_member(db, lists.WISHLIST, audio.item_id)


@pytest.mark.parametrize("change", ["arrival", "rename", "departure"])
def test_the_exact_notes_must_still_apply_when_the_write_lock_is_granted(editor_client, db, monkeypatch, change):
    ticket = _ticket(editor_client)
    notes = () if change == "arrival" else (_linked(db),)
    db.commit()
    earlier = _confirmation(_check(editor_client, db, ticket), *notes)
    execute = database._Connection.execute
    committed = []
    current = []

    def at_lock(conn, sql, *args):
        if sql == "BEGIN IMMEDIATE" and not committed:
            with database.get_db() as rival:
                execute(rival, sql)
                if change == "arrival":
                    current.append(_linked(rival))
                elif change == "rename":
                    item_write.update_item_fields(rival, notes[0].item_id, {"title": "New audio title"})
                    current.append(Match(notes[0].item_id, "New audio title", "audiobook", True, False))
                else:
                    item_write.update_item_fields(rival, notes[0].item_id, {"isbn": None})
                committed.append(tuple(rival.iterdump()))
        return execute(conn, sql, *args)

    monkeypatch.setattr(database._Connection, "execute", at_lock)
    refusal = _confirm(editor_client, earlier)
    assert 'data-scan-status="error"' in refusal.text and "Scan the book again." in refusal.text
    assert all(text not in refusal.text for text in ("Linked", "New audio title", "Stone Harbour", UPC, ISBN))
    assert committed == [tuple(db.iterdump())]
    again = _confirmation(_check(editor_client, db, _ticket(editor_client)), *current)
    assert _confirm(editor_client, again).context["status"] == "added"


@pytest.mark.parametrize("abs_id", ["\t", "\r\n", " \t ", "\u00a0", "\u2003\u3000"],
                         ids=["tab", "line-break", "mixed", "no-break-space", "unicode-spaces"])
def test_whitespace_is_not_an_audiobookshelf_link(editor_client, db, abs_id):
    ticket = _ticket(editor_client)
    earlier = _confirmation(_check(editor_client, db, ticket))
    item = _insert_item(db, title="Spoken edition", media_type="audiobook", isbn=ISBN, abs_id=abs_id)
    db.commit()
    audio = Match(item, "Spoken edition", "audiobook", True, False)
    _refuse_both(editor_client, db, ticket, earlier, (audio,))


def test_confirmation_expires_during_the_locked_holder_census(editor_client, db, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    audio = _linked(db)
    db.commit()
    panel = _check(editor_client, db, _ticket(editor_client))
    receipt = _confirmation(panel, audio)
    scan, _, deadline = retail_review.read(panel.context["request"], receipt, confirming=True)
    assert scan.noted

    # Age only the review service's clock. The genuine JWT stays valid throughout.
    clock = SimpleNamespace(time=lambda: deadline - 1)
    execute = database._Connection.execute
    conflict = retail_review.conflict
    locked = []

    def remember_lock(conn, sql, *args):
        cursor = execute(conn, sql, *args)
        if sql == "BEGIN IMMEDIATE":
            locked.append(conn)
        return cursor

    def finish_census(db, review, number):
        assert db in locked and db.in_transaction and not retail_review.expired(deadline)
        verdict = conflict(db, review, number)
        assert verdict is None and review.matches == (audio,)
        assert retail_review.with_notes(scan, review) == scan
        clock.time = lambda: deadline
        return verdict

    insert = Mock(wraps=item_write.insert_item)
    monkeypatch.setattr(database._Connection, "execute", remember_lock)
    monkeypatch.setattr(retail_review, "time", clock)
    monkeypatch.setattr(retail_review, "conflict", finish_census)
    monkeypatch.setattr(item_write, "insert_item", insert)
    before, version = tuple(db.iterdump()), _version(db)
    refusal = _confirm(editor_client, receipt)
    assert clock.time() == deadline
    assert 'data-scan-status="error"' in refusal.text and "Scan the book again." in refusal.text
    assert all(text not in refusal.text for text in (
        audio.title, f'href="/item/{audio.item_id}"', "Stone Harbour", UPC, ISBN, "data-retail-confirm"))
    insert.assert_not_called()
    assert _version(db) == version and tuple(db.iterdump()) == before
