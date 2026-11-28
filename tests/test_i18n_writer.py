"""The catalog writer (`scripts/i18n.py`) leaves Weblate's lines alone.

Weblate saves the `.po` files through translate-toolkit. If `make i18n` then
rewrites a line Weblate wrote, Weblate's next rebase conflicts and the
component locks. `tests/fixtures/i18n/weblate_messages.po` was written by
translate-toolkit 3.21.0 (`pypo`, `width=-1`; the fixture holds no string
with a `\n`, so its bytes are what Weblate's recommended `po_line_wrap = 65535`
writes too), from a catalog carved out of
`de/messages.po` plus two synthetic entries the real catalogs lack: a
`msgctxt` and a `#.` translator comment. No real msgid contains a newline, so
that case is absent. translate-toolkit is not a dependency: the fixture is
committed as bytes (G165).

Loading `scripts/i18n.py` patches Babel's `Catalog.mime_headers` for the whole
process. That is harmless here: the app reads `.mo` files through stdlib
`gettext`, never through Babel.
"""

import importlib.util
import shutil
from pathlib import Path

import pytest
from babel.messages.catalog import Catalog

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "i18n.py"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "i18n" / "weblate_messages.po"


def _load():
    spec = importlib.util.spec_from_file_location("i18n_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def i18n_script():
    return _load()


@pytest.fixture
def weblate_tree(tmp_path, monkeypatch, i18n_script):
    """A one-language, one-domain locale tree holding the Weblate fixture.

    `_extract` returns a template built from the fixture's own entries, so the
    test never depends on the app's current string set.
    """
    po = tmp_path / "de" / "LC_MESSAGES" / "messages.po"
    po.parent.mkdir(parents=True)
    shutil.copyfile(FIXTURE, po)
    source = i18n_script._read(po)

    def extract(domain):
        template = Catalog()
        for m in source:
            if m.id:
                template.add(m.id, None, m.locations, auto_comments=m.auto_comments,
                             flags=m.flags, context=m.context)
        return template

    monkeypatch.setattr(i18n_script, "ROOT", tmp_path)  # the scripts print paths relative to it
    monkeypatch.setattr(i18n_script, "LOCALES", tmp_path)
    monkeypatch.setattr(i18n_script, "LANGUAGES", ("de",))
    monkeypatch.setattr(i18n_script, "DOMAINS", {"messages": i18n_script.DOMAINS["messages"]})
    monkeypatch.setattr(i18n_script, "_extract", extract)
    return po


def test_a_weblate_written_catalog_survives_make_i18n(i18n_script, weblate_tree):
    i18n_script.update()
    i18n_script.compile_all()
    assert weblate_tree.read_bytes() == FIXTURE.read_bytes()
    assert weblate_tree.with_suffix(".mo").exists()


def test_compile_writes_only_the_mo(i18n_script, weblate_tree, monkeypatch):
    i18n_script.compile_all()
    mo = weblate_tree.with_suffix(".mo")
    before_mo = mo.read_bytes()
    # From the fixture, not the file: a writer that rewrote the .po on the
    # first compile would otherwise be compared against its own output.
    edited = FIXTURE.read_bytes().replace(b'msgstr "Verleihen"', b'msgstr "Ausleihen"')
    assert edited != FIXTURE.read_bytes()
    weblate_tree.write_bytes(edited)

    def no_po_writes(path, catalog):
        raise AssertionError(f"compile rewrote {path}")

    # Bytes alone would miss a rewrite that happens to reproduce them.
    monkeypatch.setattr(i18n_script, "_write_po", no_po_writes)
    i18n_script.compile_all()
    assert weblate_tree.read_bytes() == edited
    assert mo.read_bytes() != before_mo


@pytest.mark.parametrize("po", sorted((SCRIPT.parent.parent / "app" / "locales").glob("*/LC_MESSAGES/*.po")),
                         ids=lambda p: f"{p.parts[-3]}/{p.name}")
def test_the_committed_catalogs_are_the_writers_own_output(i18n_script, po):
    original = po.read_bytes()
    assert i18n_script._po_bytes(i18n_script._read(po), i18n_script._header_block(original)) == original


# --- check(): a stale .mo is advisory on a pull-request build -----------------

def _compiled(i18n_script):
    i18n_script.compile_all()


def _stale_mo(po):
    mo = po.with_suffix(".mo")
    mo.write_bytes(mo.read_bytes() + b"\0")
    return mo


def test_a_stale_mo_is_advisory_on_a_pull_request(i18n_script, weblate_tree, monkeypatch, capsys):
    _compiled(i18n_script)
    _stale_mo(weblate_tree)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    assert i18n_script.check() == 0
    out = capsys.readouterr().out
    assert "advisory:" in out and "is stale" in out
    assert "make i18n" not in out


def test_a_missing_mo_is_advisory_on_a_pull_request(i18n_script, weblate_tree, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    assert not weblate_tree.with_suffix(".mo").exists()
    assert i18n_script.check() == 0
    assert "advisory:" in capsys.readouterr().out


@pytest.mark.parametrize("event", [None, "push"])
def test_a_stale_mo_fails_outside_a_pull_request(i18n_script, weblate_tree, monkeypatch, capsys, event):
    _compiled(i18n_script)
    _stale_mo(weblate_tree)
    if event is None:
        monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    else:
        monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    assert i18n_script.check() == 1
    out = capsys.readouterr().out
    assert "is stale" in out and "advisory" not in out and "make i18n" in out


def test_a_missing_msgid_still_fails_on_a_pull_request(i18n_script, weblate_tree, monkeypatch):
    _compiled(i18n_script)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    real = i18n_script._extract

    def extract(domain):
        template = real(domain)
        template.add("A string the catalog lacks", None, [("app/templates/x.html", 1)])
        return template

    monkeypatch.setattr(i18n_script, "_extract", extract)
    assert i18n_script.check() == 1


def test_an_unknown_placeholder_still_fails_on_a_pull_request(i18n_script, weblate_tree, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    catalog = i18n_script._read(weblate_tree)
    catalog.add("Hello %(who)s", "Hallo %(oops)s", [("app/templates/x.html", 1)])
    weblate_tree.write_bytes(i18n_script._po_bytes(catalog, i18n_script._header_block(weblate_tree.read_bytes())))
    _compiled(i18n_script)
    assert i18n_script.check() == 1
    assert "msgstr" in capsys.readouterr().out
