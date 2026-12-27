"""Hardcover write paths pre-clean a provider ISBN rather than refuse it (#54
"pre-clean provider ISBNs on sync and archive import" — T6), and now route
their updates through the item_write funnel instead of a bare `UPDATE items`.

Covers: `/api/hardcover/add-to-shelf` (app/routers/hardcover.py), the
Hardcover-import metadata insert (`_import_single_book_metadata`), and
`sync_reading_statuses` (app/services/hardcover.py). No test exercised any
of these three before this file.
"""
import asyncio

import pytest

from app import config
from app.routers import hardcover as hc_router
from app.services import covers, lists
from app.services import hardcover as hc_svc
from app.services.item_write import InvalidIsbn, READING_STATUSES, trash_item
from tests.conftest import _assert_ownership_partition, _insert_item, hardcover_bound, personal_state
from tests.test_intake import _install_blind_once, _install_lock_probe

ASIN = "B00EXAMPLE"


class TestAddToShelfIsbnPreclean:
    def test_drops_an_asin_shaped_isbn(self, editor_client, db):
        """A Hardcover ISBN is a provider value: dropped on a bad check
        digit, not refused — unlike a user-typed ISBN elsewhere in the app."""
        resp = editor_client.post(
            "/api/hardcover/add-to-shelf",
            json={"title": "ASIN Book", "isbn": ASIN},
        )

        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        row = db.execute(
            "SELECT isbn, isbn10 FROM items WHERE id = ?", (body["item_id"],)
        ).fetchone()
        assert row["isbn"] is None
        assert row["isbn10"] is None

    def test_valid_isbn_is_still_stored_with_its_derived_isbn10(self, editor_client, db):
        resp = editor_client.post(
            "/api/hardcover/add-to-shelf",
            json={"title": "Real Book", "isbn": "9780441013593"},
        )

        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        row = db.execute(
            "SELECT isbn, isbn10 FROM items WHERE id = ?", (body["item_id"],)
        ).fetchone()
        assert row["isbn"] == "9780441013593"
        assert row["isbn10"] == "0441013597"

    def test_forced_value_error_surfaces_as_json_not_a_500(self, editor_client, db, monkeypatch):
        """G47: the `except ItemValueError` arm has no real path to it today
        (the ISBN is pre-cleaned before insert_item() ever sees it, and
        every other field this endpoint writes is fixed or provider-free of
        the funnel's other invariants) — force it to prove the arm itself
        is live, the way the task's mutation check does by removing the
        pre-clean instead."""
        def _boom(db, **kwargs):
            raise InvalidIsbn("forced for the test", value=None)

        monkeypatch.setattr(hc_router, "insert_item", _boom)

        resp = editor_client.post(
            "/api/hardcover/add-to-shelf",
            json={"title": "Forced Failure"},
        )

        assert resp.status_code == 200
        assert resp.json() == {"ok": False, "message": "forced for the test"}
        assert db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"] == 0


class TestAddToShelfDuplicateGuards:
    """T4/issue #83: the two duplicate guards now read under the write lock
    instead of a separate pre-check block. Confirm the observable outcome
    is unchanged for each arm, and that the two arms together still catch
    the duplicate rather than one arm's None overwriting the other's hit."""

    def test_hardcover_book_id_arm_reports_duplicate_without_inserting(self, editor_client, db):
        existing_id = _insert_item(
            db, title="Existing Book", isbn=None, hardcover_book_id=555,
        )
        db.execute("COMMIT")

        resp = editor_client.post(
            "/api/hardcover/add-to-shelf",
            json={"title": "Existing Book", "hardcover_book_id": 555},
        )

        assert resp.status_code == 200
        assert resp.json() == {
            "ok": False, "message": "Already in your library", "item_id": existing_id,
        }
        assert db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"] == 1

    def test_isbn_arm_reports_duplicate_without_inserting(self, editor_client, db):
        existing_id = _insert_item(
            db, title="Existing Book", isbn="9780441013593", hardcover_book_id=None,
        )
        db.execute("COMMIT")

        resp = editor_client.post(
            "/api/hardcover/add-to-shelf",
            json={"title": "Existing Book", "isbn": "9780441013593"},
        )

        assert resp.status_code == 200
        assert resp.json() == {
            "ok": False, "message": "Already in your library", "item_id": existing_id,
        }
        assert db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"] == 1

    def test_hardcover_book_id_hit_is_not_overwritten_by_a_non_matching_isbn(
        self, editor_client, db,
    ):
        """G31 pin: a request can carry a matching hardcover_book_id *and*
        an isbn that matches nothing in the library. The hardcover_book_id
        arm's hit must survive — a bare second `if isbn:` would overwrite
        `existing` with the isbn arm's None and let the insert through.
        Neither of the two tests above covers this: each seeds and sends
        only one field."""
        existing_id = _insert_item(
            db, title="Existing Book", isbn="9780000000026", hardcover_book_id=555,
        )
        db.execute("COMMIT")

        resp = editor_client.post(
            "/api/hardcover/add-to-shelf",
            json={
                "title": "Existing Book", "hardcover_book_id": 555,
                "isbn": "9780441013593",
            },
        )

        assert resp.status_code == 200
        assert resp.json() == {
            "ok": False, "message": "Already in your library", "item_id": existing_id,
        }
        assert db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"] == 1

    def test_a_missing_hardcover_book_id_still_falls_through_to_the_isbn_arm(
        self, editor_client, db,
    ):
        """The two arms fall through, and must keep doing so. A book added by
        barcode scan carries an isbn and no hardcover_book_id; adding it again
        from Hardcover search sends both fields, so the id arm misses and the
        isbn arm is what recognises it. Writing the second arm as `elif`
        instead of `if not existing` skips it here, and the request reaches
        the insert where UNIQUE(isbn, media_type) raises an uncaught
        IntegrityError — a 500 where this body belongs. `main` returns the
        duplicate body for this request; so must the locked version."""
        existing_id = _insert_item(
            db, title="Scanned Book", isbn="9780441013593", hardcover_book_id=None,
        )
        db.execute("COMMIT")

        resp = editor_client.post(
            "/api/hardcover/add-to-shelf",
            json={"title": "Scanned Book", "hardcover_book_id": 777,
                  "isbn": "9780441013593"},
        )

        assert resp.status_code == 200
        assert resp.json() == {
            "ok": False, "message": "Already in your library", "item_id": existing_id,
        }
        assert db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"] == 1

    def test_guards_read_under_the_write_lock(self, editor_client, db, monkeypatch):
        """G18: a rival writer must not be able to take the write lock while
        the hardcover_book_id guard is being read — see `_install_lock_probe`
        in tests/test_intake.py for the mechanics."""
        probe_results = []

        def predicate(sql):
            return "hardcover_book_id = ?" in sql

        _install_lock_probe(monkeypatch, hc_router, predicate, probe_results)

        resp = editor_client.post(
            "/api/hardcover/add-to-shelf",
            json={"title": "Lockable Book", "hardcover_book_id": 999},
        )

        assert resp.status_code == 200
        assert probe_results, "the guard query never ran — the probe did not fire"
        assert probe_results[-1].startswith("locked"), (
            f"a rival writer could take the write lock while add_hardcover_to_shelf's "
            f"duplicate guard was being read (got {probe_results[-1]!r}) — the route "
            "is missing its BEGIN IMMEDIATE, or takes it after the guard SELECT (G18)"
        )


class TestAddToShelfNeitherRow:
    """Issue #125 T11: a "neither" row (owned=0, not on the wishlist) that
    already carries the hardcover_book_id or isbn is joined to the wishlist
    rather than duplicated; an owned or wishlisted row is unchanged."""

    def test_neither_row_matched_by_hardcover_book_id_is_wishlisted(self, editor_client, db):
        existing_id = _insert_item(
            db, title="Tracked Book", isbn=None, hardcover_book_id=555, owned=0,
        )
        db.commit()

        resp = editor_client.post(
            "/api/hardcover/add-to-shelf",
            json={"title": "Tracked Book", "hardcover_book_id": 555},
        )

        assert resp.status_code == 200
        assert resp.json() == {
            "ok": True, "message": "Added to wishlist", "item_id": existing_id,
        }
        assert db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"] == 1
        row = db.execute("SELECT owned FROM items WHERE id = ?", (existing_id,)).fetchone()
        assert row["owned"] == 0
        from app.services import lists
        assert lists.is_member(db, lists.WISHLIST, existing_id)
        _assert_ownership_partition(db)

    def test_neither_row_matched_by_isbn_is_wishlisted(self, editor_client, db):
        existing_id = _insert_item(
            db, title="Tracked Book", isbn="9780441013593", hardcover_book_id=None, owned=0,
        )
        db.commit()

        resp = editor_client.post(
            "/api/hardcover/add-to-shelf",
            json={"title": "Tracked Book", "isbn": "9780441013593"},
        )

        assert resp.status_code == 200
        assert resp.json() == {
            "ok": True, "message": "Added to wishlist", "item_id": existing_id,
        }
        assert db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"] == 1
        from app.services import lists
        assert lists.is_member(db, lists.WISHLIST, existing_id)
        _assert_ownership_partition(db)

    def test_owned_row_is_unchanged(self, editor_client, db):
        existing_id = _insert_item(
            db, title="Owned Book", isbn=None, hardcover_book_id=555, owned=1,
        )
        db.commit()

        resp = editor_client.post(
            "/api/hardcover/add-to-shelf",
            json={"title": "Owned Book", "hardcover_book_id": 555},
        )

        assert resp.status_code == 200
        assert resp.json() == {
            "ok": False, "message": "Already in your library", "item_id": existing_id,
        }
        assert db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"] == 1
        from app.services import lists
        assert not lists.is_member(db, lists.WISHLIST, existing_id)
        _assert_ownership_partition(db)

    def test_wishlisted_row_is_unchanged(self, editor_client, db):
        existing_id = _insert_item(
            db, title="Wishlisted Book", isbn=None, hardcover_book_id=555, owned=0,
            wishlisted=True,
        )
        db.commit()

        resp = editor_client.post(
            "/api/hardcover/add-to-shelf",
            json={"title": "Wishlisted Book", "hardcover_book_id": 555},
        )

        assert resp.status_code == 200
        assert resp.json() == {
            "ok": False, "message": "Already in your library", "item_id": existing_id,
        }
        assert db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"] == 1
        from app.services import lists
        assert lists.is_member(db, lists.WISHLIST, existing_id)
        _assert_ownership_partition(db)


ISBN13 = "9780441013593"
ISBN10 = "0441013597"
HYPHENATED = "978-0-441-01359-3"
ANY_FORM = [ISBN13, ISBN10, HYPHENATED]


def _add(client, isbn, **extra):
    return client.post("/api/hardcover/add-to-shelf",
                       json={"title": "Held", "isbn": isbn, **extra})


def _import(**book):
    return hc_router._import_single_book_metadata(
        {"title": "Held", **book}, overwrite=False, title_index={},
        **hardcover_bound(),
    )


def _row(db, item_id):
    return dict(db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())


def _count(db):
    return db.execute("SELECT COUNT(*) AS c FROM items").fetchone()["c"]


class TestHeldBookInAnyIsbnForm:
    """A book is recognised whichever ISBN form Hardcover sends, and whichever
    form an older row stored."""

    @pytest.mark.parametrize("isbn", ANY_FORM)
    def test_discover_add_recognises_a_held_book_in_any_isbn_form(
        self, editor_client, db, isbn,
    ):
        held = _insert_item(db, title="Held", isbn=ISBN13, media_type="book")
        db.commit()

        resp = _add(editor_client, isbn, hardcover_book_id=7)

        assert resp.status_code == 200
        assert resp.json() == {
            "ok": False, "message": "Already in your library", "item_id": held,
        }
        assert _count(db) == 1

    @pytest.mark.parametrize("isbn", ANY_FORM)
    def test_import_recognises_a_held_book_in_any_isbn_form(self, db, isbn):
        _insert_item(db, title="Held", isbn=ISBN13)
        db.commit()

        result, _ = _import(isbn=isbn)

        assert result != "added"
        assert _count(db) == 1

    @pytest.mark.parametrize("isbn", ANY_FORM)
    def test_add_finds_an_older_isbn10_row(self, editor_client, db, isbn):
        held = _insert_item(db, title="Held", isbn=ISBN10, isbn10=None)
        db.commit()

        resp = _add(editor_client, isbn)

        assert resp.json()["item_id"] == held
        assert resp.json()["ok"] is False
        assert _count(db) == 1

    @pytest.mark.parametrize("field", ["isbn", "isbn10"])
    @pytest.mark.parametrize("isbn", [ISBN13, ISBN10])
    def test_import_finds_an_older_isbn10_row(self, db, field, isbn):
        _insert_item(db, title="Held", isbn=ISBN10, isbn10=None)
        db.commit()

        result, _ = _import(**{"isbn": None, field: isbn})

        assert result != "added"
        assert _count(db) == 1

    def test_the_isbn13_holder_wins_over_an_older_isbn10_row(self, editor_client, db):
        _insert_item(db, title="Older", isbn=ISBN10)
        held = _insert_item(db, title="Held", isbn=ISBN13)
        db.commit()

        assert _add(editor_client, ISBN10).json()["item_id"] == held

    def test_an_unclean_value_is_still_matched_as_sent(self, editor_client, db):
        held = _insert_item(db, title="Held", isbn=ASIN)
        db.commit()

        assert _add(editor_client, ASIN).json()["item_id"] == held
        assert _count(db) == 1

    def test_a_wished_holder_is_not_changed(self, editor_client, db):
        held = _insert_item(db, title="Held", isbn=ISBN13, owned=0, wishlisted=True)
        db.commit()
        before = dict(db.execute("SELECT * FROM items WHERE id = ?", (held,)).fetchone())

        resp = _add(editor_client, ISBN10)

        assert resp.json()["message"] == "Already in your library"
        assert dict(db.execute(
            "SELECT * FROM items WHERE id = ?", (held,)).fetchone()) == before
        assert lists.is_member(db, lists.WISHLIST, held)
        _assert_ownership_partition(db)

    def test_import_of_only_an_isbn10_stores_both_forms(self, db):
        result, cover_job = _import(isbn=None, isbn10=ISBN10)

        assert result == "added"
        row = db.execute("SELECT isbn, isbn10 FROM items").fetchone()
        assert (row["isbn"], row["isbn10"]) == (ISBN13, ISBN10)
        assert cover_job["isbn"] == ISBN13

    def test_cover_download_receives_the_cleaned_isbn(self, editor_client, db, monkeypatch):
        sent = []

        async def fake_download(item_id, isbn, *args, **kwargs):
            sent.append(isbn)
            return None

        monkeypatch.setattr(covers, "download_cover", fake_download)

        resp = _add(editor_client, HYPHENATED, cover_url="https://example.com/c.jpg")

        assert resp.json()["ok"] is True
        assert sent == [ISBN13]

    def test_a_missed_hardcover_id_still_reaches_the_isbn_guard(
        self, editor_client, db,
    ):
        """The lost-race catch would hide a skipped guard behind the same
        "already held" answer; only the guard joins the row to the wishlist."""
        held = _insert_item(db, title="Held", isbn=ISBN13, owned=0)
        db.commit()
        assert not lists.is_member(db, lists.WISHLIST, held)

        resp = _add(editor_client, ISBN13, hardcover_book_id=777)

        assert resp.json() == {
            "ok": True, "message": "Added to wishlist", "item_id": held,
        }
        assert lists.is_member(db, lists.WISHLIST, held)

    def test_a_lost_race_for_the_isbn_answers_already_held(
        self, editor_client, db, monkeypatch,
    ):
        held = _insert_item(db, title="Held", isbn=ISBN13)
        db.commit()
        _install_blind_once(monkeypatch, hc_router, lambda sql: "isbn IN" in sql)

        resp = _add(editor_client, ISBN13)

        assert resp.status_code == 200
        assert resp.json() == {
            "ok": False, "message": "Already in your library", "item_id": held,
        }
        assert _count(db) == 1

    def test_a_lost_race_names_the_book_and_not_an_older_audiobook(
        self, editor_client, db, monkeypatch,
    ):
        _insert_item(db, title="Heard", isbn=ISBN13, media_type="audiobook")
        held = _insert_item(db, title="Held", isbn=ISBN13)
        db.commit()
        _install_blind_once(monkeypatch, hc_router, lambda sql: "isbn IN" in sql)

        assert _add(editor_client, ISBN13).json() == {
            "ok": False, "message": "Already in your library", "item_id": held,
        }

    @pytest.mark.parametrize("media", config.MEDIA_TYPES)
    def test_only_the_book_family_answers_for_a_book(self, editor_client, db, media):
        held = _insert_item(db, title="Mine", isbn=ISBN13, media_type=media)
        db.commit()
        before = _row(db, held)

        reply = _add(editor_client, ISBN13).json()

        if media in {"book", "audiobook", "ebook", "comic", "manga"}:
            assert reply == {"ok": False, "message": "Already in your library", "item_id": held}
            assert _count(db) == 1
        else:
            assert reply["ok"] is True and reply["item_id"] != held
            assert _count(db) == 2
        assert _row(db, held) == before

    @pytest.mark.parametrize("ebook_first", [True, False])
    def test_a_book_answers_before_an_ebook(self, editor_client, db, ebook_first):
        ids = {media: _insert_item(db, title="Held", isbn=isbn, media_type=media)
               for media, isbn in sorted([("ebook", ISBN13), ("book", ISBN10)], reverse=ebook_first)}
        db.commit()
        assert _add(editor_client, ISBN13).json()["item_id"] == ids["book"]

    def test_a_film_that_is_linked_still_answers(self, editor_client, db):
        held = _insert_item(db, title="Film", isbn=None, media_type="dvd", hardcover_book_id=7)
        db.commit()
        assert _add(editor_client, ISBN13, hardcover_book_id=7).json()["item_id"] == held
        assert _count(db) == 1

    def test_a_film_does_not_stand_in_for_a_book_in_trash(self, editor_client, db):
        film = _insert_item(db, title="Film", isbn=ISBN13, media_type="dvd")
        book = _insert_item(db, title="Held", isbn=ISBN13)
        trash_item(db, book)
        db.commit()
        before = _row(db, film)

        reply = _add(editor_client, ISBN13).json()

        assert (reply["ok"], reply["item_id"], reply["restored"]) == (True, book, True)
        assert db.execute("SELECT deleted_at FROM items WHERE id = ?", (book,)).fetchone()[0] is None
        assert _row(db, film) == before


class TestImportMetadataIsbnPreclean:
    def test_new_book_drops_an_asin_shaped_isbn(self, db):
        result, cover_job = hc_router._import_single_book_metadata(
            {"title": "ASIN Import", "isbn": ASIN}, overwrite=False, title_index={},
            **hardcover_bound(),
        )

        assert result == "added"
        row = db.execute(
            "SELECT isbn, isbn10 FROM items WHERE title = ?", ("ASIN Import",)
        ).fetchone()
        assert row["isbn"] is None
        assert row["isbn10"] is None


class TestApplyUpdatesThroughFunnel:
    def test_apply_updates_goes_through_update_item_fields(self, db):
        item_id = _insert_item(db, title="Old", isbn=None, publisher=None)
        db.execute("COMMIT")

        hc_router._apply_updates(db, item_id, {"publisher": "Ace"})

        row = db.execute(
            "SELECT publisher, updated_at FROM items WHERE id = ?", (item_id,)
        ).fetchone()
        assert row["publisher"] == "Ace"
        assert row["updated_at"]

    def test_empty_updates_is_a_no_op(self, db):
        item_id = _insert_item(db, title="Old", isbn=None, publisher="Ace")
        db.execute("COMMIT")
        db.execute("UPDATE items SET updated_at = '2000-01-01 00:00:00' WHERE id = ?", (item_id,))
        db.execute("COMMIT")

        hc_router._apply_updates(db, item_id, {})

        row = db.execute(
            "SELECT publisher, updated_at FROM items WHERE id = ?", (item_id,)
        ).fetchone()
        assert row["publisher"] == "Ace"
        assert row["updated_at"] == "2000-01-01 00:00:00"


class TestSyncReadingStatuses:
    def test_hc_to_status_values_are_all_valid_reading_statuses(self):
        """Structural pin: sync_reading_statuses feeds HC_TO_STATUS's values
        straight into update_item_fields()'s reading_status column, so every
        one of them must already be in the funnel's domain — a drift here
        would turn a routine Hardcover pull into a 500."""
        assert set(hc_svc.HC_TO_STATUS.values()) <= set(READING_STATUSES)

    def test_updates_reading_status_through_the_funnel(self, reader, db, monkeypatch):
        item_id = _insert_item(
            db, title="Linked Book", isbn=None,
            hardcover_book_id=42, reading_status="want_to_read",
        )
        db.execute("COMMIT")

        async def fake_get_user_id(token):
            return 1

        async def fake_get_user_books(token, user_id, status_ids=None, client=None):
            return [{"hardcover_book_id": 42, "reading_status": "reading"}]

        monkeypatch.setattr(hc_svc, "get_user_id", fake_get_user_id)
        monkeypatch.setattr(hc_svc, "get_user_books", fake_get_user_books)

        result = asyncio.run(hc_svc.sync_reading_statuses("token"))

        assert result == {"updated": 1, "unchanged": 0, "total": 1}
        updated_at = db.execute(
            "SELECT updated_at FROM items WHERE id = ?", (item_id,)
        ).fetchone()["updated_at"]
        assert personal_state(db, item_id)["reading_status"] == "reading"
        assert updated_at


class TestTheAnswerSaysWhetherTheBookIsOwned:
    """A book back from Trash keeps its ownership, and the series card marks it by
    this. Two ways in restore one: by Hardcover id here, by ISBN in the funnel."""

    ISBN = "9780441013593"

    def _wishlisted(self, db, item_id):
        return lists.is_member(db, lists.WISHLIST, item_id)

    def test_a_new_book_is_not_owned(self, editor_client, db):
        body = _add(editor_client, self.ISBN, hardcover_book_id=77).json()
        assert (body["ok"], body["restored"], body["owned"]) == (True, False, False)
        assert self._wishlisted(db, body["item_id"])

    @pytest.mark.parametrize("owned", [1, 0])
    @pytest.mark.parametrize("found_by", ["hardcover id", "isbn"])
    def test_a_restored_book_says_what_it_is(self, editor_client, db, owned, found_by):
        by_id = found_by == "hardcover id"
        item_id = _insert_item(db, title="Back Again", isbn=None if by_id else self.ISBN, owned=owned,
                               hardcover_book_id=77 if by_id else None, deleted_at="2026-12-01T00:00:00")
        db.commit()
        body = _add(editor_client, None if by_id else self.ISBN, hardcover_book_id=77).json()
        assert (body["ok"], body["item_id"], body["restored"]) == (True, item_id, True)
        assert body["owned"] is bool(owned)
        assert self._wishlisted(db, item_id) is not bool(owned)
