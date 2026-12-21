"""Decorated emulator window sharing the existing mapping workspace."""

import asyncio
from gettext import gettext as _

from gi.repository import Gdk, Gio, GLib, Graphene, Gtk

from waydroid_helper.controller.widgets.spec import EditingContext
from waydroid_helper.util.task import Task
from waydroid_helper.controller.android.input import AKeyEventAction, AMotionEventAction
from waydroid_helper.controller.android.keycodes import AKeyCode
from waydroid_helper.controller.app.embedded_session import (
    EmbeddedSession,
    compositor_type,
)
from waydroid_helper.controller.app.emulator_display import (
    apply_android_mode,
    clear_conflicting_native_size,
    load_display_mode,
    prepare_embedded_display,
    read_native_size,
    startup_display_mode,
    store_display_mode,
)
from waydroid_helper.controller.app.emulator_device_settings import DeviceSettings
from waydroid_helper.controller.app.emulator_editor import EditorHost
from waydroid_helper.build_features import GAMEPAD
from waydroid_helper.controller.app.desktop_ime_setup import DesktopImeSetup
from waydroid_helper.controller.app.host_ime import HostIme
from waydroid_helper.controller.app.input_recording import InputRecording
from waydroid_helper.controller.app.mapping_panel import HelperEditor
from waydroid_helper.controller.app.mapping_profiles import ProfileWorkspace
from waydroid_helper.controller.app.mapping_profiles_dialog import MappingProfilesDialog
from waydroid_helper.controller.app.emulator_tools import EmulatorTools
from waydroid_helper.controller.app.emulator_tasks import AndroidTasks
from waydroid_helper.controller.app.emulator_toolbar import EmulatorToolbar
from waydroid_helper.controller.app.emulator_viewport import EmulatorViewport
from waydroid_helper.controller.app.emulator_xtmapper import EmulatorMapperHost
from waydroid_helper.controller.xtmapper.controller import XtMapperController
from waydroid_helper.controller.app.window import MappingWindow
from waydroid_helper.compat_widget import MessageDialog, ToolbarView
from waydroid_helper.controller.core.control_msg import InjectKeycodeMsg
from waydroid_helper.controller.core.event_bus import Event, EventType
from waydroid_helper.controller.core.handler.mapping.key_mapping_event_handler import (
    TextInputMappingHandler,
)
from waydroid_helper.extensions.repository import ExtensionRepository
from waydroid_helper.models import SessionState
from waydroid_helper.util.host import APP_ID, app_config_dir
from waydroid_helper.util.state_waiter import wait_for_state
from waydroid_helper.util.subprocess_manager import launch_helper
from waydroid_helper.util.log import logger
from waydroid_helper.util.numeric import clamp


class WindowResizeGrip(Gtk.Box):
    """Leave controls at the edge of the Android screen accessible."""

    def __init__(self, editors: EditorHost, **kwargs):
        super().__init__(**kwargs)
        self.editors = editors

    def do_contains(self, x, y):
        if not Gtk.Widget.do_contains(self, x, y):
            return False
        editor = self.editors.current
        if editor is None:
            return True
        valid, point = self.compute_point(editor.canvas, Graphene.Point().init(x, y))
        return not valid or not editor.has_control_at(point.x, point.y)


class EmulatorWindow(MappingWindow):
    embedded = True

    def create_key_mapping_handler(self):
        return TextInputMappingHandler(
            self.key_mapping_manager, lambda: self.send_key(AKeyCode.AKEYCODE_BACK)
        )

    def build_canvas(self, overlay):
        self.session = EmbeddedSession()
        self.edit_shade = Gtk.Box(can_target=False, visible=False)
        self.edit_shade.add_css_class("mapping-edit-shade")
        overlay.add_overlay(self.edit_shade)
        self.fixed.set_visible(False)
        overlay.add_overlay(self.fixed)
        overlay.set_focusable(True)
        return overlay

    def control_display(self):
        return self.session.socket

    def setup_window(self):
        # The emulator uses a display-specific application ID. Register the
        # shared icons before GTK creates the header or opens the control menu.
        theme = Gtk.IconTheme.get_for_display(self.get_display())
        icon_path = "/com/jaoushingan/WaydroidHelper/mapping-icons"
        if icon_path not in (theme.get_resource_path() or ()):
            theme.add_resource_path(icon_path)
        self.set_title(_("Waydroid Emulator"))
        self.extension_repository = ExtensionRepository()
        prepare_embedded_display(self.get_display(), self.extension_repository)
        self.viewport = EmulatorViewport(compositor_type()(socket=self.session.socket), self.canvas)
        self.viewport.connect("notify::canvas-scale", self._redraw_controls)
        self.viewport.set_mapping_input(False)
        self.screen_geometry.set_host_resolution(*self.viewport.mapping_size)
        self.notification_box.set_margin_top(12)
        self.preferences = Gio.Settings.new(APP_ID)
        self.restarting = False
        self.restart_dialog = None
        self.close_dialog = None
        self.device_settings = None
        self.active_display_mode = None
        self._display_connected = False
        self.last_display_mode = load_display_mode(
            self.preferences, "emulator-last-display-mode"
        )
        self.tools = EmulatorTools(self, self.adb)
        self.recorder = InputRecording(
            self,
            read_input_windows=self.adb.read_input_windows,
            on_recording_changed=self._sync_input_route,
        )
        self.editors = EditorHost()
        self.xtmapper = XtMapperController(EmulatorMapperHost(self))
        self.gamepad = None
        if GAMEPAD:
            from waydroid_helper.controller.app.emulator_gamepad import GamepadInput
            self.gamepad = GamepadInput(self, self._redraw_controls)
        profiles = app_config_dir() / "profiles"
        self.profiles = ProfileWorkspace(
            profiles,
            capture=lambda: self.layout_service.serialize_layout(self.workspace_manager.iter_widgets()),
            restore=lambda data: self.layout_service.restore_layout(
                data, self.widget_factory, lambda: self.on_clear_widgets(None), self.attach_widget_at_position
            ),
            release_input=self._release_mapping_input,
        )
        self.foreground_package = "home"
        self.foreground_task = 0
        self.profile_dialog = None
        self.preferences.connect(
            "changed::emulator-hint-opacity", self._sync_hint_opacity
        )
        self._sync_hint_opacity(self.preferences, "emulator-hint-opacity")
        self.profiles.load_initial()
        self.mini_width = None
        self._pending_resize = 0
        self.android_tasks = None
        self.host_ime = HostIme(self, self._ime_changed)
        self.ime_setup = DesktopImeSetup(self, self.host_ime)
        self.toolbar = EmulatorToolbar(self, self.adb)
        self.status_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            visible=False,
        )
        self.status_box.add_css_class("emulator-status")
        self.status = Gtk.Label(
            wrap=True, max_width_chars=44, justify=Gtk.Justification.CENTER
        )
        self.status_box.append(self.status)
        self.retry = Gtk.Button(label=_("Retry"), halign=Gtk.Align.CENTER)
        self.retry.connect("clicked", lambda *_: self.start_android())
        self.status_box.append(self.retry)
        self.event_bus.subscribe(
            EventType.CONTROL_CONNECTED, self._on_control_connected, subscriber=self
        )
        frame = Gtk.Overlay()
        frame.set_child(self.viewport)
        frame.add_overlay(self.status_box)

        self.exit_fullscreen = Gtk.Button(
            icon_name="view-restore-symbolic",
            tooltip_text=_("Exit fullscreen (F11)"),
            halign=Gtk.Align.END,
            valign=Gtk.Align.START,
            margin_top=6,
            margin_end=6,
            visible=False,
        )
        self.exit_fullscreen.connect("clicked", lambda *_: self.toggle_fullscreen())
        frame.add_overlay(self.exit_fullscreen)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._reveal_fullscreen_control)
        frame.add_controller(motion)

        box = ToolbarView()
        box.add_top_bar(self.toolbar.widget)
        box.set_content(frame)
        decoration = Gtk.Overlay()
        decoration.set_child(box)
        self.resize_handles = self._add_resize_handles(decoration)
        self.set_content(decoration)
        self.viewport.set_name("emulator-display")
        # A rounded clip over the guest prevents GTK from offloading its
        # buffer. Only square the two corners touching the Android display.
        if self.viewport.can_offload:
            self.add_css_class("emulator-display-window")
        self.style_manager.add_custom_style("""
            window.emulator-display-window, window.emulator-display-window > contents {
                border-bottom-left-radius: 0;
                border-bottom-right-radius: 0;
            }
            #emulator-display { background: black; }
            #emulator-display #mode-notification-box { padding: 5px 12px; border-radius: 14px; }
            #emulator-display #mode-notification-label { font-size: 13px; font-weight: 500; }
            .mapping-edit-shade { background-color: rgba(0, 0, 0, .48); }
            .emulator-header { min-height: 36px; padding: 0 6px; }
            .emulator-header .emulator-tool > button, .emulator-header button.emulator-tool,
            .emulator-header windowcontrols button { min-width: 28px; min-height: 26px; padding: 2px 4px; }
            .emulator-header headerbar.compact .emulator-tool > button,
            .emulator-header headerbar.compact windowcontrols button { padding-left: 0; padding-right: 0; }
            .emulator-status { color: white; background: alpha(black, .75); }
            .emulator-status { padding: 8px 14px; border-radius: 8px; }

        """)
        self.set_resizable(False)
        remembered = self.preferences.get_int("emulator-window-width")
        self._set_width(
            remembered
            if self.preferences.get_boolean("emulator-remember-size") and remembered > 0
            else self.viewport.DEFAULT_WINDOW_SIZE[0]
        )
        self._update_resize_handles()
        self.preferences.connect(
            "changed::emulator-lock-size", self._update_resize_handles
        )
        self.connect("notify::maximized", self._update_resize_handles)
        self.connect("notify::fullscreened", self._fullscreen_changed)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self._f1_pressed = False
        keys.connect("key-pressed", self._on_shortcut)
        keys.connect("key-released", self._on_shortcut_release)
        self.add_controller(keys)
        click = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", lambda _gesture, _count, x, y: self._on_canvas_press(x, y))
        self.canvas.add_controller(click)
        capture = Gtk.EventControllerLegacy(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        capture.connect("event", self._on_canvas_event)
        self.canvas.add_controller(capture)
        # In passthrough mode the guest is the pointer target. Check bindings
        # in capture, before Casilda's click and scroll controllers run.
        self._guest_buttons = set()
        self._guest_events = Gtk.EventControllerLegacy()
        self._guest_events.connect("event", self._on_guest_event)
        self._guest_scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        self._guest_scroll.connect("scroll", self._on_guest_scroll)
        for controller in (self._guest_events, self._guest_scroll):
            controller.set_propagation_phase(Gtk.PropagationPhase.NONE)
            self.viewport.guest.add_controller(controller)
        self.preferences.connect("changed::emulator-input-passthrough", self._sync_input_route)
        self.connect("notify::cursor", self._sync_pointer_target)
        self._placed_controls = self.fixed.observe_children()
        self._placed_controls.connect(
            "items-changed", lambda *_: self.queue_editor_refresh()
        )
        self.startup = None
        return self.viewport.guest

    def start_window(self):
        if self.find_property("visible-dialog"):
            self.connect("notify::visible-dialog", self._on_input_focus_changed)
        self.connect("map", self._on_map)
        self.switch_mode(self.MAPPING_MODE)

    def _sync_hint_opacity(self, settings, key):
        controller = self.widget_transparency_controller
        controller.hint_opacity = settings.get_double(key)
        controller.apply_to_all()

    def _on_map(self, _window):
        self.disconnect_by_func(self._on_map)
        self.start_android()

    def _sync_mapping_geometry(self):
        size = self.viewport.mapping_size
        if self.screen_geometry.get_host_resolution() == size:
            return
        # The guest can announce its logical dimensions after the home profile
        # has already loaded. Reproject from stored layout coordinates once.
        # Ordinary host-window resizes only change the viewport transform.
        self._release_mapping_input()
        edit = self.profiles.edit
        working = self.profiles.capture() if edit else None
        self.screen_geometry.set_host_resolution(*size)
        if edit:
            # Both snapshots must use the same coordinate space for the Save
            # button's dirty check. Cancel already restores a versioned layout.
            self.profiles.restore(edit.initial)
            edit.initial = self.profiles.capture()
            self.profiles.restore(working)
        else:
            self.profiles.load_initial()

    def _use_waydroid_geometry(self, native_size):
        # Waydroid opts out of maximized xdg configure events when either
        # persistent dimension is set. Fit that user-sized surface as a unit,
        # with the negotiated startup extent filling any unspecified axis.
        configured = [
            int(value) if value.isdecimal() else 0 for value in native_size
        ]
        guest_w, guest_h = self.viewport.output_size
        size = (
            (configured[0] or guest_w, configured[1] or guest_h)
            if any(configured)
            else None
        )
        self._configure_output(size)

    def _configure_output(self, size):
        if size == self.viewport.configured_output:
            return
        self.viewport.set_configured_output(size)
        self._sync_mapping_geometry()
        self._set_width(self.windowed_width)

    def start_android(self):
        self.status_box.set_visible(False)
        self.retry.set_label(_("Retry"))
        if self.startup and not self.startup.done():
            self.scrcpy_lifecycle.start()
            return
        self._sync_input_route(connected=False)
        self.startup = asyncio.create_task(self._start())

    async def _start_with_display_mode(self, mode):
        # Advertise the configured Wayland output before Android's HWC
        # connects. The allocation then stays stable during host-window resizes.
        logical_size = mode.logical_size(self.get_surface().get_scale())
        self._configure_output(logical_size)
        # GTK applies queue_allocate() on the next layout pass. Wait for the
        # output actually advertised to Android before starting its compositor.
        if not await wait_for_state(self.viewport, logical_size, timeout=5, state_property="output-size"):
            raise TimeoutError("Timed out waiting for the Android display allocation")
        address = await self.session.start(dpi=mode.dpi)
        native_size = await read_native_size(self.session.properties)
        if await clear_conflicting_native_size(self.session.properties, native_size, logical_size):
            # A previous version persisted fixed HWC dimensions in Android.
            # They can only be cleared once the guest property service is up.
            # Relaunch our own session so HWC picks up the now-unpinned output.
            logger.info("Reopening embedded Waydroid after clearing fixed output %s", native_size)
            await self.session.close()
            address = await self.session.start(dpi=mode.dpi)
            # System-level Waydroid properties may be imported on every boot.
            # Fit that physical output if it returns. Android still receives
            # the requested logical resolution through the window manager.
            native_size = await read_native_size(self.session.properties)
            if any(native_size):
                logger.warning("Waydroid restored fixed display dimensions %s", native_size)
                self._use_waydroid_geometry(native_size)
        return address

    async def _confirm_session_switch(self, previous):
        dialog = MessageDialog(
            heading=_("Session Will Be Stopped"),
            body=_(
                "Opening the emulator will restart the current Waydroid session. Open Android apps will close."
            ),
            parent=self,
        )
        dialog.add_response(Gtk.ResponseType.CANCEL, _("Cancel"))
        dialog.add_response(Gtk.ResponseType.OK, _("Continue"))
        dialog.set_response_appearance(Gtk.ResponseType.OK, "destructive-action")
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        if await dialog.wait_response() != Gtk.ResponseType.OK:
            return False
        await self.session.stop_confirmed_session(previous.wayland_display)
        return True

    async def _wait_for_adb_authorization(self, adb):
        try:
            await adb.wait_for_authorization(on_unauthorized=self._show_adb_authorization)
        finally:
            self._dismiss_adb_authorization()

    async def _start(self):
        observer = None
        try:
            status = await self.session.status()
            if (
                status.state == SessionState.RUNNING
                and status.wayland_display != self.session.socket
            ):
                if not await self._confirm_session_switch(status):
                    self.request_shutdown()
                    return
            mode = self.selected_display_mode()
            address = await self._start_with_display_mode(mode)
            service = self.scrcpy_lifecycle
            self.adb.serial = f"{address}:5555"
            await self._wait_for_adb_authorization(self.adb)
            await apply_android_mode(self.adb.serial, mode)
            self._set_active_display_mode(mode)
            self.xtmapper.attach(self.adb.serial)
            service.start()
            self.android_tasks = AndroidTasks(
                self.adb.serial,
                self._tasks_changed,
                self.show_notification,
                # Losing the tab monitor says nothing about the foreground app.
                unavailable=lambda: self.toolbar.tabs.update_tasks([], 0),
            )
            observer = asyncio.create_task(self.android_tasks.observe())
            try:
                await self.tools.location.attach(self.adb.serial)
            except Exception as error:
                logger.exception("Could not restore virtual GPS on %s", self.session.socket)
                self.show_notification(str(error))
            await asyncio.shield(self.session.launcher.task())
            raise ConnectionError(_("Waydroid session ended."))
        except Exception as error:
            logger.exception("Embedded display on %s: %s", self.session.socket, error)
            self.status.set_label(str(error) or _("Timed out waiting for Waydroid."))
            self.status_box.set_visible(True)
        finally:
            self.fixed.set_visible(False)
            self._set_active_display_mode(None, connected=False)
            self._release_mapping_input()
            self._sync_input_route(connected=False)
            self.key_mapping_handler.forget_presses()
            await self.xtmapper.detach()
            await self.cleanup_scrcpy()
            await self.tools.location.detach()
            await self.ime_setup.detach()
            if observer:
                observer.cancel()
                await asyncio.gather(observer, return_exceptions=True)
                self.android_tasks = None
                self._tasks_changed([], 0)

    def _on_control_connected(self, _event):
        if self._is_closing:
            return
        self.status_box.set_visible(False)
        self._sync_control_input()

    def _sync_control_input(self):
        available = self.server.input_available()
        self.fixed.set_visible(available and not self.xtmapper.active)
        self._sync_input_route(connected=available)
        self._sync_display_settings()

    def mapper_changed(self):
        self._release_mapping_input()
        self.key_mapping_handler.forget_presses()
        self._guest_buttons.clear()
        self._sync_control_input()
        if not self.xtmapper.active:
            self.select_input()
        self.toolbar.sync_mode()

    def sync_mapper_settings(self):
        if self.device_settings:
            self.device_settings.input.sync()
        self.toolbar.sync_mode()

    def focus_input(self):
        if editor := self.editors.current:
            editor.canvas.grab_focus()
            return
        target = self.canvas if self.canvas.get_focusable() else self.viewport.guest
        target.grab_focus()

    def _sync_input_route(self, *_, connected=None):
        if self._is_closing:
            return
        if connected is None:
            connected = self.server.input_available()
        # XtMapper's Wayland surface needs both keyboard and pointer focus.
        # A connected scrcpy control channel still serves the navigation bar.
        connected = connected and not self.xtmapper.active
        if not connected:
            self._guest_buttons.clear()
        elif self._guest_buttons:
            # Changing the GTK target cancels Casilda's click gesture.
            # Let it deliver the matching release before switching routes.
            return
        native = (
            connected
            and self.current_mode == self.MAPPING_MODE
            and self.recorder.started is None
            and self.preferences.get_boolean("emulator-input-passthrough")
        )
        if self.default_handler.native_passthrough != native:
            # End the old route before moving the pointer target. Do not
            # cancel a recording which is just switching to scrcpy.
            self.key_mapping_handler.forget_presses()
            super()._release_mapping_input()
            self.default_handler.native_passthrough = native
            phase = Gtk.PropagationPhase.CAPTURE if native else Gtk.PropagationPhase.NONE
            self._guest_events.set_propagation_phase(phase)
            self._guest_scroll.set_propagation_phase(phase)
        self.viewport.set_mapping_input(connected, passthrough=native)
        self._sync_pointer_target()

    def _sync_pointer_target(self, *_):
        if self._is_closing or not self.default_handler.native_passthrough or self._guest_buttons:
            return
        # Aim and Fire own relative motion and hide the window cursor. Keep
        # guest cursor requests and native motion out of that interaction.
        cursor = self.get_cursor()
        self.viewport.set_pointer_target(cursor is not None and cursor.get_name() == "none")

    def _on_guest_scroll(self, controller, dx, dy):
        return self.input_router.on_window_mouse_scroll(controller, dx, dy)

    def _on_guest_event(self, controller, _event):
        event = controller.get_current_event()
        if event is None or self._is_closing or not self.server.input_available():
            return False
        if isinstance(event, Gdk.TouchEvent):
            return self._on_canvas_event(controller, event)
        kind = event.get_event_type()
        if kind == Gdk.EventType.TOUCHPAD_PINCH:
            phase = {
                Gdk.TouchpadGesturePhase.BEGIN: "begin",
                Gdk.TouchpadGesturePhase.UPDATE: "scale-changed",
                Gdk.TouchpadGesturePhase.END: "end",
                Gdk.TouchpadGesturePhase.CANCEL: "cancel",
            }[event.get_gesture_phase()]
            self.input_router.on_window_mouse_zoom(controller, event.get_pinch_scale(), phase)
            return True
        if kind == Gdk.EventType.MOTION_NOTIFY:
            pos = self.input_event_factory.event_position(event)
            if pos is not None:
                # Some backends omit the cursor position on Ctrl+wheel.
                self.default_handler.mouse_handler.remember_position(*pos)
                self.input_router.on_window_mouse_motion(controller, *pos)
            return self.pointer_input_ownership.blocks_default_mouse_input()
        if kind in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
            button = event.get_button()
            if kind == Gdk.EventType.BUTTON_PRESS and button == Gdk.BUTTON_PRIMARY:
                pos = self.input_event_factory.event_position(event)
                if pos is not None:
                    self._on_canvas_press(*pos)
            handled = self.input_router.on_window_mouse_event(controller, event)
            if kind == Gdk.EventType.BUTTON_PRESS and not handled:
                self._guest_buttons.add(button)
            elif kind == Gdk.EventType.BUTTON_RELEASE and button in self._guest_buttons:
                self._guest_buttons.remove(button)
                GLib.idle_add(self._sync_input_route)
                return False
            return handled
        return False

    def _on_control_display_changed(self, event):
        super()._on_control_display_changed(event)
        self.key_mapping_handler.forget_presses()
        self._sync_control_input()

    def _on_control_disconnected(self, event):
        super()._on_control_disconnected(event)
        self.key_mapping_handler.forget_presses()
        self._sync_control_input()

    def _on_control_unavailable(self, message):
        self.status.set_label(message)
        self.retry.set_label(_("Reconnect Android input"))
        self.status_box.set_visible(True)

    def dialog_visible(self):
        # Adw.Window versions predating Adw.Dialog have no visible-dialog.
        return bool(self.find_property("visible-dialog") and self.get_property("visible-dialog"))

    def _on_input_focus_changed(self, *_):
        if not self.is_active() or self.dialog_visible():
            self.key_mapping_handler.forget_presses()
            if not self.is_active():
                self._f1_pressed = False
                if editor := self.editors.current:
                    editor.forget_keys()
                self.input_router.forget_input()
                if self._guest_buttons:
                    # The release may be delivered to a different window.
                    self._guest_buttons.clear()
                    self._sync_input_route()
            self._release_mapping_input()

    def _ime_changed(self, visible):
        if visible == self.key_mapping_handler.ime_visible:
            return
        self.key_mapping_handler.set_ime_visible(visible)
        logger.debug("Embedded Android IME visible=%s", visible)
        if visible and self.current_mode == self.MAPPING_MODE:
            self._release_mapping_input(reset_device=False)

    def _release_mapping_input(self, *, reset_device=True):
        if self.gamepad:
            self.gamepad.reset()
        if self.recorder.player or (reset_device and self.recorder.started is not None):
            self.recorder.stop()
        super()._release_mapping_input(reset_device=reset_device)

    def _tasks_changed(self, apps, active):
        self.toolbar.tabs.update_tasks(apps, active)
        package = next((app["package"] for app in apps if app["id"] == active), "home")
        # Android can change the foreground independently of our tab buttons.
        # Keep the edit transaction tied to its original package until exit.
        if (self.foreground_task, self.foreground_package) != (active, package):
            self.foreground_task = active
            self.foreground_package = package
            self.xtmapper.foreground_changed()
        if package != self.profiles.package and not self.profiles.edit:
            if self.profile_dialog:
                self.profile_dialog.close()
            self.select_input()

    def select_input(self, kind=None):
        if self.profiles.edit or self.xtmapper.active:
            return
        if self.foreground_package != self.profiles.package or (
            kind and kind != self.profiles.kind
        ):
            self._release_mapping_input()
            try:
                self.profiles.switch(self.foreground_package, kind)
            except (ValueError, OSError) as error:
                self.show_notification(str(error))
        self.toolbar.sync_mode()

    def open_profiles(self):
        if self.profiles.edit or self.xtmapper.active:
            return
        if self.profile_dialog is None:
            self.profile_dialog = MappingProfilesDialog(self, self.profiles.kind)
            self.profile_dialog.on_dismissed(
                lambda *_: setattr(self, "profile_dialog", None)
            )
        self.profile_dialog.present()

    def editing_context(self):
        return EditingContext(self.profiles.kind, lambda: self.gamepad.available_triggers if self.gamepad else set())

    def place_at_point(self, widget, x, y):
        width, height = self.screen_geometry.get_host_resolution()
        x = round(clamp(x - widget.width / 2, 0, width - widget.width))
        y = round(clamp(y - widget.height / 2, 0, height - widget.height))
        self.create_widget_at_position(widget, x, y)
        self.workspace_manager.clear_all_selections()
        widget.set_selected(True)
        widget.grab_focus()

    def attach_widget_at_position(self, widget, x, y):
        widget.enable_hint_settings()
        super().attach_widget_at_position(widget, x, y)
        widget.get_config_manager().connect(
            "config-changed", lambda *_: self.queue_editor_refresh()
        )
        self.queue_editor_refresh()

    def _redraw_controls(self, *_args):
        for widget in self.workspace_manager.iter_widgets():
            widget.queue_draw()

    def queue_editor_refresh(self):
        if self.profiles.edit:
            self.editors.queue_sync()

    def edit_profile(self, new=False, ident=None):
        if self.profiles.edit or self.xtmapper.active or self.xtmapper.busy:
            return
        self._release_mapping_input()
        try:
            self.profiles.begin_edit(new, ident)
        except (ValueError, OSError) as error:
            self.show_notification(str(error))
            return
        super().switch_mode(self.EDIT_MODE)

    def finish_profile(self, save):
        # Window shortcuts and header buttons bypass the masked canvas.
        if self.settings_popover_presenter.modal_active:
            return False
        try:
            if save:
                # Keyboard shortcuts can save with a keycap still focused.
                # Commit its pending chord before serializing the layout.
                self.clear_all_selections()
            self.profiles.finish(save)
        except (OSError, ValueError) as error:
            logger.exception("Failed to finish mapping profile")
            self.show_notification(str(error))
            return False
        super().switch_mode(self.MAPPING_MODE)
        self.xtmapper.restore_if_ready()
        self.select_input()
        return True

    def cycle_profile(self, offset):
        if self.profiles.edit:
            return
        lib = self.profiles.library()
        ids = [ident for ident, _, _ in lib.entries()]
        if ids:
            active = lib.active()
            index = ids.index(active) if active in ids else (-1 if offset > 0 else 0)
            ident = ids[(index + offset) % len(ids)]
            self.profiles.apply(ident)
            self.show_notification(lib.read(ident)["profile"]["name"])

    def task_action(self, action, task_id):
        if self.android_tasks and not self.editors.current:
            self.android_tasks.command(action, task_id)
        self.focus_input()

    def send_key(self, keycode):
        if self.editors.current:
            return
        if not self.server.input_available():
            self.show_notification(_("Android input is not connected."))
            return
        for action in (AKeyEventAction.DOWN, AKeyEventAction.UP):
            message = InjectKeycodeMsg(action, keycode, 0, 0)
            self.event_bus.emit(Event(EventType.CONTROL_MSG, self, message))

    def switch_mode(self, new_mode):
        # The shared canvas router can also request a mode switch.
        if new_mode == self.EDIT_MODE and self.current_mode != new_mode:
            self.edit_profile()
            return self.current_mode == new_mode
        if new_mode == self.MAPPING_MODE and self.profiles.edit:
            return self.finish_profile(True)
        return super().switch_mode(new_mode)

    def _on_canvas_event(self, controller, _event):
        # The legacy signal argument can be None even during dispatch.
        event = controller.get_current_event()
        if event is None:
            return False
        if self.profiles.edit is not None:
            # Refresh after GTK finishes the edit, including a touch drag.
            if event.get_event_type() in (
                Gdk.EventType.BUTTON_RELEASE,
                Gdk.EventType.KEY_RELEASE,
                Gdk.EventType.TOUCH_END,
            ):
                self.queue_editor_refresh()
            return False
        if not isinstance(event, Gdk.TouchEvent):
            return False
        if (
            self.current_mode != self.MAPPING_MODE
            or self._is_closing
            or not self.server.input_available()
        ):
            return False

        # Take raw contacts before click/zoom recognizers can synthesize
        # another gesture. Touchpad gestures still reach the normal router.
        sequence, action, position = self.input_event_factory.create_touch_event(event)
        if (
            action == AMotionEventAction.DOWN
            and position is not None
            and event.get_pointer_emulated()
        ):
            self._on_canvas_press(*position)
        self.default_handler.touch_handler.process(sequence, action, position)
        return True

    def _on_canvas_press(self, x, y):
        if self.current_mode == self.MAPPING_MODE:
            self.canvas.grab_focus()
            self.host_ime.clicked(x, y)

    def _on_mode_changed(self, widget, pspec):
        self.key_mapping_handler.forget_presses()
        if self.current_mode == self.EDIT_MODE:
            self.recorder.stop()
            self.editors.present(HelperEditor(self))
        else:
            self.editors.dismiss()
        super()._on_mode_changed(widget, pspec)
        self._sync_input_route()
        self.widget_transparency_controller.apply_to_all()
        self.set_title(_("Waydroid Emulator"))
        self.toolbar.sync_mode()

    def _on_shortcut_release(self, controller, keyval, keycode, state):
        if editor := self.editors.current:
            editor.key_released(keycode)
        if keyval == Gdk.KEY_F1:
            self._f1_pressed = False

    def _on_shortcut(self, controller, keyval, keycode, state):
        if self.dialog_visible():
            return False
        if keyval == Gdk.KEY_F1:
            if self._f1_pressed:
                return True
            self._f1_pressed = True
        if editor := self.editors.current:
            return editor.key(keyval, keycode, state)
        if keyval == Gdk.KEY_F1:
            if self.xtmapper.active:
                self.xtmapper.edit()
            elif self.canvas.get_focusable():
                self.edit_profile()
            else:
                return False
            return True
        if self.xtmapper.active and keyval != Gdk.KEY_F11:
            return False
        if (
            not self.key_mapping_handler.ime_visible
            and state & Gdk.ModifierType.CONTROL_MASK
            and keyval in (Gdk.KEY_bracketleft, Gdk.KEY_bracketright)
        ):
            self.cycle_profile(1 if keyval == Gdk.KEY_bracketright else -1)
            return True
        if keyval == Gdk.KEY_F9:
            self.tools.screenshot()
            return True
        if keyval == Gdk.KEY_0 and state & Gdk.ModifierType.CONTROL_MASK:
            self.toolbar.volume.popup()
            return True
        if keyval in (Gdk.KEY_g, Gdk.KEY_G) and state == Gdk.ModifierType.ALT_MASK:
            self.toggle_mini()
            return True
        if keyval == Gdk.KEY_F11:
            self.toggle_fullscreen()
            return True
        return False

    def _reveal_fullscreen_control(self, frame_motion, x, y):
        self.exit_fullscreen.set_visible(self.is_fullscreen() and y < 54)

    def toggle_fullscreen(self):
        self._cancel_pending_resize()
        if self.is_fullscreen():
            self.unfullscreen()
        else:
            # A non-resizable xdg toplevel advertises a maximum size equal to
            # its natural size. Drop that constraint before GNOME configures
            # the fullscreen surface, then restore it on leaving fullscreen.
            self.set_resizable(True)
            self.viewport.set_size_request(-1, -1)
            self.fullscreen()

    def _fullscreen_changed(self, *_):
        fullscreen = self.is_fullscreen()
        self.toolbar.widget.set_visible(not fullscreen or self.editors.current is not None)
        self.exit_fullscreen.set_visible(fullscreen)
        if not fullscreen:
            self.set_resizable(False)
            self._set_width(self.windowed_width)
        self._update_resize_handles()

    def toggle_mini(self):
        if self.is_fullscreen():
            self.unfullscreen()
        if self.mini_width is None:
            self.mini_width = self.windowed_width
            self._set_width(360)
        else:
            width, self.mini_width = self.mini_width, None
            self._set_width(width)

    def _add_resize_handles(self, decoration):
        # Cover the title bar and the display with narrow input-only strips.
        # Add the corners last so a diagonal drag wins where strips meet.
        start, end, fill = Gtk.Align.START, Gtk.Align.END, Gtk.Align.FILL
        handles = []
        for cursor, horizontal, vertical, anchor in (
            ("n", fill, start, "BOTTOM"),
            ("s", fill, end, "TOP"),
            ("w", start, fill, "RIGHT"),
            ("e", end, fill, "LEFT"),
            ("nw", start, start, "BOTTOM_RIGHT"),
            ("ne", end, start, "BOTTOM_LEFT"),
            ("sw", start, end, "TOP_RIGHT"),
            ("se", end, end, "TOP_LEFT"),
        ):
            thickness = 14 if horizontal != fill and vertical != fill else 7
            handle = WindowResizeGrip(self.editors, halign=horizontal, valign=vertical)
            handle.set_size_request(
                -1 if horizontal == fill else thickness,
                -1 if vertical == fill else thickness,
            )
            handle.set_cursor_from_name(cursor + "-resize")
            drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
            drag.connect("drag-begin", self._begin_resize, cursor, anchor)
            drag.connect("drag-update", self._resize, cursor)
            handle.add_controller(drag)
            decoration.add_overlay(handle)
            handles.append(handle)
        return handles

    def _begin_resize(self, gesture, x, y, edge, anchor):
        self._cancel_pending_resize()
        self._drag_width = self.viewport.get_width()
        self._drag_height = self.viewport.get_height()
        self._drag_origin = gesture.get_current_event().get_position()[1:]
        self._resize_frame = None
        if hasattr(self, "set_gravity"):
            self.set_gravity(getattr(Gtk.WindowGravity, anchor))
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        logger.debug("Emulator resize from %s at width %d", edge, self._drag_width)

    def _resize(self, gesture, offset_x, offset_y, edge):
        # GTK synthesizes untimed motion events when a layout moves the
        # resize handle under a stationary pointer. Replaying their stale
        # surface coordinates after changing gravity causes a resize loop.
        event = gesture.get_current_event()
        if event is None or event.get_time() == Gdk.CURRENT_TIME:
            return
        # Pointer coordinates are relative to the current surface. On a west
        # or north drag the compositor shifts its origin to keep the opposite
        # edge fixed. Subtract the committed size delta to recover the
        # pointer displacement relative to the start of the gesture.
        ok, x, y = event.get_position()
        if ok:
            map_w, map_h = self.viewport.mapping_size

            def width_at(origin):
                dx, dy = x - self._drag_origin[0], y - self._drag_origin[1]
                if hasattr(self, "set_gravity"):
                    if "w" in edge:
                        dx -= origin[0] - self._drag_width
                    if "n" in edge:
                        dy -= origin[1] - self._drag_height
                return self.viewport.drag_width(
                    self._drag_width, map_h / map_w, edge, dx, dy
                )

            self._cancel_pending_resize()
            width = width_at((self.viewport.get_width(), self.viewport.get_height()))
            clock = self.get_frame_clock()
            if self._resize_frame is not None:
                timings = clock.get_timings(self._resize_frame)
                if timings is None or not timings.get_complete():
                    # The last motion before a pause may precede presentation
                    # of the new origin. Keep both projections and select the
                    # matching frame once the compositor reports its time.
                    previous = width_at(self._previous_drag_size)
                    self._pending_resize = GLib.timeout_add(
                        30, self._finish_drag_sample, event.get_time(), previous, width
                    )
                    return
            self._apply_drag_width(width)

    def _finish_drag_sample(self, timestamp, previous, current):
        self._pending_resize = 0
        timings = self.get_frame_clock().get_timings(self._resize_frame)
        presented = timings.get_presentation_time() if timings else 0
        # GDK event times are unsigned 32-bit milliseconds. Frame times
        # use the same monotonic clock in microseconds with a wider counter.
        after_present = presented and (timestamp - presented // 1000) % 2**32 < 2**31
        self._apply_drag_width(current if after_present else previous)
        return GLib.SOURCE_REMOVE

    def _apply_drag_width(self, width):
        if round(width) != self.windowed_width:
            self._previous_drag_size = (
                self.viewport.get_width(),
                self.viewport.get_height(),
            )
            self._set_width(width, dragging=True)
            self._resize_frame = self.get_frame_clock().get_frame_counter() + 1

    def _cancel_pending_resize(self):
        if self._pending_resize:
            GLib.source_remove(self._pending_resize)
            self._pending_resize = 0

    def _update_resize_handles(self, *_):
        enabled = not self.preferences.get_boolean("emulator-lock-size")
        for handle in self.resize_handles:
            handle.set_visible(
                enabled and not self.is_fullscreen() and not self.is_maximized()
            )

    def open_device_settings(self, page=None):
        if self.device_settings is None:
            dialog = DeviceSettings(self, self.preferences, restart=self.restart_now)
            self.device_settings = dialog

            def closed(*_args):
                self.device_settings = None
                if not self._is_closing:
                    self.focus_input()

            dialog.connect("unmap" if isinstance(dialog, Gtk.Window) else "closed", closed)
            self._sync_display_settings()
        if page:
            self.device_settings.stack.set_visible_child_name(page)
        self.device_settings.present()

    def selected_display_mode(self):
        return startup_display_mode(self.preferences)

    def _sync_display_settings(self):
        if self.device_settings:
            connected = self._display_connected and self.server.input_available() and not self.restarting
            self.device_settings.display.set_runtime_mode(self.active_display_mode, connected)

    def _set_active_display_mode(self, mode, *, connected=True):
        self.active_display_mode = mode
        self._display_connected = connected
        if mode and mode != self.last_display_mode:
            self.last_display_mode = mode
            store_display_mode(self.preferences, "emulator-last-display-mode", mode)
        self._sync_display_settings()

    async def require_extension(self, extension_id):
        if await self.extension_repository.is_installed(extension_id):
            return True
        await launch_helper("--open-extension", extension_id)
        return False

    def run_device_action(self, callback):
        if not self.server.input_available() or self.restarting:
            self.show_notification(_("Android input is not connected."))
            return

        async def execute():
            try:
                await callback()
            except Exception as error:
                logger.exception("Emulator device action failed")
                self.show_notification(str(error))

        Task.create_task(execute())

    def request_restart(self):
        if self.restarting or self._is_closing or self.restart_dialog:
            return
        dialog = self.restart_dialog = MessageDialog(
            heading=_("Restart device"),
            body=_("Open Android apps will close."),
            parent=self,
        )
        dialog.add_response(Gtk.ResponseType.CANCEL, _("Later"))
        dialog.add_response(Gtk.ResponseType.OK, _("Restart"))
        dialog.set_default_response(Gtk.ResponseType.CANCEL)

        def respond(_dialog, response):
            self.restart_dialog = None
            if response == Gtk.ResponseType.OK:
                self.restart_now()

        dialog.on_response(respond)
        dialog.present()

    def restart_now(self):
        if self.restarting or self._is_closing or self.restart_dialog:
            return False
        self.restarting = True
        self.start_restart = asyncio.create_task(self._restart())
        return True

    async def _restart(self):
        try:
            if self.startup:
                self.startup.cancel()
                await asyncio.gather(self.startup, return_exceptions=True)
            self.recorder.stop()
            await self.tools.finish()
            await self.cleanup_scrcpy()
            await self.session.close()
            if not self._is_closing:
                self.startup = None
                self.start_android()
        except Exception as error:
            logger.exception("Could not restart embedded Waydroid")
            self.status.set_label(str(error))
            self.status_box.set_visible(True)
        finally:
            self.restarting = False

    def restore_size(self):
        self.mini_width = None
        if self.is_fullscreen():
            self.unfullscreen()
        self._set_width(self.viewport.DEFAULT_WINDOW_SIZE[0])

    def _set_width(self, width, *, dragging=False):
        if not dragging:
            self._cancel_pending_resize()
            if hasattr(self, "set_gravity"):
                self.set_gravity(Gtk.WindowGravity.TOP_LEFT)
        monitor = (
            self.get_display().get_monitor_at_surface(self.get_surface())
            if self.get_surface()
            else None
        )
        map_w, map_h = self.viewport.mapping_size
        max_width = self.viewport.DEFAULT_WINDOW_SIZE[0] * 4
        if monitor:
            geometry = monitor.get_geometry()
            max_width = min(
                geometry.width - 24, (geometry.height - 100) * map_w // map_h
            )
        self.toolbar.set_compact(min(width, max_width) < 560)
        min_width = max(
            360, self.toolbar.widget.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        )
        self.windowed_width = clamp(round(width), min_width, max_width)
        height = round(self.windowed_width * map_h / map_w)
        # GTK/Wayland has no aspect-ratio hint for an interactive toplevel
        # resize. Pin both content dimensions in one allocation so even an
        # intermediate frame fits the guest without stretching or black bars.
        self.viewport.set_size_request(self.windowed_width, height)
        self.set_default_size(1, 1)

    def _on_close_request(self, window):
        if self._is_closing:
            return True
        if not self.preferences.get_boolean("emulator-confirm-close"):
            self.request_shutdown()
            return True
        if self.close_dialog is not None:
            self.close_dialog.present()
            return True
        dialog = self.close_dialog = MessageDialog(
            heading=_("Close Waydroid?"),
            body=_("Open Android apps will close."),
            parent=self,
        )
        skip = Gtk.CheckButton(label=_("Do not ask again"))
        dialog.set_extra_child(skip)
        dialog.add_response(Gtk.ResponseType.CANCEL, _("Cancel"))
        dialog.add_response(Gtk.ResponseType.OK, _("Close"))
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        dialog.set_response_appearance(Gtk.ResponseType.OK, "destructive-action")

        def respond(_dialog, response):
            self.close_dialog = None
            if response == Gtk.ResponseType.OK:
                if skip.get_active():
                    self.preferences.set_boolean("emulator-confirm-close", False)
                self.request_shutdown()

        dialog.on_response(respond)
        dialog.present()
        return True

    async def _shutdown(self):
        self._cancel_pending_resize()
        if self.gamepad:
            self.gamepad.close()
        if self.preferences.get_boolean("emulator-remember-size"):
            self.preferences.set_int(
                "emulator-window-width", self.mini_width or self.windowed_width
            )
        if self.restarting:
            self.start_restart.cancel()
            await asyncio.gather(self.start_restart, return_exceptions=True)
        if self.startup:
            self.startup.cancel()
            await asyncio.gather(self.startup, return_exceptions=True)
        self.editors.dismiss()
        self.on_clear_widgets(None)
        try:
            self.recorder.stop()
            await self.tools.finish()
            await self.cleanup_scrcpy()
        finally:
            try:
                await self.session.close()
            except Exception:
                logger.exception("Failed to close session on %s", self.session.socket)
            finally:
                self.viewport.detach()
                self.session.release_display()
                self.destroy()
