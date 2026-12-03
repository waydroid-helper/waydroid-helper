#!/usr/bin/env bash
set -euo pipefail

script_dir=$(dirname "$(realpath "$0")")
project_root=$(dirname "$script_dir")
build_dir="$project_root/.build/appimage-meson"
# Use a fresh install tree so optional features from an earlier build cannot
# leak into this package. Only finished artifacts are published to AppDir/dist.
mkdir -p "$project_root/.build"
appdir=$(mktemp -d "$project_root/.build/appimage-stage.XXXXXXXX")
trap 'rm -rf -- "$appdir"' EXIT

meson setup "$build_dir" "$project_root" --prefix=/usr --libdir=lib -Dbuild_appimage=true "$@"
meson install -C "$build_dir" --destdir "$appdir"
cd "$appdir"
app_id=com.jaoushingan.WaydroidHelper
rsvg-convert -w 256 -h 256 "usr/share/icons/hicolor/scalable/apps/$app_id.svg" -o "$app_id.png"

# Debian's alternatives can select either the SysV or TCP fakeroot variant.
# Bundle the daemon and preload library used by that same launcher. Reading
# the loaded library path also handles multiarch libdirs without guessing.
fakeroot_bin=$(realpath "$(command -v fakeroot)")
fakeroot_name=$(basename "$fakeroot_bin")
fakeroot_lib=$(fakeroot awk '$NF ~ /\/libfakeroot[^/]*\.so(\.[0-9.]+)?$/ {print $NF; exit}' /proc/self/maps)
install -Dm755 "$fakeroot_lib" usr/lib/libfakeroot/libfakeroot.so
install -m755 "$(dirname "$fakeroot_bin")/${fakeroot_name/fakeroot/faked}" usr/bin/faked
install -m755 "$fakeroot_bin" usr/bin/fakeroot-real
install -m755 "$(command -v adb)" usr/bin/adb
cat > usr/bin/fakeroot <<'EOF'
#!/bin/sh
exec "$APPDIR/usr/bin/fakeroot-real" -l "$APPDIR/usr/lib/libfakeroot/libfakeroot.so" --faked "$APPDIR/usr/bin/faked" "$@"
EOF
chmod +x usr/bin/fakeroot

# GI loads its libraries by name. Keep build-time discovery on the exact
# fork revisions installed by Meson, even when the host also ships Manette.
export GI_TYPELIB_PATH="$appdir/usr/lib/waydroid-helper/gamepad:$appdir/usr/lib/girepository-1.0${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
export LD_LIBRARY_PATH="$appdir/usr/lib/waydroid-helper/gamepad:$appdir/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

cp "$script_dir"/{build.py,build.spec} .
cp -r "$script_dir/hooks" .
ln -s "$script_dir/.env.sample" .env
ln -s "$project_root/requirements.txt" .
ln -s "$project_root/COPYING" LICENSE
mv usr/bin/waydroid-helper .
python3 build.py -o "$project_root/AppDir/dist"
