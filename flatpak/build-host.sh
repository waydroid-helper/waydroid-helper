#!/bin/sh
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
output=${1:?output archive path}
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
version=$(sed -n "s/^[[:space:]]*version:[[:space:]]*'\([^']*\)'.*/\1/p" "$root/meson.build" | head -n 1)
if [ -z "$version" ]; then
    echo "Failed to determine project version from meson.build" >&2
    exit 1
fi
install -d "$stage/usr/bin"
sed "s|@VERSION@|$version|g" "$root/waydroid_helper/waydroid-cli.in" >"$stage/usr/bin/waydroid-cli"
chmod 755 "$stage/usr/bin/waydroid-cli"
private=usr/libexec/waydroid-helper
install -d "$stage/$private"
sed "s|@VERSION@|$version|g" "$root/flatpak/host-service" >"$stage/$private/host-service"
chmod 755 "$stage/$private/host-service"
install -m644 "$root/waydroid_helper/tools/mount_service.py" "$root/waydroid_helper/tools/monitor_service.py" "$stage/$private/"
# Keep the isolated host package independent of GTK and the GUI logger.
# Use the same import paths as the full application, with an empty package
# initializer so no other installed copy can supply these service helpers.
install -d "$stage/$private/waydroid_helper/util"
: > "$stage/$private/waydroid_helper/__init__.py"
: > "$stage/$private/waydroid_helper/util/__init__.py"
install -m644 "$root/waydroid_helper/util/glib.py" "$root/waydroid_helper/util/mount.py" \
    "$root/waydroid_helper/util/version.py" "$stage/$private/waydroid_helper/util/"
for mode in mount monitor; do
    case "$mode" in
        mount) scope=system ;;
        monitor) scope=user ;;
    esac
    unit="waydroid-$mode.service"
    install -d "$stage/usr/lib/systemd/$scope"
    sed "s|/usr/bin/waydroid-helper --start-$mode|/$private/host-service $mode|" \
        "$root/systemd/$scope/$unit" >"$stage/usr/lib/systemd/$scope/$unit"
done
install -Dm644 "$root/dbus/id.waydro.Mount.conf" "$stage/usr/share/dbus-1/system.d/id.waydro.Mount.conf"
activation=usr/share/dbus-1/system-services/id.waydro.Mount.service
install -d "$stage/$(dirname "$activation")"
sed "s|/usr/bin/waydroid-helper --start-mount|/$private/host-service mount|" \
    "$root/dbus/id.waydro.Mount.service" >"$stage/$activation"
policy=com.jaoushingan.WaydroidHelper.policy
install -d "$stage/usr/share/polkit-1/actions"
sed 's|@package_bindir@|/usr/bin|g' "$root/data/$policy.in" >"$stage/usr/share/polkit-1/actions/$policy"
mkdir -p "$(dirname "$output")"
# Only ship files. Extracting this archive must not reset ownership, mode or
# timestamps on existing system directories such as /usr and /usr/bin.
output=$(realpath -m "$output")
(cd "$stage" && find usr -type f -print0 | LC_ALL=C sort -z |
    tar --null --no-recursion --mtime=@0 --owner=0 --group=0 --numeric-owner -czf "$output" -T -)
