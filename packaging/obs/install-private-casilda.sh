#!/bin/sh
set -eu

# Meson installs the fork's runtime and development files to their upstream
# locations. Only the embedded process uses Casilda in the distribution packages.
stage=${1:?package staging directory}
libdir=$stage${2:?absolute library directory}
typelib=$libdir/girepository-1.0/Casilda-1.0.typelib
if [ ! -f "$typelib" ]; then
    exit 0
fi

private=$libdir/waydroid-helper/casilda
mkdir -p "$private"
mv "$typelib" "$libdir"/libcasilda-1.0.so.1* "$private/"
rm "$libdir/libcasilda-1.0.so" "$libdir/pkgconfig/casilda-1.0.pc" "$stage/usr/share/gir-1.0/Casilda-1.0.gir"
rm -r "$stage/usr/include/casilda"
