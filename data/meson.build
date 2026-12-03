application_id = 'com.jaoushingan.WaydroidHelper'

gnome.compile_resources(
    'waydroid-helper',
    '@0@.gresource.xml'.format(application_id),
    gresource_bundle: true,
    install: true,
    install_dir: pkgdatadir,
)

i18n.merge_file(
    input: 'com.jaoushingan.WaydroidHelper.desktop.in',
    output: 'com.jaoushingan.WaydroidHelper.desktop',
    type: 'desktop',
    po_dir: '../po',
    install: true,
    install_dir: get_option('datadir') / 'applications',
)

if get_option('install_host_services')
  conf = configuration_data()
  conf.set('package_bindir', get_option('prefix') / get_option('bindir'))

  configure_file(
      input: 'com.jaoushingan.WaydroidHelper.policy.in',
      output: 'com.jaoushingan.WaydroidHelper.policy',
      configuration: conf,
      install: true,
      install_dir: get_option('datadir') / 'polkit-1' / 'actions',
  )
endif

i18n.merge_file(
    input: 'com.jaoushingan.WaydroidHelper.metainfo.xml.in',
    output: 'com.jaoushingan.WaydroidHelper.metainfo.xml',
    po_dir: '../po',
    install: true,
    install_dir: get_option('datadir') / 'metainfo',
)

install_data(
    'com.jaoushingan.WaydroidHelper.gschema.xml',
    install_dir: get_option('datadir') / 'glib-2.0' / 'schemas',
)

data = ['devices.json']
install_data(
    data,
    install_dir: get_option('datadir') / meson.project_name() / 'data',
)

# 安装脚本文件
install_subdir(
    'scripts',
    install_dir: get_option('datadir') / meson.project_name() / 'data',
)

scalable_dir = 'icons' / 'hicolor' / 'scalable' / 'apps'
install_data(
  scalable_dir / ('@0@.svg').format(application_id),
  install_dir: get_option('datadir') / scalable_dir,
)

symbolic_dir = 'icons' / 'hicolor' / 'symbolic' / 'apps'
install_data(
  [
    symbolic_dir / ('@0@-symbolic.svg').format(application_id),
  ],
  install_dir: get_option('datadir') / symbolic_dir,
)
