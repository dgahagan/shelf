"""The app with IGDB answered in-process, in one ASGI callable.

IGDB's addresses are constants, with no setting that points them at the shared
stub, so a test that adds a game from a title search replaces the two client
functions that call out. Everything else is the real app.

Boot with `uvicorn tests.e2e.igdb_app:app`, with IGDB_CLIENT_ID and
IGDB_CLIENT_SECRET set to anything.
"""
import importlib

GAME = {"igdb_id": 5, "title": "Picker Quest", "publish_year": 2021}

_app = None


async def _search_games(query, client_id, client_secret, client, **kwargs):
    from app.services import provider_result
    return provider_result.found("igdb", [dict(GAME)])


async def _lookup_game(igdb_id, client_id, client_secret, client):
    return dict(GAME)


def _real_app():
    global _app
    if _app is None:
        # Not a module-level import: G14 forbids importing app.main at the top
        # of any file under tests/.
        igdb = importlib.import_module("app.services.igdb")
        igdb.search_games, igdb.lookup_game = _search_games, _lookup_game
        _app = importlib.import_module("app.main").app
    return _app


async def app(scope, receive, send):
    await _real_app()(scope, receive, send)
