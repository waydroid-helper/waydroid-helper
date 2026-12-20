"""Placement palette and inspectors for the Android XtMapper controls."""

from gettext import gettext as _

from gi.repository import Gdk, Gtk

from waydroid_helper.controller.ui.menus import control_menu_grid, style_control_button

from .widget_settings_popover import confirm_settings, settings_panel
from .xtmapper_canvas import key_label
from .xtmapper_profile import DPADS, NAMES, PAIR_TAGS


class XtSettings:
    def __init__(self, editor):
        self.editor = editor

    def _popup(self, child, rect=None, *, menu=False):
        editor = self.editor
        editor.close_popup()
        popup = editor.popup = Gtk.Popover(autohide=True, has_arrow=not menu)
        popup.set_child(child)
        if rect:
            target = Gdk.Rectangle()
            target.x, target.y, target.width, target.height = map(round, rect)
            popup.set_parent(editor.canvas)
            popup.set_pointing_to(target)
        else:
            popup.set_parent(editor.header.options)
        if not menu:
            popup.set_position(Gtk.PositionType.BOTTOM)

        def closed(widget):
            if editor.popup is widget:
                editor.popup = None
            widget.unparent()

        popup.connect("closed", closed)
        popup.popup()

    def _show(self, rect=None):
        confirm_settings(self.box, self.editor.close_popup)
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_width=True,
            propagate_natural_height=True,
            max_content_width=400,
            max_content_height=340,
        )
        scroll.set_child(self.box)
        self.box = None
        self._popup(scroll, rect)

    def _note(self, text):
        label = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=33)
        label.add_css_class("dim-label")
        label.add_css_class("caption")
        self.box.append(label)

    def _row(self, text):
        row = Gtk.Box(spacing=6)
        row.append(Gtk.Label(label=text, xalign=0, hexpand=True, wrap=True, max_width_chars=20))
        self.box.append(row)
        return row

    def _action(self, container, text, callback):
        button = Gtk.Button(label=text, focus_on_click=False)
        button.connect("clicked", lambda *_: callback())
        container.append(button)
        return button

    def _set(self, target, name, value):
        self.editor.remember()
        if isinstance(target, dict):
            target[name] = value
        else:
            setattr(target, name, value)
        self.editor.sync()

    def _toggle(self, text, target, name):
        value = target[name] if isinstance(target, dict) else getattr(target, name)
        switch = Gtk.Switch(active=value, valign=Gtk.Align.CENTER)
        switch.connect("notify::active", lambda w, *_: self._set(target, name, w.get_active()))
        self._row(text).append(switch)

    def _spin(self, text, target, name, start, end, step=1, factor=1):
        value = target[name] if isinstance(target, dict) else getattr(target, name)
        widget = Gtk.SpinButton.new_with_range(start, end, step)
        widget.set_value(value * factor)
        widget.set_width_chars(4)

        def change(w):
            new = w.get_value() / factor
            self._set(target, name, round(new) if isinstance(value, int) else new)

        widget.connect("value-changed", change)
        self._row(text).append(widget)

    def _key(self, label, index, key):
        e = self.editor
        row = self._row(label)
        self._action(row, key_label(key) if key else _("Bind"), lambda: e.bind(index))
        if key and (isinstance(index, str) or e.selected.kind == "aim"):
            clear = Gtk.Button(icon_name="edit-clear-symbolic", tooltip_text=_("Disable shortcut"))
            clear.add_css_class("flat")

            def disable(_button):
                e.close_popup()
                if isinstance(index, str):
                    self._set(e.profile.shortcuts, index, "")
                else:
                    self._set(e.selected, "keys", [""])

            clear.connect("clicked", disable)
            row.append(clear)

    def catalog(self, position):
        e = self.editor
        scrolled, grid = control_menu_grid()
        items = (
            ("tap", "mapping-tap-symbolic"),
            ("dpad", "mapping-d-pad-symbolic"),
            ("swipe", "mapping-swipe-symbolic"),
            ("shift", "object-flip-horizontal-symbolic"),
            ("aim", "find-location-symbolic"),
            ("camera", "camera-video-symbolic"),
            ("fire", "mapping-fire-symbolic"),
            ("right", "mapping-right-click-symbolic"),
            ("walk", "input-mouse-symbolic"),
            ("macro", "mapping-recorded-action-symbolic"),
        )
        for kind, icon in items:
            button = Gtk.Button(sensitive=e.profile.can_add(kind))
            style_control_button(button, NAMES[kind], icon)
            if kind == "fire":
                button.set_tooltip_text(
                    _("Place Mouse aim first, then move its left-click target.")
                )
            elif kind == "dpad":
                button.set_tooltip_text(_("Up to three D-pads per profile."))

            def add(_button, item=kind):
                e.arm(item, e._pos(*position))

            button.connect("clicked", add)
            grid.append(button)
        self._popup(scrolled, (*position, 1, 1), menu=True)

    def _preset(self, keys):
        self._set(self.editor.selected, "keys", list(keys))
        self.editor.close_popup()

    def control(self, position=None):
        e = self.editor
        c = e.selected
        if not c:
            return
        e.binding = None
        e.sync()
        self.box = settings_panel(f"{NAMES[c.kind]} {_('Settings')}")
        if c.kind == "dpad":
            buttons = Gtk.Box(spacing=4, homogeneous=True)
            self.box.append(buttons)
            for label, keys in zip(("WASD", "↑↓←→", "IJKL"), DPADS):
                self._action(buttons, label, lambda k=keys: self._preset(k))
            for i, direction in enumerate((_("Up"), _("Down"), _("Left"), _("Right"))):
                self._key(direction, i, c.keys[i])
        elif c.kind in PAIR_TAGS:
            self._key(_("First point"), 0, c.keys[0])
            self._key(_("Second point"), 1, c.keys[1])
            if c.kind == "shift":
                self._spin(_("Transition (ms)"), c, "duration", -1, 5000)
                self._note(
                    _(
                        "Use −1 for the XtMapper default. Hold one key and press the other to slide without lifting."
                    )
                )
            else:
                self._note(
                    _(
                        "Each key swipes from the centre to its endpoint. Drag the centre to move both."
                    )
                )
        elif c.keys:
            self._key(_("Trigger"), 0, c.keys[0])
        if c.kind in ("walk", "dpad"):
            self._spin(_("Radius (%)"), c, "radius", 2.5, 50, 0.5, 100)
        if c.kind in ("camera", "aim"):
            buttons = Gtk.Box(spacing=6, homogeneous=True)
            self.box.append(buttons)
            self._action(buttons, _("Middle button"), lambda: self._preset(["MMB"]))
            if c.kind == "aim":
                self._action(buttons, _("Right button"), lambda: self._preset(["RMB"]))
            self._spin(_("Horizontal sensitivity"), c, "sensitivity_x", 0.1, 5, 0.05)
            self._spin(_("Vertical sensitivity"), c, "sensitivity_y", 0.1, 5, 0.05)
        if c.kind == "camera":
            self._toggle(_("Toggle camera"), c, "toggle")
        elif c.kind == "aim":
            self._toggle(_("Limit aim area"), c, "limited")
            self._toggle(_("Nonlinear horizontal sensitivity"), c, "nonlinear")
            self._note(
                _(
                    "Drag the handles to resize the aim area. Drag the mouse icon to move the firing point."
                )
            )
        elif c.kind == "macro":
            self._note(_("Recorded gesture · %d ms") % sum(c.delays))
        elif c.kind in ("walk", "right"):
            self._note(_("Mouse walk takes priority over other right-button actions."))
        self._show(position or e.canvas.selected_rect())

    def options(self):
        e = self.editor
        config = e.profile.options
        e.reset()
        self.box = settings_panel(_("XtMapper settings"))
        self._note(_("These settings apply to all XtMapper profiles."))
        self._toggle(_("Show controls in Android"), config, "show_controls")
        self._spin(_("Opacity (%)"), config, "show_controls_opacity", 1, 80, 1, 100)
        self._toggle(_("Toggle mouse aim"), config, "mouse_aim_shortcut_toggle")
        self._toggle(_("Right-click to aim"), config, "right_click_mouse_aim")
        self._toggle(_("Ctrl + wheel to zoom"), config, "ctrl_mouse_wheel_zoom")
        self._toggle(_("Ctrl + drag to zoom"), config, "ctrl_drag_mouse_gesture")
        self._spin(_("Swipe delay (ms)"), config, "swipe_delay_ms", 0, 1000)
        self._spin(_("Shift duration (ms)"), config, "shift_transition_ms", 0, 5000)
        self.box.append(Gtk.Separator())
        self._note(_("Profile shortcuts use the modifier keys configured in XtMapper."))
        for shortcut, label in (
            ("PAUSE", _("Pause or resume")),
            ("EDITOR", _("Android editor")),
            ("SWITCH", _("Switch profile")),
            ("GRAVE_AIM", _("Alternate aim key")),
        ):
            self._key(label, shortcut, e.profile.shortcuts[shortcut])
        self._show()
