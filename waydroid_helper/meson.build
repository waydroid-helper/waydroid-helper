moduledir = pkgdatadir / 'waydroid_helper'
python = import('python')

conf = configuration_data()
conf.set('EMBEDDED_WINDOW', has_embedded_window ? 'True' : 'False')
conf.set('GAMEPAD', has_gamepad ? 'True' : 'False')
conf.set('VERSION', meson.project_version())
conf.set('prefix', get_option('prefix'))
conf.set('localedir', get_option('prefix') / get_option('localedir'))
conf.set('pkgdatadir', pkgdatadir)
conf.set('libdir', get_option('prefix') / get_option('libdir'))
conf.set('datadir', get_option('prefix') / get_option('datadir'))
conf.set('bindir', get_option('prefix') / get_option('bindir'))
conf.set('project_name',  meson.project_name())
conf.set('PYTHON', python.find_installation('python3').full_path())
build_appimage = get_option('build_appimage')

if build_appimage
    conf.set('build_appimage', 'True')
else
    conf.set('build_appimage', 'False')
endif

configure_file(input: 'build_features.py.in', output: 'build_features.py',
               configuration: conf, install_dir: moduledir)

configure_file(
    input: 'waydroid-helper.in',
    output: 'waydroid-helper',
    configuration: conf,
    install: true,
    install_dir: get_option('bindir'),
    install_mode: 'rwxr-xr-x',
)

configure_file(
    input: 'waydroid-cli.in',
    output: 'waydroid-cli',
    configuration: conf,
    install: true,
    install_dir: get_option('bindir'),
    install_mode: 'rwxr-xr-x',
)

# Keep the install manifest explicit. Use each directory as both source and
# destination so a module cannot be silently flattened into another package.
module_files = {
    '.': [
        '__init__.py',
        'cage_command.py',
        'extensions_page.py',
        'main.py',
        'model_controller.py',
        'models.py',
        'sdk.py',
        'waydroid.py',
    ],
    'compat_widget': [
        '__init__.py',
        'animation_target.py',
        'banner.py',
        'dialog.py',
        'file_dialog.py',
        'header_bar.py',
        'message_dialog.py',
        'navigation_page.py',
        'navigation_view.py',
        'spinner.py',
        'stack_toolbar.py',
        'toolbar_view.py',
    ],
    'config': [
        '__init__.py',
        'file_manager.py',
        'models.py',
    ],
    'controller': [
        '__init__.py',
    ],
    'controller/android': [
        '__init__.py',
        'input.py',
        'keycodes.py',
        'task-monitor.dex',
    ],
    'controller/app': [
        'desktop_ime_setup.py',
        'embedded_session.py',
        'emulator_device_settings.py',
        'emulator_display.py',
        'emulator_editor.py',
        'emulator_gamepad.py',
        'emulator_location.py',
        'emulator_location_dialog.py',
        'emulator_preferences.py',
        'emulator_tabs.py',
        'emulator_tasks.py',
        'emulator_toolbar.py',
        'emulator_tools.py',
        'emulator_viewport.py',
        'emulator_window.py',
        'emulator_xtmapper.py',
        'gamepad_preview.py',
        'gamepad_settings.py',
        'host_ime.py',
        'input_event_factory.py',
        'input_recording.py',
        'mapping_panel.py',
        'mapping_profiles.py',
        'mapping_profiles_dialog.py',
        'mode_controller.py',
        'scrcpy_lifecycle.py',
        'widget_layout_key_codec.py',
        'widget_layout_service.py',
        'widget_settings_popover.py',
        'widget_transparency_controller.py',
        'window.py',
        'window_input_router.py',
        'workspace_manager.py',
    ],
    'controller/xtmapper': [
        '__init__.py',
        'codec.py',
        'controller.py',
        'controls.py',
        'device.py',
        'gestures.py',
        'profile.py',
        'repository.py',
        'service.py',
        'session.py',
    ],
    'controller/xtmapper/ui': [
        '__init__.py',
        'canvas.py',
        'editor.py',
        'settings.py',
        'targets.py',
    ],
    'controller/core': [
        '__init__.py',
        'camera_pan.py',
        'constants.py',
        'control_msg.py',
        'event_bus.py',
        'gamepad_right_stick.py',
        'key_system.py',
        'pinch.py',
        'runtime.py',
        'server.py',
        'types.py',
        'utils.py',
    ],
    'controller/core/handler': [
        '__init__.py',
        'event_handlers.py',
    ],
    'controller/core/handler/default': [
        '__init__.py',
        'default_event_handler.py',
        'default_key_handler.py',
        'default_mouse_handler.py',
        'default_touch_handler.py',
    ],
    'controller/core/handler/mapping': [
        '__init__.py',
        'key_mapping_event_handler.py',
        'key_mapping_manager.py',
    ],
    'controller/gamepad': [
        '__init__.py',
        'artwork.py',
        'diagram.py',
        'hardware.py',
        'layout.py',
    ],
    'controller/platform': [
        '__init__.py',
        'base.py',
    ],
    'controller/platform/wayland': [
        '__init__.py',
        'platform.py',
    ],
    'controller/platform/x11': [
        '__init__.py',
        'platform.py',
    ],
    'controller/third_party': [
        'LICENSE',
        'scrcpy-server',
    ],
    'controller/ui': [
        '__init__.py',
        'editor_controls.py',
        'layout_file_actions.py',
        'menus.py',
        'styles.py',
        'swipe_placement.py',
    ],
    'controller/widgets': [
        '__init__.py',
        'config.py',
        'factory.py',
        'spec.py',
    ],
    'controller/widgets/base': [
        '__init__.py',
        'base_widget.py',
        'binding_art.py',
        'cast_cancel_button.py',
        'control_art.py',
        'decorator_contracts.py',
        'draw_overlay.py',
        'editable_widget.py',
        'edit_controls.py',
        'edit_interaction.py',
        'mode_layout.py',
        'paired_gesture.py',
        'pan_anchor.py',
        'placed_path.py',
        'resize_handles.py',
        'stroke_config.py',
        'timed_gesture.py',
        'touch_control.py',
        'trigger_path.py',
        'trigger_repeat.py',
        'trigger_thresholds.py',
    ],
    'controller/widgets/components': [
        '__init__.py',
        'aim.py',
        'analog_stick.py',
        'cancel_casting.py',
        'directional_pad.py',
        'fire.py',
        'gamepad_skill_casting.py',
        'gestures.py',
        'macro.py',
        'recorded_action.py',
        'repeated_click.py',
        'right_click_to_walk.py',
        'single_click.py',
        'skill_casting.py',
        'trigger_gestures.py',
    ],
    'controller/widgets/decorators': [
        '__init__.py',
        'base_decorator.py',
        'editable.py',
        'editable_session.py',
        'resizable.py',
        'resize_geometry.py',
    ],
    'extensions': [
        '__init__.py',
        'downloader.py',
        'hooks.py',
        'manager.py',
        'models.py',
        'repository.py',
        'resolver.py',
        'runner.py',
        'settings.py',
        'systemd_user.py',
    ],
    'extensions/ui': [
        '__init__.py',
        'browse_view.py',
        'confirmation.py',
        'detail_page.py',
        'extension_row.py',
        'extensions_page.py',
        'installed_view.py',
        'settings_dialog.py',
        'styles.py',
    ],
    'tools': [
        '__init__.py',
        'monitor_service.py',
        'mount_service.py',
    ],
    'ui': [
        '__init__.py',
        'general_page.py',
        'gpu_combo_row.py',
        'gsf_retriever.py',
        'host_integration.py',
        'infobar.py',
        'instance_detail_page.py',
        'key_mapping_preference_dialog.py',
        'mapper_input_rows.py',
        'popovers.py',
        'props_page.py',
        'scripts_page.py',
        'shared_folder.py',
        'shared_folder_dialog.py',
        'window.py',
    ],
    'util': [
        '__init__.py',
        'abx_reader.py',
        'adb_helper.py',
        'android_image.py',
        'arch.py',
        'host.py',
        'log.py',
        'mount.py',
        'numeric.py',
        'state_waiter.py',
        'storage.py',
        'subprocess_manager.py',
        'task.py',
        'template.py',
        'version.py',
        'weak_ref.py',
    ],
}

foreach directory, names : module_files
    sources = []
    foreach name : names
        sources += [directory / name]
    endforeach
    install_data(sources, install_dir: moduledir / directory)
endforeach
