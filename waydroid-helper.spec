Name:           waydroid-helper
Version:        0.3.6
Release:        0.%(date +%%Y%%m%%d.%%H)%{?dist}
Summary:        A GUI application for Waydroid configuration and extension installation

License:        GPLv3+
URL:            https://github.com/waydroid-helper/waydroid-helper
Source:        {{{ git_dir_pack }}}
%global __provides_exclude_from ^%{_libdir}/waydroid-helper/.*$
# Casilda and Manette are private. The feature conditionals below supply
# Shumate and Rsvg only for builds that use them.
%global __requires_exclude ^(libcasilda-1[.]0[.]so[.]1($|[(])|libwaydroid-helper-manette-0[.]2[.]so[.]0($|[(])|typelib[(](Casilda|Manette|Shumate|Rsvg)[)])

# Fedora 45+ and openSUSE Tumbleweed provide GTK 4.24 and wlroots 0.20.
%if 0%{?fedora} >= 45 || (0%{?suse_version} && !0%{?sle_version})
%bcond_without embedded_window
%else
%bcond_with embedded_window
%endif
%if %{with embedded_window}
%bcond_without gamepad
%else
%bcond_with gamepad
%endif

%if %{with embedded_window}
BuildRequires:  meson >= 1.8
BuildRequires:  gcc
BuildRequires:  pkgconfig(gtk4) >= 4.24
BuildRequires:  pkgconfig(wlroots-0.20)
BuildRequires:  pkgconfig(gobject-introspection-1.0)
BuildRequires:  pkgconfig(wayland-client)
BuildRequires:  pkgconfig(wayland-server)
BuildRequires:  pkgconfig(wayland-scanner)
BuildRequires:  pkgconfig(wayland-protocols)
BuildRequires:  pkgconfig(libdrm)
BuildRequires:  pkgconfig(pixman-1)
BuildRequires:  pkgconfig(xkbcommon)
%else
BuildArch:      noarch
BuildRequires:  meson >= 0.62
%endif
%if %{with gamepad}
BuildRequires:  pkgconfig(gudev-1.0)
BuildRequires:  pkgconfig(libevdev)
BuildRequires:  pkgconfig(hidapi-hidraw)
%endif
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
%if %{with embedded_window}
Requires:       typelib(Shumate) = 1.0
%endif
%if %{with gamepad}
Requires:       typelib(Rsvg) = 2.0
Requires:       typelib(GUdev) = 1.0
%endif
%else
Requires:       gtk4
Requires:       libadwaita
Requires:       vte291-gtk4
%if %{with embedded_window}
Requires:       libshumate
%endif
%if %{with gamepad}
Requires:       librsvg2
Requires:       libgudev
%endif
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
Requires:       python3-cffi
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
meson setup build --prefix=%{_prefix} --libdir=%{_libdir} --wrap-mode=nodownload \
    -Dembedded_window=%{?with_embedded_window:enabled}%{!?with_embedded_window:disabled} \
    -Dgamepad=%{?with_gamepad:enabled}%{!?with_gamepad:disabled}
meson compile -C build

%install
DESTDIR=%{buildroot} meson install -C build --no-rebuild
%if %{with embedded_window}
sh packaging/obs/install-private-casilda.sh %{buildroot} %{_libdir}
sh packaging/obs/install-subproject-license.sh casilda %{buildroot}%{_datadir}/licenses/%{name}/Casilda-COPYING
%endif
%if %{with gamepad}
sh packaging/obs/install-subproject-license.sh libmanette %{buildroot}%{_datadir}/licenses/%{name}/libmanette-COPYING
%endif

%files
%license COPYING
%if %{with embedded_window}
%license %{_datadir}/licenses/%{name}/Casilda-COPYING
%endif
%if %{with gamepad}
%license %{_datadir}/licenses/%{name}/libmanette-COPYING
%endif
%doc README.md

# Binaries
%{_bindir}/waydroid-helper
%{_bindir}/waydroid-cli

%if %{with embedded_window}
%{_libdir}/waydroid-helper/
%endif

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
* Sun Dec 27 2026 Rikka <ayasa0520@gmail.com> - 0.3.6-1
- Open the embedded window by default where supported.
- Add XtMapper 3.0.0 support and an editor for per-app profiles.
- Customize window shortcuts and switch profiles during gameplay.
- Support ordered key combinations and mouse Back and Forward buttons.
- Update the bundled scrcpy server to 5.2 and track display changes.

* Sun Dec 20 2026 Rikka <ayasa0520@gmail.com> - 0.3.5-1
- Fix the disabled Save button in Extension Settings after changing a value.
- Keep GTK signal handlers active while dialogs and pages are open.

* Sun Dec 20 2026 Rikka <ayasa0520@gmail.com> - 0.3.4-1
- Use the selected GPU and forward multi-touch input in the embedded window.
- Add optional keyboard and mouse passthrough and support relative pointer motion.
- Fix D-pad clicks, key swaps, macro scaling and mapping hint alignment.
- Refresh the extension catalog and check minimum Helper versions.

* Sun Dec 13 2026 Rikka <ayasa0520@gmail.com> - 0.3.3-1
- Restore shared folders across sessions and reduce key mapping and gamepad latency.
- Restore offline extension browsing and improve GPU selection and image version detection.

* Mon Dec 07 2026 Rikka <ayasa0520@gmail.com> - 0.3.2-1
- Update AppImage packaging, fix aim camera panning, and simplify Waydroid host integration.

* Sat Dec 05 2026 Rikka <ayasa0520@gmail.com> - 0.3.1-1
- Add Flatpak distribution and update shared folder and extension management.

* Thu Dec 03 2026 Rikka <ayasa0520@gmail.com> - 0.3.0-1
- Add the embedded Waydroid window and gamepad mapping, and update AppImage packaging.

* Sun Mar 08 2026 Rikka <ayasa0520@gmail.com> - 0.2.9-1
- Initial build
