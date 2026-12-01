Name:           waydroid-helper
Version:        0.2.9
Release:        0.%(date +%%Y%%m%%d.%%H)%{?dist}
Summary:        A GUI application for Waydroid configuration and extension installation

License:        GPLv3+
URL:            https://github.com/waydroid-helper/waydroid-helper
Source:        {{{ git_dir_pack }}}

BuildArch:      noarch
BuildRequires:  meson >= 0.62
BuildRequires:  gettext
BuildRequires:  python3
BuildRequires:  desktop-file-utils
BuildRequires:  hicolor-icon-theme
%if 0%{?suse_version}
BuildRequires:  gtk4-tools
%else
BuildRequires:  gtk-update-icon-cache
%endif
BuildRequires:  pkgconfig(dbus-1)
BuildRequires:  pkgconfig(glib-2.0)
BuildRequires:  pkgconfig(systemd)

Requires:       python3
# Both openSUSE and Mageia expose versioned typelib() capabilities.
# Fedora ships the same typelibs in the runtime library packages below.
%if 0%{?suse_version} || 0%{?mageia}
Requires:       typelib(Gtk) = 4.0
Requires:       typelib(Adw) = 1
Requires:       typelib(Vte) = 3.91
%else
Requires:       gtk4
Requires:       libadwaita
Requires:       vte291-gtk4
%endif
Requires:       waydroid
Requires:       fakeroot
Requires:       android-tools
%if 0%{?suse_version}
# Tumbleweed can install multiple Python flavors simultaneously. Its python3-*
# aliases select modules for the interpreter used by the installed launcher.
Requires:       python3-aiofiles
Requires:       python3-httpx
Requires:       python3-pycairo
Requires:       python3-gobject >= 3.50
Requires:       python3-gobject-cairo
Requires:       python3-pywayland
Requires:       python3-PyYAML
Requires:       python3-dbus-python
%else
Requires:       python3dist(aiofiles)
Requires:       python3dist(httpx)
Requires:       python3dist(pycairo)
Requires:       python3dist(pygobject) >= 3.50
Requires:       python3dist(pywayland)
Requires:       python3dist(pyyaml)
Requires:       python3dist(dbus-python)
Requires:       python3-gobject
%endif
Recommends:     bindfs

%description
Waydroid Helper is a graphical user interface application that provides
a user-friendly way to configure Waydroid and install extensions,
including Magisk, ARM translation, and various Google services alternatives.

%prep
%autosetup -n %{name}

%build
meson setup build --prefix=%{_prefix}
meson compile -C build

%global debug_package %{nil}

%install
DESTDIR=%{buildroot} meson install -C build --no-rebuild

%files
%license COPYING
%doc README.md

# Binaries
%{_bindir}/waydroid-helper
%{_bindir}/waydroid-cli

# Application data
%{_datadir}/waydroid-helper/

# Desktop entry and icons
%{_datadir}/applications/com.jaoushingan.WaydroidHelper.desktop
%{_datadir}/icons/hicolor/scalable/apps/com.jaoushingan.WaydroidHelper.svg
%{_datadir}/icons/hicolor/symbolic/apps/com.jaoushingan.WaydroidHelper-symbolic.svg

# Metainfo and schemas
%{_datadir}/metainfo/com.jaoushingan.WaydroidHelper.metainfo.xml
%{_datadir}/glib-2.0/schemas/com.jaoushingan.WaydroidHelper.gschema.xml

# Polkit policy
%{_datadir}/polkit-1/actions/com.jaoushingan.WaydroidHelper.policy

# Localization
%{_datadir}/locale/zh_CN/LC_MESSAGES/waydroid-helper.mo
%{_datadir}/locale/de/LC_MESSAGES/waydroid-helper.mo
%{_datadir}/locale/ru/LC_MESSAGES/waydroid-helper.mo
%{_datadir}/locale/zh_TW/LC_MESSAGES/waydroid-helper.mo

# D-Bus configuration
%{_datadir}/dbus-1/system.d/id.waydro.Mount.conf
%{_datadir}/dbus-1/system-services/id.waydro.Mount.service

# Systemd services
%{_prefix}/lib/systemd/system/waydroid-mount.service
%{_prefix}/lib/systemd/user/waydroid-monitor.service

%changelog
* Sun Mar 08 2026 Rikka <ayasa0520@gmail.com> - 0.2.9-1
- Initial build
