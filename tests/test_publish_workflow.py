"""The publish workflow gives `latest` to a stable release and to nothing else.

The metadata action adds the tag by itself when `flavor` says `latest=auto`.
A `latest` line of our own cannot tell a release from a manual run.
"""

import pathlib

import yaml

WORKFLOW = pathlib.Path(".github/workflows/docker-publish.yml")


def _workflow():
    return yaml.safe_load(WORKFLOW.read_text())


def _metadata():
    steps = _workflow()["jobs"]["build-and-push"]["steps"]
    found = [s for s in steps if s.get("uses", "").startswith("docker/metadata-action@")]
    assert len(found) == 1
    return found[0]["with"]


def _tag_lines():
    """Each tag line as a dict: `type=raw,value=x` is {"type": "raw", "value": "x"}."""
    lines = [line.strip() for line in _metadata()["tags"].splitlines()]
    return [dict(part.split("=", 1) for part in line.split(",") if "=" in part)
            for line in lines if line and not line.startswith("#")]


def test_no_tag_line_names_latest():
    assert _tag_lines()
    assert not [t for t in _tag_lines() if "latest" in t.get("value", "") or "latest" in t.get("pattern", "")]


def test_latest_is_automatic_on_a_tag_push_and_off_on_a_manual_run():
    assert _metadata()["flavor"].split("\n") == [
        "latest=${{ github.event_name == 'push' && 'auto' || 'false' }}", ""]


def test_the_version_tags_are_each_there_once():
    assert [t["pattern"] for t in _tag_lines() if t["type"] == "semver"] == [
        "{{version}}", "{{major}}.{{minor}}"]


def test_a_manual_run_must_name_its_tag():
    # YAML reads the bare key `on` as true.
    override = _workflow()[True]["workflow_dispatch"]["inputs"]["tag_override"]
    assert override["required"] is True
    assert "ptional" not in override["description"]
    assert [t["enable"] for t in _tag_lines() if "inputs.tag_override" in t.get("value", "")] == [
        "${{ inputs.tag_override != '' }}"]


def test_only_a_version_tag_push_starts_a_release():
    assert _workflow()[True]["push"] == {"tags": ["v*"]}
