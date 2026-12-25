"""What the two label-sheet pages share: input parsing and sheet layout.

The copy-label sheet (`labels.py`) and the location-label sheet use one
template (`label_sheet_base.html`); this module is the part of their routes
that is not specific to either kind of label.
"""

from urllib.parse import urlencode

from fastapi import HTTPException

from app.services import copy_labels

# Longer than any SQLite rowid or sheet position: refused before int() runs,
# so a huge digit string cannot cost anything.
MAX_DIGITS = 18


def optional_int(raw: str, name: str, *, minimum: int = 0) -> int | None:
    """Parse an optional integer query/form value; 400 on anything else."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if (not (raw.isascii() and raw.isdigit()) or len(raw) > MAX_DIGITS
            or int(raw) < minimum):
        raise HTTPException(status_code=400, detail=f"{name} must be a whole number")  # i18n: ok — the form sends numbers
    return int(raw)


def resolve_layout(preset: str, start: str, offset: str) -> tuple[copy_labels.Preset, int, int]:
    """The stock, the first label position (1-based, clamped) and the offset."""
    stock = copy_labels.PRESETS.get(preset) or copy_labels.PRESETS[copy_labels.DEFAULT_PRESET]
    first = optional_int(start, "start") or 1
    skip = optional_int(offset, "offset") or 0
    return stock, min(max(first, 1), stock.per_sheet), skip


def lay_out(cells: list[dict], *, stock: copy_labels.Preset, first: int, skip: int,
            has_next: bool, path: str, selector: dict) -> dict:
    """Blanks, sheets and the Previous/Next addresses for one page of labels.

    `cells` are the page's labels (at most `SHEET_CAP`); `selector` is carried
    unchanged into both links. The start position applies to the first sheet
    of the first chunk only: later chunks begin on a fresh sheet.
    """
    blanks = first - 1 if skip == 0 else 0
    padded = [None] * blanks + cells
    sheets = ([padded[i:i + stock.per_sheet] for i in range(0, len(padded), stock.per_sheet)]
              if cells else [])

    def page_url(new_offset: int) -> str:
        query = {**selector, "preset": stock.key, "start": first}
        if new_offset:
            query["offset"] = new_offset
        return path + "?" + urlencode(query)

    cap = copy_labels.SHEET_CAP
    return {
        "sheets": sheets,
        "prev_url": page_url(max(skip - cap, 0)) if skip > 0 else None,
        "next_url": page_url(skip + cap) if has_next else None,
    }
