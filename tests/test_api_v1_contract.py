"""The v1 versioning promise, pinned.

Within v1, changes are additive only: removing or renaming a field, or
changing its type or meaning, is v2 — see docs/API.md.

`PINNED` is the literal field set of every v1 response model. A removed
field fails `test_a_pinned_field_still_exists`. A new field passes that
test but fails `test_the_field_set_is_exactly_the_pin` until `PINNED` is
edited on purpose: that edit is the deliberate-update point. Types and
meaning are not checked here; they are reviewed with the model.
"""

import pytest
from fastapi.routing import APIRoute

from app.services import api_tokens
from tests.test_api_v1_items import JPEG, _bearer
from tests.test_features_gate import _set

PINNED = {
    "StatsResponse": {
        "items",
        "loans",
        "value",
        "upcoming",
        "generated_at",
    },
    "ItemsSection": {
        "total",
        "owned",
        "wishlist",
        "by_media_type",
    },
    "MediaTypeCount": {
        "media_type",
        "total",
        "owned",
        "wishlist",
    },
    "LoansSection": {
        "open",
        "overdue",
    },
    "ValueSection": {
        "total",
        "currency",
    },
    "UpcomingSection": {
        "count",
        "next_release_date",
    },
    "ItemPage": {
        "items",
        "total",
        "page",
        "per_page",
        "has_more",
    },
    "Item": {
        "id",
        "title",
        "subtitle",
        "authors",
        "media_type",
        "isbn",
        "isbn10",
        "upc",
        "asin",
        "publisher",
        "publish_year",
        "language",
        "series_name",
        "series_position",
        "series_label",
        "owned",
        "wishlisted",
        "borrowed",
        "reading_status",
        "rating",
        "location",
        "tags",
        "cover_url",
        "created_at",
        "updated_at",
        "value",
    },
    "Borrowed": {
        "from_",  # "from" in the answer
        "since",
        "due_date",
        "overdue",
    },
    "ItemValue": {
        "estimated",
        "manual",
        "effective",
        "currency",
        "updated_at",
    },
    "LocationRef": {
        "id",
        "name",
    },
    "ItemDetail": {
        "id",
        "title",
        "subtitle",
        "authors",
        "media_type",
        "isbn",
        "isbn10",
        "upc",
        "asin",
        "publisher",
        "publish_year",
        "language",
        "series_name",
        "series_position",
        "series_label",
        "owned",
        "wishlisted",
        "borrowed",
        "reading_status",
        "rating",
        "location",
        "tags",
        "cover_url",
        "created_at",
        "updated_at",
        "value",
        "description",
        "page_count",
        "narrator",
        "duration_mins",
        "platform",
        "original_title",
        "min_players",
        "max_players",
        "min_age",
        "piece_count",
        "date_started",
        "date_finished",
        "digitization",
        "digitization_note",
        "disc_formats",
        "copies",
    },
    "Copy": {
        "id",
        "copy_number",
        "location",
        "condition",
        "is_primary",
    },
    "LoansResponse": {
        "loans",
        "total",
    },
    "LoanEntry": {
        "id",
        "item_id",
        "item_title",
        "borrower",
        "checked_out",
        "due_date",
        "overdue",
    },
    "ScanRequest": {
        "code",
        "mode",
        "media_type",
        "location_id",
        "borrower_id",
    },
    "LendRequest": {
        "borrower_id",
    },
    "BorrowerList": {
        "borrowers",
    },
    "ScanResult": {
        "ok",
        "status",
        "message",
        "item_id",
        "title",
        "authors",
        "owned",
    },
    "Named": {
        "id",
        "name",
    },
    "LocationList": {
        "locations",
    },
    "TokenInfo": {
        "can_write",
    },
    "SeriesResponse": {
        "series",
        "total",
    },
    "SeriesEntry": {
        "name",
        "media_types",
        "item_count",
        "owned_count",
        "wishlist_count",
        "owned_positions",
        "gaps",
        "complete",
        "items",
    },
    "SeriesItem": {
        "id",
        "title",
        "position",
        "label",
        "owned",
        "wishlisted",
    },
    "UpcomingResponse": {
        "upcoming",
        "total",
    },
    "UpcomingEntry": {
        "id",
        "title",
        "authors",
        "series_name",
        "series_position",
        "release_date",
        "cover_url",
    },
}


def _model(name):
    import app.routers.api_v1 as api_v1
    import app.routers.api_v1_write as api_v1_write

    return getattr(api_v1, name, None) or getattr(api_v1_write, name)


@pytest.mark.parametrize("name", sorted(PINNED))
def test_a_pinned_field_still_exists(name):
    missing = PINNED[name] - set(_model(name).model_fields)
    assert not missing, (
        f"v1 model {name} lost field(s) {sorted(missing)}: removing a v1 field "
        "breaks the versioning promise; that is v2."
    )


@pytest.mark.parametrize("name", sorted(PINNED))
def test_the_field_set_is_exactly_the_pin(name):
    added = set(_model(name).model_fields) - PINNED[name]
    assert not added, (
        f"v1 model {name} gained field(s) {sorted(added)}: additive changes are "
        "allowed in v1, but the pin in PINNED must be updated deliberately "
        "(and docs/API.md with it)."
    )


def test_every_v1_model_is_pinned():
    import app.routers.api_v1 as api_v1
    import app.routers.api_v1_write as api_v1_write
    from pydantic import BaseModel

    defined = {
        n for module in (api_v1, api_v1_write) for n, v in vars(module).items()
        if isinstance(v, type) and issubclass(v, BaseModel) and v is not BaseModel
        and v.__module__ == module.__name__
    }
    assert defined, "found no BaseModel in app.routers.api_v1"
    assert defined == set(PINNED), (
        f"unpinned models: {sorted(defined - set(PINNED))}; "
        f"pinned but gone: {sorted(set(PINNED) - defined)}"
    )


# Every feature a v1 route is gated on, turned on so each route answers 200.
_GATED = ("api", "lending", "series", "release_radar", "hardcover", "valuation")


def test_every_v1_route_answers_head_and_is_no_store(client, viewer_user, admin_user, db):
    from app.main import app
    from app.services import covers
    from tests.conftest import _insert_item

    item_id = _insert_item(db, "Contract Book", isbn="9780000050014")
    covers.set_item_cover(db, item_id, covers.store_cover(f"{item_id}.jpg", JPEG), touch=False)
    db.commit()
    token = _bearer(db, viewer_user)
    raw = api_tokens.create(db, admin_user["id"], "app", household_id=1, can_write=True)["token"]
    db.execute("COMMIT")
    writer = {"Authorization": f"Bearer {raw}"}
    client.cookies.clear()
    for key in _GATED:
        _set(key, True)

    routes = [r for r in app.routes if isinstance(r, APIRoute) and r.path.startswith("/api/v1")
              and "GET" in r.methods]
    assert routes, "no /api/v1 routes found"
    problems = []
    for route in routes:
        path = route.path.replace("{item_id}", str(item_id))
        if "{" in path:
            problems.append(f"{route.path}: unfilled path parameter, loop cannot exercise it")
            continue
        if "HEAD" not in route.methods:
            problems.append(f"{route.path}: HEAD not in methods {sorted(route.methods)}")
        # A read that asks for `editor` answers a write token only.
        editor = any(getattr(d.call, "gate", None) == "editor" for d in route.dependant.dependencies)
        if editor and client.get(path, headers=token).status_code != 403:
            problems.append(f"{route.path}: a read token was not refused")
        resp = client.get(path, headers=writer if editor else token)
        if resp.status_code != 200:
            problems.append(f"{route.path}: GET answered {resp.status_code}, loop cannot exercise it")
        elif resp.headers.get("cache-control") != "no-store":
            problems.append(f"{route.path}: Cache-Control is {resp.headers.get('cache-control')!r}, not no-store")
    assert not problems, "\n".join(problems)
