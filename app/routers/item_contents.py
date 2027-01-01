"""The contents of a magazine or journal, edited on the item's page (#312).

The rules live in `app/services/item_contents.py`. Every change answers with the
list drawn again from what is stored then (`fragments/item_contents_list.html`),
so a person also sees what somebody else changed. What was typed is never lost:
the list holds one open form at a time, and the two forms that add stand outside it.

A form refused for its text, or because somebody else wrote first, is a 200, and
the reason stands beside the form: htmx swaps no 4xx. An item that is gone is a 404
with a toast (G145).
"""

import json

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from markupsafe import Markup, escape
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import body_limit, i18n
from app.auth import _raise_insufficient_role, require_role
from app.database import get_db
from app.row_ids import FormInt, RowId
from app.routers import items_common
from app.services import contents_text, item_contents, membership

router = APIRouter(prefix="/api/items/{item_id}/contents")

#: Texts of one article that were sent without an answer (`add`).
_MAX_TRIED = 20


def _gone() -> HTMLResponse:
    message = i18n.gettext("This item is no longer here, or it can have no contents.")
    return HTMLResponse(message, status_code=404,
                        headers={"HX-Trigger": items_common._toast_header(message, "error")})


def _draw(request: Request, item_id: int, rows, template: str = "item_contents_list", **context) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(
        request, f"fragments/{template}.html",
        {"item_id": item_id, "contents": rows, "contents_stamp": item_contents.list_stamp(rows),
         "contents_edit": True, **context})


def _refusal(message: str, field: str | None = None, more: str = "") -> HTMLResponse:
    """For the message place of the form that was sent. The form is not drawn again.
    `field` gets the focus (item-contents.js), and `more` is markup."""
    return HTMLResponse(
        Markup('<p role="alert" data-contents-refused="{}" class="text-sm text-shelf-error wrap-anywhere">'
               '{}</p>{}').format(field or "", message, more),
        headers={"HX-Retarget": "find [data-contents-message]", "HX-Reswap": "innerHTML"})


def _write(request: Request, item_id: int, write):
    """Run `write(db)` under the write lock (G18), with the role and the item read
    there. Returns the rows stored then, the exception `write` raised, if it is
    `Changed`, and what it returned; or None when there is no such item."""
    result = changed = rows = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        allowed = membership.actor_may_edit(db)
        offered = allowed and item_contents.is_offered(db, item_id)
        if offered:
            try:
                result = write(db)
            except item_contents.Changed as exc:
                changed = exc
            rows = item_contents.of_item(db, item_id)
    if not allowed:
        _raise_insufficient_role(request)
    return (rows, changed, result) if offered else None


def _read(item_id: int):
    """The rows, or None when the item has no such section."""
    with get_db() as db:
        db.execute("BEGIN")
        return item_contents.of_item(db, item_id) if item_contents.is_offered(db, item_id) else None


@router.get("")
async def section(request: Request, item_id: RowId, edit: str = "", _=Depends(require_role("editor"))):
    """The whole section, open for changes or not."""
    rows = _read(item_id)
    if rows is None:
        return _gone()
    editing = edit == "1"
    focus = "contents-edit" if not editing else "contents-list" if rows else "contents-add-title"
    return items_common.with_focus(
        _draw(request, item_id, rows, "item_contents", contents_edit=editing), focus)


@router.get("/list")
async def contents_list(request: Request, item_id: RowId, article: str = "",
                        _=Depends(require_role("editor"))):
    """The list without an open form. `article` is the one whose form was cancelled."""
    rows = _read(item_id)
    if rows is None:
        return _gone()
    back = next((f"contents-change-{r['id']}" for r in rows if str(r["id"]) == article), "contents-list")
    return items_common.with_focus(_draw(request, item_id, rows), back)


@router.get("/{article_id}/edit")
async def edit_form(request: Request, item_id: RowId, article_id: RowId, _=Depends(require_role("editor"))):
    """The list with the form of one article open in its place."""
    rows = _read(item_id)
    if rows is None:
        return _gone()
    row = next((r for r in rows if r["id"] == article_id), None)
    if row is None:
        return _draw(request, item_id, rows, alert=i18n.gettext("Somebody else deleted this article."))
    return items_common.with_focus(
        _draw(request, item_id, rows, form={**row, "was": row["stamp"], "was_number": row["number"]}),
        "contents-title")


def _tried(raw: str) -> list[dict]:
    """The articles in the JSON of item-contents.js. What is none is left out: it
    cannot be stored."""
    try:
        texts = json.loads(raw or "[]")
    except (ValueError, RecursionError):
        return []
    found = []
    for text in texts[:_MAX_TRIED] if isinstance(texts, list) else []:
        try:
            found.append(item_contents.article(*(text[k] for k in ("title", "authors", "pages"))))
        except (item_contents.Refused, KeyError, TypeError):
            continue
    return found


@router.post("")
async def add(request: Request, item_id: RowId, title: str = Form(""), authors: str = Form(""),
              pages: str = Form(""), seen: FormInt = -1, tried: str = Form(""),
              _=Depends(require_role("editor"))):
    """One article at the end. `contents-added` says that it is stored (item-contents.js).

    `seen` comes with an article that is sent again because no answer came the first
    time: the id of the newest article the page showed then. `tried` holds the texts
    that were sent and may be stored, as JSON, when this one is a correction."""
    def write(db):
        if seen < 0:
            item_contents.add(db, item_id, [new])
            return False
        return item_contents.add_again(db, item_id, new, seen, _tried(tried))

    try:
        new = item_contents.article(title, authors, pages)
        done = _write(request, item_id, write)
    except item_contents.Refused as exc:
        return _refusal(str(exc), exc.field)
    if done is None:
        return _gone()
    said = (i18n.gettext("It was saved already, and is now: %(title)s") if done[2]
            else i18n.gettext("Added: %(title)s"))
    resp = _draw(request, item_id, done[0], said=said % {"title": new["title"]})
    resp.headers["HX-Trigger"] = "contents-added"
    return resp


@router.post("/read")
async def read_paste(request: Request, item_id: RowId, _=Depends(require_role("editor"))):
    """What a pasted text says, for a person to check. Writes nothing.

    The form is read here, because Starlette stops at 1 MiB for one field by itself,
    and a Japanese text that is short enough is longer than that on its way here. The
    limit of the whole request (`BodyLimitMiddleware`) holds as everywhere."""
    form = await request.form(max_part_size=body_limit.DEFAULT_CEILING)
    text, order = str(form.get("text") or ""), str(form.get("order") or "")
    with get_db() as db:
        db.execute("BEGIN")
        if not item_contents.is_offered(db, item_id):
            return _gone()
        rows, room = item_contents.of_item(db, item_id), item_contents.room(db, item_id)
    try:
        found = contents_text.read(text, order, room=room)
    except item_contents.Refused as exc:
        return HTMLResponse('<p role="alert" data-contents-refused="text" class="mt-3 text-sm text-shelf-error">'
                            f'{escape(str(exc))}</p>')
    here = {item_contents.likeness(r["title"], r["authors"]) for r in rows}
    for row in found:
        row["here"] = item_contents.likeness(row["title"], row["authors"]) in here
    return items_common.with_focus(
        _draw(request, item_id, rows, "item_contents_preview", found=found,
              heading=contents_text.has_heading(text)), "contents-preview-head")


#: What one article of the preview sends: `use`, `here`, `title`, `authors`, `pages`.
_PASTE_FIELDS = 5


@router.post("/paste")
async def add_paste(request: Request, item_id: RowId, _=Depends(require_role("editor"))):
    """The checked rows of the preview, at the end: all of them, or none.

    Somebody else may have added some of them since the text was read. Then nothing is
    stored, and the refusal asks: `skip` leaves those out, and `again` holds the stamp
    of the list the person was told about, so the same press adds them once more.

    The form is read here, because Starlette stops at 1,000 fields by itself."""
    try:
        form = await request.form(max_fields=item_contents.MAX_ARTICLES * _PASTE_FIELDS + 10)
    except StarletteHTTPException:
        return _refusal(i18n.gettext("An issue can have up to %(limit)s articles.")
                        % {"limit": item_contents.MAX_ARTICLES})
    chosen = []  # (n, article)
    for n in range(item_contents.MAX_ARTICLES):
        if not form.get(f"use-{n}"):
            continue
        try:
            chosen.append((n, item_contents.article(
                *(form.get(f"{k}-{n}") for k in ("title", "authors", "pages")))))
        except item_contents.Refused as exc:
            return _refusal(i18n.gettext("Article %(number)s: %(reason)s") % {"number": n + 1, "reason": exc},
                            f"{exc.field}-{n}")
    if not chosen:
        return _refusal(i18n.gettext("No article is selected."), "use-0")

    def write(db):
        """The number added, or the refusal."""
        rows = item_contents.of_item(db, item_id)
        here = {item_contents.likeness(r["title"], r["authors"]) for r in rows}
        now = {n for n, a in chosen
               if not form.get(f"here-{n}") and item_contents.likeness(a["title"], a["authors"]) in here}
        stamp = item_contents.list_stamp(rows)
        if now and not form.get("skip") and form.get("again") != stamp:
            return _already_here(len(now), len(chosen) - len(now), stamp)
        articles = [a for n, a in chosen if n not in now or not form.get("skip")]
        item_contents.add(db, item_id, articles)
        return len(articles)

    try:
        done = _write(request, item_id, write)
    except item_contents.Refused as exc:
        return _refusal(str(exc))
    if done is None:
        return _gone()
    rows, _changed, count = done
    if isinstance(count, HTMLResponse):
        return count
    said = i18n.ngettext("%(count)s article added", "%(count)s articles added", count) % {"count": count}
    return items_common.with_focus(
        _draw(request, item_id, rows, said=said, paste_done=True), "contents-list")


def _already_here(count: int, others: int, stamp: str) -> HTMLResponse:
    message = i18n.ngettext(
        "Nothing was added yet: %(count)s of these articles is in the contents by now. "
        "To add it a second time, press Add these articles again.",
        "Nothing was added yet: %(count)s of these articles are in the contents by now. "
        "To add them a second time, press Add these articles again.", count) % {"count": count}
    more = Markup('<input type="hidden" name="again" value="{}">').format(stamp)
    if others:
        more += Markup(
            '<button type="submit" name="skip" value="1" class="mt-2 px-3 py-2 rounded-lg text-xs font-medium border '
            'border-shelf-border bg-shelf-card text-shelf-text hover:bg-shelf-hover transition-colors">{}</button>'
        ).format(i18n.gettext("Add only the others"))
    return _refusal(message, "skip", more)


@router.post("/{article_id}/move")
async def move(request: Request, item_id: RowId, article_id: RowId, to: str = Form(""),
               _=Depends(require_role("editor"))):
    """One place up or down from where the article is now."""
    def write(db):
        row = next((r for r in item_contents.of_item(db, item_id) if r["id"] == article_id), None)
        if row is None:
            raise item_contents.Changed
        return row["title"], item_contents.move(db, item_id, article_id, row["number"] + (-1 if to == "up" else 1))

    done = _write(request, item_id, write)
    if done is None:
        return _gone()
    rows, changed, moved = done
    if changed:
        return items_common.with_focus(
            _draw(request, item_id, rows, alert=i18n.gettext("Somebody else deleted this article.")),
            "contents-list")
    title, number = moved
    # The same button again, for the next press. At an end it is off, and the other one is there.
    pressed = "up" if to == "up" else "down"
    if number == (1 if pressed == "up" else len(rows)):
        pressed = "down" if pressed == "up" else "up"
    return items_common.with_focus(
        _draw(request, item_id, rows, said=i18n.gettext("%(title)s is now number %(number)s") % {
            "title": title, "number": number}),
        f"contents-{pressed}-{article_id}")


@router.post("/{article_id}")
async def change(request: Request, item_id: RowId, article_id: RowId, title: str = Form(""),
                 authors: str = Form(""), pages: str = Form(""), was: str = Form(""),
                 number: str = Form(""), was_number: FormInt = 0, _=Depends(require_role("editor"))):
    """Save one article, and move it when its number was changed."""
    typed = {"id": article_id, "title": title, "authors": authors, "pages": pages,
             "was": was, "number": number, "was_number": was_number}
    try:
        new = item_contents.article(title, authors, pages)
        wanted = was_number
        if number.strip():
            wanted = int(number) if number.strip().isdecimal() and len(number.strip()) < 6 else 0
            if wanted < 1:
                raise item_contents.Refused(i18n.gettext("The number must be a whole number from 1."), "number")
    except item_contents.Refused as exc:
        return _refusal(str(exc), exc.field)

    def write(db):
        item_contents.change(db, item_id, article_id, was, new)
        if wanted != was_number:
            item_contents.move(db, item_id, article_id, wanted)

    done = _write(request, item_id, write)
    if done is None:
        return _gone()
    rows, changed, _none = done
    if changed is None:
        return items_common.with_focus(
            _draw(request, item_id, rows, said=i18n.gettext("Saved: %(title)s") % {"title": new["title"]}),
            f"contents-change-{article_id}")
    if changed.row is None:
        return items_common.with_focus(_draw(
            request, item_id, rows, form={**typed, "id": None},
            alert=i18n.gettext("Somebody else deleted this article. Save it to add it again at the end, or cancel.")),
            "contents-title")
    now = changed.row
    return items_common.with_focus(_draw(
        request, item_id, rows, form={**typed, "was": now["stamp"]},
        alert=i18n.gettext("Somebody else changed this article. It is now: %(article)s. "
                           "Save to put your text in its place, or cancel to keep theirs.")
        % {"article": " · ".join(filter(None, (now["title"], now["authors"], now["pages"])))}),
        "contents-title")


@router.delete("")
async def delete_all(request: Request, item_id: RowId, was: str = "", _=Depends(require_role("editor"))):
    done = _write(request, item_id, lambda db: item_contents.delete_all(db, item_id, was))
    if done is None:
        return _gone()
    rows, changed, _none = done
    if changed:
        return items_common.with_focus(_draw(request, item_id, rows, alert=i18n.gettext(
            "Somebody else changed the contents, so nothing was deleted. Look at them and try again.")),
            "contents-list")
    return items_common.with_focus(
        _draw(request, item_id, rows, said=i18n.gettext("All articles deleted")), "contents-list")


@router.delete("/{article_id}")
async def delete(request: Request, item_id: RowId, article_id: RowId, was: str = "",
                 _=Depends(require_role("editor"))):
    def write(db):
        before = item_contents.of_item(db, item_id)
        item_contents.delete(db, item_id, article_id, was)
        return before

    done = _write(request, item_id, write)
    if done is None:
        return _gone()
    rows, changed, before = done
    if changed and changed.row:
        return items_common.with_focus(_draw(request, item_id, rows, alert=i18n.gettext(
            "Somebody else changed this article, so it was not deleted. Look at it and try again.")),
            f"contents-delete-{article_id}")
    if changed:  # gone already, which is what was asked for
        return items_common.with_focus(_draw(request, item_id, rows), "contents-list")
    beside = items_common.neighbour([r["id"] for r in before], article_id)
    title = next(r["title"] for r in before if r["id"] == article_id)
    return items_common.with_focus(
        _draw(request, item_id, rows, said=i18n.gettext("Deleted: %(title)s") % {"title": title}),
        f"contents-delete-{beside}" if beside else "contents-list")
