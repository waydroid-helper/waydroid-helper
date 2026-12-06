#!/bin/sh
set -eu

# Build waydroid-helper (including Casilda embedded window and libmanette
# gamepad support) and package it into a portable sharun AppImage.
# Intended to run inside an Arch Linux build container
# (ghcr.io/pkgforge-dev/archlinux:latest) after appimage/get-dependencies.sh.

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
project_root=$(CDPATH= cd -- "$script_dir/.." && pwd)
build_dir="$project_root/.build/appimage-meson"
tools_dir="$project_root/.build/appimage-tools"

ARCH=${ARCH:-$(uname -m)}
VERSION=${VERSION:-$(awk -F"'" '/version:/ {print $2; exit}' "$project_root/meson.build")}
export ARCH VERSION

OUTPATH=${OUTPATH:-"$project_root/AppDir/dist"}
OUTNAME=${OUTNAME:-"waydroid-helper-${VERSION}-${ARCH}.AppImage"}
APPDIR=${APPDIR:-"$project_root/.build/AppDir"}
export OUTPATH OUTNAME APPDIR

# Only replace system packages with archlinux-pkgs-debloated inside CI or
# containers so running this script on a developer workstation never alters
# host Mesa/GTK packages unless explicitly opted in via DEBLOAT_PKGS=1.
if [ -z "${DEBLOAT_PKGS:-}" ]; then
	if [ -n "${CI:-}" ] || [ -f /.dockerenv ] || [ -f /run/.containerenv ]; then
		DEBLOAT_PKGS=1
	else
		DEBLOAT_PKGS=0
	fi
fi

QUICK_SHARUN_URL=${QUICK_SHARUN_URL:-https://raw.githubusercontent.com/pkgforge-dev/Anylinux-AppImages/refs/heads/main/useful-tools/quick-sharun.sh}
GET_DEBLOATED_URL=${GET_DEBLOATED_URL:-https://raw.githubusercontent.com/pkgforge-dev/Anylinux-AppImages/refs/heads/main/useful-tools/get-debloated-pkgs.sh}

download_tool() {
	dst=$1
	url=$2
	if [ -x "$dst" ]; then
		return 0
	fi
	mkdir -p "${dst%/*}"
	if command -v wget >/dev/null 2>&1; then
		wget --retry-connrefused --tries=30 "$url" -O "$dst"
	elif command -v curl >/dev/null 2>&1; then
		curl --retry-connrefused --retry 30 -fsSL "$url" -o "$dst"
	else
		printf '%s\n' "ERROR: wget or curl is required to download $url" >&2
		exit 1
	fi
	chmod +x "$dst"
}

if command -v quick-sharun >/dev/null 2>&1; then
	QUICK_SHARUN=$(command -v quick-sharun)
else
	QUICK_SHARUN="$tools_dir/quick-sharun"
	download_tool "$QUICK_SHARUN" "$QUICK_SHARUN_URL"
fi

if [ "$DEBLOAT_PKGS" = 1 ]; then
	if command -v get-debloated-pkgs >/dev/null 2>&1; then
		GET_DEBLOATED_PKGS=$(command -v get-debloated-pkgs)
	else
		GET_DEBLOATED_PKGS="$tools_dir/get-debloated-pkgs"
		download_tool "$GET_DEBLOATED_PKGS" "$GET_DEBLOATED_URL"
	fi
fi

rm -rf "$build_dir" "$APPDIR"
mkdir -p "$project_root/.build" "$OUTPATH"

meson setup "$build_dir" "$project_root" \
	--prefix=/usr \
	--libdir=lib \
	-Dbuild_appimage=true \
	-Dembedded_window=enabled \
	-Dgamepad=enabled \
	"$@"
meson compile -C "$build_dir"
meson install -C "$build_dir" --no-rebuild
glib-compile-schemas /usr/share/glib-2.0/schemas

if [ "$DEBLOAT_PKGS" = 1 ]; then
	# Install debloated Mesa/Vulkan/ICU/libxml2/glycin packages after Meson
	# build so full headers and GIR files were present during compilation.
	# Keep upstream gtk4 and librsvg to preserve full GI typelibs and Wayland/DMABUF.
	"$GET_DEBLOATED_PKGS" --add-common --prefer-nano ! gtk4-mini ! gtk3-mini ! qt6-base-mini
fi

export DESKTOP=/usr/share/applications/com.jaoushingan.WaydroidHelper.desktop
# The scalable SVG embeds a large bitmap that exceeds appimagetool's fixed
# 128 KiB SquashFS metadata sidecar slot; rasterize a 256x256 PNG for .DirIcon.
icon_png="$build_dir/com.jaoushingan.WaydroidHelper.png"
rsvg-convert -w 256 -h 256 \
	/usr/share/icons/hicolor/scalable/apps/com.jaoushingan.WaydroidHelper.svg \
	-o "$icon_png"
export ICON="$icon_png"
export DEPLOY_PYTHON=1
export DEPLOY_OPENGL=1
export DEPLOY_VULKAN=1
export DEPLOY_GLIB_NETWORKING=1
export DEPLOY_GSTREAMER=0
export DEPLOY_LOCALE=1
export STRACE_BINARY=waydroid-helper

# CLI utilities deployed for the isolated fakeroot extension-building sandbox.
# After quick-sharun wraps them, their sharun hardlinks are moved out of
# AppDir/bin into AppDir/bin/fakeroot-tools so they never shadow host tools
# during normal execution, while ensuring LD_PRELOAD=libfakeroot-0.so runs
# exclusively against bundled glibc binaries inside extension builds.
fakeroot_tools="
	bash tar gzip bzip2 lzip xz zstd unzip xxd
	sed grep find xargs gawk
	mkdir cp mv rm ln chmod chown chgrp install cat touch ls
	head tail cut tr sort uniq basename dirname readlink realpath
	stat mktemp dd wc env id mknod uname sha256sum md5sum truncate
	expr sleep test true false echo printf
"

# Assemble the explicit list of binaries, GI libraries, Python C extensions
# and data directories to pass to quick-sharun.
set -- \
	/usr/bin/waydroid-helper \
	/usr/bin/waydroid-cli \
	/usr/bin/adb \
	/usr/bin/faked \
	/usr/share/waydroid-helper \
	/usr/lib/waydroid-helper/gamepad \
	/usr/share/icons/Adwaita

for tool in $fakeroot_tools; do
	if [ -x "/usr/bin/$tool" ]; then
		set -- "$@" "/usr/bin/$tool"
	fi
done

for pattern in \
	'/usr/lib/libgtk-4.so*' \
	'/usr/lib/libadwaita-1.so*' \
	'/usr/lib/libvte-2.91-gtk4.so*' \
	'/usr/lib/libcasilda-1.0.so*' \
	'/usr/lib/libshumate-1.0.so*' \
	'/usr/lib/librsvg-2.so*' \
	'/usr/lib/libgudev-1.0.so*' \
	'/usr/lib/libfakeroot/libfakeroot-0.so' \
	'/usr/lib/waydroid-helper/gamepad/libwaydroid-helper-manette-0.2.so*' \
	'/usr/lib/python*/lib-dynload/_ssl*.so' \
	'/usr/lib/python*/lib-dynload/_hashlib*.so' \
	'/usr/lib/python*/site-packages/gi/*.so' \
	'/usr/lib/python*/site-packages/cairo/*.so' \
	'/usr/lib/python*/site-packages/pywayland/*.so' \
	'/usr/lib/python*/site-packages/_cffi_backend*.so' \
	'/usr/lib/python*/site-packages/_dbus*.so' \
	'/usr/lib/python*/site-packages/yaml/*.so'
do
	# shellcheck disable=SC2086
	for item in $pattern; do
		if [ -e "$item" ]; then
			set -- "$@" "$item"
		fi
	done
done

deploy_tmp_dir="$tools_dir/deploy"
mkdir -p "$deploy_tmp_dir"
TMPDIR="$deploy_tmp_dir" "$QUICK_SHARUN" "$@"

# Save values changed by AppRun and sharun before sourcing the bundle hooks.
# A leading 1 preserves an explicitly empty value. An empty record means unset.
{
	head -n 1 "$APPDIR/AppRun.sh"
	cat <<-'EOF'
		for name in PATH HOME XDG_CACHE_HOME XDG_CONFIG_HOME XDG_DATA_HOME \
		    XDG_DATA_DIRS XDG_CONFIG_DIRS LD_PRELOAD LD_LIBRARY_PATH PYTHONPATH PYTHONHOME \
		    GI_TYPELIB_PATH GIO_MODULE_DIR GIO_LAUNCH_DESKTOP GSETTINGS_SCHEMA_DIR \
		    GSETTINGS_BACKEND GSK_RENDERER GTK_PATH GTK_EXE_PREFIX GTK_DATA_PREFIX GTK_IM_MODULE_FILE \
		    VK_DRIVER_FILES __EGL_VENDOR_LIBRARY_DIRS __EGL_VENDOR_LIBRARY_FILENAMES \
		    __GLX_VENDOR_LIBRARY_NAME MESA_LOADER_DRIVER_OVERRIDE LIBGL_KOPPER_DRI2 \
		    VTEST_SOCKET_NAME SSL_CERT_FILE SSL_CERT_DIR XKB_CONFIG_ROOT LOCPATH
		do
		    eval 'value=${'"$name"'+1${'"$name"'}}'
		    export "WAYDROID_HELPER_HOST_$name=$value"
		done
		export WAYDROID_HELPER_HOST_PATH="1${HOSTPATH-${PATH#"$APPDIR/bin:"}}"
		for name in HOME XDG_CACHE_HOME XDG_CONFIG_HOME XDG_DATA_HOME; do
		    eval 'value=${REAL_'"$name"'-}'
		    if [ -n "$value" ]; then
		        export "WAYDROID_HELPER_HOST_$name=1$value"
		    fi
		done
		unset name value
	EOF
	tail -n +2 "$APPDIR/AppRun.sh"
} > "$APPDIR/AppRun.sh.new"
mv "$APPDIR/AppRun.sh.new" "$APPDIR/AppRun.sh"
chmod +x "$APPDIR/AppRun.sh"

# Map relocated paths inside each process. A /tmp symlink would point all
# instances of this build at whichever AppDir started last.
path_hook="$APPDIR/bin/01-path-mapping-hardcoded.hook"
if [ -f "$path_hook" ]; then
	tar -xf "$deploy_tmp_dir/sharun+helper-libs-$(uname -m).tar" \
		-C "$APPDIR/lib/sharun-preload" path-mapping.so
	{
		sed -n '/^_tmp_\(bin\|lib\|share\)=/p' "$path_hook"
		cat <<-'EOF'
			for mapping in "${_tmp_bin:-}:bin" "${_tmp_lib:-}:lib" "${_tmp_share:-}:share"; do
			    path=${mapping%%:*}
			    if [ -n "$path" ]; then
			        export PATH_MAPPING="/tmp/$path:$APPDIR/${mapping#*:}${PATH_MAPPING:+,$PATH_MAPPING}"
			    fi
			done
			unset mapping path _tmp_bin _tmp_lib _tmp_share
		EOF
	} > "$path_hook.new"
	mv "$path_hook.new" "$path_hook"
fi

# The recipe tools share the bundle's libraries and have their own sharun
# preload list. The loader applies it to each bundled tool for that exec.
tools_dir="$APPDIR/bin/fakeroot-tools"
tools_bin_dir="$tools_dir/.launchers"
mkdir -p "$tools_bin_dir"
ln -s ../../lib "$tools_dir/lib"
ln -s ../../shared "$tools_dir/shared"
ln -s ../../sharun "$tools_dir/sharun"
ln -s ../../AppRun "$tools_dir/AppRun"
ln -s libfakeroot/libfakeroot-0.so "$APPDIR/lib/libfakeroot-0.so"
printf '%s\n' libfakeroot-0.so > "$tools_dir/.preload"

cc -Os -s -static "$script_dir/fakeroot-wrap.c" -o "$tools_dir/.wrap"
chmod +x "$tools_dir/.wrap"

for tool in $fakeroot_tools; do
	if [ -e "$APPDIR/bin/$tool" ]; then
		mv "$APPDIR/bin/$tool" "$tools_bin_dir/$tool"
		ln -s .wrap "$tools_dir/$tool"
	fi
done

for alias_name in \
	python3 sh awk egrep fgrep \
	gunzip zcat bunzip2 bzcat unxz xzcat unzstd zstdcat
do
	ln -s .wrap "$tools_dir/$alias_name"
done

cat <<-'EOF' > "$APPDIR/bin/fakeroot"
#!/bin/sh
set -eu

case "$0" in
	*/*)
		_bin_dir=${0%/*}
		app_bin=$(CDPATH= cd -- "${_bin_dir:-/}" && pwd)
		;;
	*)
		app_bin=$PWD
		;;
esac
tools_bin="$app_bin/fakeroot-tools"

while [ $# -gt 0 ]; do
	case "$1" in
		--) shift; break ;;
		-u|--unknown-is-real) shift ;;
		*) break ;;
	esac
done

if [ $# -eq 0 ]; then
	printf '%s\n' 'usage: fakeroot [--] command [args...]' >&2
	exit 1
fi

export FAKED_MODE="${FAKED_MODE:-unknown-is-root}"
export FAKEROOTDONTTRYCHOWN=1
faked_out=$("$app_bin/faked")
faked_key=${faked_out%%:*}
faked_pid=${faked_out##*:}

cleanup() {
	kill -TERM "$faked_pid" 2>/dev/null || :
}
trap cleanup EXIT INT TERM

export FAKEROOTKEY="$faked_key"
export PATH="$tools_bin:$app_bin:${PATH:-/usr/bin:/bin}"

status=0
"$@" || status=$?
exit "$status"
EOF
chmod +x "$APPDIR/bin/fakeroot"

# Include AppStream metainfo and host integration reference files for users
# extracting systemd / D-Bus / polkit configs from the AppImage.
for rel in \
	share/metainfo/com.jaoushingan.WaydroidHelper.metainfo.xml \
	share/polkit-1/actions/com.jaoushingan.WaydroidHelper.policy \
	share/dbus-1/system.d/id.waydro.Mount.conf \
	share/dbus-1/system-services/id.waydro.Mount.service \
	lib/systemd/system/waydroid-mount.service \
	lib/systemd/user/waydroid-monitor.service
do
	if [ -f "/usr/$rel" ]; then
		install -Dm644 "/usr/$rel" "$APPDIR/$rel"
	fi
done

rm -f "$OUTPATH/$OUTNAME" "$OUTPATH/$OUTNAME.zsync"
# Waydroid's vold can abort host FUSE connections. Embed extraction before
# appimagetool writes the image and its update metadata.
ADD_PERMA_ENV_VARS="${ADD_PERMA_ENV_VARS:+$ADD_PERMA_ENV_VARS
}APPIMAGE_EXTRACT_AND_RUN=1" "$QUICK_SHARUN" --make-appimage
if ! "$OUTPATH/$OUTNAME" --appimage-envs | grep -Fxq 'APPIMAGE_EXTRACT_AND_RUN=1'; then
	printf '%s\n' 'ERROR: AppImage is missing its extract-and-run default' >&2
	exit 1
fi

if [ "${SKIP_APPIMAGE_TEST:-0}" != 1 ]; then
	"$QUICK_SHARUN" --test "$OUTPATH/$OUTNAME"
fi
