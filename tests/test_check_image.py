"""`scripts/check_image.sh` against a fake `docker`, and its place in the publish
workflow. No container runs here; the script's real run is the publish itself.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

from tests.test_nightly_workflow import _block, _calls, _find, _job, _key, _lines, _steps

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_image.sh"

# Writes each call to `calls` and answers from the files beside it. `states`
# holds one answer per poll; the last one repeats. Any other call is an error, and
# so is one about another image or container.
FAKE_DOCKER = r"""#!/bin/sh
here=$(dirname "$0")
echo "$*" >> "$here/calls"
case "$1 $2" in
    "run --rm")
        [ "$3 $4 $5 $6" = "shelf:test python -m app.version" ] || exit 64
        cat "$here/version"
        ! grep -q unknown "$here/version" ;;
    "run --detach")
        echo "$4" > "$here/name"
        echo 0123abcd ;;
    "inspect --format")
        [ "$4" = "$(cat "$here/name")" ] || exit 64
        head -n 1 "$here/states"
        [ "$(wc -l < "$here/states")" -le 1 ] || sed -i 1d "$here/states" ;;
    "logs shelf-check-"*)
        [ "$2" = "$(cat "$here/name")" ] || exit 64
        echo "a line from the container" ;;
    "rm --force") ;;
    *) exit 64 ;;
esac
"""


@pytest.fixture
def check(tmp_path):
    """Runs the script; returns (exit code, output, docker calls)."""
    for name, text in (("docker", FAKE_DOCKER), ("sleep", "#!/bin/sh\nexec /bin/sleep 0.05\n")):
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o755)

    def run(*args, version="1.2.3", states=("running healthy",), wait="20"):
        (tmp_path / "calls").write_text("")
        (tmp_path / "version").write_text(version + "\n")
        (tmp_path / "states").write_text("".join(s + "\n" for s in states))
        done = subprocess.run(
            [str(SCRIPT), "shelf:test", *args], capture_output=True, text=True, timeout=60,
            env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "CHECK_IMAGE_WAIT": wait},
        )
        return done.returncode, done.stdout + done.stderr, (tmp_path / "calls").read_text().splitlines()

    return run


def _assert_removed(calls):
    started = [c for c in calls if c.startswith("run --detach")]
    assert len(started) == 1
    # The normal command: nothing follows the image name.
    name = re.fullmatch(r"run --detach --name (\S+) --volume /data shelf:test", started[0])[1]
    assert calls[-1] == f"rm --force --volumes {name}"


def test_the_right_release_that_starts_passes(check):
    code, out, calls = check("v1.2.3")
    assert code == 0, out
    _assert_removed(calls)


@pytest.mark.parametrize("args", [(), ("",)], ids=["no tag", "empty tag"])
def test_a_source_build_without_a_tag_passes(check, args):
    code, out, calls = check(*args, version="1.2.3+source")
    assert code == 0, out
    _assert_removed(calls)


@pytest.mark.parametrize("args, version", [
    (("v1.2.4",), "1.2.3"),
    (("v1.2.3",), "1.2.3+source"),
    ((), "1.2.3"),
    (("v1.2.3",), "unknown"),
    ((), "unknown"),
], ids=["wrong version", "source for a tag", "release without a tag", "unknown for a tag", "unknown"])
def test_a_wrong_answer_fails_before_anything_starts(check, args, version):
    code, out, calls = check(*args, version=version)
    assert code == 1
    assert f"'{version}'" in out
    if version == "unknown":
        assert "could not name its version" in out
    else:
        assert all(f"'{tag}'" in out for tag in args)
    assert len(calls) == 1


@pytest.mark.parametrize("tag, version", [
    ("1.2.3", "1.2.3"),
    ("v1.2.3+source", "1.2.3+source"),
    ("v1.2.3-beta.1", "1.2.3-beta.1"),
])
def test_only_a_plain_release_tag_is_accepted(check, tag, version):
    code, out, calls = check(tag, version=version)
    assert (code, calls) == (1, [])
    assert f"'{tag}'" in out


def test_it_waits_for_healthy(check):
    states = ["running starting"] * 3 + ["running unhealthy", "running healthy"]
    code, out, calls = check("v1.2.3", states=states)
    assert code == 0, out
    assert len([c for c in calls if c.startswith("inspect")]) == 5
    _assert_removed(calls)


@pytest.mark.parametrize("states, wait, reason", [
    (["running starting", "exited unhealthy"], "20", "stopped before it was healthy (exited)"),
    (["running starting"], "1", "not healthy after 1 seconds"),
    (["running none"], "20", "no health check"),
], ids=["exits", "never healthy", "no health check"])
def test_an_image_that_does_not_start_fails_with_its_log(check, states, wait, reason):
    code, out, calls = check("v1.2.3", states=states, wait=wait)
    assert code == 1
    assert reason in out and "a line from the container" in out
    _assert_removed(calls)


# --- docker-publish.yml, read as text ----------------------------------------

WORKFLOW = "docker-publish.yml"
CHECK = 'scripts/check_image.sh dangahagan/shelf:scan "$SHELF_RELEASE"'
BUILD_ARGS = "build-args: SHELF_RELEASE=${{ env.SHELF_RELEASE }}"


def _publish_steps():
    return _steps(WORKFLOW, "build-and-push")


def test_the_tag_is_set_once_and_both_builds_get_it():
    definition = "SHELF_RELEASE: ${{ github.ref_type == 'tag' && github.ref_name || '' }}"
    # Every line that names it, so a second value in any scope or spelling shows.
    named = [line.strip() for line in _lines(WORKFLOW) if "SHELF_RELEASE" in line]
    assert named == [definition, BUILD_ARGS, f"run: {CHECK}", BUILD_ARGS]
    assert [_key(line) for line in _lines(WORKFLOW)].count("SHELF_RELEASE") == 1
    env = _block(_job(WORKFLOW, "build-and-push"), "env", 4)
    assert [line.strip() for line in env] == [definition]

    builds = [s for s in _publish_steps() if "docker/build-push-action@" in "\n".join(s)]
    assert len(builds) == 2
    for step in builds:
        assert step[_find(step, "build-args", 10)].strip() == BUILD_ARGS


def test_the_image_is_checked_after_the_scan_and_before_the_token_and_the_push():
    steps = _publish_steps()
    calls = _calls(steps)
    check = calls.index(CHECK)
    # Nothing can skip it or let it fail quietly.
    assert {_key(line) for line in steps[check]} == {"name", "run"}
    scan = next(i for i, s in enumerate(steps) if "trufflehog.log" in "\n".join(s))
    logins = [i for i, call in enumerate(calls) if call.startswith("docker/login-action@")]
    pushes = [i for i, s in enumerate(steps) if any(_key(line) == "push" for line in s)]
    assert len(logins) == 2 and len(pushes) == 1
    assert scan < check < logins[1] < pushes[0]


def test_latest_needs_a_release_tag():
    rules = [line.strip() for line in _lines(WORKFLOW) if "value=latest" in line]
    assert rules == [
        "type=raw,value=latest,enable=${{ github.ref_type == 'tag' && !contains(github.ref, '-') }}"
    ]
