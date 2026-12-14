"""Audiobookshelf sync should not lose healthy libraries to one slow library."""
import asyncio
import json
import logging

import httpx
import pytest
import respx

from app.services import audiobookshelf
from app.services.audiobookshelf import sync
from tests.test_abs_libraries import _set_setting

ABS = "http://abs.example:13378"


def _libraries_response():
    return httpx.Response(200, json={"libraries": [
        {"id": "lib_slow", "name": "Slow Audiobooks", "mediaType": "book"},
        {"id": "lib_good", "name": "Audiobooks", "mediaType": "book"},
    ]})


def _items_response(abs_id, title):
    return httpx.Response(200, json={"results": [{
        "id": abs_id,
        "media": {
            "metadata": {"title": title},
            "numAudioFiles": 1,
            "duration": 3600,
        },
    }]})


@respx.mock
def test_sync_skips_timed_out_library_and_continues(db):
    respx.get(f"{ABS}/api/libraries").mock(return_value=_libraries_response())
    respx.get(f"{ABS}/api/libraries/lib_slow/items").mock(
        side_effect=httpx.ReadTimeout("slow library")
    )
    respx.get(f"{ABS}/api/libraries/lib_good/items").mock(
        return_value=_items_response("li_good", "Healthy Book")
    )
    respx.get(f"{ABS}/api/items/li_good/cover").mock(return_value=httpx.Response(404))

    stats = asyncio.run(sync(ABS, "token"))

    assert stats == {
        "added": 1, "updated": 0, "unchanged": 0, "skipped": 0, "errors": 1
    }
    rows = db.execute("SELECT title, abs_id FROM items").fetchall()
    assert [(r["title"], r["abs_id"]) for r in rows] == [("Healthy Book", "li_good")]

# --- A run that listed nothing is a failure --------------------------------

NOTHING_READ = "Shelf could not read any Audiobookshelf library"

FAILURES = {
    "read_timeout": (dict(side_effect=httpx.ReadTimeout("slow")), "ReadTimeout"),
    "connect_error": (dict(side_effect=httpx.ConnectError("down")), "ConnectError"),
    "read_error": (dict(side_effect=httpx.ReadError("dropped")), "ReadError"),
    "http_503": (dict(return_value=httpx.Response(503)), "HTTP 503"),
    "html_body": (dict(return_value=httpx.Response(200, text="<html>login</html>")),
                  "not a JSON object"),
    "json_list": (dict(return_value=httpx.Response(200, json=[])), "not a JSON object"),
    "null_results": (dict(return_value=httpx.Response(200, json={"results": None})),
                     "results is not a list"),
}


def _libs(*pairs):
    return httpx.Response(200, json={"libraries": [
        {"id": lib_id, "name": name, "mediaType": "book"} for lib_id, name in pairs
    ]})


def _warnings(caplog):
    return [r.getMessage() for r in caplog.records
            if r.name == audiobookshelf.logger.name and r.levelno == logging.WARNING]


@pytest.fixture
def recorded(monkeypatch):
    """Record calls to the auto-linker instead of running it."""
    calls = []
    monkeypatch.setattr(audiobookshelf, "_auto_link_items", lambda: calls.append(1))
    return calls


@pytest.mark.parametrize("failure", FAILURES)
@respx.mock
def test_one_failed_listing_beside_a_healthy_one(db, caplog, recorded, failure):
    kwargs, reason = FAILURES[failure]
    respx.get(f"{ABS}/api/libraries").mock(
        return_value=_libs(("lib_bad", "Bad Shelf"), ("lib_good", "Audiobooks")))
    respx.get(f"{ABS}/api/libraries/lib_bad/items").mock(**kwargs)
    respx.get(f"{ABS}/api/libraries/lib_good/items").mock(
        return_value=_items_response("li_good", "Healthy Book"))
    respx.get(f"{ABS}/api/items/li_good/cover").mock(return_value=httpx.Response(404))

    with caplog.at_level(logging.WARNING, logger=audiobookshelf.logger.name):
        stats = asyncio.run(sync(ABS, "token"))

    assert stats["added"] == 1 and stats["errors"] == 1 and "error" not in stats
    assert [r["title"] for r in db.execute("SELECT title FROM items")] == ["Healthy Book"]
    warned = _warnings(caplog)
    assert len(warned) == 1
    assert "Bad Shelf" in warned[0] and reason in warned[0] and "Audiobooks (" not in warned[0]
    assert recorded == [1]


@pytest.mark.parametrize("failure", FAILURES)
@respx.mock
def test_every_listing_failed_is_an_error(db, caplog, recorded, failure):
    kwargs, reason = FAILURES[failure]
    respx.get(f"{ABS}/api/libraries").mock(
        return_value=_libs(("lib_a", "Alpha"), ("lib_b", "Beta")))
    route_a = respx.get(f"{ABS}/api/libraries/lib_a/items").mock(**kwargs)
    route_b = respx.get(f"{ABS}/api/libraries/lib_b/items").mock(**kwargs)
    progress = []

    async def on_progress(*args):
        progress.append(args)

    with caplog.at_level(logging.WARNING, logger=audiobookshelf.logger.name):
        result = asyncio.run(sync(ABS, "token", on_progress=on_progress))

    assert route_a.called and route_b.called
    assert NOTHING_READ in result["error"]
    assert "added" not in result
    assert progress == [] and recorded == []
    warned = _warnings(caplog)
    assert len(warned) == 1
    assert "Alpha" in warned[0] and "Beta" in warned[0] and reason in warned[0]


@pytest.mark.parametrize("body", [{"results": []}, {}], ids=["empty_results", "no_results_key"])
@respx.mock
def test_an_empty_listing_is_not_a_failure(db, caplog, body):
    respx.get(f"{ABS}/api/libraries").mock(return_value=_libs(("lib_a", "Alpha")))
    respx.get(f"{ABS}/api/libraries/lib_a/items").mock(
        return_value=httpx.Response(200, json=body))

    with caplog.at_level(logging.WARNING, logger=audiobookshelf.logger.name):
        stats = asyncio.run(sync(ABS, "token"))

    assert stats == {"added": 0, "updated": 0, "unchanged": 0, "skipped": 0, "errors": 0}
    assert _warnings(caplog) == []


@respx.mock
def test_no_libraries_is_not_a_failure(db):
    respx.get(f"{ABS}/api/libraries").mock(return_value=_libs())
    stats = asyncio.run(sync(ABS, "token"))
    assert "error" not in stats and stats["errors"] == 0


@respx.mock
def test_every_library_excluded_is_not_a_failure(db):
    _set_setting(db, "abs_excluded_libraries", json.dumps(["lib_a"]))
    respx.get(f"{ABS}/api/libraries").mock(return_value=_libs(("lib_a", "Alpha")))
    stats = asyncio.run(sync(ABS, "token"))
    assert "error" not in stats and stats["errors"] == 0


@respx.mock
def test_the_only_library_mapped_to_a_missing_household_is_not_tried(db):
    _set_setting(db, "abs_library_households", json.dumps({"lib_a": 99}))
    respx.get(f"{ABS}/api/libraries").mock(return_value=_libs(("lib_a", "Alpha")))
    items = respx.get(f"{ABS}/api/libraries/lib_a/items").mock(
        return_value=httpx.Response(200, json={"results": []}))

    stats = asyncio.run(sync(ABS, "token"))

    assert "error" not in stats and stats["errors"] == 1
    assert not items.called


@respx.mock
def test_a_library_without_a_name_is_named_by_its_id(db, caplog):
    respx.get(f"{ABS}/api/libraries").mock(return_value=httpx.Response(200, json={
        "libraries": [{"id": "lib_noname", "mediaType": "book"},
                      {"id": "lib_blank", "name": "", "mediaType": "book"},
                      {"id": "lib_spaces", "name": "   ", "mediaType": "book"},
                      {"id": "lib_good", "name": "Audiobooks", "mediaType": "book"}]}))
    respx.get(f"{ABS}/api/libraries/lib_noname/items").mock(return_value=httpx.Response(500))
    respx.get(f"{ABS}/api/libraries/lib_blank/items").mock(return_value=httpx.Response(500))
    respx.get(f"{ABS}/api/libraries/lib_spaces/items").mock(return_value=httpx.Response(500))
    respx.get(f"{ABS}/api/libraries/lib_good/items").mock(
        return_value=httpx.Response(200, json={"results": []}))

    with caplog.at_level(logging.WARNING, logger=audiobookshelf.logger.name):
        asyncio.run(sync(ABS, "token"))

    warned = _warnings(caplog)
    assert len(warned) == 1
    assert "lib_noname (HTTP 500)" in warned[0] and "lib_blank (HTTP 500)" in warned[0]
    assert "lib_spaces (HTTP 500)" in warned[0]


# --- Both manual routes carry the failure through ---------------------------

def _all_listings_fail(router):
    router.get(f"{ABS}/api/libraries").mock(return_value=_libs(("lib_a", "Alpha")))
    return router.get(f"{ABS}/api/libraries/lib_a/items").mock(
        side_effect=httpx.ConnectError("down"))


@pytest.mark.parametrize("route", ["post", "stream"])
def test_the_manual_routes_report_a_run_that_listed_nothing(admin_client, db, route):
    _set_setting(db, "abs_url", ABS)
    _set_setting(db, "abs_token", "tok")
    with respx.mock(assert_all_called=False) as router:
        listing = _all_listings_fail(router)
        if route == "post":
            body = admin_client.post("/api/sync/audiobookshelf").json()
            assert NOTHING_READ in body["error"] and "added" not in body
        else:
            resp = admin_client.get("/api/sync/audiobookshelf/stream",
                                    headers={"Accept": "text/event-stream"})
            frames = [json.loads(line[len("data: "):]) for line in resp.text.splitlines()
                      if line.startswith("data: ")]
            assert frames[-1]["type"] == "done"
            assert NOTHING_READ in frames[-1]["error"] and "added" not in frames[-1]
            assert [f for f in frames if f["type"] == "progress"] == []
        assert listing.called
