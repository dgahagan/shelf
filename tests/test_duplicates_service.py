"""The duplicate-grouping service (`app/services/duplicates.py`)."""

import pytest

from app.services import covers, duplicates, item_copies, item_merge, item_write, trash
from app.services.title_match import fold_title
from tests.conftest import _insert_borrower, _insert_item, _insert_location


def _ids(groups):
    return [g.member_ids for g in groups]


def _book(db, title, **kw):
    """An identifier-less book unless the caller passes one."""
    kw.setdefault("isbn", None)
    return _insert_item(db, title=title, **kw)


def _tag(db, item_id, name):
    tag_id = db.execute("INSERT INTO tags (name) VALUES (?)", (name,)).lastrowid
    db.execute("INSERT INTO item_tags (item_id, tag_id) VALUES (?, ?)", (item_id, tag_id))


class TestFoldTitle:
    @pytest.mark.parametrize("raw, folded", [
        ("The Hobbit", "hobbit"),
        ("hobbit", "hobbit"),
        ("A Tale of Two Cities", "tale of two cities"),
        ("An Instance", "instance"),
        ("The", "the"),
        ("Café", "cafe"),
        ("Philosopher's Stone", "philosophers stone"),
        ("三体", "三体"),
        ("???", ""),
    ])
    def test_fold(self, raw, folded):
        assert fold_title(raw) == folded


class TestIdentifierGroups:
    def test_isbn10_and_isbn13_twins_group(self, db):
        a = _insert_item(db, title="Dune", isbn="0441013597")
        b = _insert_item(db, title="Dune (Ace)", isbn="9780441013593")
        ident, title, _ = duplicates.groups(db)
        assert _ids(ident) == [(a, b)]
        assert ident[0].key == "9780441013593" and ident[0].kind == "identifier"
        assert title == []

    def test_pre_20_upc_in_isbn_beside_a_filed_upc(self, db):
        a = _insert_item(db, title="Alien", isbn="012345678905", media_type="dvd")
        b = _insert_item(db, title="Alien", isbn=None, upc="0012345678905", media_type="dvd")
        ident, _, _ = duplicates.groups(db)
        assert _ids(ident) == [(a, b)]

    def test_never_across_media_type(self, db):
        _insert_item(db, title="Dune", isbn="9780441013593", media_type="book")
        _insert_item(db, title="Dune", isbn="9780441013593", media_type="ebook")
        assert duplicates.groups(db)[0] == []

    def test_periodical_and_music_families_are_in_neither_list(self, db):
        _insert_item(db, title="LP", isbn=None, upc="0012345678905", media_type="vinyl")
        _insert_item(db, title="LP", isbn="012345678905", media_type="vinyl")
        _insert_item(db, title="Mag", isbn=None, upc="0098765432109", media_type="magazine")
        _insert_item(db, title="Mag", isbn="098765432109", media_type="magazine")
        _book(db, "LP", media_type="vinyl")
        _book(db, "LP", media_type="vinyl")
        ident, title, _ = duplicates.groups(db)
        assert ident == [] and title == []

    def test_asin_in_isbn_falls_through_to_upc(self, db):
        a = _insert_item(db, title="X", isbn="B00EXAMPLE", upc="0012345678905", media_type="dvd")
        b = _insert_item(db, title="Y", isbn=None, upc=None, media_type="dvd")
        db.execute("UPDATE items SET isbn = '012345678905' WHERE id = ?", (b,))
        row = db.execute("SELECT * FROM items_live WHERE id = ?", (a,)).fetchone()
        assert duplicates.identifier_key(row) == "0012345678905"
        assert _ids(duplicates.groups(db)[0]) == [(a, b)]

    def test_asin_alone_is_identifier_less(self, db):
        a = _insert_item(db, title="Same", isbn="B00EXAMPLE")
        b = _book(db, "Same")
        row = db.execute("SELECT * FROM items_live WHERE id = ?", (a,)).fetchone()
        assert duplicates.identifier_key(row) is None
        assert _ids(duplicates.groups(db)[1]) == [(a, b)]


class TestTitleGroups:
    def test_article_case_and_author_spelling(self, db):
        # name_key agrees for "J.R.R." and "J. R. R." — both are 'j r r tolkien'.
        a = _book(db, "The Hobbit", authors="J.R.R. Tolkien")
        b = _book(db, "hobbit", authors="J. R. R. Tolkien")
        _, title, _ = duplicates.groups(db)
        assert _ids(title) == [(a, b)]
        assert title[0].kind == "title_author" and title[0].media_type == "book"

    def test_no_author_on_both_sides_groups(self, db):
        a, b = _book(db, "Untitled Notes"), _book(db, "Untitled Notes")
        assert _ids(duplicates.groups(db)[1]) == [(a, b)]

    def test_different_authors_do_not_group(self, db):
        _book(db, "Poems", authors="Ann Smith")
        _book(db, "Poems", authors="Bob Jones")
        assert duplicates.groups(db)[1] == []

    def test_a_row_with_an_identifier_never_joins(self, db):
        _insert_item(db, title="Emma", isbn="9780141439587")
        _book(db, "Emma")
        assert duplicates.groups(db) == ([], [], {"identifier": 0, "title_author": 0})

    def test_equal_chinese_titles_group_and_another_stays_out(self, db):
        a, b = _book(db, "三体"), _book(db, "三体")
        _book(db, "流浪地球")
        assert _ids(duplicates.groups(db)[1]) == [(a, b)]

    def test_titles_without_a_letter_or_digit_never_group(self, db):
        _book(db, "???")
        _book(db, "???")
        assert duplicates.groups(db)[1] == []

    def test_single_article_token_and_diacritics(self, db):
        a, b = _book(db, "The"), _book(db, "the")
        c, d = _book(db, "Café"), _book(db, "Cafe")
        assert sorted(_ids(duplicates.groups(db)[1])) == [(a, b), (c, d)]


class TestDismissals:
    def _three(self, db):
        return [_book(db, "Twin") for _ in range(3)]

    def test_fully_dismissed_hidden_and_third_member_resurfaces(self, db):
        a, b = _book(db, "Twin"), _book(db, "Twin")
        assert duplicates.dismiss(db, [a, b]) is None
        assert duplicates.groups(db)[1] == []
        c = _book(db, "Twin")
        assert _ids(duplicates.groups(db)[1]) == [(a, b, c)]

    def test_dismiss_writes_every_pair_once(self, db):
        a, b, c = self._three(db)
        assert duplicates.dismiss(db, [c, a, b]) is None
        pairs = db.execute(
            "SELECT item_a_id, item_b_id FROM duplicate_dismissals ORDER BY 1, 2"
        ).fetchall()
        assert [tuple(p) for p in pairs] == [(a, b), (a, c), (b, c)]
        assert duplicates.dismiss(db, [a, b, c]) is None
        assert db.execute("SELECT COUNT(*) FROM duplicate_dismissals").fetchone()[0] == 3

    def test_restore_unhides(self, db):
        a, b = _book(db, "Twin"), _book(db, "Twin")
        duplicates.dismiss(db, [a, b])
        duplicates.restore(db, b, a)
        assert _ids(duplicates.groups(db)[1]) == [(a, b)]
        assert duplicates.dismissed_pairs(db) == []

    def test_trash_restore_and_purge(self, db):
        a, b, c = self._three(db)
        duplicates.dismiss(db, [a, b])
        assert item_write.trash_item(db, c)
        # c gone, and {a, b} fully dismissed: hidden.
        assert duplicates.groups(db)[1] == []
        assert item_write.trash_item(db, b)
        assert duplicates.dismissed_pairs(db) == []
        assert db.execute("SELECT COUNT(*) FROM duplicate_dismissals").fetchone()[0] == 1
        assert item_write.restore_item(db, b)
        assert duplicates.groups(db)[1] == []
        assert [(p["a_id"], p["b_id"]) for p in duplicates.dismissed_pairs(db)] == [(a, b)]
        assert item_write.trash_item(db, b)
        assert trash.purge_item(db, b)
        assert db.execute("SELECT COUNT(*) FROM duplicate_dismissals").fetchone()[0] == 0

    def test_dismiss_refuses_a_trashed_or_unknown_id(self, db):
        a, b = _book(db, "Twin"), _book(db, "Twin")
        item_write.trash_item(db, b)
        msg = "One of these records no longer exists — reload the page"
        assert duplicates.dismiss(db, [a, b]) == msg
        assert duplicates.dismiss(db, [a, 999999]) == msg
        assert db.execute("SELECT COUNT(*) FROM duplicate_dismissals").fetchone()[0] == 0

    @pytest.mark.parametrize("raw, exact, answer", [
        ([1], None, "Pick at least two records"),
        ([1, 1], None, "Pick at least two records"),
        (list(range(1, duplicates.MAX_IDS + 2)), None, "Too many records in one group"),
        ([1, "2"], None, "Invalid request"),
        ([1, True], None, "Invalid request"),
        ([1, 0], None, "Invalid request"),
        ([1, 2.0], None, "Invalid request"),
        ("1,2", None, "Invalid request"),
        (None, None, "Invalid request"),
        ([1, 2, 3], 2, "Invalid request"),
        ([3, 1, 2], None, [1, 2, 3]),
        ([2, 1], 2, [1, 2]),
        (list(range(1, duplicates.MAX_IDS + 1)), None, list(range(1, duplicates.MAX_IDS + 1))),
        (list(range(1, 201)), None, list(range(1, 201))),  # issue #163: the cap is 200, argued from the per-render _dismissed() read
    ])
    def test_parse_ids(self, raw, exact, answer):
        assert duplicates.parse_ids(raw, exact=exact) == answer


class TestCards:
    def test_member_facts(self, db):
        shelf, attic = _insert_location(db, "Shelf"), _insert_location(db, "Attic")
        a = _book(db, "Twin", publisher="Ace", description="d" * 10)
        b = _book(db, "Twin")
        item_copies.insert_copy(db, {"item_id": a, "copy_number": 1, "location_id": shelf})
        item_copies.insert_copy(db, {"item_id": a, "copy_number": 2, "location_id": attic})
        gone = item_copies.insert_copy(db, {"item_id": a, "copy_number": 3, "location_id": attic})
        item_copies.trash_copy(db, gone)
        _tag(db, a, "signed")
        _tag(db, a, "gift")
        borrower = _insert_borrower(db)
        db.execute("INSERT INTO checkouts (item_id, borrower_id) VALUES (?, ?)", (b, borrower))

        (group,) = duplicates.groups(db)[1]
        first, second = group.members
        assert (first.copy_count, first.rooms, first.tag_count, first.on_loan) == (
            2, ("Attic", "Shelf"), 2, False)
        assert (second.copy_count, second.rooms, second.tag_count, second.on_loan) == (
            0, (), 0, True)
        assert first.filled == ("description", "publisher")
        assert dict(first.values)["publisher"] == "Ace"
        assert second.filled == ()


class TestAsksOwnEach:
    """When the page shows "I own both of these"."""

    @staticmethod
    def _asked(db):
        (group,) = duplicates.groups(db)[1]
        return group.asks_own_each

    def test_only_while_an_owned_record_has_no_copy_and_no_location(self, db):
        shelf = _insert_location(db, "Shelf")
        a, b = _book(db, "Twin"), _book(db, "Twin")
        assert self._asked(db)
        item_copies.add_copy(db, a)
        assert self._asked(db)
        item_copies.add_copy(db, b)
        assert not self._asked(db)
        item_copies.trash_copy(db, item_copies.copies_for_item(db, b)[0]["id"])
        assert self._asked(db)
        # The merge gives an owned record with only a location a copy there.
        db.execute("UPDATE items SET location_id = ? WHERE id = ?", (shelf, b))
        assert not self._asked(db)

    def test_not_for_one_owned_record_and_a_wish(self, db):
        _book(db, "Twin")
        _book(db, "Twin", owned=0)
        assert not self._asked(db)
        _book(db, "Twin")
        assert self._asked(db)

    def test_not_for_files(self, db):
        for _ in range(2):
            _book(db, "Twin", media_type="ebook")
        assert not self._asked(db)


class TestDigitizationMember:
    def _film(self, db, **kw):
        return _insert_item(db, title="Twin", isbn=None, media_type="dvd", **kw)

    def test_the_pair_is_one_value_in_words(self, db):
        both = self._film(db, digitization="verified", digitization_note="disc 2 missing")
        note_only = self._film(db, digitization_note="later")
        state_only = self._film(db, digitization="skipped", owned=0)
        none = self._film(db)

        (group,) = duplicates.groups(db)[1]
        got = {m.id: [v for k, v in m.values if k == "digitization"] for m in group.members}

        assert got == {both: ["Digitized and checked — disc 2 missing"],
                       note_only: ["Not digitized — later"],
                       state_only: ["Skipped"],
                       none: []}

    def test_a_book_with_a_dormant_value_shows_nothing(self, db):
        a = _book(db, "Twin")
        _book(db, "Twin")
        db.execute("UPDATE items SET digitization = 'done' WHERE id = ?", (a,))

        (group,) = duplicates.groups(db)[1]

        assert all("digitization" not in m.filled for m in group.members)


class TestAsinMembers:
    def test_members_with_an_asin_render_without_error(self, db):
        a = _book(db, "Twin", media_type="audiobook", asin="B0D1234567")
        b = _book(db, "Twin", media_type="audiobook")

        (group,) = duplicates.groups(db)[1]

        assert sorted(group.member_ids) == sorted([a, b])
        by_id = {m.id: m for m in group.members}
        assert by_id[a].filled == ("asin",)
        assert dict(by_id[a].values)["asin"] == "B0D1234567"
        assert by_id[b].filled == ()


class TestShownValues:
    def test_zero_is_shown_and_empty_text_is_not(self, db):
        a = _book(db, "Twin", manual_value=0, publisher="", notes="")
        _book(db, "Twin")

        (group,) = duplicates.groups(db)[1]

        assert {m.id: m for m in group.members}[a].values == (("manual_value", 0),)

    def test_groups_are_one_value_each(self, db):
        a = _book(db, "Twin", language="de", series_name="Saga", series_position=0,
                  abs_id="li_1", abs_library_id="lib", hardcover_book_id=7,
                  hardcover_edition_id=9)
        _book(db, "Twin", series_position=3)

        (group,) = duplicates.groups(db)[1]
        first, second = group.members

        assert first.id == a
        assert first.values == (("language", "German"), ("series", "Saga #0"),
                                ("audiobookshelf", "li_1"), ("hardcover", "7 / 9"))
        assert second.values == ()


ISBN13, ISBN10 = "9780441013593", "0441013597"
MISSING, STORED = "missing", "stored"  # a cover path with no file, and with one

# Three records each. The merge of each choice of kept record is compared with
# what the page said it would copy.
PLANNED_GROUPS = {
    "mixed gaps": ("dvd", [
        dict(upc="12345", manual_value=0, digitization_note="later", cover=MISSING),
        dict(manual_value=5, digitization="done", publisher="Ace", disc_format="bluray",
             notes="Signed.", series_name="Saga", hardcover_edition_id=9, cover=STORED),
        dict(publisher="Baen", notes="Boxed.", series_name="saga", series_position=0,
             abs_id="li_1", abs_library_id="lib", duration_mins=90, language="de",
             visibility="private", cover=STORED),
    ]),
    "a cover with no file": ("book", [
        dict(notes="Same."),
        dict(notes="Same.", series_name="Saga", series_position=1, cover=MISSING),
        dict(notes="Same.\n\nOther.", series_name="Else", series_position=2, cover=STORED),
    ]),
    "an ISBN a later record holds": ("book", [
        dict(upc=ISBN13), dict(isbn=ISBN10, publisher="Ace"), dict(isbn=ISBN13)]),
    "an ISBN a later record holds in its short form": ("book", [
        dict(upc=ISBN13), dict(isbn=ISBN13), dict(isbn=ISBN10)]),
    "a dormant value": ("book", [
        dict(), dict(disc_format="dvd", digitization="done"), dict(subtitle="A Tale")]),
    "player limits that do not all fit": ("board_game", [
        dict(min_players=5), dict(max_players=4), dict(max_players=6, publisher="Ace")]),
}


class TestMergePlan:
    def _seed(self, db, name):
        media_type, records = PLANNED_GROUPS[name]
        ids = []
        for record in records:
            fields = {"isbn": None, **record}
            cover = fields.pop("cover", None)
            item_id = _insert_item(db, title="Twin", media_type=media_type, **fields)
            if cover:
                db.execute("UPDATE items SET cover_path = ? WHERE id = ?",
                           (f"covers/{item_id}.jpg", item_id))
            if cover == STORED:
                (covers.COVERS_DIR / f"{item_id}.jpg").write_bytes(
                    b"\xff\xd8\xff\xe0" + bytes([item_id]) * 3000)
            ids.append(item_id)
        db.commit()
        return ids

    def _plans(self, db):
        ident, title, _ = duplicates.groups(db)
        (group,) = ident + title
        return {m.id: m.merge_plan for m in group.members}

    @pytest.mark.parametrize("keeper", [0, 1, 2])
    @pytest.mark.parametrize("name", PLANNED_GROUPS)
    def test_the_plan_is_what_the_merge_does(self, db, name, keeper):
        ids = self._seed(db, name)
        keep = ids[keeper]
        plan = self._plans(db)[keep]

        def shown():
            row = db.execute("SELECT * FROM items_live WHERE id = ?", (keep,)).fetchone()
            return dict(duplicates._shown_values(row))

        done = {}
        merged_covers = []
        others = [i for i in ids if i != keep]
        for other in others:
            before = shown()
            merged_covers.append(item_merge.merge_into(db, keep, other))
            for field, value in shown().items():
                if before.get(field) != value:
                    mode = "add" if field == "notes" and "notes" in before else "copy"
                    done.setdefault(other, {}).setdefault(mode, set()).add(field)
        item_merge.copy_cover(db, keep, merged_covers)
        if "cover" in shown() and "cover" not in before:
            stored = (covers.COVERS_DIR / f"{keep}.jpg").read_bytes()
            done.setdefault(stored[-1], {}).setdefault("copy", set()).add("cover")

        assert {i: {mode: set(fields) for mode, fields in modes.items()}
                for i, modes in plan.items()} == done

    def test_the_plan_of_the_mixed_group(self, db):
        """The same plans written out, so the comparison above cannot pass on nothing."""
        a, b, c = self._seed(db, "mixed gaps")
        assert self._plans(db) == {
            a: {b: {"copy": ["disc_format", "hardcover", "notes", "publisher", "series"]},
                c: {"copy": ["audiobookshelf", "duration_mins", "language", "series"],
                    "add": ["notes"]}},
            b: {a: {"copy": ["upc"]},
                c: {"copy": ["audiobookshelf", "duration_mins", "language", "series"],
                    "add": ["notes"]}},
            c: {a: {"copy": ["digitization", "manual_value", "upc"]},
                b: {"copy": ["disc_format", "hardcover"], "add": ["notes"]}},
        }

    def test_the_first_cover_with_a_file_is_marked(self, db):
        a, b, c = self._seed(db, "a cover with no file")
        plans = self._plans(db)
        assert "cover" in plans[a][c]["copy"]
        assert "cover" not in plans[a][b]["copy"]
        assert all("cover" not in modes.get("copy", []) for modes in plans[b].values())

    def test_the_isbn_is_marked_on_the_record_it_comes_from(self, db):
        a, b, c = self._seed(db, "an ISBN a later record holds")
        assert self._plans(db)[a] == {b: {"copy": ["publisher"]}, c: {"copy": ["isbn"]}}

    def test_a_limit_that_would_invert_the_pair_is_not_in_the_plan(self, db):
        a, b, c = self._seed(db, "player limits that do not all fit")
        plans = self._plans(db)
        assert plans[a] == {c: {"copy": ["max_players", "publisher"]}}
        assert plans[b] == {c: {"copy": ["publisher"]}}

    @pytest.mark.parametrize("over", [0, 1])
    def test_a_very_large_group_has_no_plan(self, db, over):
        for n in range(duplicates.MAX_PLANNED + over):
            _book(db, "Twin", publisher="Ace" if n else None)
        (group,) = duplicates.groups(db)[1]
        assert bool(group.members[0].merge_plan) is (not over)


class TestOrderingAndCap:
    def test_order_by_title_then_id_and_cap(self, db):
        for t in ("Zeta", "alpha", "Mid"):
            _book(db, t)
            _book(db, t)
        _, title, hidden = duplicates.groups(db)
        assert [g.members[0].title for g in title] == ["alpha", "Mid", "Zeta"]
        _, capped, hidden = duplicates.groups(db, cap=2)
        assert [g.members[0].title for g in capped] == ["alpha", "Mid"]
        assert hidden == {"identifier": 0, "title_author": 1}

    def test_dismissed_pairs_newest_first(self, db):
        a, b, c, d = (_book(db, t) for t in ("One", "One", "Two", "Two"))
        duplicates.dismiss(db, [a, b])
        duplicates.dismiss(db, [c, d])
        db.execute("UPDATE duplicate_dismissals SET created_at = '2020-01-01' "
                   "WHERE item_a_id = ?", (a,))
        pairs = duplicates.dismissed_pairs(db)
        assert [(p["a_id"], p["b_id"]) for p in pairs] == [(c, d), (a, b)]
        assert pairs[0]["a_title"] == "Two"


def test_statement_count_does_not_grow_with_groups(db):
    def count(n_groups):
        db.execute("DELETE FROM items")
        for i in range(n_groups):
            a = _book(db, f"Twin {i}")
            _book(db, f"Twin {i}")
            item_copies.insert_copy(db, {"item_id": a, "copy_number": 1})
        statements = []
        db.set_trace_callback(statements.append)
        try:
            ident, title, _ = duplicates.groups(db)
        finally:
            db.set_trace_callback(None)
        assert len(title) == n_groups
        return len(statements)

    assert count(2) == count(20)


def test_the_dismissals_are_read_before_the_items(db):
    """Else every item is paired with every item, which took 4 s for 4,000 of them."""
    a, b = _book(db, "Twin"), _book(db, "Twin")
    duplicates.dismiss(db, [a, b])
    statements = []
    db.set_trace_callback(statements.append)
    try:
        assert duplicates._dismissed(db) == {(a, b)}
    finally:
        db.set_trace_callback(None)
    plan = [r["detail"] for r in db.execute("EXPLAIN QUERY PLAN " + statements[0])
            if "_scope" not in r["detail"] and "SUBQUERY" not in r["detail"]]
    assert plan[0].startswith("SCAN d"), plan
