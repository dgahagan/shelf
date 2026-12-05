"""The coverDrop resource owner, adapted from the fork's existing cleanup."""

import json
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _run(scenario):
    program = r"""
        const vm = require('node:vm');
        const {source, scenario} = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
        const created = [], revoked = [];
        class DataTransfer {
            constructor() {
                this.files = [];
                this.items = {add: file => this.files.push(file)};
            }
        }
        const context = {document: {addEventListener() {}}, DataTransfer,
            URL: {
                createObjectURL(file) { created.push(file.name); return 'blob:test-' + created.length; },
                revokeObjectURL(url) { revoked.push(url); },
            }};
        vm.runInNewContext(source, context);
        const state = context.coverDrop();
        state.$refs = {coverInput: {files: []}};
        const choose = (name, type = 'image/png') => state.handleFile({target: {files: name ? [{name, type}] : []}});
        const drop = (name, type = 'image/png') => state.handleDrop({dataTransfer: {files: name ? [{name, type}] : []}});
        eval(scenario);
    """
    result = subprocess.run(["node", "-e", program], input=json.dumps({
        "source": (ROOT / "static/js/item_edit.js").read_text(), "scenario": scenario,
    }), text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("method", ["choose", "drop"])
def test_repeated_previews_release_only_the_previous_owned_url(method):
    result = _run("""
        METHOD('first.png'); const first = state.preview;
        METHOD('second.png'); const second = state.preview;
        METHOD('third.png');
        console.log(JSON.stringify({created, revoked, first, second, preview: state.preview,
            owned: state.ownedPreview, files: state.$refs.coverInput.files}));
    """.replace("METHOD", method))
    assert result["created"] == ["first.png", "second.png", "third.png"]
    assert result["revoked"] == [result["first"], result["second"]]
    assert result["preview"] == result["owned"] == "blob:test-3"
    if method == "drop":
        assert result["files"] == [{"name": "third.png", "type": "image/png"}]


def test_clear_restores_native_preview_and_destroy_is_idempotent():
    result = _run("""
        state.preview = '/covers/server-owned.jpg'; choose(null); state.destroy();
        const initial = {preview: state.preview, revoked: [...revoked]};
        choose('first.png'); choose(null); const cleared = state.preview;
        choose('last.png'); state.destroy(); state.destroy();
        console.log(JSON.stringify({initial, cleared, created, revoked, owned: state.ownedPreview}));
    """)
    assert result == {"initial": {"preview": False, "revoked": []}, "cleared": False,
                      "created": ["first.png", "last.png"], "revoked": ["blob:test-1", "blob:test-2"], "owned": ""}


def test_ignored_drops_do_not_discard_existing_selection_or_preview():
    result = _run("""
        drop('first.png'); state.dragging = true; drop('not-an-image.txt', 'text/plain'); drop(null);
        console.log(JSON.stringify({created, revoked, preview: state.preview, dragging: state.dragging,
            files: state.$refs.coverInput.files}));
    """)
    assert result == {"created": ["first.png"], "revoked": [], "preview": "blob:test-1", "dragging": False,
                      "files": [{"name": "first.png", "type": "image/png"}]}


def test_native_file_picker_validation_and_drop_then_picker_use_one_owner():
    result = _run("""
        drop('first.png'); choose('second.gif', 'image/gif'); choose('server-validation.bin', 'application/octet-stream');
        console.log(JSON.stringify({created, revoked, preview: state.preview}));
    """)
    # Do not change the native picker/server validation contract in a resource fix.
    assert result == {"created": ["first.png", "second.gif", "server-validation.bin"],
                      "revoked": ["blob:test-1", "blob:test-2"], "preview": "blob:test-3"}
