"""Retail book receipts (#299): access must still hold when answering or filing."""

from types import SimpleNamespace

import pytest

from app import database, household
from app.services import openlibrary, provider_result, retail_review, upcitemdb
from tests.conftest import _add_member, _create_reader, _create_user, _insert_item, signed_in

REVIEW = "/api/books/retail/review"
CONFIRM = "/api/books/retail/confirm"
CODE = "2928377166533"
ISBN = "9780306406157"
TITLE = "Unpublished edition"


@pytest.fixture
def card(editor_client, db, monkeypatch):
    async def miss(code, client):
        assert code == CODE
        return provider_result.no_match("upcitemdb")

    monkeypatch.setattr(upcitemdb, "lookup", miss)
    response = editor_client.post("/api/scan", data={
        "isbn": CODE, "media_type": "book", "tags": "Gift", "reading_status": "reading"})
    assert response.status_code == 200 and "data-retail-open" in response.text
    assert response.context["retail_ticket"] in response.text
    assert not db.execute("SELECT 1 FROM items").fetchone()
    return response.context


def _check(client, db, ticket):
    # The original miss may have history. The review must not add even a draft.
    before = tuple(db.iterdump())
    response = client.post(REVIEW, data={"step": "check", "ticket": ticket, "isbn": ISBN, "title": TITLE})
    assert response.status_code == 200 and "data-retail-confirm" in response.text
    assert TITLE in response.text and tuple(db.iterdump()) == before
    assert 'name="ticket" value="' + response.context["confirmation"] + '"' in response.text
    return response.context["confirmation"]


def _refused(response):
    assert response.status_code == 200 and "Scan the book again." in response.text
    assert TITLE not in response.text and ISBN not in response.text
    assert 'name="ticket"' not in response.text and "data-retail-confirm" not in response.text


@pytest.mark.parametrize("change", ["reader", "account", "library", "session"])
def test_neither_receipt_follows_a_switch(card, editor_client, editor_user, db, change):
    ticket = card["retail_ticket"]
    confirmation = _check(editor_client, db, ticket)
    uid = editor_user["id"]
    if change == "reader":
        reader = _create_reader("Mia", guardians=(uid,))
        editor_client.cookies.set(household.READING_AS_COOKIE, str(reader))
    elif change == "account":
        signed_in(editor_client, _create_user("other", "password123", "Other", "editor"))
    elif change == "library":
        db.execute("INSERT INTO households (id, name) VALUES (2, 'Second')")
        _add_member(db, uid, household_id=2, role="member")
        db.commit()
        editor_client.cookies.set(household.LIBRARY_COOKIE, "2")
    else:
        db.execute("UPDATE users SET token_version = token_version + 1 WHERE id = ?", (uid,))
        db.commit()
        signed_in(editor_client, editor_user)

    before = tuple(db.iterdump())
    _refused(editor_client.post(REVIEW, data={"ticket": ticket, "step": "start"}))
    assert tuple(db.iterdump()) == before
    _refused(editor_client.post(CONFIRM, data={"ticket": confirmation, "confirm_book": "yes"}))
    assert tuple(db.iterdump()) == before


def _demote(db, uid):
    assert db.execute("UPDATE household_members SET role = 'viewer' WHERE household_id = 1 AND user_id = ?",
                      (uid,)).rowcount == 1


@pytest.mark.parametrize("change", ["expiry", "demotion", "session", "holder"])
def test_confirm_rechecks_under_the_write_lock(card, editor_client, editor_user, db, monkeypatch, change):
    ticket = card["retail_ticket"]
    if change == "expiry":
        # The JWT itself remains valid on the real clock. Only this review ages.
        deadline = 4_000_000_000
        clock = SimpleNamespace(time=lambda: deadline - 1)
        monkeypatch.setattr(retail_review, "time", clock)
        scan = retail_review.Scan(CODE, "add", None, "Gift", "reading")
        ticket = retail_review.sign(card["request"], scan, expires=deadline)
    confirmation = _check(editor_client, db, ticket)
    before, expected = tuple(db.iterdump()), []
    execute = database._Connection.execute

    def at_lock(conn, sql, *args):
        if sql != "BEGIN IMMEDIATE" or expected:
            return execute(conn, sql, *args)
        if change == "expiry":
            cursor = execute(conn, sql, *args)
            clock.time = lambda: deadline
            expected.append(before)
            return cursor
        # Commit a rival write immediately before SQLite grants the confirm lock.
        with database.get_db() as rival:
            assert tuple(rival.iterdump()) == before
            if change == "holder":
                _insert_item(rival, title="Other wish", isbn="0-306-40615-2", owned=0, wishlisted=True)
            elif change == "demotion":
                _demote(rival, editor_user["id"])
            else:
                rival.execute("UPDATE users SET token_version = token_version + 1 WHERE id = ?", (editor_user["id"],))
            expected.append(tuple(rival.iterdump()))
        return execute(conn, sql, *args)

    monkeypatch.setattr(database._Connection, "execute", at_lock)
    response = editor_client.post(CONFIRM, data={"ticket": confirmation, "confirm_book": "yes"})
    assert expected == [tuple(db.iterdump())]
    if change == "holder":
        assert response.status_code == 200 and 'data-scan-status="duplicate"' in response.text
        assert "Other wish" in response.text
    else:
        _refused(response)


@pytest.mark.parametrize("step", ["title", "isbn"])
@pytest.mark.parametrize("when", ["lookup", "render"])
def test_revocation_discards_the_lookup_panel(card, editor_client, editor_user, db, monkeypatch, step, when):
    before, expected = tuple(db.iterdump()), []
    templates = editor_client.app.state.templates
    render = templates.TemplateResponse

    def revoke():
        with database.get_db() as rival:
            assert tuple(rival.iterdump()) == before
            _demote(rival, editor_user["id"])
            expected.append(tuple(rival.iterdump()))

    async def lookup(value, client, **kwargs):
        assert value == (ISBN if step == "isbn" else "Moon")
        book = {"title": TITLE, "isbn": ISBN}
        if when == "lookup":
            revoke()
        return provider_result.found("openlibrary", book if step == "isbn" else [book])

    def draw(*args, **kwargs):
        panel = render(*args, **kwargs)
        if when == "lookup":
            assert TITLE.encode() not in panel.body
        if when == "render" and TITLE.encode() in panel.body:
            revoke()
        return panel

    monkeypatch.setattr(openlibrary, "lookup" if step == "isbn" else "search_books", lookup)
    monkeypatch.setattr(templates, "TemplateResponse", draw)
    fields = {"isbn": ISBN} if step == "isbn" else {"query": "Moon"}
    response = editor_client.post(REVIEW, data={"step": step, "ticket": card["retail_ticket"], **fields})
    assert expected == [tuple(db.iterdump())]
    _refused(response)


def test_conflict_cannot_disclose_a_title_after_demotion(card, editor_client, editor_user, db, monkeypatch):
    confirmation = _check(editor_client, db, card["retail_ticket"])
    _insert_item(db, title="Private edition", isbn=ISBN)
    db.commit()
    templates = editor_client.app.state.templates
    render = templates.TemplateResponse
    revoked = []

    def draw(*args, **kwargs):
        panel = render(*args, **kwargs)
        if b"Private edition" in panel.body:
            with database.get_db() as rival:
                _demote(rival, editor_user["id"])
                revoked.append(tuple(rival.iterdump()))
        return panel

    monkeypatch.setattr(templates, "TemplateResponse", draw)
    response = editor_client.post(CONFIRM, data={"ticket": confirmation, "confirm_book": "yes"})
    assert revoked == [tuple(db.iterdump())]
    assert "Private edition" not in response.text
    _refused(response)


@pytest.mark.parametrize("stage", ["search", "edit", "confirm", "conflict"])
def test_original_receipt_can_expire_while_drawing_the_panel(card, editor_client, db, monkeypatch, stage):
    deadline = 4_000_000_000
    clock = SimpleNamespace(time=lambda: deadline - 1)
    monkeypatch.setattr(retail_review, "time", clock)
    scan = retail_review.Scan(CODE, "add", None, "Gift", "reading")
    ticket = retail_review.sign(card["request"], scan, expires=deadline)
    if stage == "conflict":
        ticket = _check(editor_client, db, ticket)
        _insert_item(db, title="Private edition", isbn=ISBN)
        db.commit()
    before = tuple(db.iterdump())
    templates = editor_client.app.state.templates
    render = templates.TemplateResponse
    drawn = []

    def draw(*args, **kwargs):
        panel = render(*args, **kwargs)
        if panel.context.get("stage") == stage:
            drawn.append(stage)
            clock.time = lambda: deadline
        return panel

    monkeypatch.setattr(templates, "TemplateResponse", draw)
    if stage == "conflict":
        response = editor_client.post(CONFIRM, data={"ticket": ticket, "confirm_book": "yes"})
    else:
        step = {"search": "start", "edit": "edit", "confirm": "check"}[stage]
        response = editor_client.post(REVIEW, data={"ticket": ticket, "step": step, "title": TITLE, "isbn": ISBN})
    assert drawn == [stage] and tuple(db.iterdump()) == before
    assert "Private edition" not in response.text
    _refused(response)
