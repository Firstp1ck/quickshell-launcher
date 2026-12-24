#!/usr/bin/env bash
# Tags the current origin/main and starts the release workflow: release.sh <vX.Y.Z> [--replace-unpublished-tag]
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
fail() { echo "release: $1" >&2; exit 1; }
tag=${1:?Pass vX.Y.Z}
version=$(PYTHONPATH=. python3 -B -c 'from backend.version import __version__; print(__version__)')
[[ $tag == "v$version" ]] || fail "$tag is not the version in backend/version.py, v$version"
[[ -s releases/$tag.md ]] || fail "the release notes releases/$tag.md are missing"
[[ -z $(git status --porcelain) ]] || fail 'commit the changes before releasing'
git fetch origin main --tags
[[ $(git rev-parse HEAD) == "$(git rev-parse origin/main)" ]] || fail 'check out the current commit of origin/main'
release_state=$(gh api --paginate "repos/{owner}/{repo}/releases" --jq ".[] | select(.tag_name == \"$tag\") | .draft") ||
    fail 'the releases could not be read'
case $release_state in
    '' | true) ;;
    *) fail "$tag is published already and is never replaced" ;;
esac
if git show-ref --verify --quiet "refs/tags/$tag"; then
    [[ ${2:-} == --replace-unpublished-tag ]] || fail "$tag exists; look at its workflow run instead of moving it"
    # A run that is under way was started for the commit the tag points to now.
    active=$(gh api --paginate "repos/{owner}/{repo}/actions/workflows/appimage.yml/runs" \
        --jq '.workflow_runs[] | select(.status != "completed") | .html_url') || fail 'the workflow runs could not be read'
    [[ -z $active ]] || fail "a run of the workflow has not ended; cancel it or wait for it, then try again: $active"
    old_tag=$(git rev-parse "refs/tags/$tag")
    git tag -f -a "$tag" -m "Quickshell Launcher $version"
    git push --force-with-lease="refs/tags/$tag:$old_tag" origin "refs/tags/$tag"
else
    git tag -a "$tag" -m "Quickshell Launcher $version"
    git push origin "refs/tags/$tag"
fi
gh workflow run appimage.yml --ref main -f "release_tag=$tag"
