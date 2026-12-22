#!/usr/bin/env python3
"""Transparent controller window composition root."""

from __future__ import annotations

import asyncio
import math
import signal
from gettext import gettext as _
from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.events import GLibEventLoopPolicy
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk

from waydroid_helper.util.task import Task
from waydroid_helper.compat_widget import PropertyAnimationTarget
from waydroid_helper.config.models import RootConfig
from waydroid_helper.controller.app.input_event_factory import (
    GdkKeySymbolResolver,
    GtkInputEventFactory,
)
from waydroid_helper.controller.app.mode_controller import ModeController
from waydroid_helper.controller.app.scrcpy_lifecycle import ScrcpyLifecycleService
from waydroid_helper.controller.app.widget_layout_service import WidgetLayoutService
from waydroid_helper.controller.app.widget_settings_popover import (
    WidgetSettingsPopoverPresenter,
)
from waydroid_helper.controller.app.widget_transparency_controller import (
    WidgetTransparencyController,
)
from waydroid_helper.controller.app.window_input_router import (
    WindowInputRouter,
    WindowInputRouterDependencies,
)
from waydroid_helper.controller.app.workspace_manager import WorkspaceManager
from waydroid_helper.controller.platform import WindowPlatform
from waydroid_helper.controller.core.event_bus import CircleProjection
from waydroid_helper.controller.core import (
    ControllerRuntimeContext,
    DefaultHandlerRuntimeConfig,
    Event,
    EventBus,
    EventType,
    KeyRegistry,
    PointerInputOwnership,
    ScreenGeometry,
    Server,
)
from waydroid_helper.controller.core.constants import APP_TITLE
from waydroid_helper.controller.core.handler import (
    DefaultEventHandler,
    InputEventHandlerChain,
    KeyMappingEventHandler,
    KeyMappingManager,
)
from waydroid_helper.controller.core.utils import PointerIdManager
from waydroid_helper.controller.ui.layout_file_actions import LayoutFileActions
from waydroid_helper.controller.ui.menus import ContextMenuManager
from waydroid_helper.controller.ui.styles import StyleManager
from waydroid_helper.controller.widgets.factory import WidgetFactory
from waydroid_helper.controller.widgets.spec import EditingContext, Placement
from waydroid_helper.util import AdbHelper, connect_weakly, logger

if TYPE_CHECKING:
    from waydroid_helper.controller.widgets.base import BaseWidget


Adw.init()


class CircleOverlay(Gtk.Widget):
    """Circular overlay for drawing skill release range indicators."""

    def __init__(self):
        super().__init__(visible=False)
        self.circle_data: CircleProjection | None = None

    def set_circle_data(self, data):
        self.circle_data = data
        self.set_visible(bool(data))
        if data:
            self.queue_draw()

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        width, height = self.get_width(), self.get_height()
        if not self.circle_data:
            return

        radius_world = self.circle_data.circle_radius
        tilt_deg = self.circle_data.tilt_angle
        fov_deg = self.circle_data.camera_fov
        origin_x_ratio = self.circle_data.origin_x / 100.0
        origin_y_ratio = self.circle_data.origin_y / 100.0

        if width <= 0 or height <= 0 or radius_world <= 0:
            return

        origin_sx = origin_x_ratio * width
        origin_sy = origin_y_ratio * height
        if fov_deg <= 0 or fov_deg >= 180:
            fov_deg = 36.0
        focal = (height / 2.0) / math.tan(math.radians(fov_deg) / 2.0)
        tilt_rad = math.radians(tilt_deg)
        cam_dist = 13.66

        # Projecting the ground circle gives an axis-aligned ellipse. With
        # q = radius * cos(tilt) / camera_distance, its vertical extrema
        # relative to the origin are -h/(1+q) and h/(1-q). The projected
        # origin is therefore NOT the ellipse center. Keep the dot fixed at
        # the origin used by SkillCasting._map_circle_to_circle.
        q = radius_world * math.cos(tilt_rad) / cam_dist
        denominator = 1 - q * q
        if denominator <= 0:
            return
        scale = radius_world * focal / cam_dist
        rx = scale / math.sqrt(denominator)
        ry = scale * math.sin(tilt_rad) / denominator
        center_y = origin_sy + ry * q

        # A rounded rectangle with half-size corners is an ellipse. GSK can
        # composite its border directly without a viewport-sized Cairo upload,
        # even while the radius slider is moving. Expand by half the stroke
        # because GSK draws borders inside their outline.
        snapshot.push_clip(Graphene.Rect().init(0, 0, width, height))
        rx += 1.5
        ry += 1.5
        bounds = Graphene.Rect().init(origin_sx - rx, center_y - ry, 2 * rx, 2 * ry)
        corner = Graphene.Size().init(rx, ry)
        outline = Gsk.RoundedRect()
        outline.init(bounds, corner, corner, corner, corner)
        stroke = Gdk.RGBA()
        stroke.red = stroke.green = stroke.blue = 0.6
        stroke.alpha = 0.8
        snapshot.append_border(outline, [3.0] * 4, [stroke] * 4)

        dot = Graphene.Rect().init(origin_sx - 4, origin_sy - 4, 8, 8)
        clip = Gsk.RoundedRect()
        clip.init_from_rect(dot, 4)
        color = Gdk.RGBA()
        color.red = color.green = color.blue = 0.5
        color.alpha = 0.9
        snapshot.push_rounded_clip(clip)
        snapshot.append_color(color, dot)
        snapshot.pop()
        snapshot.pop()


class MappingWindow(Adw.Window):
    """Shared mapping workspace, controllers and Android input transport."""

    embedded = False
    EDIT_MODE = ModeController.EDIT_MODE
    MAPPING_MODE = ModeController.MAPPING_MODE
    ADB_AUTHORIZATION_MESSAGE = _("Tap “Allow” in Android’s USB debugging prompt.")

    current_mode = GObject.Property(
        type=str,
        default=EDIT_MODE,
        nick="Current Mode",
        blurb="The current operating mode (edit or mapping)",
    )

    def __init__(self, app, display_name: str):
        super().__init__(application=app)
        try:
            self._build_workspace(display_name)
        except Exception:
            # GTK registers the window with the application in the parent
            # constructor. A failed Python constructor otherwise leaves an
            # invisible window holding the primary D-Bus process alive.
            self.destroy()
            raise

    def _build_workspace(self, display_name: str):
        self._is_closing = False

        if self.get_display().get_name() != display_name:
            display = Gdk.Display.open(display_name)
            if display:
                self.set_display(display)
            else:
                raise ValueError("Failed to open display")

        self.connect("close-request", self._on_close_request)
        self.set_title(APP_TITLE)

        overlay = Gtk.Overlay.new()
        self.swipe_placement = None
        self.canvas = overlay
        self.input_router: WindowInputRouter | None = None

        self.fixed = Gtk.Fixed.new()
        self.fixed.set_name("mapping-widget")
        self.input_surface = self.build_canvas(overlay)
        self.pointer_platform = WindowPlatform(self)

        self.event_bus = EventBus()
        self.screen_geometry = ScreenGeometry()
        self.pointer_id_manager = PointerIdManager()
        self.pointer_input_ownership = PointerInputOwnership()
        self.key_registry = KeyRegistry(GdkKeySymbolResolver())
        self.input_event_factory = GtkInputEventFactory(
            self.input_surface, self.key_registry, surface_to_widget=self.embedded
        )
        self.key_mapping_manager = KeyMappingManager(self.event_bus)
        self.config = RootConfig()
        self.config.bind_default_handler()
        self.server = Server("127.0.0.1", self.event_bus, self.screen_geometry)
        self.runtime_context = ControllerRuntimeContext(
            event_bus=self.event_bus,
            screen_geometry=self.screen_geometry,
            pointer_id_manager=self.pointer_id_manager,
            key_registry=self.key_registry,
            input_event_factory=self.input_event_factory,
            key_mapping_service=self.key_mapping_manager,
            is_edit_mode=lambda: self.current_mode == self.EDIT_MODE,
            pointer_input_ownership=self.pointer_input_ownership,
            default_handler_config=self._input_defaults(),
            pointer_platform=self.pointer_platform.get,
            schedule_after_control_barrier=self.server.schedule_after_barrier,
        )

        self._setup_notification_overlay(overlay)

        self.widget_factory = WidgetFactory(self.runtime_context)
        self.style_manager = StyleManager(self.get_display())
        self.workspace_manager = WorkspaceManager(
            self, self.fixed, self.event_bus, click_to_bind=self.embedded
        )
        self.widget_transparency_controller = WidgetTransparencyController(
            self.workspace_manager.iter_widgets
        )
        self.layout_service = WidgetLayoutService(self.runtime_context)
        self.layout_file_actions = LayoutFileActions(self)
        self.menu_manager = ContextMenuManager(
            self,
            self.layout_service,
            self.layout_file_actions,
            self.canvas,
        )

        self.circle_overlay = CircleOverlay()
        self.circle_overlay.set_can_target(False)
        overlay.add_overlay(self.circle_overlay)

        self.settings_popover_presenter = WidgetSettingsPopoverPresenter(
            self,
            self.event_bus,
            self.canvas,
            self.input_surface,
        )
        self.event_bus.subscribe(
            EventType.SETTINGS_WIDGET,
            self._on_widget_settings_requested,
            subscriber=self,
        )
        self.event_bus.subscribe(
            EventType.WIDGET_SELECTION_OVERLAY,
            self._on_widget_selection_overlay,
            subscriber=self,
        )

        self.event_handler_chain = InputEventHandlerChain()
        self.key_mapping_handler = self.create_key_mapping_handler()
        self.adb = AdbHelper()
        self.default_handler = DefaultEventHandler(
            self.runtime_context,
            is_only_touch=self.server.is_only_touch,
            read_input_windows=self.adb.read_input_windows,
        )
        connect_weakly(self.config.default_handler, "notify", self._on_input_defaults_changed)
        self.event_handler_chain.add_handler(self.key_mapping_handler)
        self.event_handler_chain.add_handler(self.default_handler)

        self.scrcpy_lifecycle = ScrcpyLifecycleService(
            self.server,
            self.adb,
            display=self.control_display(),
            on_unauthorized=self._show_adb_authorization,
            on_authorization_finished=self._dismiss_adb_authorization,
            on_unavailable=self._on_control_unavailable,
        )

        self.mode_controller = ModeController(
            window=self,
            event_bus=self.event_bus,
            iter_widgets=self.workspace_manager.iter_widgets,
            clear_selections=self.clear_all_selections,
            restore_widget_opacity=self.restore_all_widgets_opacity,
            notify=self.show_notification,
        )
        # The native guest exists only once the concrete window has assembled
        # its viewport. Connect focus and mode transitions after installing the
        # router so callbacks always see the same fully initialized services.
        native_keyboard = self.setup_window()
        self.input_router = WindowInputRouter(
            WindowInputRouterDependencies(
                host=self.input_surface,
                window=self,
                native_keyboard=native_keyboard,
                native_passthrough=lambda: self.default_handler.native_passthrough,
                input_available=lambda: not self._is_closing and self.server.input_available(),
                get_current_mode=lambda: self.current_mode,
                switch_mode=self.switch_mode,
                toggle_widget_transparency=self.toggle_all_widgets_transparency,
                clear_selections=self.clear_all_selections,
                show_widget_creation_menu=self._show_widget_creation_menu,
                mode_controller=self.mode_controller,
                input_event_factory=self.input_event_factory,
                event_handler_chain=self.event_handler_chain,
                event_bus=self.event_bus,
                workspace_manager=self.workspace_manager,
                finish_wheel_zoom=self.default_handler.mouse_handler.finish_wheel_zoom,
                cancel_zoom=lambda: self.default_handler.mouse_handler.finish_zoom(cancel=True),
            )
        )
        self.input_router.install()
        self.connect("notify::current-mode", self._on_mode_changed)
        self.connect("notify::is-active", self._on_input_focus_changed)
        self.event_bus.subscribe(
            EventType.CONTROL_DISCONNECTED,
            self._on_control_disconnected,
            subscriber=self,
        )
        self.event_bus.subscribe(
            EventType.CONTROL_DISPLAY_CHANGED,
            self._on_control_display_changed,
            subscriber=self,
        )
        self.start_window()

    def _input_defaults(self) -> DefaultHandlerRuntimeConfig:
        # Keep GSettings and mutable UI objects out of the input handlers.
        defaults = self.config.default_handler
        return DefaultHandlerRuntimeConfig(
            keyboard_inject_mode=defaults.keyboard_inject_mode,
            mouse_natural_scroll=defaults.mouse_natural_scroll,
            mouse_hover=defaults.mouse_hover,
        )

    def _on_input_defaults_changed(self, *_args) -> None:
        self.default_handler.apply_config(self._input_defaults())

    def control_display(self) -> str | None:
        return None

    def start_window(self) -> None:
        raise NotImplementedError

    def _show_adb_authorization(self):
        self.show_notification(self.ADB_AUTHORIZATION_MESSAGE, duration_ms=8000)

    def _dismiss_adb_authorization(self):
        self.dismiss_notification(self.ADB_AUTHORIZATION_MESSAGE)

    def _on_control_unavailable(self, message):
        self.show_notification(message)

    def _on_control_disconnected(self, _event):
        self._release_mapping_input()

    def _on_control_display_changed(self, _event):
        self._release_mapping_input()

    def _on_input_focus_changed(self, *_):
        if not self.is_active():
            self.input_router.forget_input()
            self._release_mapping_input()

    def _release_mapping_input(self, *, reset_device=True):
        if reset_device:
            self.default_handler.touch_handler.reset()
            self.default_handler.mouse_handler.reset()
            self.default_handler.keyboard_handler.reset()
            if self.input_router is not None:
                self.input_router.suspend_input()
        else:
            self.default_handler.mouse_handler.finish_zoom(cancel=True)
        self.key_mapping_manager.release_pressed()
        for control in self.workspace_manager.iter_widgets():
            control.stop_gesture()
        self.event_bus.emit(Event(EventType.EXIT_STARING, self, None))
        if reset_device:
            self.server.reset_input()

    def build_canvas(self, overlay: Gtk.Overlay) -> Gtk.Widget:
        raise NotImplementedError

    def create_key_mapping_handler(self):
        return KeyMappingEventHandler(self.key_mapping_manager)

    def setup_window(self) -> Gtk.Widget | None:
        raise NotImplementedError

    def _show_widget_creation_menu(self, x: float, y: float) -> None:
        self.menu_manager.show_widget_creation_menu(x, y, self.widget_factory)

    def _setup_notification_overlay(self, overlay: Gtk.Overlay) -> None:
        self._notification_fade_out_timer = 0
        self._notification_animation = None
        self.notification_label = Gtk.Label.new("")
        self.notification_label.set_name("mode-notification-label")
        self.notification_label.set_wrap(True)
        self.notification_label.set_max_width_chars(54)
        self.notification_label.set_justify(Gtk.Justification.CENTER)

        # A wrapped label can be narrower than the notification background.
        # Justification centers the lines inside the label, while CenterBox
        # centers the label itself without changing where the text wraps.
        self.notification_box = Gtk.CenterBox()
        self.notification_box.set_name("mode-notification-box")
        self.notification_box.set_halign(Gtk.Align.CENTER)
        self.notification_box.set_valign(Gtk.Align.START)
        self.notification_box.set_margin_top(60)
        self.notification_box.set_center_widget(self.notification_label)
        self.notification_box.set_opacity(0.0)
        self.notification_box.set_can_target(False)
        overlay.add_overlay(self.notification_box)

    def _on_widget_selection_overlay(self, event: Event[CircleProjection | None]):
        self.circle_overlay.set_circle_data(event.data)

    def _on_widget_settings_requested(self, event: "Event[bool]") -> None:
        event.source.prepare_settings()
        self.settings_popover_presenter.show(event.source, event.data)

    def _on_close_request(self, window):
        self.request_shutdown()
        return True

    def request_shutdown(self):
        if not self._is_closing:
            self._is_closing = True
            Task.create_task(self._shutdown())

    async def _shutdown(self):
        try:
            self._release_mapping_input()
            self.on_clear_widgets(None)
            await self.cleanup_scrcpy()
        finally:
            self.destroy()

    async def cleanup_scrcpy(self) -> None:
        await self.scrcpy_lifecycle.close()

    def fixed_put(self, widget, x, y) -> None:
        self.fixed.put(widget, x, y)
        widget.x = x
        widget.y = y

    def fixed_move(self, widget, x, y) -> None:
        self.fixed.move(widget, x, y)
        widget.x = x
        widget.y = y

    def editing_context(self) -> EditingContext:
        return EditingContext()

    def place_control(self, widget_type: str, x: float, y: float) -> None:
        widget = self.widget_factory.create_widget(widget_type, x=x, y=y)
        if widget is None:
            return
        if widget.SPEC.placement == Placement.POINT:
            self.place_at_point(widget, x, y)
        else:
            self.begin_swipe_placement(widget)

    def place_at_point(self, widget, x, y):
        self.create_widget_at_position(widget, x, y)

    def begin_swipe_placement(self, widget):
        from waydroid_helper.controller.ui.swipe_placement import SwipePlacement

        self.clear_all_selections()
        def completed(points, duration):
            width, height = self.screen_geometry.get_host_resolution()
            x, y = widget.set_recorded_path(points, duration, width, height)
            self.cancel_swipe_placement(completed=True)
            self.create_widget_at_position(widget, x, y)
            widget.set_selected(True)
            widget.capture_key_at_endpoint()

        self.swipe_placement = SwipePlacement(
            completed, widget.on_delete, widget.SPEC.placement == Placement.ENDPOINTS
        )
        self.canvas.add_overlay(self.swipe_placement)
        self.swipe_placement.grab_focus()
        self.show_notification(widget.PLACEMENT_HINT, duration_ms=4000)

    def cancel_swipe_placement(self, completed=False):
        if self.swipe_placement is not None:
            if not completed:
                self.swipe_placement.cancelled()
            self.canvas.remove_overlay(self.swipe_placement)
            self.swipe_placement = None

    def clear_all_selections(self) -> None:
        self.cancel_swipe_placement()
        self.workspace_manager.clear_all_selections()

    def toggle_all_widgets_transparency(self) -> bool:
        is_transparent = self.widget_transparency_controller.toggle()
        if is_transparent:
            self.show_notification(_("Widgets Transparent (F12: Toggle Widgets)"))
        else:
            self.show_notification(_("Widgets Normal (F12: Toggle Widgets)"))
        return is_transparent

    def restore_all_widgets_opacity(self) -> bool:
        return self.widget_transparency_controller.restore_normal()

    def create_widget_at_position(self, widget: "BaseWidget", x: float, y: float) -> None:
        self.attach_widget_at_position(widget, x, y)
        self.show_notification(widget.PLACED_HINT or widget.WIDGET_DESCRIPTION, duration_ms=4000)

    def attach_widget_at_position(self, widget: "BaseWidget", x: float, y: float) -> None:
        """Attach and register a control for either manual placement or layout restoration."""
        widget.configure_editor(self.editing_context())
        self.fixed_put(widget, x, y)
        widget.initialize_bindings()
        if self.current_mode == self.MAPPING_MODE:
            widget.set_mapping_mode(True)
        self.widget_transparency_controller.apply_to_widget(widget)

    def on_clear_widgets(self, button: Gtk.Button | None) -> None:
        widgets_to_delete = list(self.workspace_manager.iter_widgets())
        for widget in widgets_to_delete:
            self.workspace_manager.delete_specific_widget(widget)
        self.workspace_manager.clear_interaction_state()

    def delete_selected_widgets(self) -> None:
        self.workspace_manager.delete_selected_widgets()

    def show_notification(self, text: str, *, duration_ms: int = 1500) -> None:
        self.notification_label.set_label(text)

        if self._notification_fade_out_timer:
            GLib.source_remove(self._notification_fade_out_timer)
        if self._notification_animation is not None:
            self._notification_animation.reset()

        self.notification_box.set_opacity(0)
        animation_target = PropertyAnimationTarget(self.notification_box, "opacity")
        self._notification_animation = Adw.TimedAnimation.new(
            self.notification_box,
            0.0,
            1.0,
            300,
            animation_target,
        )
        self._notification_animation.set_easing(Adw.Easing.LINEAR)
        self._notification_animation.play()
        self._notification_fade_out_timer = GLib.timeout_add(
            duration_ms,
            self._fade_out_notification,
        )

    def dismiss_notification(self, text: str) -> None:
        # A different mapping hint may have replaced this prompt while its
        # caller was waiting for Android. Leave that hint on its own timer.
        if self._notification_fade_out_timer and self.notification_label.get_text() == text:
            GLib.source_remove(self._notification_fade_out_timer)
            self._fade_out_notification()

    def _fade_out_notification(self):
        opacity = self.notification_box.get_opacity()
        self._notification_animation.reset()
        animation_target = PropertyAnimationTarget(self.notification_box, "opacity")
        self._notification_animation = Adw.TimedAnimation.new(
            self.notification_box,
            opacity,
            0.0,
            500,
            animation_target,
        )
        self._notification_animation.set_easing(Adw.Easing.LINEAR)
        self._notification_animation.play()
        self._notification_fade_out_timer = 0
        return GLib.SOURCE_REMOVE

    def _on_mode_changed(self, widget, pspec) -> None:
        if self.current_mode != self.MAPPING_MODE:
            self._release_mapping_input()
        self.mode_controller.apply_mode(self.current_mode)

    def switch_mode(self, new_mode: str) -> bool:
        if new_mode not in [self.EDIT_MODE, self.MAPPING_MODE]:
            return False
        if self.current_mode == new_mode:
            return True
        self.set_property("current-mode", new_mode)
        return True

    def unregister_widget_key_mapping(self, widget) -> bool:
        return self.key_mapping_manager.unsubscribe(widget)


class TransparentWindow(MappingWindow):
    """Legacy maximized overlay for an independently displayed Android surface."""

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        # The standalone overlay has no guest image underneath its controls.
        # When the last control disappears, an empty snapshot can skip the
        # Wayland buffer commit and leave the previous pixels on screen.
        # Keep one transparent color node so GTK still damages and clears
        # the old bounds, without a full-window Cairo surface or a timer.
        snapshot.append_color(Gdk.RGBA(), Graphene.Rect().init(0, 0, 1, 1))
        Adw.Window.do_snapshot(self, snapshot)

    def build_canvas(self, overlay):
        overlay.set_child(self.fixed)
        return self

    def start_window(self):
        GLib.idle_add(self.show_notification, _("Edit Mode (F1: Switch Mode)"))
        self.scrcpy_lifecycle.start()

    def _on_mode_changed(self, widget, pspec):
        if self.current_mode == self.MAPPING_MODE:
            self.scrcpy_lifecycle.start()
        super()._on_mode_changed(widget, pspec)

    def setup_window(self) -> None:
        self.set_content(self.canvas)
        self.realize()
        self.set_decorated(False)
        self.maximize()
        self.set_name("transparent-window")

    def do_size_allocate(self, width: int, height: int, baseline: int):
        Adw.Window.do_size_allocate(self, width, height, baseline)
        host_width, host_height = self.screen_geometry.get_host_resolution()
        if self.is_maximized() and host_width == 0 and host_height == 0:
            width = self.get_allocated_width()
            height = self.get_allocated_height()

            self.set_default_size(width, height)
            self.set_size_request(width, height)
            self.screen_geometry.set_host_resolution(width, height)
            self.fixed.set_size_request(width, height)
            self.set_resizable(False)
            logger.info("Window maximized: %s x %s", width, height)


class KeyMapper(Adw.Application):
    def __init__(self, display_name: str, embedded: bool = False):
        sanitized_display = (
            display_name.replace(":", "_").replace("/", "_").replace("-", "_")
        )
        suffix = ".Emulator" if embedded else ""
        super().__init__(
            application_id=(
                "com.jaoushingan.WaydroidHelper.KeyMapper."
                f"{sanitized_display}{suffix}"
            ),
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE if embedded else Gio.ApplicationFlags(0),
        )
        self.embedded = embedded
        self.display_name = display_name
        self.window = None

    def do_command_line(self, command_line):
        # Gio forwards repeated button clicks to the process that owns the
        # window. Return startup failures to the launcher, which can show the
        # error after GTK releases the application's D-Bus name.
        try:
            self._present_window()
        except Exception as error:
            logger.exception("Could not open the embedded window on %s", self.display_name)
            command_line.printerr_literal(f"{error}\n")
            if self.window is None:
                self.quit()
            return 1
        return 0

    def do_activate(self):
        # Direct D-Bus activation has no command-line caller to receive an
        # error. Report it here and release the name if startup failed.
        try:
            self._present_window()
        except Exception:
            logger.exception("Could not activate the window on %s", self.display_name)
            if self.window is None:
                self.quit()

    def _present_window(self):
        if self.window:
            self.window.present()
            return
        window_type = TransparentWindow
        if self.embedded:
            from waydroid_helper.controller.app.emulator_window import EmulatorWindow
            window_type = EmulatorWindow
        self.window = window_type(self, self.display_name)
        self.window.present()
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.on_sigterm)

    def on_sigterm(self):
        if self.window:
            self.window.request_shutdown()
        return GLib.SOURCE_REMOVE


def create_keymapper(display_name: str, embedded: bool = False):
    asyncio.set_event_loop_policy(
        GLibEventLoopPolicy()  # pyright:ignore[reportUnknownArgumentType]
    )
    app = KeyMapper(display_name, embedded)
    return app.run([])
