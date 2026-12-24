#!/usr/bin/env bash
# Publishes the files of a verified build. Called by the workflow; publish-release.sh <vX.Y.Z> <directory>.
set -euo pipefail
repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
tag=${1:?Pass vX.Y.Z}
dist=$(realpath "${2:?Pass the build artifact directory}")
fail() { echo "publish-release: $1" >&2; exit 1; }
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
if [[ -n $existing ]]; then
    [[ $existing == true ]] || fail "$tag is published already and is never replaced"
    gh release upload "$tag" "${files[@]}" --clobber
else
    gh release create "$tag" "${files[@]}" --verify-tag --draft \
        --title "Quickshell Launcher $version" --notes-file "$notes"
fi
uploaded=$(gh release view "$tag" --json assets --jq '.assets[].name')
for expected in "${files[@]}"; do
    [[ $'\n'$uploaded$'\n' == *$'\n'"$expected"$'\n'* ]] || fail "$expected is missing in the draft, which was not published"
done
gh release edit "$tag" --draft=false --notes-file "$notes"
gh release view "$tag" --json url,isDraft,assets
