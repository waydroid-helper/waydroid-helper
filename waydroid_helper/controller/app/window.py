#!/usr/bin/env python3
"""Transparent controller window composition root."""

from __future__ import annotations

import asyncio
import math
import signal
from gettext import gettext as _

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.events import GLibEventLoopPolicy
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk

from waydroid_helper.util.task import Task
from waydroid_helper.compat_widget import PropertyAnimationTarget
from waydroid_helper.config.models import RootConfig
from waydroid_helper.controller.bindings import binding_conflicts
from waydroid_helper.controller.gtk_input import GdkKeySymbolResolver, GtkInput
from waydroid_helper.controller.shortcuts import Shortcut, WindowShortcuts
from waydroid_helper.controller.app.scrcpy_lifecycle import ScrcpyLifecycleService
from waydroid_helper.controller.app.widget_layout_service import WidgetLayoutService
from waydroid_helper.controller.app.widget_settings_popover import (
    WidgetSettingsPopoverPresenter,
)
from waydroid_helper.controller.app.window_input_router import WindowInputRouter
from waydroid_helper.controller.app.workspace_manager import WorkspaceManager
from waydroid_helper.controller.platform import WindowPointer
from waydroid_helper.controller.core.event_bus import CircleProjection
from waydroid_helper.controller.core import (
    ControllerRuntimeContext,
    Event,
    EventBus,
    EventType,
    KeyRegistry,
    ScreenGeometry,
    Server,
)
from waydroid_helper.controller.core.constants import APP_TITLE
from waydroid_helper.controller.core.key_mapping import KeyMappingManager
from waydroid_helper.controller.core.keyboard_injector import KeyboardInjector, KeyInjectMode
from waydroid_helper.controller.core.mouse_injector import MouseInjector
from waydroid_helper.controller.core.touch_injector import TouchInjector
from waydroid_helper.controller.core.utils import PointerIdManager
from waydroid_helper.controller.ui.menus import ContextMenuManager
from waydroid_helper.controller.ui.styles import StyleManager
from waydroid_helper.controller.ui.swipe_placement import SwipePlacement
from waydroid_helper.controller.widgets.base.base_widget import BaseWidget
from waydroid_helper.controller.widgets.factory import WidgetFactory
from waydroid_helper.controller.widgets.spec import EditingContext, Placement
from waydroid_helper.util import AdbHelper, connect_weakly, logger
from waydroid_helper.util.glib import unix_signal_add
from waydroid_helper.util.host import APP_ID


Adw.init()


class CircleOverlay(Gtk.Widget):
    """Circular overlay for drawing skill release range indicators."""

    def __init__(self) -> None:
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
    EDIT_MODE = "edit"
    MAPPING_MODE = "mapping"
    hints_visible = GObject.Property(type=bool, default=True)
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
        self.swipe_placement: SwipePlacement | None = None
        self.canvas = overlay

        self.fixed = Gtk.Fixed.new()
        self.fixed.set_name("mapping-widget")
        self.input_surface = self.build_canvas(overlay)
        self.pointer = WindowPointer(self)

        self.event_bus = EventBus()
        self.screen_geometry = ScreenGeometry()
        self.pointer_id_manager = PointerIdManager()
        self.key_registry = KeyRegistry(GdkKeySymbolResolver())
        self.gtk_input = GtkInput(self.input_surface, surface_to_widget=self.embedded)
        self.key_mapping_manager = KeyMappingManager()
        self.ime_visible = False
        self.native_passthrough = False
        self.config = RootConfig()
        self.config.bind_mapper_input()
        self.server = Server("127.0.0.1", self.event_bus, self.screen_geometry)
        self.runtime_context = ControllerRuntimeContext(
            event_bus=self.event_bus,
            screen_geometry=self.screen_geometry,
            pointer_id_manager=self.pointer_id_manager,
            key_registry=self.key_registry,
            key_mapping_manager=self.key_mapping_manager,
            pointer=self.pointer,
            server=self.server,
        )

        self._setup_notification()

        self.widget_factory = WidgetFactory(self.runtime_context)
        self.style_manager = StyleManager(self.get_display())
        self.workspace_manager = WorkspaceManager(
            self, self.fixed, self.event_bus, click_to_bind=self.embedded
        )
        self.hint_opacity = 1.0
        self.connect("notify::hints-visible", self._on_hints_changed)
        self._validation_tick = 0
        self._placed_controls = self.fixed.observe_children()
        self._placed_controls.connect("items-changed", self.queue_editor_refresh)
        self.preferences = Gio.Settings.new(APP_ID)
        self.shortcuts = WindowShortcuts(self.preferences, embedded=self.embedded)
        self.layout_service = WidgetLayoutService(self.runtime_context, self.shortcuts)
        self.menu_manager = ContextMenuManager(self)

        self.circle_overlay = CircleOverlay()
        self.circle_overlay.set_can_target(False)
        overlay.add_overlay(self.circle_overlay)

        self.settings_popover_presenter = WidgetSettingsPopoverPresenter(self)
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

        self.adb = AdbHelper()
        self.keyboard = KeyboardInjector(self.event_bus)
        self.mouse = MouseInjector(self.runtime_context, self.adb)
        self.touch = TouchInjector(self.runtime_context)
        self._on_input_defaults_changed()
        connect_weakly(self.config.mapper_input, "notify", self._on_input_defaults_changed)

        self.scrcpy_lifecycle = ScrcpyLifecycleService(
            self.server,
            self.adb,
            display=self.control_display(),
            on_unauthorized=self._show_adb_authorization,
            on_authorization_finished=self._dismiss_adb_authorization,
            on_unavailable=self._on_control_unavailable,
        )

        # The native guest exists only once the concrete window has assembled
        # its viewport. Connect focus and mode transitions after installing the
        # router so callbacks always see the same fully initialized services.
        native_keyboard = self.setup_window()
        connect_weakly(self.shortcuts, "changed", self._on_shortcuts_changed)
        self.input_router = WindowInputRouter(self, native_keyboard)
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

    def _on_input_defaults_changed(self, *_args) -> None:
        defaults = self.config.mapper_input
        self.keyboard.inject_mode = KeyInjectMode.from_config_value(defaults.keyboard_inject_mode)
        self.mouse.natural_scroll = defaults.mouse_natural_scroll
        self.mouse.mouse_hover = defaults.mouse_hover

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
        self.input_router.suspend_input(reset_device=reset_device)
        if reset_device:
            self.touch.reset()
            self.mouse.reset()
            self.keyboard.reset()
        else:
            self.mouse.finish_zoom(cancel=True)
        self.key_mapping_manager.cancel()
        for control in self.workspace_manager.iter_widgets():
            control.stop_gesture()
        if reset_device:
            self.server.reset_input()

    def build_canvas(self, overlay: Gtk.Overlay) -> Gtk.Widget:
        raise NotImplementedError

    def pointer_capture_changed(self, captured: bool) -> None:
        self.set_cursor_from_name("none" if captured else "default")

    def handle_shortcut(self, keyval, keycode, state):
        action = self.shortcuts.match(self, keyval, keycode, state)
        if self.current_mode == self.EDIT_MODE:
            focus = self.get_focus()
            if isinstance(focus, BaseWidget) and focus.editor and focus.capture_region is not None:
                if keyval == Gdk.KEY_Escape:
                    focus.editor.cancel_editing()
                    self.clear_all_selections()
                    return True
                if action and focus.editing_context.kind != "gamepad":
                    focus.editor.discard_preview()
                    self.show_notification(self.shortcuts.message(action), duration_ms=3000)
                    return True
        return self._dispatch_key(action, keyval, keycode, state)

    def _dispatch_key(self, action, keyval, keycode, state):
        if action == Shortcut.EDIT:
            self.switch_mode(self.MAPPING_MODE if self.current_mode == self.EDIT_MODE else self.EDIT_MODE)
            return True
        if self.current_mode == self.MAPPING_MODE and action == Shortcut.HINTS:
            self.hints_visible = not self.hints_visible
            return True
        return False

    def _on_shortcuts_changed(self, *_args):
        self.queue_editor_refresh()
        if not self.embedded:
            self.set_title(f"{APP_TITLE} - {self._mode_notice()}")

    def shortcut_released(self, keycode):
        """An embedded editor may need to finish a shortcut capture."""

    def setup_window(self) -> Gtk.Widget | None:
        raise NotImplementedError

    def _setup_notification(self) -> None:
        self._notification_fade_out_timer = 0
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
        self._notification_animation = Adw.TimedAnimation.new(
            self.notification_box, 0.0, 1.0, 300,
            PropertyAnimationTarget(self.notification_box, "opacity"),
        )
        self._notification_animation.set_easing(Adw.Easing.LINEAR)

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
            self.clear_widgets()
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

    def _apply_hint_opacity(self) -> None:
        opacity = self.hint_opacity if self.hints_visible else 0.0
        self.fixed.set_opacity(opacity if self.current_mode == self.MAPPING_MODE else 1.0)

    def _on_hints_changed(self, *_args) -> None:
        if self.current_mode == self.MAPPING_MODE:
            self._apply_hint_opacity()
            shortcut = self.shortcuts.label(Shortcut.HINTS)
            self.show_notification(
                _("Control hints shown · %s to hide") % shortcut if self.hints_visible
                else _("Control hints hidden · %s to show") % shortcut
            )

    def create_widget_at_position(self, widget: "BaseWidget", x: float, y: float) -> None:
        self.attach_widget_at_position(widget, x, y)
        self.show_notification(widget.PLACED_HINT or widget.WIDGET_DESCRIPTION, duration_ms=4000)

    def attach_widget_at_position(self, widget: "BaseWidget", x: float, y: float) -> None:
        """Attach and register a control for either manual placement or layout restoration."""
        widget.configure_editor(self.editing_context())
        self.fixed_put(widget, x, y)
        widget.initialize_bindings()
        widget.connect("bindings-changed", self.queue_editor_refresh)
        if self.current_mode == self.MAPPING_MODE:
            widget.set_mapping_mode(True)

    def queue_editor_refresh(self, *_):
        if self.current_mode == self.EDIT_MODE and not self._validation_tick:
            self._validation_tick = self.add_tick_callback(self._refresh_bindings)

    def _refresh_bindings(self, *_):
        self._validation_tick = 0
        if self.current_mode == self.EDIT_MODE:
            self.check_bindings()
        return GLib.SOURCE_REMOVE

    def check_bindings(self) -> str | None:
        widgets = list(self.workspace_manager.iter_widgets())
        issues = binding_conflicts((w.binding_rows for w in widgets), self.shortcuts)
        for i, widget in enumerate(widgets):
            widget.show_binding_errors({
                name: issues[i, name] for name in widget.binding_rows if (i, name) in issues
            })
        return next(iter(issues.values()), None)

    def commit_bindings(self) -> bool:
        self.clear_all_selections()
        if issue := self.check_bindings():
            self.show_notification(issue)
            return False
        return True

    def capture_layout(self) -> dict:
        return self.layout_service.serialize_layout(self.workspace_manager.iter_widgets())

    def restore_layout(self, data: dict) -> int:
        mapping = self.current_mode == self.MAPPING_MODE
        if mapping:
            self._release_mapping_input()
        self.clear_widgets()
        count = self.layout_service.populate(data, self)
        if mapping:
            self.key_mapping_manager.compile(self.workspace_manager.iter_widgets())
        return count

    def clear_widgets(self) -> None:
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
        self._animate_notice(1.0, 300)
        self._notification_fade_out_timer = GLib.timeout_add(
            duration_ms,
            self._fade_out_notification,
        )

    def _animate_notice(self, opacity: float, duration_ms: int) -> None:
        # A second message can replace the first while it is fading.
        start = self.notification_box.get_opacity()
        animation = self._notification_animation
        animation.reset()
        animation.set_value_from(start)
        animation.set_value_to(opacity)
        animation.set_duration(duration_ms)
        animation.play()

    def dismiss_notification(self, text: str) -> None:
        # A different mapping hint may have replaced this prompt while its
        # caller was waiting for Android. Leave that hint on its own timer.
        if self._notification_fade_out_timer and self.notification_label.get_text() == text:
            GLib.source_remove(self._notification_fade_out_timer)
            self._fade_out_notification()

    def _fade_out_notification(self):
        self._animate_notice(0.0, 500)
        self._notification_fade_out_timer = 0
        return GLib.SOURCE_REMOVE

    def _mode_notice(self) -> str:
        shortcut = self.shortcuts.label(Shortcut.EDIT)
        if self.current_mode == self.MAPPING_MODE:
            return _("Mapping mode · %s to edit") % shortcut
        return _("Edit mode · %s to finish") % shortcut

    def _on_mode_changed(self, widget, pspec) -> None:
        mapping = self.current_mode == self.MAPPING_MODE
        notice = self._mode_notice()
        if mapping:
            self.clear_all_selections()
            self.set_cursor_from_name("default")
        else:
            self._release_mapping_input()
            self.hints_visible = True

        controls = list(self.workspace_manager.iter_widgets())
        for control in controls:
            control.set_mapping_mode(mapping)
        self.key_mapping_manager.compile(controls if mapping else ())
        self._apply_hint_opacity()
        if self.get_mapped():
            self.show_notification(notice)
        self.set_title(f"{APP_TITLE} - {notice}")

    def switch_mode(self, new_mode: str) -> bool:
        if new_mode not in [self.EDIT_MODE, self.MAPPING_MODE]:
            return False
        if self.current_mode == new_mode:
            return True
        self.set_property("current-mode", new_mode)
        return True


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

    def switch_mode(self, new_mode):
        if (new_mode == self.MAPPING_MODE and self.current_mode == self.EDIT_MODE
                and not self.commit_bindings()):
            return False
        return super().switch_mode(new_mode)

    def start_window(self):
        GLib.idle_add(self.show_notification, self._mode_notice())
        self.scrcpy_lifecycle.start()

    def _on_mode_changed(self, widget, pspec):
        if self.current_mode == self.MAPPING_MODE:
            self.scrcpy_lifecycle.start()
        super()._on_mode_changed(widget, pspec)

    def setup_window(self) -> None:
        self.canvas.add_overlay(self.notification_box)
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
        self.window: MappingWindow | None = None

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
        window_type: type[MappingWindow] = TransparentWindow
        if self.embedded:
            from waydroid_helper.controller.app.emulator_window import EmulatorWindow
            window_type = EmulatorWindow
        self.window = window_type(self, self.display_name)
        self.window.present()
        unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.on_sigterm)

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
