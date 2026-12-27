project('waydroid-helper',
          version: '0.3.6',
    meson_version: '>= 0.62.0',
  default_options: [ 'warning_level=2', 'werror=false', ],
)

i18n = import('i18n')
gnome = import('gnome')
pkgdatadir = get_option('prefix') / get_option('datadir') / meson.project_name()

# Track changes to the pinned sources even when only a wrap changes.
# Meson otherwise keeps the old subproject paths in an existing build.
fs = import('fs')
fs.read('subprojects/casilda.wrap')
fs.read('subprojects/libmanette.wrap')

embedded = get_option('embedded_window').require(meson.version().version_compare('>=1.8'),
  error_message: 'Casilda requires Meson 1.8 or later')
has_embedded_window = false
if (dependency('gtk4', version: '>=4.24', required: embedded).found() and
    dependency('wlroots-0.20', required: embedded).found())
  has_embedded_window = subproject('casilda', required: embedded).found()
endif

gamepad = get_option('gamepad').require(has_embedded_window,
  error_message: 'Gamepad input requires the embedded window')
has_gamepad = subproject('libmanette', required: gamepad, default_options: [
  'demos=false', 'build-tests=false', 'vapi=false', 'introspection=true', 'gudev=enabled',
]).found()
summary({'Embedded window': has_embedded_window, 'Gamepad': has_gamepad}, bool_yn: true)

subdir('data')
subdir('waydroid_helper')
subdir('po')
if get_option('install_host_services')
  subdir('dbus')
  subdir('systemd')
endif

gnome.post_install(
     glib_compile_schemas: true,
    gtk_update_icon_cache: true,
  update_desktop_database: true,
)
