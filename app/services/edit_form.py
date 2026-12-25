"""Rules for a save of the edit form that need more than one field.

The form may be older than the row: a search can fill in a field while the form
is open. `unseen` names the fields the form drew empty and got back empty, so the
person has neither seen nor typed what the row now holds there. Such a value may be
cleared here. A value the form showed, or that was typed, is saved as it is or the
whole save is refused, with one exception: two impossible player limits that a change
of type took off the screen are cleared, because no message could point at them.

`update_item` calls `settle` under its write lock, with the media type already in
its canonical form. Nothing here opens a connection or logs (G3).
"""

from app.database import get_game_platforms
from app.services import disc_format

#: The fields that belong to one media type, as the form shows them.
#: `duration_mins` is left out: several types use it, and the form shows it for one.
TYPE_FIELDS = {
    "platform": "video_game",
    "disc_format": "dvd",
    "min_players": "board_game",
    "max_players": "board_game",
    "min_age": "board_game",
    "narrator": "audiobook",
    "asin": "audiobook",
}

_PLAYERS = ("min_players", "max_players")


def settle(db, row, fields: dict, form, drawn_empty: list[str]) -> str | None:
    """Bring `fields` in order against the stored `row`. `form` is what was posted, and
    `drawn_empty` its list of the fields it drew empty. The answer is the code of a
    refusal, or None."""
    unseen = {k for k in drawn_empty if form.get(k) == ""}
    _clear_other_types(db, row, fields, unseen, form.get("drawn_media_type"))
    return _order_players(row, fields, unseen, _players_are_hidden(row, fields, drawn_empty))


def _clear_other_types(db, row, fields: dict, unseen: set[str], drawn_type: str | None) -> None:
    """A new media type takes the unseen fields of the other types with it, when this
    form changed the type. A form that posts the type it was opened with undoes a
    change made in another tab, and what was chosen there is no search's work. A form
    that names no type is older than this rule."""
    new = fields.get("media_type")
    if not new or new == row["media_type"] or drawn_type in (None, new):
        return
    for key, home in TYPE_FIELDS.items():
        if key in unseen and home != new and not _delisted(db, key, row[key]):
            fields[key] = None


def _delisted(db, key: str, value) -> bool:
    """A platform or disc format that the form's list does not offer (any more). It
    shows as empty too, but no search filled it in: somebody chose it once."""
    if not value:
        return False
    if key == "platform":
        return value not in get_game_platforms(db)
    if key == "disc_format":
        return value not in dict(disc_format.options())
    return False


def _players_are_hidden(row, fields: dict, drawn_empty: list[str]) -> bool:
    """Whether the form had put the player limits away when it was sent. It does that
    under every type but a board game, unless it was opened with a value in one of the
    block's three fields (`data-always-visible` in item_edit.html)."""
    return ((fields.get("media_type") or row["media_type"]) != "board_game"
            and {"min_players", "max_players", "min_age"} <= set(drawn_empty))


def _order_players(row, fields: dict, unseen: set[str], off_screen: bool) -> str | None:
    """A minimum above the maximum. Judged on the pair the row would hold, and only
    when this save changes one of them, so that a row which is already inverted can
    still be edited elsewhere."""
    if all(fields.get(k, row[k]) == row[k] for k in _PLAYERS):
        return None
    low, high = (fields.get(k, row[k]) for k in _PLAYERS)
    # A limit can be text: an archive edited by hand brings it in. The form cannot
    # show it, so there is nothing to refuse.
    if not all(isinstance(v, (int, float)) for v in (low, high)) or low <= high:
        return None
    clear = [k for k in _PLAYERS if k in unseen or off_screen]
    if not clear:
        return "players_order"
    fields.update(dict.fromkeys(clear))
    return None
