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
    "<input type=\"hidden\" value=\"{{ item.media_type }}\">",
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
