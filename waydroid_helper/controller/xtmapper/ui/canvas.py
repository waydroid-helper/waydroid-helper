"""Retained editor targets, rendered over the Android image only during editing."""

from gi.repository import GLib, Graphene, Gtk

from waydroid_helper.controller.widgets.decorators.resizable import snapshot_resize_handles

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
        self.caret_visible = False
        self._blink = 0
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        motion.connect("leave", lambda *_: self.clear_hover())
        self.add_controller(motion)

    @property
    def size(self):
        return self.get_width(), self.get_height()

    def suspend(self):
        self.clear_hover()
        if self._blink:
            GLib.source_remove(self._blink)
            self._blink = 0

    def clear(self):
        self.suspend()
        for target in self.targets:
            target.unparent()
        self.targets.clear()
        for controller in list(self.observe_controllers()):
            self.remove_controller(controller)

    def _blink_caret(self):
        self.caret_visible = not self.caret_visible
        binding = self.session.binding
        for target in self.targets:
            if (
                target.is_selected
                and isinstance(binding, KeySlot)
                and binding.slot in target.keycaps
            ):
                target.queue_draw()
        return GLib.SOURCE_CONTINUE

    def redraw(self):
        for target in self.targets:
            target.queue_draw()

    def sync(self):
        self.caret_visible = isinstance(self.session.binding, KeySlot)
        if self.caret_visible and not self._blink:
            self._blink = GLib.timeout_add(500, self._blink_caret)
        elif not self.caret_visible and self._blink:
            GLib.source_remove(self._blink)
            self._blink = 0
        if not self.session.dragging:
            self.set_cursor_from_name("crosshair" if self.session.placing else None)
        old = {(type(t), t.index, t.point): t for t in self.targets}
        self.targets = []
        for index, control in enumerate(self.session.profile.controls):
            for point in control.targets:
                cls = target_type(control, point)
                target = old.pop((cls, index, point), None) or cls(self, index, point)
                selected = index == self.session.selected
                if target.is_selected or selected:
                    target.queue_draw()
                target.is_selected = selected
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
                    t.hover(hit, x, y)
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
            cursor = "ns-resize" if hit.resize in ("n", "s") else "ew-resize"
        elif hit and hit.point is None:
            cursor = "grab"
        self.set_cursor_from_name(cursor)

    def clear_hover(self):
        if self.hovered:
            self.hovered.hover(None)
            self.hovered = None

    def do_snapshot(self, snapshot):
        for target in self.targets:
            target.guides(snapshot, *self.size)
        for t in self.targets:
            self.snapshot_child(t, snapshot)
            if t.is_selected and t.resize_area:
                w, h = t.resize_area
                snapshot.save()
                snapshot.translate(Graphene.Point().init(t.cx - w / 2, t.cy - h / 2))
                snapshot_resize_handles(snapshot, w, h)
                snapshot.restore()
