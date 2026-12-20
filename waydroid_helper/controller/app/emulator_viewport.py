"""Allocate the nested output and map saved controls onto its visible area."""

from gi.repository import Gdk, GObject, Graphene, Gsk, Gtk

from waydroid_helper.controller.platform import is_wayland, is_x11


class EmulatorViewport(Gtk.Widget):
    output_size = GObject.Property(type=object)
    canvas_scale = GObject.Property(type=object)
    DEFAULT_WINDOW_SIZE = (960, 540)

    def __init__(self, compositor, canvas):
        super().__init__(hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN)
        # Keep the input canvas in the parent surface. GTK can pass the guest
        # DMA-BUF to the desktop beneath it and handles composited fallback
        # when the guest supplies several layers or a dialog covers the view.
        self.can_offload = (
            hasattr(Gtk, "GraphicsOffload")
            and is_wayland(self.get_display())
        )
        self.compositor = (
            Gtk.GraphicsOffload.new(compositor)
            if self.can_offload
            else compositor
        )
        self.guest = compositor
        self.canvas = canvas
        self.editor = None
        self._input_state = None
        self.mapping_size = self.DEFAULT_WINDOW_SIZE
        self.configured_output = None
        self.compositor.set_parent(self)
        canvas.set_parent(self)
        self._x11_motion = None
        if is_x11(self.get_display()):
            motion = Gtk.EventControllerMotion(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            motion.connect("motion", self._track_x11_motion)
            motion.connect("leave", self._track_x11_motion)
            self.add_controller(motion)

    def _track_x11_motion(self, controller, *position):
        self._x11_motion = controller.get_current_event() if position else None

    def set_mapping_input(self, connected, *, passthrough=False):
        # Before authorization the guest needs both pointer and keyboard.
        # With passthrough enabled, only pointer targeting moves to the
        # guest. The canvas keeps keyboard focus for shortcuts and the IME.
        state = (connected, passthrough)
        if state == self._input_state:
            return
        self._input_state = state
        if self.editor:
            return
        self.set_pointer_target(connected and not passthrough)
        self.canvas.set_focusable(connected)
        self.guest.set_focusable(not connected)
        if self.get_mapped():
            (self.canvas if connected else self.guest).grab_focus()

    def set_editor(self, editor):
        # The external editor is a sibling, outside the Helper input canvas.
        # Drop the guest's pointer constraint before interacting with GTK.
        if self.editor:
            self.editor.unparent()
        self.editor = editor
        if editor:
            self.guest.set_can_target(False)
            self.compositor.set_can_target(False)
            self.guest.set_focusable(False)
            editor.set_parent(self)
        else:
            connected, passthrough = self._input_state
            self._input_state = None
            self.set_mapping_input(connected, passthrough=passthrough)
        self.queue_allocate()

    def set_pointer_target(self, canvas):
        changed = self.canvas.get_can_target() != canvas
        self.canvas.set_can_target(canvas)
        self.compositor.set_can_target(not canvas)
        self.guest.set_can_target(not canvas)
        if changed:
            # GTK otherwise keeps the old target until the pointer moves,
            # e.g. on the first click after recording or pointer lock ends.
            self.queue_allocate()
            # On X11 a layout pass alone does not refresh the pointer target.
            # Only requeue real motion if the pointer is still at that spot.
            event = self._x11_motion
            if isinstance(event, Gdk.MotionEvent) and not event.get_pointer_emulated():
                surface = event.get_surface()
                inside, x, y, state = surface.get_device_position(event.get_device())
                if (inside and event.get_position() == (True, x, y)
                        and state == event.get_modifier_state()):
                    self.get_display().put_event(event)

    def set_configured_output(self, size: tuple[int, int] | None):
        """Adopt the logical extent negotiated with the Waydroid HWC."""
        self.configured_output = size
        self.mapping_size = size or self.DEFAULT_WINDOW_SIZE
        self.queue_allocate()

    @staticmethod
    def drag_width(initial_width, height_per_width, edge, dx, dy):
        horizontal = -dx if "w" in edge else dx
        vertical = -dy if "n" in edge else dy
        if len(edge) == 2:
            return initial_width + (horizontal + vertical * height_per_width) / (
                1 + height_per_width**2
            )
        if edge in ("n", "s"):
            return initial_width + vertical / height_per_width
        return initial_width + horizontal

    def do_size_allocate(self, width, height, baseline):
        if width <= 0 or height <= 0:
            return
        map_w, map_h = self.mapping_size
        scale = min(width / map_w, height / map_h)
        view_w, view_h = max(1, round(map_w * scale)), max(1, round(map_h * scale))
        origin = Graphene.Point().init((width - view_w) / 2, (height - view_h) / 2)
        position = Gsk.Transform().translate(origin)

        # A desktop resize changes only the presentation transform. Waydroid's
        # hardware composer treats a new wl_output mode as a display hotplug.
        # Latch the initial allocation for instances without a configured mode
        # so dragging a corner never reconfigures SurfaceFlinger.
        guest_w, guest_h = (
            self.configured_output or self.output_size or (view_w, view_h)
        )
        self.compositor.allocate(
            guest_w, guest_h, -1, position.scale(view_w / guest_w, view_h / guest_h)
        )

        # Stored controls have their own stable coordinate system. Their GTK
        # transform maps both drawing and pointer events to the visible output.
        canvas_scale = (view_w / map_w, view_h / map_h)
        self.canvas.allocate(map_w, map_h, -1, position.scale(*canvas_scale))
        if self.editor:
            # XtMapper uses normalized coordinates. Keep its keycaps and
            # buttons in GTK units even on a high-resolution Android display.
            self.editor.allocate(view_w, view_h, -1, position)
        # GTK can reuse child snapshots when only the ancestor transform
        # changes. Let the workspace invalidate just its scaled artwork.
        if self.canvas_scale != canvas_scale:
            self.canvas_scale = canvas_scale
        if self.output_size != (guest_w, guest_h):
            self.output_size = (guest_w, guest_h)

    def do_snapshot(self, snapshot):
        self.snapshot_child(self.compositor, snapshot)
        if self.editor:
            self.snapshot_child(self.editor, snapshot)
        # In XtMapper mode the Helper controls are hidden and this layer is
        # input-transparent. Its shared notifications remain above the editor.
        self.snapshot_child(self.canvas, snapshot)

    def detach(self):
        self.canvas.unparent()
        if self.can_offload:
            self.compositor.set_child(None)
        self.compositor.unparent()
        # Window callbacks may outlive the guest. Drop the presentation
        # wrapper and the native widget after removing them from GTK's tree.
        self.compositor = None
        self.guest = None
