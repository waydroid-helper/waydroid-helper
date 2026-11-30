#!/usr/bin/env bash
set -euo pipefail

# All three recipes reference the same immutable archive. Only files tracked in
# this commit can enter it, even when the caller uses a non-pristine checkout.
output=$(realpath -m "${1:?supply an empty output directory}")
run=${2:?supply the GitHub Actions run number}
[[ $run =~ ^[1-9][0-9]*$ ]]
mkdir -p "$output"
[[ -z $(ls -A "$output") ]]
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$(git rev-parse --show-toplevel)"
commit=$(git rev-parse HEAD)
name=waydroid-helper
base=$(dpkg-parsechangelog -S Version)
version=${base%-*}+git${run}
archive=${name}_${version}.orig.tar.gz
export SOURCE_DATE_EPOCH=$(git show -s --format=%ct "$commit")
git archive --prefix="$name/" "$commit" -- . ':(exclude)debian' | gzip -n > "$work/$archive"
tar -xf "$work/$archive" -C "$work"
git archive "$commit" debian | tar -x -C "$work/$name"

# Debian keeps its packaging delta separate from the common upstream archive.
# An explicit snapshot stanza avoids rewriting the upstream changelog history.
package=$work/$name
{
    printf '%s (%s-1) unstable; urgency=medium\n\n' "$name" "$version"
    printf '  * GitHub main snapshot %s.\n\n' "$commit"
    printf ' -- Takanashi Rikka <ayasa0520@gmail.com>  %s\n\n' "$(date -u -R -d "@$SOURCE_DATE_EPOCH")"
    cat "$package/debian/changelog"
} > "$work/changelog"
mv "$work/changelog" "$package/debian/changelog"
mkdir -p "$package/debian/source"
printf '3.0 (quilt)\n' > "$package/debian/source/format"
(cd "$work" && dpkg-source -b "$name")

# COPR expands git_dir_pack itself. OBS has no network in the build worker
# and receives the same verified source that dpkg-source used above.
sed -E -e "s/^Version:.*/Version:        $version/" \
       -e 's/^Release:.*/Release:        1%{?dist}/' \
       -e "s/^Source[0-9]*:.*/Source0:        $archive/" \
       "$package/$name.spec" > "$output/$name.spec"
checksum=$(sha256sum "$work/$archive" | cut -d' ' -f1)
sed -e "s/@VERSION@/$version/g" -e "s/@ARCHIVE@/$archive/g" \
    -e "s/@SHA256@/$checksum/g" "$package/packaging/obs/PKGBUILD.in" > "$output/PKGBUILD"
cp "$work/$archive" "$work/${name}_${version}-1.dsc" "$work/${name}_${version}-1.debian.tar."* "$output/"
