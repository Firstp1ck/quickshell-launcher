#!/usr/bin/env bash
# Publishes the files of a verified build. Called by the workflow; publish-release.sh <vX.Y.Z> <directory>.
# GITHUB_SHA names the commit the files were built from.
set -euo pipefail
repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
tag=${1:?Pass vX.Y.Z}
dist=$(realpath "${2:?Pass the build artifact directory}")
fail() { echo "publish-release: $1" >&2; exit 1; }
commit=${GITHUB_SHA:?The commit of the build is not set}

# Fail unless the tag on GitHub leads to the commit of the build. The ruleset that release.sh asks for keeps it there,
# but it can be switched off.
check_tag() {
    local object type sha
    object=$(gh api "repos/{owner}/{repo}/git/ref/tags/$tag" --jq '"\(.object.type) \(.object.sha)"') ||
        fail "the tag $tag could not be read"
    read -r type sha <<<"$object"
    if [[ $type == tag ]]; then
        sha=$(gh api "repos/{owner}/{repo}/git/tags/$sha" --jq .object.sha) || fail "the tag $tag could not be read"
    fi
    [[ $sha == "$commit" ]] || fail "$tag does not point to $commit, from which these files were built. Nothing was published"
}
version=$(PYTHONPATH="$repo" python3 -B -c 'from backend.version import __version__; print(__version__)')
[[ $tag == "v$version" ]] || fail "$tag is not the version of the source, v$version"
notes="$repo/releases/$tag.md"
[[ -s $notes ]] || fail "the release notes releases/$tag.md are missing"
image="Quickshell_Launcher-$version-x86_64.AppImage"
sources=Quickshell_Launcher-corresponding-sources.tar
files=("$image" "$image.sha256" "$sources" "$sources.sha256")
cd "$dist"
sha256sum --check "$image.sha256" "$sources.sha256" || fail 'a file does not match its checksum'
# Fail before uploading rather than exceed GitHub's limit for one file.
[[ $(stat -c %s "$sources") -lt 2147483648 ]] || fail "$sources is larger than 2 GiB"
existing=$(gh api --paginate 'repos/{owner}/{repo}/releases' --jq ".[] | select(.tag_name == \"$tag\") | .draft") ||
    fail 'the releases could not be read'
check_tag
if [[ -n $existing ]]; then
    [[ $existing == true ]] || fail "$tag is published already and is never replaced"
    gh release upload "$tag" "${files[@]}" --clobber
else
    gh release create "$tag" "${files[@]}" --verify-tag --draft \
        --title "Quickshell Launcher $version" --notes-file "$notes"
fi
uploaded=$(gh release view "$tag" --json assets --jq '.assets[].name' | LC_ALL=C sort) || fail 'the draft could not be read'
expected=$(printf '%s\n' "${files[@]}" | LC_ALL=C sort)
[[ $uploaded == "$expected" ]] ||
    fail "the draft was not published, because it does not have exactly the files of this build. It has: ${uploaded//$'\n'/, }"
check_tag
gh release edit "$tag" --draft=false --notes-file "$notes"
gh release view "$tag" --json url,isDraft,assets
