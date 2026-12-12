#!/bin/sh
# Rebuild the packaged scrcpy-server from the pinned upstream sources.
set -eu

src=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
revision=5b18ce0d2e91fd9875b3fe3b10a2c5dcb4399cd1
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/source" "$work/build"
curl -fsSL "https://codeload.github.com/Genymobile/scrcpy/tar.gz/$revision" -o "$work/upstream.tar.gz"
tar -xzf "$work/upstream.tar.gz" --strip-components=1 -C "$work/source"
# The tarball has no .git directory. If TMPDIR is inside a checkout, Git
# otherwise discovers the parent repo and silently skips every patch outside
# the temporary directory's repository-relative prefix.
GIT_CEILING_DIRECTORIES=$(cd "$work" && pwd -P) \
    git -C "$work/source" apply "$src/mapping-control.patch"
export ANDROID_HOME=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-"$HOME/Android/Sdk"}}
ANDROID_PLATFORM=36 ANDROID_BUILD_TOOLS=36.0.0 BUILD_DIR="$work/build" \
    "$work/source/server/build_without_gradle.sh"
cp "$work/build/scrcpy-server" "$src/../../waydroid_helper/controller/third_party/scrcpy-server"
