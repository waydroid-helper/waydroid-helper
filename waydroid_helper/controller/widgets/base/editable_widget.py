"""Presentation shared by Helper controls and XtMapper editor targets."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gi.repository import GLib, GObject, Gtk

from . import binding_art, control_art as art
from .draw_overlay import snapshot_artwork
from .edit_controls import EditControlAction, EditControls

if TYPE_CHECKING:
    from cairo import Context

RegionId = str | int


class EditableWidget(Gtk.Widget):
    """Draw an editable control, independent of the input and profile backends.

    The parent editor dispatches pointer events in local coordinates and owns
    the binding. A widget only needs the ID of the keycap being edited.
    """

    __gtype_name__ = "WaydroidEditableWidget"
    SETTINGS_SYMBOL = "gear"
    EDIT_PADDING = 0
    is_selected = GObject.Property(type=bool, default=False)
    width: float
    height: float

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._edit_controls = EditControls()
        self.is_hovered = False
        self.hover_region: RegionId | None = None
        self.capture_region: RegionId | None = None
        self.caret_visible = False
        self._blink_source = 0

    def set_selected(self, selected: bool) -> None:
        if self.is_selected != selected:
            self.is_selected = selected
            self.queue_draw()

    def update_hover(self, x: float, y: float, region: RegionId | None) -> None:
        changed = not self.is_hovered or self.hover_region != region
        self.is_hovered = True
        self.hover_region = region
        if self._edit_controls.update_hover(self, x, y) or changed:
            self.queue_draw()

    def clear_hover(self) -> None:
        if self.is_hovered:
            self.is_hovered = False
            self.hover_region = None
            self._edit_controls.clear_hover()
            self.queue_draw()

    def set_capture_region(self, region: RegionId | None) -> None:
        if self.capture_region == region:
            return
        self.capture_region = region
        self._stop_caret()
        if self.get_mapped():
            self._start_caret()
        self.queue_draw()

    def do_map(self) -> None:
        Gtk.Widget.do_map(self)
        self._start_caret()

    def do_unmap(self) -> None:
        self._stop_caret()
        self.clear_hover()
        Gtk.Widget.do_unmap(self)

    def _start_caret(self) -> None:
        if self.capture_region is not None and not self._blink_source:
            self.caret_visible = True
            self._blink_source = GLib.timeout_add(500, self._blink_caret)

    def _stop_caret(self) -> None:
        if self._blink_source:
            GLib.source_remove(self._blink_source)
            self._blink_source = 0
        self.caret_visible = False

    def _blink_caret(self) -> bool:
        self.caret_visible = not self.caret_visible
        self.queue_draw()
        return GLib.SOURCE_CONTINUE

    @property
    def edit_controls_visible(self) -> bool:
        return self.is_selected or self.is_hovered

    def get_edit_chrome_radius(self) -> float:
        return max(1, min(self.width, self.height) / 2 - 3)

    def get_delete_button_bounds(self):
        return self._edit_controls.default_delete_button_bounds(
            self.width, self.height, self.get_edit_chrome_radius()
        )

    def get_settings_button_bounds(self):
        return self._edit_controls.default_settings_button_bounds(
            self.width, self.height, self.get_edit_chrome_radius()
        )

    def edit_action_at(self, x: float, y: float) -> EditControlAction:
        return self._edit_controls.action_at(self, x, y)

    def is_point_in_delete_button(self, x: float, y: float) -> bool:
        return self.edit_controls_visible and self._edit_controls.hit_test_delete(self, x, y)

    def is_point_in_settings_button(self, x: float, y: float) -> bool:
        return self.edit_controls_visible and self._edit_controls.hit_test_settings(self, x, y)

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        self.snapshot_editor(snapshot)

    def snapshot_editor(self, snapshot: Gtk.Snapshot) -> None:
        padding = self.EDIT_PADDING if self.edit_controls_visible else 0
        snapshot_artwork(self, snapshot, self._draw_editor, padding=padding)

    def _draw_editor(self, cr: Context, width: int, height: int) -> None:
        self.draw_widget_content(cr, width, height)
        self.draw_bindings(cr, width, height)
        if self.edit_controls_visible:
            self.draw_selection_border(cr, width, height)
            self._edit_controls.draw(self, cr)

    def draw_widget_content(self, cr: Context, width: int, height: int) -> None:
        art.disc(cr, width / 2, height / 2, min(width, height) / 2 - 6, art.BODY, art.OUTLINE)

    def draw_bindings(self, cr: Context, width: int, height: int) -> None:
        """Draw the labels supplied by the control's editor."""

    def draw_keycap(
        self, cr: Context, ident: RegionId, cap: binding_art.Keycap, *, compact: bool = False
    ) -> None:
        binding_art.paint_keycap(
            cr,
            cap,
            editing=self.capture_region == ident,
            hovered=not compact and self.hover_region == ident,
            caret=self.caret_visible,
        )

    def draw_selection_border(self, cr: Context, width: int, height: int) -> None:
        art.ring(cr, width / 2, height / 2, min(width, height) / 2 - 6, self.is_selected)
