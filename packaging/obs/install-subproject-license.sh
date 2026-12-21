#!/bin/sh
set -eu

# Old revisions can coexist. Install the license of the exact source Meson uses.
subprojects=$(dirname "$0")/../../subprojects
directory=$(sed -n 's/^directory[[:space:]]*=[[:space:]]*//p' "$subprojects/$1.wrap")
test -n "$directory"
install -Dm644 "$subprojects/$directory/COPYING" "$2"
