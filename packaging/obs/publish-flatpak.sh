#!/usr/bin/env bash
set -euo pipefail

bundles=$(realpath "$1")
version=${RELEASE_TAG#v}
package="$OBS_PACKAGE-flatpak"
repository=openSUSE_Tumbleweed
app=com.jaoushingan.WaydroidHelper
files=("$app-x86_64.flatpak" "$app-aarch64.flatpak" waydroid-helper-host.tar.gz)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
umask 077
printf '[general]\napiurl = https://api.opensuse.org\n[https://api.opensuse.org]\nuser = %s\npass = %s\n' \
    "$OBS_USER" "$OBS_PASS" > oscrc
unset OBS_PASS
obs() { osc --config "$work/oscrc" "$@"; }

obs ls "$OBS_PROJECT" > packages
if ! grep -Fxq "$package" packages; then
    cat > package.xml <<META
<package project="$OBS_PROJECT" name="$package">
  <title>Waydroid Helper Flatpak</title>
  <description>Flatpak bundles for x86_64 and aarch64 and their matching host integration.</description>
  <build><disable/><enable repository="$repository" arch="x86_64"/></build>
</package>
META
    obs meta pkg "$OBS_PROJECT" "$package" -F package.xml
fi
obs checkout "$OBS_PROJECT" "$package"
cd "$OBS_PROJECT/$package"
if [[ -f simpleimage ]]; then
    previous=$(sed -n 's/^Version: //p' simpleimage)
    if dpkg --compare-versions "$previous" gt "$version"; then
        echo "OBS already publishes version $previous."
        exit 0
    fi
fi
# The two native builders exported these bundles from the Flatpak manifest.
# An OBS simpleimage recipe publishes the same files as standalone downloads.
cat > simpleimage <<RECIPE
Name: $package
Version: $version
BuildRequires: bash coreutils
#!BuildIgnore: rpmlint-mini
#!NoSquashfs
#!NoTarBall
%build
set -e
cd /usr/src/packages
cp SOURCES/*.flatpak SOURCES/waydroid-helper-host.tar.gz OTHER/
RECIPE
for file in "${files[@]}"; do cp "$bundles/$file" .; done
obs addremove
if [[ -n $(obs status) ]]; then
    obs commit -m "Publish Waydroid Helper $RELEASE_TAG"
fi

base="https://download.opensuse.org/repositories/${OBS_PROJECT//:/:/}/$repository"
for file in "${files[@]}"; do
    until curl --fail --silent --show-error --location --max-time 45 "$base/$file" -o "$work/download" && \
            cmp -s "$work/download" "$bundles/$file"; do
        sleep 30
    done
    echo "Published $file"
done
