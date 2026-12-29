"""Hold app/body_limit.py's ceiling table to the routes, in both directions.

A row naming no route is dead; an upload route with no row fails closed with a
413 at the default ceiling. Both are caught here rather than in production.
"""
import ast
import inspect
import re
import textwrap
import typing

from fastapi import UploadFile
from fastapi.routing import APIRoute

# {("full.module.name", "/full/route/path"): "reason"} - never a basename (G88).
# Empty: every upload route has a row.
EXEMPT_UPLOAD_ROUTES: dict[tuple[str, str], str] = {}

_PARAM = re.compile(r"\{[^}]*\}")


def _concrete(path):
    return _PARAM.sub("1", path)


def _clean_source(endpoint):
    """Endpoint source with comments and docstrings gone (G53, G88).

    ast.unparse drops comments; docstrings are removed from the tree first, so
    prose about `.read(` or `UploadFile` cannot trip the census.
    """
    tree = ast.parse(textwrap.dedent(inspect.getsource(endpoint)))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
                    and isinstance(body[0].value.value, str):
                node.body = body[1:] or [ast.Pass()]
    return ast.unparse(tree)


def _annotates_upload(endpoint):
    try:
        hints = typing.get_type_hints(endpoint)
    except Exception:
        hints = {n: p.annotation for n, p in inspect.signature(endpoint).parameters.items()}
    for hint in hints.values():
        if hint is UploadFile or "UploadFile" in str(hint):
            return True
    return False


def _is_upload_route(endpoint):
    """Heuristic: an UploadFile parameter or File( call, or a request.form()
    whose result is then .read( - which is how the archive/restore/intake
    routes take a file without declaring one."""
    src = _clean_source(endpoint)
    if _annotates_upload(endpoint) or re.search(r"\bFile\(", src):
        return True
    return "request.form()" in src and any(
        ".read(" in text for text in [src, *map(_clean_source, _form_helpers(endpoint, src))])


def _form_helpers(endpoint, src):
    """The functions the route hands its whole form to: `form = await
    request.form()`, then `await _save_edit(item_id, form)`. One step, no more."""
    tree = ast.parse(src)
    forms = {target.id for node in ast.walk(tree) if isinstance(node, ast.Assign)
             and "request.form()" in ast.unparse(node.value)
             for target in node.targets if isinstance(target, ast.Name)}
    called = {node.func.id for node in ast.walk(tree)
              if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
              and any(isinstance(arg, ast.Name) and arg.id in forms
                      for arg in [*node.args, *(k.value for k in node.keywords)])}
    found = (inspect.unwrap(endpoint).__globals__.get(name) for name in sorted(called))
    return [f for f in found if inspect.isfunction(f)]


_BODY_METHODS = {"POST", "PUT", "PATCH"}


def _upload_route_methods():
    """-> {(module, method, path)} for each body-carrying method of every
    APIRoute that takes a file."""
    from app.main import app
    found = set()
    for route in app.router.routes:
        if not isinstance(route, APIRoute):
            continue
        methods = _BODY_METHODS & set(route.methods or ())
        if methods and _is_upload_route(route.endpoint):
            found.update((route.endpoint.__module__, m, route.path) for m in methods)
    return found


def _upload_routes():
    """-> {(module, path)} of every POST/PUT/PATCH APIRoute that takes a file."""
    return {(module, path) for module, _, path in _upload_route_methods()}


def _has_row(path, method="POST"):
    """Does `method path` resolve to a table row — as the middleware sees it?

    Through `ceiling_for`, not the patterns alone: rows apply to POST only, so
    a PUT upload at a covered path still gets the default (codex-M2).
    """
    from app.body_limit import _table, ceiling_for
    concrete = _concrete(path)
    return (any(p.fullmatch(concrete) for p, _ in _table())
            and ceiling_for(method, concrete) == next(c for p, c in _table() if p.fullmatch(concrete)))


def test_every_table_row_matches_a_post_route():
    from app.body_limit import _table
    from app.main import app
    paths = [_concrete(r.path) for r in app.router.routes
             if isinstance(r, APIRoute) and "POST" in (r.methods or ())]
    dead = [p.pattern for p, _ in _table() if not any(p.fullmatch(x) for x in paths)]
    assert not dead, f"ceiling rows that match no POST route: {dead}"


def test_every_upload_route_has_a_table_row():
    problems = []
    for module, method, path in sorted(_upload_route_methods()):
        if (module, path) in EXEMPT_UPLOAD_ROUTES:
            continue
        if not _has_row(path, method):
            problems.append(f"{module} {method} {path} takes an upload but has no row in "
                            f"app/body_limit.py::_table (it would 413 at the default)")
    assert not problems, "\n".join(problems)


def test_exemptions_name_real_upload_routes():
    live = _upload_routes()
    stale = [k for k in EXEMPT_UPLOAD_ROUTES if k not in live]
    assert not stale, f"exemptions naming no upload route: {stale}"


def test_census_finds_the_known_upload_routes():
    paths = {p for _, p in _upload_routes()}
    known = {"/api/import/archive", "/api/import/archive/plan", "/api/settings/restore",
             "/api/import/csv", "/api/items/{item_id}/cover-upload",
             "/api/covers/review/{item_id}/cover-upload", "/api/items/manual",
             "/api/items/{item_id}", "/api/intake/analyze"}
    assert known <= paths, f"census missed: {sorted(known - paths)}"


def test_census_flags_a_throwaway_upload_route_and_it_has_no_row():
    from app.main import app

    async def endpoint(file: UploadFile):
        return {}

    path = "/api/zz-throwaway-upload"
    before = list(app.router.routes)
    app.router.add_api_route(path, endpoint, methods=["POST"])
    try:
        flagged = {p for _, p in _upload_routes()}
        assert path in flagged
        assert not _has_row(path)
    finally:
        app.router.routes[:] = before


async def _reads_the_file(form):
    return await form["cover"].read()


def _reads_a_word(form):
    return form["title"]


def test_the_census_follows_a_form_into_the_helper_that_reads_the_file():
    async def handed_over(request):
        form = await request.form()
        return await _reads_the_file(form)

    async def no_file(request):
        form = await request.form()
        return _reads_a_word(form)

    async def another_form(request):
        form = await request.form()
        await _reads_the_file({})
        return form

    assert _is_upload_route(handed_over)
    assert not _is_upload_route(no_file)
    assert not _is_upload_route(another_form)


def test_a_put_upload_at_a_covered_path_is_caught():
    """Rows apply to POST only, so a PUT upload at a path a POST row covers
    still resolves to the default ceiling and must be flagged (codex-M2)."""
    from app.main import app

    async def endpoint(item_id: int, cover: UploadFile):
        return {}

    path = "/api/items/{item_id}/cover-upload"
    before = list(app.router.routes)
    app.router.add_api_route(path, endpoint, methods=["PUT"])
    try:
        assert ("tests.test_body_limit_table", "PUT", path) in _upload_route_methods()
        assert _has_row(path, "POST")
        assert not _has_row(path, "PUT")
    finally:
        app.router.routes[:] = before
