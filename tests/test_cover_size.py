"""Native SSR/security contracts plus a finite Node DOM/storage model.

The model's trusted-event flag is input, not real keyboard/HTMX/browser proof.
PR261 intentionally has no owner/session confirmation protocol or save status.
"""

from gettext import GNUTranslations
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import quote

from babel.messages.catalog import Catalog
from babel.messages.mofile import write_mo
from fastapi.testclient import TestClient
from jinja2 import Environment, FileSystemLoader
import pytest
from starlette.requests import Request

from tests.conftest import _insert_item

ROOT = Path(__file__).resolve().parents[1]
PERCENTAGES = (50, 60, 70, 80, 90, 100, 120, 140, 160, 180, 200)


def _key(account="17", mount=""):
    return f"shelf.coverSize.v2:{quote(mount, safe='~()*!.' + chr(39) + '-')}:u:{account}"


def _run(scenario, *, account="17", mount="", stored="100", entries=None, absent=False, **options):
    saved = {} if absent or not isinstance(mount, str) else {_key(account, mount): stored}
    options = {"account": account, "mount": mount, "entries": {**saved, **(entries or {})}, **options}
    result = subprocess.run(
        ["node", str(ROOT / "tests/cover_size_model.js")],
        input=json.dumps({"options": options, "source": (ROOT / "static/js/cover-size.js").read_text(), "scenario": scenario}),
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("percentage", PERCENTAGES)
def test_every_saved_percentage_restores_without_initial_writes(percentage):
    result = _run("console.log(JSON.stringify({scale: scale(), values: values(), ledger}));", stored=str(percentage))
    assert float(result["scale"]) == percentage / 100
    assert result["values"] == [str(PERCENTAGES.index(percentage))] * 2
    assert result["ledger"] == [["get", _key()]]


@pytest.mark.parametrize("position,percentage", enumerate(PERCENTAGES))
def test_every_native_slider_step_updates_percent_label_and_saves_only_its_account(position, percentage):
    result = _run(f"""
        nativeChange({position}); nativeChange({position}, 'change');
        console.log(JSON.stringify({{scale: scale(), values: values(), sets: sets(),
            outputs: doc.roots.map(root => root.querySelector('output').value),
            spoken: doc.roots.map(root => input(root).getAttribute('aria-valuetext'))}}));
    """)
    assert float(result["scale"]) == percentage / 100
    assert result["values"] == [str(position)] * 2
    assert result["outputs"] == result["spoken"] == [f"{percentage}%"] * 2
    assert result["sets"] == ([] if percentage == 100 else [["set", _key(), str(percentage)]])


@pytest.mark.parametrize("raw", (None, "", "050", "100 ", "1e2", "101", "null", "NaN", "Infinity", "-50", "9" * 4096, 100))
def test_malformed_storage_defaults_without_repair_writes(raw):
    assert _run("console.log(JSON.stringify({scale: scale(), ledger}));", stored=raw) == {"scale": "1", "ledger": [["get", _key()]]}


def test_absent_storage_keeps_native_default_and_does_not_delete_legacy_or_foreign_keys():
    entries = {"shelf.coverSize.v1": "200", _key("18"): "50", _key("17", "/other"): "180"}
    result = _run("console.log(JSON.stringify({scale: scale(), ledger, entries: Object.fromEntries(entries)}));", absent=True, entries=entries)
    assert result == {"scale": "1", "ledger": [["get", _key()]], "entries": entries}


@pytest.mark.parametrize("value,expected", [("NaN", 5), ("Infinity", 5), ("-Infinity", 5), ("-1", 0), ("11", 10), ("8.6", 9)])
def test_invalid_or_outside_native_position_is_bounded(value, expected):
    result = _run(f"nativeChange({value}); console.log(JSON.stringify({{scale: scale(), values: values()}}));", stored="60")
    assert float(result["scale"]) == PERCENTAGES[expected] / 100
    assert result["values"] == [str(expected)] * 2


def test_unique_labels_htmx_replacement_and_repeated_script_evaluation_do_not_duplicate_handlers():
    result = _run("""
        nativeChange(10); nativeChange(10, 'change'); run(); run();
        const old = doc.roots[0]; doc.roots[0] = control();
        emit('htmx:afterSwap', old); emit('htmx:oobAfterSwap', old); run();
        input(old).valueAsNumber = 0; emit('input', input(old));
        console.log(JSON.stringify({values: values(), sets: sets(),
            ids: doc.roots.map(root => [input(root).id, root.querySelector('label').htmlFor,
                root.querySelector('output').htmlFor, input(root).getAttribute('aria-describedby')]),
            listeners: Object.values(listeners).map(rows => rows.length)}));
    """)
    assert result["values"] == ["10"] * 2 and result["sets"] == [["set", _key(), "200"]]
    assert all(count == 1 for count in result["listeners"])
    assert len({row[0] for row in result["ids"]}) == 2
    for identity, label, output, note in result["ids"]:
        assert identity == label == output and note == identity + "-note"


@pytest.mark.parametrize("account,mount", [(None, ""), ("0", ""), ("01", ""), ("9223372036854775808", ""), ("17", None), ("17", "//bad?key")])
def test_invalid_identity_never_reads_or_writes_storage_but_slider_works(account, mount):
    assert _run("nativeChange(0); console.log(JSON.stringify({scale: scale(), ledger}));", account=account, mount=mount) == {"scale": "0.5", "ledger": []}


@pytest.mark.parametrize("account,mount", [("17", ""), ("18", ""), ("17", "/ingress/test"), ("9007199254740993", "/shelf-a")])
def test_native_document_account_and_mount_have_independent_existing_v2_keys(account, mount):
    entries = {_key("17"): "50", _key("18"): "200", _key("17", "/ingress/test"): "140",
               _key("9007199254740992", "/shelf-a"): "60", _key("9007199254740993", "/shelf-a"): "180"}
    result = _run("nativeChange(7); console.log(JSON.stringify({ledger, entries: Object.fromEntries(entries)}));",
                  account=account, mount=mount, entries=entries)
    key = _key(account, mount)
    assert result["ledger"] == [["get", key]] + ([] if entries[key] == "140" else [["set", key, "140"]])
    assert result["entries"] == {**entries, key: "140"}


def test_original_document_key_is_not_rebound_by_fragments_and_there_is_no_history_protocol():
    result = _run("""
        doc.documentElement.setAttribute('data-cover-size-account', '18');
        doc.documentElement.setAttribute('data-cover-size-mount', '/other');
        windowEvent('pagehide', {}); windowEvent('pageshow', {persisted:true});
        nativeChange(10, 'input', {isTrusted:false});
        nativeChange(10, 'input', {defaultPrevented:true});
        emit('htmx:afterSwap', doc.roots[0]); nativeChange(7);
        console.log(JSON.stringify({ledger, windowListeners, forbidden}));
    """)
    assert result == {"ledger": [["get", _key()], ["set", _key(), "140"]], "windowListeners": {}, "forbidden": []}


@pytest.mark.parametrize("failure", ("getterFailure", "readFailure", "writeFailure"))
def test_storage_securityerror_is_silent_and_keeps_current_page_slider_usable(failure):
    result = _run("""
        nativeChange(8); nativeChange(8, 'change'); emit('htmx:afterSwap', doc.roots[0]);
        console.log(JSON.stringify({scale: scale(), values: values(), enabled: !input().disabled, sets: sets()}));
    """, **{failure: True})
    assert result == {"scale": "1.6", "values": ["8"] * 2, "enabled": True,
                      "sets": [] if failure == "getterFailure" else [["set", _key(), "160"]]}


def test_deferred_dom_ready_enhances_without_extra_reads_or_handlers():
    result = _run("emit('DOMContentLoaded', doc); run(); console.log(JSON.stringify({scale: scale(), values: values(), ledger}));",
                  stored="180", loading=True)
    assert result == {"scale": "1.8", "values": ["9"] * 2, "ledger": [["get", _key()]]}


class _Markup(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.nodes = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.nodes.append((tag, dict(attrs)))


@pytest.mark.parametrize("fixture,user", [("admin_client", "admin_user"), ("editor_client", "editor_user"), ("viewer_client", "viewer_user")])
@pytest.mark.parametrize("mount", ["", "/ingress/test"])
def test_native_browse_ssr_has_real_account_mount_label_csp_and_no_preference_api(fixture, user, request, db, monkeypatch, mount):
    from app.main import app, templates

    client, actor = request.getfixturevalue(fixture), request.getfixturevalue(user)
    monkeypatch.setattr("app.config.BASE_PATH", mount)
    monkeypatch.setitem(templates.env.globals, "base_path", mount)
    _insert_item(db, title="Native sizing item", isbn=None)
    db.commit()
    before = tuple(db.iterdump())
    # Native ingress strips the URL prefix; it does not populate ASGI root_path.
    # The mount is Shelf's configured base_path, not a transport/proxy identity.
    mounted = TestClient(app, base_url="https://testserver")
    mounted.cookies.update(client.cookies)
    mounted.headers.update(client.headers)
    try:
        response = mounted.get("/browse?account=999&mount=/other")
        assert response.status_code == 200
        nodes = _Markup(response.text).nodes
        shell = next(attrs for tag, attrs in nodes if tag == "html")
        assert shell["data-cover-size-account"] == str(actor["id"]) and shell["data-cover-size-mount"] == mount
        assert len([attrs for _, attrs in nodes if "data-cover-size-control" in attrs]) == 1
        assert any(attrs.get("src") == mount + "/static/js/cover-size.js" for _, attrs in nodes)
        assert not any("data-browse-cover-size" in attrs for tag, attrs in nodes if tag == "table")
        assert "script-src 'self'" in response.headers["content-security-policy"] and "'unsafe-eval'" not in response.headers["content-security-policy"]
        assert mounted.get("/api/ui/cover-size-owner").status_code == 404
        assert not any(getattr(route, "path", "") == "/api/ui/cover-size-owner" for route in app.routes)
        assert tuple(db.iterdump()) == before
    finally:
        mounted.close()


def test_native_browse_still_requires_a_current_session(client, viewer_user, viewer_client, db):
    db.execute("UPDATE users SET token_version = token_version + 1 WHERE id = ?", (viewer_user["id"],))
    db.commit()
    assert viewer_client.get("/browse", follow_redirects=False).status_code == 303
    client.cookies.clear()
    assert client.get("/browse?account=1", headers={"Authorization": "Bearer synthetic"}, follow_redirects=False).status_code == 303


@pytest.mark.parametrize("account", [9007199254740993, 9223372036854775807])
def test_native_html_attrs_block_keeps_large_id_text_and_escapes_mount(account):
    env = Environment(loader=FileSystemLoader(ROOT / "app/templates"), autoescape=True)
    template = env.get_template("browse.html")
    request = Request({"type": "http", "path": "/browse", "headers": [], "root_path": "/not-the-configured-mount"})
    attributes = "".join(template.blocks["html_attrs"](template.new_context({"user": {"id": account}, "request": request, "base_path": '/probe"<&'})))
    (node,) = _Markup("<html" + attributes + ">").nodes
    assert node[1] == {"data-cover-size-account": str(account), "data-cover-size-mount": '/probe"<&'}


@pytest.mark.parametrize("newstyle", [False, True])
def test_control_escapes_real_translations_and_never_submits_preferences(newstyle):
    catalog = Catalog(locale="it")
    source = (ROOT / "app/templates/fragments/cover_size_control.html").read_text()
    for label in re.findall(r"_\('([^']+)'\)", source):
        catalog.add(label, '<probe data-untrusted="yes"> & ' + label)
    stream = BytesIO()
    write_mo(stream, catalog)
    stream.seek(0)
    env = Environment(loader=FileSystemLoader(ROOT / "app/templates"), autoescape=True, extensions=["jinja2.ext.i18n"])
    env.install_gettext_translations(GNUTranslations(stream), newstyle=newstyle)
    markup = _Markup(env.get_template("fragments/cover_size_control.html").render())
    assert not any(tag in {"probe", "script", "form", "a", "button"} for tag, _ in markup.nodes)
    assert all(not {"name", "form", "style", "id"} & attrs.keys() for _, attrs in markup.nodes)
    (slider,) = [attrs for tag, attrs in markup.nodes if tag == "input"]
    assert slider == {"type": "range", "min": "0", "max": "10", "step": "1", "value": "5", "aria-valuetext": "100%", "disabled": None, "data-cover-size-input": None}
    assert "data-untrusted" not in markup.nodes[0][1]


def test_small_local_script_and_css_leave_native_list_print_text_and_geometry_rules_alone():
    script = (ROOT / "static/js/cover-size.js").read_text()
    assert len(script.splitlines()) < 90
    assert not re.search(r"fetch|cookie|csrfToken|pageshow|pagehide|AbortController|confirmOwner|retry", script, re.I)
    css = (ROOT / "static/css/input.css").read_text()
    own = css.split("/* Browse-only density:", 1)[1].split(".cover-card {", 1)[0]
    assert "@media screen" in own and "[data-browse-cover-size]" in own and "var(--media-cover-scale, 1)" in own
    assert "@media print { [data-cover-size-control] { display: none !important; } }" in own
    assert not re.search(r"transform:|font-size:|aspect-ratio:", own)
