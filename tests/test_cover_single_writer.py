"""Only `store_cover` and `promote_preview` may write into COVERS_DIR.

An AST guard, so comments and prose cannot trip it. Two assertions:

1. Any function under `app/` that references `COVERS_DIR` (a bare name or an
   `.COVERS_DIR` attribute) must not call a write construct.
2. Inside `app/services/covers.py`, no function other than the two exempt
   ones calls a write construct at all. This closes the old shape: a writer
   handed a `dest` path that another function built.

Exemptions are keyed by repo-relative path plus qualname, never by basename.

Write constructs: `write_bytes`, `write_text`, `rename`, `replace` (method or
`os.replace`), `shutil.copy*` / `shutil.move`, and `open` / `os.fdopen` /
`Path.open` with a mode containing w, a or x. A `.replace(...)` whose
receiver is a string literal or f-string is `str.replace` and is skipped. The
real covers.py has no such call today, so the rule costs nothing there.

LIMIT: the scan is per function body. Outside covers.py, a function that is
handed a path computed in another function (no `COVERS_DIR` in its own body)
is out of reach. Nested functions are scanned on their own, so a closure that
uses an outer function's `COVERS_DIR` is also out of reach.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COVERS_REL = "app/services/covers.py"
EXEMPT = {
    (COVERS_REL, "store_cover"),
    (COVERS_REL, "promote_preview"),
}
WRITE_METHODS = {"write_bytes", "write_text", "rename", "replace"}
SHUTIL_WRITES = {"move", "copy", "copy2", "copyfile", "copyfileobj", "copytree"}
OPENERS = {"open", "fdopen"}


def _own_nodes(body):
    """Yield nodes in `body`, not descending into nested function defs."""
    stack = [n for n in body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    while stack:
        node = stack.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                stack.append(child)


def _mode_writes(call):
    mode = None
    if len(call.args) >= 2:
        mode = call.args[1]
    for kw in call.keywords:
        if kw.arg == "mode":
            mode = kw.value
    if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
        return any(c in mode.value for c in "wax")
    return False


def _write_construct(call):
    """Return a label if `call` is a write construct, else None."""
    f = call.func
    if isinstance(f, ast.Attribute):
        if f.attr == "replace" and isinstance(f.value, (ast.Constant, ast.JoinedStr)):
            return None  # str.replace
        if f.attr in WRITE_METHODS:
            return f.attr
        if f.attr in SHUTIL_WRITES and isinstance(f.value, ast.Name) and f.value.id == "shutil":
            return f"shutil.{f.attr}"
        if f.attr in OPENERS and _mode_writes(call):
            return f.attr
    elif isinstance(f, ast.Name) and f.id in OPENERS and _mode_writes(call):
        return f.id
    return None


def _refs_covers_dir(nodes):
    return any(
        (isinstance(n, ast.Name) and n.id == "COVERS_DIR")
        or (isinstance(n, ast.Attribute) and n.attr == "COVERS_DIR")
        for n in nodes
    )


def _scopes(tree):
    """Yield (qualname, own-nodes list) for the module and every function."""
    yield "<module>", list(_own_nodes(tree.body))

    def visit(body, prefix):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                q = prefix + node.name
                yield q, list(_own_nodes(node.body))
                yield from visit(node.body, q + ".")
            elif isinstance(node, ast.ClassDef):
                yield from visit(node.body, prefix + node.name + ".")
            else:
                for field in ("body", "orelse", "finalbody", "handlers"):
                    sub = getattr(node, field, None)
                    if isinstance(sub, list):
                        yield from visit(
                            [s for s in sub if isinstance(s, ast.stmt)] +
                            [h for s in sub if isinstance(s, ast.ExceptHandler) for h in s.body],
                            prefix,
                        )

    yield from visit(tree.body, "")


def scan_source(source, rel):
    """Return violations as (rel, qualname, construct, line) tuples."""
    out = []
    for qual, nodes in _scopes(ast.parse(source)):
        if (rel, qual) in EXEMPT:
            continue
        in_covers = rel == COVERS_REL
        if not in_covers and not _refs_covers_dir(nodes):
            continue
        for n in nodes:
            if isinstance(n, ast.Call):
                label = _write_construct(n)
                if label:
                    out.append((rel, qual, label, n.lineno))
    return out


def _scan_tree():
    hits = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        hits += scan_source(path.read_text(encoding="utf-8"), rel)
    return hits


def test_only_store_cover_and_promote_preview_write_covers():
    assert _scan_tree() == []


def test_exempt_functions_exist():
    src = (ROOT / COVERS_REL).read_text(encoding="utf-8")
    names = {n.name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef)}
    assert {q for _, q in EXEMPT} <= names


# --- self-tests: the scanner must see each shape -------------------------

def _hits(src, rel="app/routers/x.py"):
    return scan_source(src, rel)


def test_flags_direct_write_bytes():
    assert _hits('def f(b):\n    (COVERS_DIR / "1.jpg").write_bytes(b)\n')


def test_flags_write_through_local_alias():
    assert _hits(
        "def f(n, b):\n    p = covers.COVERS_DIR / n\n    p.write_bytes(b)\n"
    )


def test_flags_os_replace_into_covers_dir():
    assert _hits("def f(t, n):\n    os.replace(t, config.COVERS_DIR / n)\n")


def test_flags_open_for_write_and_shutil():
    assert _hits('def f(n):\n    open(COVERS_DIR / n, "wb")\n')
    assert _hits("def f(a, n):\n    shutil.move(a, COVERS_DIR / n)\n")


def test_ignores_read_only_use():
    assert not _hits('def f(n):\n    return open(COVERS_DIR / n, "rb").read()\n')


def test_same_code_in_other_dir_named_covers_py_is_flagged():
    src = "def store_cover(t, n):\n    os.replace(t, COVERS_DIR / n)\n"
    assert _hits(src, "app/routers/covers.py")
    assert _hits(src, "app/other/services/covers.py")
    assert not _hits(src, COVERS_REL)


def test_covers_py_rejects_writer_given_a_dest():
    src = "def helper(src, dest):\n    src.rename(dest)\n"
    assert _hits(src, COVERS_REL)
    assert not _hits(src, "app/routers/x.py")  # the stated limit


def test_string_replace_is_not_a_write():
    assert not _hits('def f():\n    return "a".replace("b", "c")\n', COVERS_REL)


def test_old_items_py_rename_shape_is_flagged():
    """G31: the shape T2 removed from items.py must turn the guard red."""
    src = (
        "async def confirm(isbn13, dest):\n"
        '    preview_path = covers.COVERS_DIR / f"preview_{isbn13}.jpg"\n'
        "    preview_path.rename(dest)\n"
    )
    hits = _hits(src, "app/routers/items.py")
    assert hits and hits[0][2] == "rename"
