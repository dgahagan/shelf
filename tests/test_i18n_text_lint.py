"""`make check-i18n` refuses text that is not marked for translation (scripts/i18n_text.py)."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("i18n_script", ROOT / "scripts" / "i18n.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def lint(script, tmp_path):
    """Write one file into an empty tree; return the lines the lint refuses."""
    def run(name, source):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        found = []
        for problem in script.check_text(tmp_path):
            file, line, _ = problem.split(":", 2)
            assert file == name
            found.append(int(line))
        return found
    return run


SCRIPT = "static/js/page.js"
PAGE = "app/templates/fragments/page.html"


@pytest.mark.parametrize("call", [
    "showToast('Library saved');",
    "setStatus('Saving…');",
    "alert(`It is ${n} days late`);",
    "if (!confirm('Delete ' + name + '?')) return;",
    "window.prompt('New password (min 8 characters):');",
    "showToast(d.message || 'Save failed', 'error');",
    "showToast(d.ok ? t('Saved') : 'Save failed');",
    "showToast(t('Moved {count}').replace('{count}', n) + ' items');",
    "showToast(`${ok ? 'All saved' : 'Not saved'}`);",
    "showToast(`${ok ? t('All saved') : 'Not saved'}`);",
    "showToast(`${n}${ok ? '' : 'Not saved'}`);",
    "showToast(`${t('Saved {n}').replace('{n}', n)} of them`);",
])
def test_a_bare_message_in_a_script_is_refused(lint, call):
    assert lint(SCRIPT, f"var ready = 1;\n{call}\n") == [2]


def test_a_message_on_a_later_line_is_refused_there(lint):
    assert lint(SCRIPT, "showToast(\n    d.message ||\n    'Save failed',\n    'error');\n") == [3]


@pytest.mark.parametrize("call", [
    "showToast(t('Save failed'), 'error');",
    "showToast(d.message);",
    "setStatus('film_choice');",
    "showToast(t('Moved {count} items').replace('{count}', n));",
    "showToast(self.plural(n, t('{count} item'), t('{count} items')), 'not shown');",
    "// showToast('Save failed')",
    "/* alert('Save failed') */",
    "el.className = 'text-sm font-bold';",
    "function setStatus(text, kind) { box.className = 'text-sm font-bold'; }",
    "showToast('Komga and RomM'); // i18n: ok — product names",
    "showToast(`${t('Saved now')}`);",
    "showToast(`${n}`);",
    "showToast(`${ok ? 'saved' : ''}`);",
    # A brace in a string does not end the placeholder.
    "showToast(`${t('Moved {count} items').replace('{count}', n)}`);",
])
def test_these_script_lines_pass(lint, call):
    assert lint(SCRIPT, call + "\n") == []


@pytest.mark.parametrize("html", [
    '<button hx-confirm="Delete?">x</button>',
    """<form data-confirm="Delete '{{ name }}'?">""",
    '<input placeholder="{% if saved %}Saved — leave blank{% else %}{{ _(\'Key\') }}{% endif %}">',
    '<a title="Open the shelf">x</a>',
    '<a aria-label="Open the shelf">x</a>',
    '<img alt="Cover of a book">',
    "<p>Board game details</p>",
    "<p>{{ _('Go to') }} Create credentials</p>",
    "<p>Don&rsquo;t do this</p>",
    # A `>` inside an attribute does not end the tag.
    """<b {% if n > 1 %}data-x="{{ '>' }}"{% endif %} x-show="a > b" title="Open the shelf">x</b>""",
])
def test_bare_words_in_a_template_are_refused(lint, html):
    assert lint(PAGE, f"<div>\n{html}\n</div>\n") == [2]


@pytest.mark.parametrize("html, lines", [
    ("<p>Board\n   game</p>", [1]),
    ("<p>\n  Board\n\n  game</p>", [2]),
    ("<p>Board  game</p>", [1]),
    ("<p>Board&nbsp;game</p>", [1]),
    ("<p>Board\n   game details here</p>", [1, 2]),
    ("<p>Board\n   game details</p>", [1, 2]),  # the middle word is in both pairs
    ("<p>'Board\n   game'</p>", [1]),
    ("<p>{{ _('Go to') }} Board\n   game</p>", [1]),
    ('<a class="x"\n   title="Board\n   game">x</a>', [2]),  # where the attribute starts
])
def test_two_words_on_two_lines_or_wide_apart_are_refused(lint, html, lines):
    assert lint(PAGE, html + "\n") == lines


@pytest.mark.parametrize("between", [
    "{{ x }}", " {{ x }} ", "\n{{ x }}\n", " {{ x }}\n  ", " {% if x %} ", "\n{% if x %}\n", " {# x #} ", "\n  {# x #} ",
])
@pytest.mark.parametrize("html", ["<p>Board%sgame</p>", '<a title="Board%sgame">x</a>'])
def test_jinja_keeps_two_words_apart(lint, html, between):
    assert lint(PAGE, html % between + "\n") == []


def test_jinja_beside_an_attribute_hides_nothing(lint):
    assert lint(PAGE, '<a title={{ x }} hx-confirm="Delete?">x</a>\n') == [1]
    assert lint(PAGE, '<a {% if x %}title="Board game"{% endif %}>x</a>\n') == [1]


def test_a_marker_may_be_on_the_line_of_the_second_word(lint):
    marker = " {# i18n: ok — a name #}"
    assert lint(PAGE, f"<p>Board\n   game{marker}</p>\n") == []
    assert lint(PAGE, f"<p>Board\n   game</p>\n{marker}\n") == [1]


def test_a_marker_on_the_first_line_covers_only_the_pair_that_starts_there(lint):
    assert lint(PAGE, "<p>{# i18n: ok — a name #}Board\n   game details</p>\n") == [2]


@pytest.mark.parametrize("html", [
    '<a hx-confirm={% if x %}"Delete?"{% else %}"Remove?"{% endif %}>x</a>',
    """<a hx-confirm={% if x %}"{{ _('Delete?') }}"{% else %}"Remove?"{% endif %}>x</a>""",
    """<a hx-confirm={# why #} 'Delete?'>x</a>""",
    '<a title={% if x %}"Board game"{% endif %}>x</a>',
])
def test_jinja_before_the_quote_of_an_attribute_hides_nothing(lint, html):
    assert lint(PAGE, html + "\n") == [1]


@pytest.mark.parametrize("html", [
    "{{ title or 'Untitled' }}",
    "{{ 'scans' if n > 1 else 'copies' }}",
    "{{ _('Scan') if n == 1 else 'scans' }}",
    "{{ (x and 'Untitled')|upper }}",
    "{{ x|default('No title') }}",
    "{{ x|d('Untitled') }}",
    "{{ _('Total') ~ ' items' }}",
    "{{ name + ' items' }}",
    "<a title=\"{{ 'Open' if a else 'Shut' }}\">x</a>",
    "<a title={{ x or 'Untitled' }}>x</a>",
    "<a hx-confirm=\"{{ question or 'Delete?' }}\">x</a>",
    # Quotes inside earlier Jinja do not end the attribute that holds it.
    """<a class="{{ 'a' if x == "b" }}" title="{{ 'Open' }}">x</a>""",
    "<style>b {}</style><!-- c -->{{ 'Untitled' }}",
])
def test_one_word_that_an_expression_shows_is_refused(lint, html):
    assert lint(PAGE, f"<div>\n{html}\n</div>\n") == [2]


@pytest.mark.parametrize("html", [
    "<style>b { color: {{ 'red' }}; }</style>",
    "<script>var x = {{ 'two words' }};</script>",
    "<style>{% call f('two words') %}{% endcall %}</style>",
    "<!-- {{ 'two words' }} -->",
    "<a class=\"{{ 'text sm' if a }}\">x</a>",
    "<input value=\"{{ 'SHF' }}\">",
    "<input value={{ 'SHF' }} class=\"{{ f('two words') }}\">",
    "<option {{ 'selected' if a }}>x</option>",
    "{{ x|replace('a b', 'c') }}",
    "{{ 'one two' == a }}",
    "{{ x if a == 'one two' }}",
    "{{ d['one two'] }}",
    "{{ _('Untitled') }}",
    "{{ x or _('Untitled') }}",
    "{{ x or '—' }}",
    "{{ x or 'Untitled' }} {# i18n: ok — a name #}",
    "{{ x or\n   'Untitled' }} {# i18n: ok — a name #}",
])
def test_these_expressions_pass(lint, html):
    assert lint(PAGE, html + "\n") == []


@pytest.mark.parametrize("html", [
    "{{ section('Moved here') }}",
    "{{ row(line, note='no copy record') }}",
    "{{ row(line, '' if line.copies else 'no copy record') }}",
    "{% call section('found', 'Nothing confirmed yet.') %}x{% endcall %}",
    "{%- call(line) section('found', heading='Moved here', empty='Nothing here') -%}x{% endcall %}",
    "<a title=\"{{ label('Moved here') }}\">x</a>",
])
def test_two_words_handed_to_a_macro_are_refused_once(lint, html):
    assert lint(PAGE, f"<div>\n{html}\n</div>\n") == [2]


@pytest.mark.parametrize("html", [
    "{{ section('found') }}",
    "{{ section(_('Moved here')) }}",
    "{{ ngettext('one more copy', 'some more copies', n) }}",
    "{% call section('found', _('Nothing confirmed yet.')) %}{{ _('Moved here') }}{% endcall %}",
    "{% if section('Moved here') %}{% endif %}",
])
def test_these_calls_pass(lint, html):
    assert lint(PAGE, html + "\n") == []


def test_an_attribute_is_reported_on_its_own_line(lint):
    assert lint(PAGE, '<button type="button"\n        class="a b c"\n        hx-confirm="Delete?">x</button>\n') == [3]


@pytest.mark.parametrize("html", [
    """<form data-confirm="{{ _("Delete '%(name)s'?", name=name) }}">""",
    "<p>{{ _('Board game details') }}</p>",
    "<p>Shelf</p>",
    "<p>BoardGameGeek</p>",
    "{# Board game details #}",
    "<!-- Board game details -->",
    "<script>var words = 'board game details';</script>",
    "<style>/* board game details */</style>",
    """<b :title="open ? 'board game' : 'no board game'" class="two words">x</b>""",
    "<p>Edit API key {# i18n: ok — a menu on another site #}</p>",
    '<a title="Edit API key"\n   {# i18n: ok — a menu on another site #}\n   href="#">x</a>',
])
def test_these_template_lines_pass(lint, html):
    assert lint(PAGE, html + "\n") == []


@pytest.mark.parametrize("html", [
    "{{ media_types.get(item.media_type, item.media_type) }}",
    "{{ music_media_types.get(item.media_type) }}",
    "{{ media_types[item.media_type] }}",
    "{{ item.media_type }}",
    "{{ item['media_type'] }}",
    "{{ candidate.media_type|replace('_', ' ')|title }}",
    "{{ item.media_type or '—' }}",
    "{{ _('Type:') }} {{ item.media_type }}",
    "{{ _('Type:') ~ item.media_type }}",
    "{{ _('%(kind)s from %(where)s', kind=item.media_type, where=where) }}",
    "{{ item_card(item, media_types[item.media_type]) }}",
    "{% for key, label in media_types.items() %}<option value=\"{{ key }}\">{{ label }}</option>{% endfor %}",
    "{% for key, label in music_media_types.items() %}{{ key }}{% endfor %}",
    "{% for label in media_types.values() %}{{ label }}{% endfor %}",
    "{{ media_type }}",
    "{{ media_types.book }}",
    # The fallback is for the code that was looked up, and for no other.
    "{{ _(media_types[a.media_type]) if a.media_type in media_types else b.media_type }}",
    "{{ media_types[a.media_type] if a.media_type in media_types else a.media_type }}",
    "{{ (_(media_types[a.media_type]) if a.media_type in media_types else '') ~ a.media_type }}",
])
def test_an_untranslated_media_type_is_refused(lint, html):
    assert lint(PAGE, f"<p>\n{html}\n</p>\n") == [2]


@pytest.mark.parametrize("html", [
    "{{ _(media_types[item.media_type]) if item.media_type in media_types else item.media_type }}",
    "{{ (_(media_types[m.media_type]) if m.media_type in media_types else m.media_type) }}",
    "{{ _(media_types[item.media_type]) if item.media_type in media_types else (item.media_type or '—') }}",
    "{{ _(media_types[r.media_type]) if r.media_type in media_types else r.media_type|replace('_', ' ')|title }}",
    "{{ _(music_media_types[i.media_type]) if i.media_type in music_media_types else i.media_type }}",
    "{{ _(media_type_labels.get(row.media_type, row.media_type)) }}",
    "{{ media_types|length }}",
    "{{ type_name(row.media_type) }}",
    "{% for key, label in media_types.items() %}<option value=\"{{ key }}\">{{ _(label) }}</option>{% endfor %}{{ label }}",
    "{% for label in media_types.values() %}{{ _(label) }}{% endfor %}",
    "{{ _(media_types[media_type]) if media_type in media_types else media_type }}",
    "<input type=\"hidden\" value=\"{{ item.media_type }}\">",
    "<input type=\"hidden\" value=\"{{ media_type }}\">",
    "{% if item.media_type == 'dvd' %}{{ _('Film') }}{% endif %}",
    "{{ item.media_type }} {# i18n: ok — the raw code is what this page is about #}",
])
def test_these_media_types_pass(lint, html):
    assert lint(PAGE, f"<p>{html}</p>\n") == []


@pytest.mark.parametrize("name, line", [
    (SCRIPT, "showToast('Save failed'); // i18n: ok"),
    (SCRIPT, "showToast('Save failed'); /* i18n: ok — */"),
    (SCRIPT, "showToast('Save failed'); /* i18n: ok — */ doNext();"),
    (PAGE, "<p>Edit API key</p> {# i18n: ok — #}"),
    (PAGE, "<p>Edit API key {# i18n: ok — #}</p>"),
    (PAGE, "<p>Edit API key</p> <!-- i18n: ok -->"),
])
def test_a_marker_without_a_reason_is_refused(lint, name, line):
    assert lint(name, line + "\n") == [1, 1]  # the marker, and the text it does not cover


def test_the_check_fails_on_a_pull_request_too(script, tmp_path, monkeypatch, capsys):
    page = tmp_path / PAGE
    page.parent.mkdir(parents=True)
    page.write_text("<p>Board game details</p>\n", encoding="utf-8")
    monkeypatch.setattr(script, "ROOT", tmp_path)
    monkeypatch.setattr(script, "DOMAINS", {})
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    assert script.check() == 1
    out = capsys.readouterr().out
    assert out == (f"{PAGE}:1: 'Board game details': mark it for translation, "
                   "or add `i18n: ok — <reason>`\n")  # no hint to run `make i18n`: that mends nothing here

    page.write_text("<p>{{ _('Board game details') }}</p>\n", encoding="utf-8")
    assert script.check() == 0


def test_the_app_has_no_unmarked_text(script):
    assert script.check_text(ROOT) == []


PYTHON = "app/routers/page.py"


@pytest.mark.parametrize("line", [
    'return HTMLResponse("Nothing was saved")',
    'return HTMLResponse("A failure")',
    'return HTMLResponse("<p class=\'a b\'>Nothing <b>was</b> saved here</p>", status_code=404)',
    'return HTMLResponse(content="Nothing was saved")',
    'headers = _toast_header("Book saved")',
    'headers = common._toast_header("Book saved", "success")',  # through a module (G161)
    'return _refusal("Nothing was saved")',
    'return _refuse("Nothing was saved")',
    'return self.refuse("Nothing was saved")',
    'return _not_found("No such book")',
    'return _assist_message("No such book")',
    'return _bulk_refusal("No such book")',
    'raise HTTPException(status_code=404, detail="No such book")',
    'raise HTTPException(404, detail="No such book")',
    'raise HTTPException(404, "No such book")',
    'return {"ok": False, "message": "No such book"}',
    'return {"error": "No such book"}',
    'return {"notice": "No such book"}',
    'return {"note": "No such book"}',
    'rows.append({"title": title, "reason": "No such book"})',
    'return {"search_note": "No such book"}',
    'raise AuditError("No such book")',
    'raise LocationError("No such book")',
    'raise KomgaError("No such book") from exc',
    'raise KavitaError("No such book") from None',
    'raise romm_client.RomMError("No such book")',
    'raise ArchiveError("No such book")',
    'raise RestoreRefused("No such book")',
    'raise VisionError("No such book")',
    'raise ItemValueError("No such book")',
    # One word is enough beside a value.
    'return {"message": f"Saved {name}"}',
    'return {"message": f"{n} books"}',
    'return {"message": "%s books" % n}',
    'return {"message": "Saved: %(title)s" % {"title": title}}',
    'return {"message": "{} books saved".format(n)}',
    'return {"message": "No such book" if gone else i18n.gettext("Saved")}',
    'return {"message": i18n.gettext("Saved") if ok else (first or "No such book")}',
    'return {"message": problem or "No such book"}',
    'return {"message": i18n.gettext("Saved") + " for you alone"}',
    'return {"message": f"{\'No such book\' if gone else name}"}',
])
def test_a_bare_message_in_python_is_refused(lint, line):
    assert lint(PYTHON, f"def answer():\n    {line}\n") == [2]


def test_a_variable_is_followed_to_its_text(lint):
    assert lint(PYTHON, 'def answer():\n    text = "Saved"\n    if gone:\n        text = "No such book"\n'
                        '    return {"message": text}\n') == [4]
    assert lint(PYTHON, 'GONE = "No such book"\n\n\ndef answer():\n    return {"message": GONE}\n') == [1]
    # The name of another function's variable is not this one's.
    assert lint(PYTHON, 'def one():\n    text = "No such book"\n    log(text)\n\n\n'
                        'def two(text):\n    return {"message": text}\n') == []


def test_a_new_error_built_on_a_shown_one_is_covered(lint):
    assert lint(PYTHON, "class InvalidShelf(ItemValueError):\n    pass\n\n\nclass Taken(InvalidShelf):\n    pass\n\n\n"
                        'def check():\n    raise Taken("No such shelf")\n') == [10]
    assert lint(PYTHON, 'class Other(ValueError):\n    pass\n\n\nraise Other("No such shelf")\n') == []


@pytest.mark.parametrize("line", [
    'return {"message": i18n.gettext("Saved %(n)s books") % {"n": n}}',
    'return {"message": i18n.ngettext("%(n)s book saved", "%(n)s books saved", n) % {"n": n}}',
    'return {"message": i18n.pgettext("last run", "Not run yet")}',
    'return {"message": N_("No such book")}',
    'return {"message": NC_("shelf", "No such book")}',
    'return {"message": i18n.gettext(_REFUSED)}',
    'return {"message": "saved"}',  # a lone word is mostly a code
    'return {"status": "not found"}',
    'return {"message": f"{first} {second}"}',
    'return {"message": "%(first)s %(second)s" % names}',
    'return {"message": titles["one two"]}',
    'return HTMLResponse("<div class=\'one two\'></div>")',
    'logger.warning("No such book")',
    'raise ValueError("No such book")',
    'raise HTTPException(status_code=404)',
    'return {"message": "No such book"}  # i18n: ok — read by a program',
    'return {"message": "No such "\n            "book"}  # i18n: ok — read by a program',
])
def test_these_python_lines_pass(lint, line):
    assert lint(PYTHON, f"def answer():\n    {line}\n") == []


def test_a_python_marker_needs_a_reason(lint):
    assert lint(PYTHON, 'return {"message": "No such book"}  # i18n: ok\n') == [1, 1]


def test_the_api_answers_in_english(lint):
    """By its path: a page's module of the same name is still read (G88)."""
    source = 'raise HTTPException(404, detail="No such book")\n'
    assert lint("app/routers/api_v1.py", source) == []
    assert lint("app/services/api_v1.py", source) == [1]
