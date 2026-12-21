#!/usr/bin/env python3
"""
工作区管理器
负责处理所有在编辑模式下的UI交互，例如拖拽、选择、缩放、删除等。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Protocol

from waydroid_helper.controller.core.event_bus import Event, EventBus, EventType, WidgetPlacement
from waydroid_helper.controller.core.utils import is_point_in_rect
from waydroid_helper.controller.widgets.base.edit_interaction import is_drag, resize_cursor
from waydroid_helper.util.numeric import clamp


if TYPE_CHECKING:
    from waydroid_helper.controller.widgets.base import BaseWidget


class WorkspaceHost(Protocol):
    """Window operations required by workspace interaction management.

    WorkspaceManager owns selection, dragging, resizing, and deletion state. It
    depends on this narrow host contract instead of the concrete controller
    window, keeping unrelated window services outside the workspace boundary.
    """

    def create_widget_at_position(self, widget: BaseWidget, x: int, y: int) -> None: ...

    def unregister_widget_key_mapping(self, widget: BaseWidget) -> bool: ...

    def fixed_move(self, widget: BaseWidget, x: int, y: int) -> None: ...


class WorkspaceManager:
    """处理编辑模式下的所有UI交互"""

    def __init__(
        self,
        host: WorkspaceHost,
        fixed_container,
        event_bus: EventBus,
        *,
        click_to_bind: bool = False,
    ):
        self.host = host
        self.fixed = fixed_container
        self.event_bus = event_bus
        self.click_to_bind = click_to_bind
        self._cursor_name: str | None = None

        self._reset_interaction()
        self.event_bus.subscribe(
            EventType.CREATE_WIDGET,
            self._on_create_widget_requested,
            subscriber=self,
        )
        self.event_bus.subscribe(
            EventType.DELETE_WIDGET,
            self._on_delete_widget_requested,
            subscriber=self,
        )

    def _on_create_widget_requested(self, event: Event[WidgetPlacement]):
        placement = event.data
        self.host.create_widget_at_position(placement.widget, placement.x, placement.y)

    def _on_delete_widget_requested(self, event: Event[BaseWidget]):
        self.delete_specific_widget(event.data)

    def handle_primary_press(self, n_press, x, y):
        """处理编辑模式下的主键按下事件"""
        widget_at_position = self.get_widget_at_position(x, y)

        if not widget_at_position:
            self.clear_all_selections()
            return

        self.handle_widget_interaction(widget_at_position, x, y, n_press)

    def handle_pointer_motion(self, x, y):
        """处理编辑模式下的指针移动事件"""

        if self.dragging_widget:
            self.handle_widget_drag(x, y)
        elif self.resize_direction:
            self._resizer.handle_resize_motion(x, y)
        elif self._dragging_handle:
            self._sub_handle.handle_sub_handle_motion(*self.global_to_local_coords(self.selected_widget, x, y))
        elif self.selected_widget:
            if is_drag(x - self.interaction_start_x, y - self.interaction_start_y):
                self._begin_drag(x, y)

        self._update_cursor(x, y)

    def _begin_drag(self, x, y):
        widget = self.selected_widget
        start = self.interaction_start_x, self.interaction_start_y
        local = self.global_to_local_coords(widget, *start)
        if self.pending_resize_direction:
            self.resize_direction = self.pending_resize_direction
            self._resizer.start_resize(*local, self.resize_direction)
            self._resizer.handle_resize_motion(x, y)
            return
        if self._editor:
            self._editor.cancel_editing()
        if self.pending_sub_handle:
            self._dragging_handle = True
            self._sub_handle.start_sub_handle_drag(self.pending_sub_handle, *local)
            self._sub_handle.handle_sub_handle_motion(*self.global_to_local_coords(widget, x, y))
        else:
            self.dragging_widget = widget
            self.drag_start_x, self.drag_start_y = start
            self.handle_widget_drag(x, y)

    def _update_cursor(self, x, y):
        # The editor uses the desktop arrow for ordinary hover and movement.
        # Only painted handles advertise resizing or internal anchor dragging.
        # Once a gesture begins, keep its cursor until release.
        if self._dragging_handle:
            self._set_cursor_name("grabbing")
            return

        direction = self.resize_direction
        cursor_name = resize_cursor(direction)
        if direction is None and self.dragging_widget is None:
            widget = self.get_widget_at_position(x, y)
            if widget is not None and widget.is_selected:
                local = self.global_to_local_coords(widget, x, y)
                direction, handle = self._painted_handle_at(widget.resizer, widget.sub_handle, local)
                cursor_name = "grab" if handle else resize_cursor(direction)
        self._set_cursor_name(cursor_name)

    @staticmethod
    def _painted_handle_at(resizer, sub_handle, local):
        # Hover and press share the same priority. An anchor can overlap an
        # edge, so only the actual painted resize handle wins over that knob.
        direction = resizer.handle_at(*local) if resizer else None
        handle = sub_handle.hit_test_sub_handle(*local) if sub_handle and not direction else None
        return direction, handle

    def _set_cursor_name(self, name):
        if name != self._cursor_name:
            self.fixed.set_cursor_from_name(name)
            self._cursor_name = name

    def handle_pointer_release(self, x=None, y=None):
        """处理编辑模式下的指针释放事件"""
        if (
            self.click_to_bind
            and self.dragging_widget is None
            and not self.resize_direction
            and not self._dragging_handle
            and self._editor
            and x is not None and y is not None
            and not is_drag(x - self.interaction_start_x, y - self.interaction_start_y)
        ):
            self._editor.capture_at(*self.global_to_local_coords(self.selected_widget, x, y))
        self.clear_interaction_state()
        if x is not None and y is not None:
            self._update_cursor(x, y)

    def handle_widget_interaction(self, widget, x, y, n_press=1):
        """Use the editor's binding gesture while keeping drag and resize available."""
        
        local_x, local_y = self.global_to_local_coords(widget, x, y)
        was_selected = widget.is_selected
        
        self.clear_all_selections(exclude_widget=widget)
        widget.set_selected(True)
        if widget.get_parent() is not self.fixed:
            return
        # Reorder siblings without unparenting. Removing the pressed GTK widget
        # here cancels its gesture sequence and loses its key capture focus.
        if widget.get_next_sibling():
            widget.insert_after(self.fixed, self.fixed.get_last_child())

        # The original overlay binds a whole control region on double-click.
        # The embedded editor reserves a single stationary keycap click for
        # binding so users can still drag a control by its body.
        if not self.click_to_bind and n_press == 2:
            widget.on_widget_double_clicked(local_x, local_y)
            return

        self.selected_widget = widget
        self.interaction_start_x = x
        self.interaction_start_y = y
        
        self._editor = widget.editor
        self._resizer = widget.resizer
        self._sub_handle = widget.sub_handle
        if was_selected:
            self.pending_resize_direction, self.pending_sub_handle = self._painted_handle_at(
                self._resizer, self._sub_handle, (local_x, local_y)
            )
        if self._resizer and not self.pending_resize_direction and not self.pending_sub_handle:
            self.pending_resize_direction = self._resizer.check_resize_direction(local_x, local_y)
        if self.pending_resize_direction:
            if self._editor:
                self._editor.finish_editing()
            return
        widget.on_widget_clicked(local_x, local_y)

    def get_widget_at_position(self, x, y) -> BaseWidget | None:
        """获取指定位置的组件"""
        matched_child = None
        for child in self.iter_widgets():
            child_x, child_y = self.fixed.get_child_position(child)
            child_width = child.get_allocated_width()
            child_height = child.get_allocated_height()
            
            if is_point_in_rect(x, y, child_x, child_y, child_width, child_height):
                if child.contains(x - child_x, y - child_y):
                    matched_child = child
            
        return matched_child

    def iter_widgets(self) -> Iterator[BaseWidget]:
        """Iterate workspace children in GTK sibling order."""
        child = self.fixed.get_first_child()
        while child:
            yield child
            child = child.get_next_sibling()

    def global_to_local_coords(self, widget, global_x, global_y):
        """将全局坐标转换为widget内部坐标"""
        widget_x, widget_y = self.fixed.get_child_position(widget)
        return global_x - widget_x, global_y - widget_y

    def handle_widget_drag(self, x, y):
        """处理widget拖拽"""
        if not self.dragging_widget:
            return
            
        dx = x - self.drag_start_x
        dy = y - self.drag_start_y
        
        current_x, current_y = self.fixed.get_child_position(self.dragging_widget)
        new_x = current_x + dx
        new_y = current_y + dy
        
        _, _, width, height = self.dragging_widget.get_widget_bounds()
        new_x = clamp(new_x, 0, self.fixed.get_allocated_width() - width)
        new_y = clamp(new_y, 0, self.fixed.get_allocated_height() - height)
        self.host.fixed_move(self.dragging_widget, new_x, new_y)
        
        self.drag_start_x = x
        self.drag_start_y = y

    def clear_all_selections(self, exclude_widget=None):
        """取消所有组件的选择状态"""
        for child in self.iter_widgets():
            if child != exclude_widget:
                child.set_selected(False)

        self.clear_interaction_state()

    def delete_specific_widget(self, widget):
        """删除特定的widget"""
        if widget and widget.get_parent() == self.fixed:
            if self.selected_widget is widget:
                self.clear_interaction_state()
            # Unmapping can commit the last captured key. Unsubscribe after
            # that commit so deletion cannot leave a live binding behind.
            self.fixed.remove(widget)
            widget.on_delete()
            self.host.unregister_widget_key_mapping(widget)

    def cleanup(self):
        """清理WorkspaceManager的资源，包括事件订阅"""
        self.event_bus.unsubscribe_by_subscriber(self)

        self.clear_interaction_state()

    def clear_interaction_state(self):
        """Release any active grip on pointer-up, deselection or cancellation."""
        if self.resize_direction:
            self._resizer.on_resize_release()
        elif self._dragging_handle:
            self._sub_handle.finish_sub_handle_drag()
        self._reset_interaction()

    def _reset_interaction(self):
        self._set_cursor_name(None)
        self.dragging_widget = None
        self._editor = None
        self._resizer = None
        self._sub_handle = None
        self._dragging_handle = False
        self.selected_widget = None
        self.drag_start_x = 0
        self.drag_start_y = 0
        self.resize_direction = None
        self.interaction_start_x = 0
        self.interaction_start_y = 0
        self.pending_resize_direction = None
        self.pending_sub_handle = None

    def delete_selected_widgets(self):
        """删除所有选中的widget"""
        widgets_to_delete = [
            child for child in self.iter_widgets()
            if child.is_selected
        ]

        for widget in widgets_to_delete:
            self.delete_specific_widget(widget)

        self.clear_interaction_state()
