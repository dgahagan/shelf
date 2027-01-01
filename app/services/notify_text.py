"""The text of every notification sent outside the app, in one place.

Each function turns one event into `(title, body)` in the language its first
argument names: the recipient's, from `notify.Target.locale` or
`notify.person_locale`. `_spoken` sets that language for the call and puts the
previous one back, so a text depends neither on the request of the person who
acted nor on the message a loop built before it. A new kind of message gets a
function here, never an f-string at the call site.

Only the words are translated. Item titles, names, replies, amounts, dates and
numbers go in as they are.
"""
import functools

from app import i18n


def _spoken(build):
    """`build(…)` as `built(locale, …)`, run in that locale."""
    @functools.wraps(build)
    def in_locale(locale: str, *args, **kwargs):
        with i18n.speaking(locale):
            return build(*args, **kwargs)
    return in_locale


def _title(what: str, library: str | None = None) -> str:
    """`Shelf: <what>`, or `Shelf · <library>: <what>` when `library` is set
    (a server with more than one library, `notify.library_label`)."""
    sender = f"Shelf · {library}" if library else "Shelf"
    return i18n.gettext("%(sender)s: %(what)s") % {"sender": sender, "what": what}


@_spoken
def test_message() -> tuple[str, str]:
    return i18n.gettext("Shelf test notification"), i18n.gettext("Notifications from Shelf are working!")


test_message.__test__ = False  # not a test, for a module that imports it by name


@_spoken
def overdue_loans(loans: list[dict]) -> tuple[str, str]:
    """The overdue digest. Each loan has `title`, `borrower_name`, `days_out`.
    It names no library: one digest already crosses libraries."""
    n = len(loans)
    lines = [
        i18n.ngettext("%(title)s — %(borrower)s (%(num)s day out)",
                      "%(title)s — %(borrower)s (%(num)s days out)", loan["days_out"])
        % {"title": loan["title"], "borrower": loan["borrower_name"], "num": loan["days_out"]}
        for loan in loans
    ]
    what = i18n.ngettext("%(num)s overdue loan", "%(num)s overdue loans", n) % {"num": n}
    return _title(what), "\n".join(lines)


def _loan_line(loan: dict) -> str:
    """`Dune — City library, due 2027-01-25`. A lender may be unnamed."""
    if loan["part"] == "lent_overdue" and not loan.get("due_date"):
        return i18n.ngettext("%(title)s — %(borrower)s (%(num)s day out)",
                             "%(title)s — %(borrower)s (%(num)s days out)", loan["days_out"]) % {
            "title": loan["title"], "borrower": loan["borrower_name"], "num": loan["days_out"]}
    name = loan.get("borrower_name") or loan.get("lender")
    if name:
        return i18n.gettext("%(title)s — %(name)s, due %(date)s") % {
            "title": loan["title"], "name": name, "date": loan["due_date"]}
    return i18n.gettext("%(title)s — due %(date)s") % {"title": loan["title"], "date": loan["due_date"]}


@_spoken
def loan_digest(loans: list[dict]) -> tuple[str, str]:
    """The daily digest of `loan_reminders.find`: up to four parts, each under its
    heading. With nothing but overdue lent loans it is `overdue_loans`, word for
    word: a program may read that text. Like that one it names no library."""
    if all(loan["part"] == "lent_overdue" for loan in loans):
        return overdue_loans.__wrapped__(loans)
    parts = []
    for part, heading in (
        ("borrowed_soon", i18n.gettext("Bring back soon")),
        ("borrowed_overdue", i18n.gettext("Bring back, overdue")),
        ("lent_soon", i18n.gettext("Lent, due soon")),
        ("lent_overdue", i18n.gettext("Lent, overdue")),
    ):
        lines = [_loan_line(loan) for loan in loans if loan["part"] == part]
        if lines:
            parts.append("\n".join([f"{heading}:", *lines]))
    n = len(loans)
    what = i18n.ngettext("%(num)s loan reminder", "%(num)s loan reminders", n) % {"num": n}
    return _title(what), "\n\n".join(parts)


@_spoken
def price_drops(drops: list[dict], library: str | None = None) -> tuple[str, str]:
    """The price-drop digest. Each drop is `{"title", "previous", "price"}`.

    Money goes through `format_money`, which reads the display currency on its
    own connection, so call this outside any open write block.
    """
    from app.currency import format_money
    from app.services.price_alerts import drop_pct  # it imports this module

    n = len(drops)
    what = i18n.ngettext("%(num)s wishlist price drop", "%(num)s wishlist price drops", n) % {"num": n}
    lines = [
        f"{d['title']} — {format_money(d['previous'])} → "
        f"{format_money(d['price'])} (−{round(drop_pct(d['previous'], d['price']))}%)"
        for d in drops
    ]
    return _title(what, library), "\n".join(lines)


def _position(pos) -> str:
    if pos is None:
        return ""
    return f" #{int(pos)}" if float(pos).is_integer() else f" #{pos}"


def _release(r: dict) -> str:
    return (f"{r['title']} — {r['series_name']}{_position(r['series_position'])} — "
            f"{r['release_date'] or i18n.gettext('date TBA')}")


@_spoken
def releases(new: list[dict], this_week: list[dict], library: str | None = None) -> tuple[str, str]:
    """The release-radar digest. An empty section is left out."""
    n = len(new) + len(this_week)
    what = i18n.ngettext("%(num)s release update", "%(num)s release updates", n) % {"num": n}
    parts = []
    if new:
        parts.append("\n".join([i18n.pgettext("new volumes", "New:"), *map(_release, new)]))
    if this_week:
        parts.append("\n".join([i18n.gettext("Out this week:"), *map(_release, this_week)]))
    return _title(what, library), "\n\n".join(parts)


def _item(title: str | None) -> str:
    """The item's name, or "an item" when the caller has none to give."""
    return title or i18n.gettext("an item")


@_spoken
def borrow_requested(item: str | None, requester: str, library: str | None = None) -> tuple[str, str]:
    body = i18n.gettext("%(item)s — requested by %(name)s") % {"item": _item(item), "name": requester}
    return _title(i18n.gettext("borrow request"), library), body


@_spoken
def borrow_approved(item: str | None, due: str | None, library: str | None = None) -> tuple[str, str]:
    if due:
        body = i18n.gettext("%(item)s — approved, due %(date)s") % {"item": _item(item), "date": due}
    else:
        body = i18n.gettext("%(item)s — approved, no due date") % {"item": _item(item)}
    return _title(i18n.gettext("borrow request approved"), library), body


@_spoken
def borrow_declined(item: str | None, reply: str | None, library: str | None = None,
                    count: int = 1) -> tuple[str, str]:
    """A decline. `item` None is an item the requester may no longer see: the
    text then says "an item". `count` above 1 is several of one person's
    requests declined by one change, and names none of them."""
    if count > 1:
        body = i18n.ngettext("%(num)d request declined", "%(num)d requests declined", count) % {"num": count}
    else:
        if reply:
            body = i18n.gettext("%(item)s — declined: %(reply)s") % {"item": _item(item), "reply": reply}
        else:
            body = i18n.gettext("%(item)s — declined") % {"item": _item(item)}
    return _title(i18n.gettext("borrow request declined"), library), body
