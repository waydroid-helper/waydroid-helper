#!/bin/sh
set -eu

# Install build and runtime dependencies inside an Arch Linux container
# (ghcr.io/pkgforge-dev/archlinux:latest) for building a sharun AppImage.
# Debloated runtime packages (mesa-nano, icu-mini, etc.) are installed by
# appimage/build.sh after Meson compilation so full headers and GIR files
# remain available during the build.

pacman_retry() {
	n=0
	while ! pacman "$@"; do
		n=$((n + 1))
		[ "$n" -lt 3 ] || return 1
		sleep 5
	done
}

pacman_retry -Syu --needed --noconfirm \
	adwaita-icon-theme \
	android-tools \
	base-devel \
	bzip2 \
	dbus \
	desktop-file-utils \
	fakeroot \
	gettext \
	git \
	glib-networking \
	glib2-devel \
	gobject-introspection \
	gtk4 \
	hidapi \
	libadwaita \
	libdrm \
	libevdev \
	libgudev \
	librsvg \
	libshumate \
	libxkbcommon \
	libxkbcommon-x11 \
	lzip \
	meson \
	ninja \
	patchelf \
	pixman \
	python \
	python-aiofiles \
	python-cairo \
	python-cffi \
	python-dbus \
	python-gobject \
	python-httpx \
	python-pywayland \
	python-yaml \
	systemd \
	unzip \
	vim \
	vte4 \
	wayland \
	wayland-protocols \
	wget \
	wlroots0.20 \
	xorg-server-xvfb \
	zstd \
	zsync
