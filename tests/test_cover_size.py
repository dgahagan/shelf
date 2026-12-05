"""Native routes/markup and finite Node storage/history regressions.

The model's trusted-event flag is input, not a substitute for browser tests.
Ported from the fork's completed sizing work; no donor data/authority modules.
"""

import asyncio
from gettext import GNUTranslations
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import Path
import subprocess
from urllib.parse import quote

from babel.messages.catalog import Catalog
from babel.messages.mofile import write_mo
from jinja2 import Environment, FileSystemLoader
import pytest
from starlette.requests import Request


ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "/api/ui/cover-size-owner"
PERCENTAGES = (50, 60, 70, 80, 90, 100, 120, 140, 160, 180, 200)


def _key(account="17", mount=""):
    return f"shelf.coverSize.v2:{quote(mount, safe='~()*!.' + chr(39) + '-')}:u:{account}"


def _run(scenario, *, account="17", mount="", stored="100", entries=None, **failures):
    options = {"account": account, "mount": mount, "entries": {_key(account, mount): stored, **(entries or {})}, **failures}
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


@pytest.mark.parametrize("raw", (None, "", "050", "100 ", "1e2", "101", "null", "9" * 4096))
def test_malformed_storage_defaults_without_repair_writes(raw):
    assert _run("console.log(JSON.stringify({scale: scale(), ledger}));", stored=raw) == {"scale": "1", "ledger": [["get", _key()]]}


def test_one_change_synchronizes_unique_labels_without_duplicate_handlers_or_writes():
    result = _run("""
        nativeChange(10); nativeChange(10, 'change'); run(); run();
        console.log(JSON.stringify({values: values(), sets: sets(), count: requests.length,
            ids: doc.roots.map(root => [input(root).id, root.querySelector('label').htmlFor,
                root.querySelector('output').htmlFor, input(root).getAttribute('aria-describedby')]),
            listeners: Object.values(listeners).map(rows => rows.length)}));
    """)
    assert result["values"] == ["10"] * 2 and result["sets"] == [["set", _key(), "200"]]
    assert result["count"] == 0 and all(count == 1 for count in result["listeners"])
    assert len({row[0] for row in result["ids"]}) == 2
    for identity, label, output, note in result["ids"]:
        assert identity == label == output and note == identity + "-note"


@pytest.mark.parametrize("account,mount", [(None, ""), ("0", ""), ("01", ""), ("9223372036854775808", ""), ("17", "//bad?key")])
def test_invalid_identity_never_reads_or_writes_storage(account, mount):
    assert _run("nativeChange(0); console.log(JSON.stringify({scale: scale(), ledger}));", account=account, mount=mount) == {"scale": "0.5", "ledger": []}


def test_account_mount_and_large_id_partitions_never_round_or_share_values():
    old = {_key("9007199254740992", "/shelf-a"): "50", _key("9007199254740993", "/shelf-b"): "200"}
    result = _run("nativeChange(7); console.log(JSON.stringify({ledger, entries: Object.fromEntries(entries)}));",
                  account="9007199254740993", mount="/shelf-a", entries=old)
    key = _key("9007199254740993", "/shelf-a")
    assert result["ledger"] == [["get", key], ["set", key, "140"]]
    assert result["entries"] == {**old, key: "140"}


def test_fragments_storage_and_untrusted_events_cannot_recapture_owner_or_write():
    result = _run("""
        doc.documentElement.setAttribute('data-cover-size-account', '18');
        const old = doc.roots[0]; doc.roots[0] = control();
        emit('htmx:afterSwap', old); emit('htmx:oobAfterSwap', old); run();
        input(old).valueAsNumber = 10; emit('input', input(old));
        nativeChange(10, 'input', {isTrusted: false});
        storageEvent('other', '200'); storageEvent('shelf.coverSize.v2::u:17', '200', {});
        storageEvent('shelf.coverSize.v2::u:17', '160');
        const synced = values(); nativeChange(7);
        console.log(JSON.stringify({synced, values: values(), ledger}));
    """)
    assert result == {"synced": ["8"] * 2, "values": ["7"] * 2, "ledger": [["get", _key()], ["set", _key(), "140"]]}


@pytest.mark.parametrize("failure", ("getterFailure", "readFailure", "writeFailure"))
def test_storage_refusal_keeps_controls_usable_without_false_save_or_duplicate_retry(failure):
    result = _run("""
        nativeChange(8); nativeChange(8, 'change');
        console.log(JSON.stringify({scale: scale(), messages: messages(), enabled: !input().disabled, writes: sets().length}));
    """, **{failure: True, "writeFailure": True})
    assert result == {"scale": "1.6", "messages": ["unavailable"] * 2, "enabled": True, "writes": 0 if failure == "getterFailure" else 1}


def test_history_rereads_missed_updates_but_never_saves_page_only_edits_on_reply():
    result = _run("""
        restore(); entries.set('shelf.coverSize.v2::u:17', '60');
        requests[0].resolve(response()); await settle(); const restored = scale();
        restore(); nativeChange(7); storageEvent('shelf.coverSize.v2::u:17', '200');
        requests[1].resolve(response()); await settle(); nativeChange(7, 'change');
        const pageOnly = {scale: scale(), sets: sets(), messages: messages()};
        nativeChange(8); console.log(JSON.stringify({restored, pageOnly, sets: sets(), timers: timers.size}));
    """)
    assert result == {"restored": "0.6", "pageOnly": {"scale": "1.4", "sets": [], "messages": ["unsaved"] * 2}, "sets": [["set", _key(), "160"]], "timers": 0}


@pytest.mark.parametrize("reply", [{"account": "18", "mount": ""}, {"account": "17", "mount": "/other"}, {"account": 17, "mount": ""}, {}, None])
def test_mismatched_or_malformed_owner_never_rebinds(reply):
    result = _run("""
        restore(); requests[0].resolve(response(REPLY)); await settle(); nativeChange(7);
        console.log(JSON.stringify({sets: sets(), messages: messages(), persistence: persistence()}));
    """.replace("REPLY", json.dumps(reply)))
    assert result == {"sets": [], "messages": ["changed"] * 2, "persistence": ["page-only"] * 2}


@pytest.mark.parametrize("when", ["before_reply", "after_reply"])
def test_signin_changes_fence_delayed_replies_and_subsequent_writes(when):
    result = _run("""
        restore(); BEFORE requests[0].resolve(response()); await settle(); marker = 'synthetic-session-b';
        nativeChange(7); console.log(JSON.stringify({sets: sets(), messages: messages()}));
    """.replace("BEFORE", "marker = 'synthetic-session-b';" if when == "before_reply" else ""))
    assert result == {"sets": [], "messages": ["changed"] * 2}


@pytest.mark.parametrize("phase", ["response", "json"])
def test_new_restore_and_pagehide_fence_late_response_and_json(phase):
    first = "let finishJSON; requests[0].resolve(response(undefined, {json: () => new Promise(resolve => finishJSON = resolve)})); await settle();" if phase == "json" else ""
    finish = "finishJSON({account:'18', mount:''});" if phase == "json" else "requests[0].resolve(response({account:'18', mount:''}));"
    result = _run("""
        restore(); FIRST restore(); requests[1].resolve(response()); await settle(); nativeChange(8);
        FINISH await settle(); const afterOld = scale();
        restore(); windowEvent('pagehide', {}); requests[2].resolve(response()); await settle();
        console.log(JSON.stringify({afterOld, sets: sets(), aborted: requests.map(request => request.init.signal.aborted), timers: timers.size}));
    """.replace("FIRST", first).replace("FINISH", finish))
    assert result == {"afterOld": "1.6", "sets": [["set", _key(), "160"]], "aborted": [True, False, True], "timers": 0}


@pytest.mark.parametrize("failure", ["network", "401", "500", "redirect", "html", "json", "timeout"])
def test_failed_confirmation_is_page_only_and_retry_never_queues_a_save(failure):
    completion = {
        "network": "requests[0].reject(Error('offline'));",
        "401": "requests[0].resolve(response(undefined, {ok:false}));",
        "500": "requests[0].resolve(response(undefined, {ok:false}));",
        "redirect": "requests[0].resolve(response(undefined, {redirected:true}));",
        "html": "requests[0].resolve(response(undefined, {headers:{get:()=>'text/html'}}));",
        "json": "requests[0].resolve(response(undefined, {json:()=>Promise.reject(Error('bad JSON'))}));",
        "timeout": "[...timers.values()][0]();",
    }[failure]
    result = _run("""
        restore(); COMPLETE await settle(); nativeChange(0);
        const failed = {messages: messages(), sets: sets(), enabled: !input().disabled};
        emit('click', retry(), {isTrusted: false}); emit('click', retry());
        requests[1].resolve(response()); await settle(); nativeChange(0, 'change');
        const resumed = {messages: messages(), sets: sets()}; nativeChange(1);
        console.log(JSON.stringify({failed, resumed, count: requests.length, sets: sets(), timers: timers.size}));
    """.replace("COMPLETE", completion))
    assert result == {"failed": {"messages": ["unverified"] * 2, "sets": [], "enabled": True}, "resumed": {"messages": ["unsaved"] * 2, "sets": []}, "count": 2, "sets": [["set", _key(), "60"]], "timers": 0}


@pytest.mark.parametrize("mount", ["/shelf", "/shelf-é", "//not-a-host.invalid"])
def test_owner_request_cannot_escape_origin_or_captured_mount(mount):
    result = _run("""
        doc.documentElement.setAttribute('data-cover-size-mount', '/other');
        restore(); const request = {...requests[0].init, url: requests[0].url}; delete request.signal;
        console.log(JSON.stringify(request));
    """, mount=mount)
    assert result == {"url": "https://synthetic.invalid" + quote(mount, safe="/") + ENDPOINT,
                      "method": "GET", "mode": "same-origin", "credentials": "same-origin", "cache": "no-store",
                      "redirect": "error", "headers": {"Accept": "application/json"}}


@pytest.mark.parametrize("fixture,user", [("admin_client", "admin_user"), ("editor_client", "editor_user"), ("viewer_client", "viewer_user")])
def test_owner_endpoint_uses_native_identity_and_is_read_only(fixture, user, request, db, monkeypatch):
    import httpx

    client, actor = request.getfixturevalue(fixture), request.getfixturevalue(user)
    before = tuple(db.iterdump())

    def forbidden(*args, **kwargs):
        raise AssertionError("Owner check cannot contact a provider")

    monkeypatch.setattr(httpx, "AsyncClient", forbidden)
    response = client.get(ENDPOINT + "?account=999&mount=/other")
    assert response.status_code == 200 and response.json() == {"account": str(actor["id"]), "mount": ""}
    assert response.headers["cache-control"] == "no-store" and response.headers["vary"] == "Cookie"
    assert tuple(db.iterdump()) == before
    html = client.get("/browse").text
    assert f'data-cover-size-account="{actor["id"]}"' in html


def test_owner_endpoint_rejects_supplied_identity(client, viewer_user):
    response = client.get(ENDPOINT + "?account=1", headers={"Authorization": "Bearer synthetic-not-a-session"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/login"


def test_owner_endpoint_rejects_revoked_session(viewer_client, viewer_user, db):
    actor = viewer_user
    db.execute("UPDATE users SET token_version = token_version + 1 WHERE id = ?", (actor["id"],))
    db.commit()
    assert viewer_client.get(ENDPOINT, follow_redirects=False).status_code == 303


@pytest.mark.parametrize("account", [9007199254740993, 9223372036854775807])
def test_owner_keeps_large_id_text_and_trusted_mount(account):
    from app.routers.pages import cover_size_owner

    request = Request({"type": "http", "path": ENDPOINT, "headers": [], "root_path": "/shelf-é"})
    reply = asyncio.run(cover_size_owner(request, user={"id": account, "username": "not-returned"}))
    assert json.loads(reply.body) == {"account": str(account), "mount": "/shelf-é"}


class _Markup(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.nodes = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.nodes.append((tag, dict(attrs)))


@pytest.mark.parametrize("newstyle", [False, True])
def test_control_escapes_real_translations_and_never_submits_preferences(newstyle):
    catalog = Catalog(locale="it")
    source = (ROOT / "app/templates/fragments/cover_size_control.html").read_text()
    import re

    labels = re.findall(r"_\('([^']+)'\)", source)
    for label in labels:
        catalog.add(label, '<probe data-untrusted="yes"> & ' + label)
    stream = BytesIO()
    write_mo(stream, catalog)
    stream.seek(0)
    translations = GNUTranslations(stream)
    env = Environment(loader=FileSystemLoader(ROOT / "app/templates"), autoescape=True, extensions=["jinja2.ext.i18n"])
    env.install_gettext_translations(translations, newstyle=newstyle)
    markup = _Markup(env.get_template("fragments/cover_size_control.html").render())
    assert not any(tag in {"probe", "script", "form", "a"} for tag, attrs in markup.nodes)
    assert all(not {"name", "form", "style", "id"} & attrs.keys() for tag, attrs in markup.nodes)
    (slider,) = [attrs for tag, attrs in markup.nodes if tag == "input"]
    assert slider == {"type": "range", "min": "0", "max": "10", "step": "1", "value": "5", "aria-valuetext": "100%", "disabled": None, "data-cover-size-input": None}
    root = markup.nodes[0][1]
    assert root["data-cover-size-saved"].startswith('<probe data-untrusted="yes"> & ')
