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
import itertools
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
    written = i18n_script._po_bytes(i18n_script._read(po), i18n_script._header_block(original))
    # Not `assert written == original`: pytest then compares two whole catalogs,
    # which takes minutes for each file and looks like a hang on GitHub.
    if written != original:
        pytest.fail(_first_difference(po, original, written), pytrace=False)


def _first_difference(po, original, written):
    """One line that says where the file and the writer part ways, and what to do."""
    pairs = itertools.zip_longest(original.split(b"\n"), written.split(b"\n"), fillvalue=b"(end of file)")
    number, (have, want) = next((n, p) for n, p in enumerate(pairs, 1) if p[0] != p[1])
    column = next((i for i, (a, b) in enumerate(zip(have, want)) if a != b), min(len(have), len(want)))
    # Cut after repr(), which turns one Chinese character into twelve.
    have, want = (repr(line[max(column - 20, 0):])[:120] for line in (have, want))
    return (f"{po.parts[-3]}/{po.name} line {number}, byte {column + 1}: {have}, the writer has {want}. "
            "Run `python scripts/i18n.py update` and commit the .po files")


PO = Path("app/locales/zh_Hans/LC_MESSAGES/messages.po")


def test_the_first_difference_is_short_and_names_the_line():
    lines = [b"#: a.py:%d" % n for n in range(20_000)]
    edited = b"\n".join(lines[:7] + [b"x" * 5_000] + lines[8:])
    message = _first_difference(PO, edited, b"\n".join(lines))
    assert message.startswith("zh_Hans/messages.po line 8, byte 1: b'xxx") and "b'#: a.py:7'" in message
    assert "i18n.py update" in message and len(message) < 500


@pytest.mark.parametrize("have, want", [("一", "二"), ("", "二"), ("一", "")])
def test_two_long_lines_that_differ_late_are_shown_where_they_differ(have, want):
    same = "书" * 400
    message = _first_difference(PO, (same + have).encode(), (same + want).encode())
    shown_have, shown_want = message.split(": ", 1)[1].split(". Run ")[0].split(", the writer has ")
    assert shown_have != shown_want
    assert len(message) < 500


def test_a_file_that_ends_early_says_so():
    assert "(end of file)" in _first_difference(PO, b"a", b"a\nb")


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


# --- book-language names are filled from CLDR ---------------------------------

def _lang_tree(i18n_script, monkeypatch, tmp_path, lang, entries):
    """A one-language tree whose template holds `entries`: (msgid, msgstr, context)."""
    template = Catalog()
    for msgid, _, ctx in entries:
        template.add(msgid, None, [("app/x.py", 1)], context=ctx)
    po = tmp_path / lang / "LC_MESSAGES" / "messages.po"
    po.parent.mkdir(parents=True)
    seeded = Catalog(locale=lang, domain="messages", fuzzy=False)
    for msgid, msgstr, ctx in entries:
        seeded.add(msgid, msgstr, [("app/x.py", 1)], context=ctx)
    po.write_bytes(i18n_script._po_bytes(seeded))
    monkeypatch.setattr(i18n_script, "ROOT", tmp_path)
    monkeypatch.setattr(i18n_script, "LOCALES", tmp_path)
    monkeypatch.setattr(i18n_script, "LANGUAGES", (lang,))
    monkeypatch.setattr(i18n_script, "DOMAINS", {"messages": i18n_script.DOMAINS["messages"]})
    monkeypatch.setattr(i18n_script, "_extract", lambda domain: template)
    return po


def test_empty_language_names_are_filled_and_translators_win(i18n_script, monkeypatch, tmp_path):
    po = _lang_tree(i18n_script, monkeypatch, tmp_path, "de", [
        ("Catalan", "", None),
        ("German", "Teutonisch", None),
        ("Catalan", "", "other"),
        ("Not a language", "", None),
    ])
    i18n_script.update()
    got = {(m.id, m.context): m.string for m in i18n_script._read(po) if m.id}
    assert got[("Catalan", None)] == "Katalanisch"
    assert got[("German", None)] == "Teutonisch"
    assert got[("Catalan", "other")] == ""
    assert got[("Not a language", None)] == ""
    assert not any(m.fuzzy for m in i18n_script._read(po))


def test_a_filled_name_is_capitalised(i18n_script, monkeypatch, tmp_path):
    po = _lang_tree(i18n_script, monkeypatch, tmp_path, "it", [("Catalan", "", None)])
    i18n_script.update()
    assert i18n_script._read(po).get("Catalan").string == "Catalano"


def test_a_script_name_is_matched_by_code(i18n_script, monkeypatch, tmp_path):
    po = _lang_tree(i18n_script, monkeypatch, tmp_path, "de",
                    [("Chinese (Traditional)", "", None)])
    i18n_script.update()
    assert i18n_script._read(po).get("Chinese (Traditional)").string == "Chinesisch (traditionell)"


def test_a_second_update_is_byte_identical(i18n_script, monkeypatch, tmp_path):
    po = _lang_tree(i18n_script, monkeypatch, tmp_path, "de", [("Catalan", "", None)])
    i18n_script.update()
    first = po.read_bytes()
    i18n_script.update()
    assert po.read_bytes() == first


@pytest.mark.parametrize("lang", ["de", "fr", "it", "nl", "pl", "zh_Hans"])
def test_every_book_language_is_named_in_each_committed_catalog(i18n_script, lang):
    from app.services.national import BOOK_LANGS
    catalog = i18n_script._read(i18n_script.LOCALES / lang / "LC_MESSAGES" / "messages.po")
    empty = [n for n in BOOK_LANGS.values() if not (catalog.get(n) and catalog.get(n).string)]
    assert empty == []


def test_a_filled_blank_fuzzy_name_reaches_the_compiled_lookup(i18n_script, monkeypatch, tmp_path):
    """A blank entry carrying `fuzzy` must come out translated in the .mo, not omitted."""
    import gettext
    import io

    from babel.messages.mofile import write_mo

    template = Catalog()
    template.add("Catalan", None, [("app/x.py", 1)])
    catalog = Catalog(locale="de", domain="messages", fuzzy=False)
    message = catalog.add("Catalan", "", [("app/x.py", 1)])
    message.flags.add("fuzzy")
    monkeypatch.setattr(i18n_script, "_extract", lambda domain: template)
    catalog.update(template, no_fuzzy_matching=True)
    assert catalog.get("Catalan").fuzzy
    i18n_script._fill_language_names(catalog, "de")
    assert not catalog.get("Catalan").fuzzy
    buf = io.BytesIO()
    write_mo(buf, catalog)
    buf.seek(0)
    assert gettext.GNUTranslations(buf).gettext("Catalan") == "Katalanisch"


def _plural_catalog(locale, plural, entries):
    catalog = Catalog(locale=locale, domain="messages")
    for msgid, strings in entries:
        catalog.add(msgid, strings)
    return catalog


def _lookup(i18n_script, catalog):
    import gettext
    import io

    return gettext.GNUTranslations(io.BytesIO(i18n_script._mo_bytes(catalog)))


def test_an_empty_plural_reads_english_in_a_one_form_locale(i18n_script):
    catalog = _plural_catalog("zh_Hans", 0, [(("%(n)s page", "%(n)s pages"), ("", ""))])
    t = _lookup(i18n_script, catalog)
    assert t.ngettext("%(n)s page", "%(n)s pages", 2) == "%(n)s pages"
    assert t.ngettext("%(n)s page", "%(n)s pages", 1) == "%(n)s page"


def test_a_half_filled_plural_is_left_out_and_reads_english(i18n_script):
    catalog = _plural_catalog("de", 2, [(("%(n)s book", "%(n)s books"), ("%(n)s Buch", ""))])
    t = _lookup(i18n_script, catalog)
    assert "%(n)s book" not in t._catalog
    assert t.ngettext("%(n)s book", "%(n)s books", 1) == "%(n)s book"
    assert t.ngettext("%(n)s book", "%(n)s books", 2) == "%(n)s books"


def test_a_full_plural_translates_and_an_empty_singular_stays_english(i18n_script):
    catalog = _plural_catalog("de", 2, [
        (("%(n)s book", "%(n)s books"), ("%(n)s Buch", "%(n)s Buecher")),
        ("Shelf", ""),
    ])
    t = _lookup(i18n_script, catalog)
    assert t.ngettext("%(n)s book", "%(n)s books", 1) == "%(n)s Buch"
    assert t.ngettext("%(n)s book", "%(n)s books", 2) == "%(n)s Buecher"
    assert t.gettext("Shelf") == "Shelf"


def test_compiling_does_not_change_the_input_catalog(i18n_script):
    catalog = _plural_catalog("de", 2, [(("%(n)s book", "%(n)s books"), ("%(n)s Buch", ""))])
    before = [(m.id, m.string) for m in catalog]
    i18n_script._mo_bytes(catalog)
    assert [(m.id, m.string) for m in catalog] == before
    assert catalog.get(("%(n)s book", "%(n)s books")) is not None
