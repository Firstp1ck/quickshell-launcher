#!/usr/bin/env bash
# Tags the current origin/main and starts the release workflow: release.sh <vX.Y.Z>
# A tag is never moved. If a release fails for a reason in the source, the next version is released instead.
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
git show-ref --verify --quiet "refs/tags/$tag" && fail "$tag exists; look at its workflow run"
# Without this rule the tag could move while its files are being published, and they would belong to another commit.
rulesets=$(gh api --paginate "repos/{owner}/{repo}/rulesets" \
    --jq '.[] | select(.target == "tag" and .enforcement == "active") | .id') || fail 'the rulesets could not be read'
protected=
for ruleset in $rulesets; do
    protected=$(gh api "repos/{owner}/{repo}/rulesets/$ruleset" --jq 'select((.conditions.ref_name.include | index("refs/tags/v*"))
        and .conditions.ref_name.exclude == [] and .bypass_actors == []
        and ([.rules[].type] | index("update") and index("deletion"))) | .id') || fail 'a ruleset could not be read'
    [[ -z $protected ]] || break
done
[[ -n $protected ]] || fail 'no active ruleset keeps the tags v* from being moved and deleted; see RELEASING.md'
git tag -a "$tag" -m "Quickshell Launcher $version"
git push origin "refs/tags/$tag"
gh workflow run appimage.yml --ref main -f "release_tag=$tag"
