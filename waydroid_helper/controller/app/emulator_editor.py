"""One active editor and one toolbar slot for the embedded display."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from gettext import gettext as _

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from waydroid_helper.controller.shortcuts import Shortcut, ShortcutAction


class EditorSession(ABC):
    """One presentation of an edit transaction owned by a mapper."""

    def __init__(
        self,
        window,
        canvas: Gtk.Widget,
        *,
        tool: tuple[str, str, Callable[[], None]],
        cancel: Callable[[], None],
        save: Callable[[], None],
    ):
        self.window = window
        self.canvas = canvas
        self.cancel = cancel
        self.save = save
        self.header = EditorHeader(self, tool)

    @abstractmethod
    def mount(self) -> None:
        """Expose the editor's input surface."""

    @abstractmethod
    def unmount(self) -> None:
        """Return input to the active mapper."""

    @abstractmethod
    def sync(self) -> None:
        """Reflect pending changes in the editing UI."""

    @abstractmethod
    def has_control_at(self, x: float, y: float) -> bool:
        """Give an editor target precedence over a window resize grip."""

    @abstractmethod
    def clear(self) -> None:
        """Remove controls from the draft."""

    @abstractmethod
    def reset(self) -> None:
        """Cancel the current gesture or selection."""

    @abstractmethod
    def show_menu(self) -> None:
        """Open this mapper's control catalog at the canvas centre."""

    def key(self, val: int, code: int, state: Gdk.ModifierType, action: ShortcutAction | None) -> bool:
        if action == Shortcut.EDIT:
            self.save()
        elif val == Gdk.KEY_Escape:
            self.reset()
        elif val == Gdk.KEY_Menu or (val == Gdk.KEY_F10 and state & Gdk.ModifierType.SHIFT_MASK):
            self.show_menu()
        else:
            return False
        return True

    def key_released(self, code: int) -> None:
        """Optional handling for bindings that complete on release."""

    def forget_keys(self) -> None:
        """Discard held keys when another window may receive their releases."""


class EditorHost:
    """Mount a session's header and canvas together, then release both on exit."""

    def __init__(self):
        self.stack = Gtk.Stack(vhomogeneous=False, hhomogeneous=False)
        self.toolbar = Gtk.Box()
        self.stack.add_named(self.toolbar, "normal")
        self.current: EditorSession | None = None
        self._compact = False
        self._refresh = 0

    def set_compact(self, compact: bool) -> None:
        self._compact = compact
        if self.current:
            self.current.header.compact(compact)

    def present(self, editor: EditorSession) -> None:
        if self.current is not None:
            raise RuntimeError("A mapping editor is already active")
        self.current = editor
        try:
            editor.header.compact(self._compact)
            self.stack.add_named(editor.header.widget, "edit")
            editor.mount()
            editor.sync()
            self.stack.set_visible_child(editor.header.widget)
            editor.canvas.grab_focus()
        except Exception:
            self.dismiss()
            raise

    def dismiss(self) -> None:
        editor = self.current
        if editor is None:
            return
        self.current = None
        if self._refresh:
            self.stack.remove_tick_callback(self._refresh)
            self._refresh = 0
        editor.header.disconnect_actions()
        try:
            editor.unmount()
        finally:
            self.stack.set_visible_child(self.toolbar)
            self.stack.remove(editor.header.widget)

    def queue_sync(self) -> None:
        # Coalesce changes until the next frame. A busy guest may keep the
        # main loop from reaching idle priority for several hundred ms.
        if self.current and not self._refresh:
            self._refresh = self.stack.add_tick_callback(self._sync)

    def _sync(self, _widget, _clock) -> bool:
        self._refresh = 0
        if self.current:
            self.current.sync()
        return GLib.SOURCE_REMOVE


class EditorHeader:
    """Common editor chrome. Each mapper supplies its own actions and data."""

    def __init__(self, editor: EditorSession, tool):
        self.widget = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        self.window = editor.window
        self.widget.add_css_class("flat")
        if hasattr(self.widget, "set_show_title"):
            self.widget.set_show_title(False)
        else:
            self.widget.set_title_widget(Gtk.Box())
        actions = Gtk.Box(spacing=4)
        self.widget.pack_end(actions)
        self.title = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        self.widget.pack_start(self.title)
        self._tool_labels: list[Gtk.Label] = []
        self._connections: list[tuple[Gtk.Button, int]] = []
        self._add_tool(actions, _("Tutorial"), "help-browser-symbolic", self.tutorial)
        self.tool_button = self._add_tool(actions, *tool)
        self._add_tool(actions, _("Clear"), "edit-clear-all-symbolic", editor.clear)
        cancel = Gtk.Button(label=_("Cancel"))
        self._connect(cancel, editor.cancel)
        actions.append(cancel)
        self.save = Gtk.Button(label=_("Save"))
        self.save.add_css_class("suggested-action")
        self._connect(self.save, editor.save)
        actions.append(self.save)

    def _add_tool(self, actions, label, icon, callback):
        button = Gtk.Button(tooltip_text=label)
        button.add_css_class("flat")
        content = Gtk.Box(spacing=4)
        content.append(Gtk.Image(icon_name=icon))
        text = Gtk.Label(label=label)
        content.append(text)
        button.set_child(content)
        self._tool_labels.append(text)
        self._connect(button, callback)
        actions.append(button)
        return button

    def _connect(self, button, callback):
        handler = button.connect("clicked", lambda *_: callback())
        self._connections.append((button, handler))

    def disconnect_actions(self):
        for button, handler in self._connections:
            button.disconnect(handler)
        self._connections.clear()

    def compact(self, value):
        for label in self._tool_labels:
            label.set_visible(not value)

    def tutorial(self):
        from waydroid_helper.controller.app.emulator_preferences import (
            EmulatorPreferences,
        )

        sheet = EmulatorPreferences(self.window, _("Tutorial"), height=330)
        group = Adw.PreferencesGroup()
        sheet.page.add(group)
        for title, tip in [
            (_("Add control"), _("Right-click the Android image to place a control.")),
            (
                _("Edit controls"),
                _(
                    "Click a key label and press the input to bind. Drag the control to move it. Open its settings to adjust it."
                ),
            ),
            (
                _("Save profile"),
                _("Save applies this profile. Cancel restores your previous controls."),
            ),
        ]:
            group.add(Adw.ActionRow(title=title, subtitle=tip))
        sheet.present()
