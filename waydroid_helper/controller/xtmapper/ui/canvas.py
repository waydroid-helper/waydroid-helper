"""Retained editor targets, rendered over the Android image only during editing."""

from gi.repository import Gtk

from waydroid_helper.controller.widgets.base.edit_interaction import resize_cursor

from ..gestures import Hit
from ..session import KeySlot
from .targets import EndpointTarget, target_type


class XtCanvas(Gtk.Widget):
    def __init__(self, session):
        super().__init__(focusable=True, hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.session = session
        self.add_css_class("mapping-edit-shade")
        self.targets = []
        self.hovered = None
        self.popup = None
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        motion.connect("leave", lambda *_: self.clear_hover())
        self.add_controller(motion)

    @property
    def size(self):
        return self.get_width(), self.get_height()

    def clear(self):
        self.clear_hover()
        for target in self.targets:
            target.unparent()
        self.targets.clear()
        for controller in list(self.observe_controllers()):
            self.remove_controller(controller)

    def sync(self):
        binding = self.session.binding
        if not self.session.dragging:
            self.set_cursor_from_name("crosshair" if self.session.placing else None)
        old = {(type(t), t.index, t.point): t for t in self.targets}
        self.targets = []
        for index, control in enumerate(self.session.profile.controls):
            slot = binding.slot if isinstance(binding, KeySlot) and binding.index == index else None
            for point in control.targets:
                cls = target_type(control, point)
                target = old.pop((cls, index, point), None) or cls(self, index, point)
                target.set_selected(index == self.session.selected)
                # A D-pad owns four keycaps on one target. Paired controls
                # have one target per slot and only one should blink.
                target.set_capture_region(
                    slot if len(control.targets) == 1 or slot == point else None
                )
                self.targets.append(target)
        self.targets.sort(key=lambda t: t.is_selected)
        for target in old.values():
            if target is self.hovered:
                self.clear_hover()
            target.unparent()
        self.refresh_geometry()

    def refresh_geometry(self):
        self.queue_allocate()
        self.queue_draw()

    def do_size_allocate(self, width, height, baseline):
        for target in self.targets:
            target.position(width, height)
        if self.popup:
            self.popup.present()

    def selected_rect(self):
        for target in self.targets:
            if target.is_selected and target.signature:
                return target.settings_rect()
        return None

    def hit(self, x, y, *, hover=False):
        for t in reversed(self.targets):
            if t.signature and (hit := t.hit(x, y)):
                if hover:
                    if t is not self.hovered:
                        self.clear_hover()
                        self.hovered = t
                    t.update_hover(x - t.x, y - t.y, hit.key)
                return hit
        if hover:
            self.clear_hover()
        for target in reversed(self.targets):
            if (
                isinstance(target, EndpointTarget)
                and target.point == 0
                and target.centre_hit(x, y, *self.size)
            ):
                return Hit(target.index, None)
        return None

    def _motion(self, controller, x, y):
        if self.session.placing or self.session.dragging:
            return
        hit = self.hit(x, y, hover=True)
        cursor = None
        if hit and hit.resize:
            cursor = resize_cursor(hit.resize)
        elif hit and hit.point is None:
            cursor = "grab"
        self.set_cursor_from_name(cursor)

    def clear_hover(self):
        if self.hovered:
            self.hovered.clear_hover()
            self.hovered = None

    def do_snapshot(self, snapshot):
        for target in self.targets:
            target.guides(snapshot, *self.size)
        for t in self.targets:
            self.snapshot_child(t, snapshot)
            if t.is_selected and t.handles:
                t.handles.snapshot(snapshot)
