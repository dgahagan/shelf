#!/usr/bin/env bash
# Check a built Shelf image before it is published, or by hand:
#   scripts/check_image.sh IMAGE [TAG]
#
# 1. The image must name its version: with a TAG (vX.Y.Z) a release build of
#    exactly that version, without one a build from source.
# 2. Started with its normal command and an empty data volume, it must turn
#    healthy. If it does not, its log is printed.
#
# CHECK_IMAGE_WAIT is how many seconds to wait for healthy (default 120).
set -euo pipefail

fail() {
    echo "check_image: $*" >&2
    exit 1
}

if [ $# -lt 1 ] || [ $# -gt 2 ] || [ -z "$1" ]; then
    echo "usage: $0 IMAGE [TAG]" >&2
    exit 2
fi
image=$1
tag=${2:-}
wait_seconds=${CHECK_IMAGE_WAIT:-120}

if [ -n "$tag" ] && ! [[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    fail "the tag '$tag' is not a release tag of the form vX.Y.Z"
fi

answer=$(docker run --rm "$image" python -m app.version) \
    || fail "the image could not name its version (it answered '$answer')"
if [ -n "$tag" ]; then
    [ "$answer" = "${tag#v}" ] \
        || fail "the tag is '$tag', but the image says its version is '$answer'"
else
    [[ $answer == *+source ]] \
        || fail "no tag was given, but the image says it is the release '$answer', not a source build"
fi
echo "Version: $answer"

name="shelf-check-$$-$RANDOM"
trap 'docker rm --force --volumes "$name" >/dev/null 2>&1 || true' EXIT

fail_with_log() {
    echo "--- log of the container ---" >&2
    docker logs "$name" >&2 || true
    echo "--- end of the log ---" >&2
    fail "$@"
}

docker run --detach --name "$name" --volume /data "$image" >/dev/null \
    || fail_with_log "the container did not start"

deadline=$((SECONDS + wait_seconds))
while true; do
    state=$(docker inspect --format \
        '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' \
        "$name") || state="missing none"
    case $state in
        "running healthy") break ;;
        "running none") fail_with_log "the image has no health check" ;;
        "running "*) ;;
        *) fail_with_log "the container stopped before it was healthy (${state% *})" ;;
    esac
    [ "$SECONDS" -lt "$deadline" ] \
        || fail_with_log "the container was not healthy after $wait_seconds seconds"
    sleep 2
done
echo "Started and healthy."
