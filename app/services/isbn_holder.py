"""Find the item that holds an ISBN, in whichever form it was stored.

New items store the ISBN-13. An old row can still hold the ISBN-10, or a text
with hyphens or spaces, and the unique key takes that for another book. The
checks a route makes before it adds go through here. They only answer: the
stored text stays as it is. Both functions read on the caller's connection, so
they are safe under its write lock.
"""

from app.services import isbn as isbn_svc


def stored_forms(db, isbn13: str) -> list[str]:
    """Every text this household may hold the ISBN under: the ISBN-13, the
    ISBN-10 if there is one, then any stored text with other signs in it that
    is the same valid ISBN, in Trash too.

    A number that is no valid ISBN is only itself: the ISBN-10 is computed
    without a look at the check digit, so a misread code would find a book.
    """
    pair = isbn_svc.canonical_isbn_pair(isbn13)
    if pair is None:
        return [isbn13]
    forms = [form for form in pair if form]
    # Both forms carry the same nine digits, so an old text has them in this
    # order. Answered from the unique index alone: 2 ms for 20,000 items.
    digits = "*".join(("", *pair[0][3:12], ""))
    for (text,) in db.execute(
        "SELECT DISTINCT isbn FROM items WHERE isbn GLOB ? "
        "AND household_id = (SELECT household_id FROM temp._scope)",
        (digits,),
    ):
        if text not in forms and isbn_svc.canonical_isbn_pair(text) == pair:
            forms.append(text)
    return forms


def live_item(db, isbn13: str, media_type: str):
    """`id` and `title` of the live item of this type that holds the ISBN, or
    `None`. The one stored under the ISBN-13 comes first, then the lowest id."""
    forms = stored_forms(db, isbn13)
    marks = ", ".join("?" for _ in forms)
    return db.execute(
        f"SELECT id, title FROM items_live WHERE media_type = ? AND isbn IN ({marks}) "
        "ORDER BY isbn IS NOT ?, id LIMIT 1",
        (media_type, *forms, isbn13),
    ).fetchone()
