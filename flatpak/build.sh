#!/bin/bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
stage="$root/.build/flatpak"
id=com.jaoushingan.WaydroidHelper
mkdir -p "$stage/dist"
flatpak-builder --user --force-clean --state-dir="$stage/state" --repo="$stage/repo" "$@" \
    "$stage/app" "$root/flatpak/$id.yml"
out=$(mktemp -d "$stage/dist/.bundle-XXXXXXXX")
trap 'rm -rf -- "$out"' EXIT
bundle="$id-$(flatpak --default-arch).flatpak"
flatpak build-bundle --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
    "$stage/repo" "$out/$bundle" "$id"
# Export the same host archive carried inside the finished installation.
cp "$stage/app/files/share/waydroid-helper/waydroid-helper-host.tar.gz" "$out/"
mv -f "$out/$bundle" "$out/waydroid-helper-host.tar.gz" "$stage/dist/"
