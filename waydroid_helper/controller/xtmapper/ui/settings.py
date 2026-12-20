"""GTK popovers for XtMapper controls and profile-wide options."""

from dataclasses import replace
from gettext import gettext as _

from gi.repository import Gdk, Gtk

from waydroid_helper.controller.app.widget_settings_popover import confirm_settings, settings_panel
from waydroid_helper.controller.ui.menus import control_menu_grid, style_control_button

from ..controls import (
    DPADS,
    Camera,
    DPad,
    Macro,
    MouseAim,
    MouseMotion,
    MouseWalk,
    Paired,
    Radial,
    RightClick,
    Shift,
    Swipe,
    Tap,
)
from ..profile import Shortcut
from ..session import KeySlot
from .targets import key_label


class SettingsForm:
    def __init__(self, title):
        self.box = settings_panel(title)

    def content(self, close):
        confirm_settings(self.box, close)
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_width=True,
            propagate_natural_height=True,
            max_content_width=400,
            max_content_height=340,
        )
        scroll.set_child(self.box)
        return scroll

    def note(self, text):
        label = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=33)
        label.add_css_class("dim-label")
        label.add_css_class("caption")
        self.box.append(label)

    def row(self, text):
        row = Gtk.Box(spacing=6)
        row.append(Gtk.Label(label=text, xalign=0, hexpand=True, wrap=True, max_width_chars=20))
        self.box.append(row)
        return row

    @staticmethod
    def action(container, text, callback):
        button = Gtk.Button(label=text, focus_on_click=False)
        button.connect("clicked", lambda *_: callback())
        container.append(button)

    def buttons(self, choices):
        row = Gtk.Box(spacing=4, homogeneous=True)
        self.box.append(row)
        for label, action in choices:
            self.action(row, label, action)

    def toggle(self, text, value, change):
        switch = Gtk.Switch(active=value, valign=Gtk.Align.CENTER)
        switch.connect("notify::active", lambda w, *_: change(w.get_active()))
        self.row(text).append(switch)

    def spin(self, text, value, change, start, end, step=1, factor=1):
        widget = Gtk.SpinButton.new_with_range(start, end, step)
        widget.set_value(value * factor)
        widget.set_width_chars(4)
        if step > 1:
            widget.set_snap_to_ticks(True)

        def changed(w):
            new = w.get_value() / factor
            change(round(new / step) * step if type(value) is int else new)

        widget.connect("value-changed", changed)
        self.row(text).append(widget)


class EditorPopovers:
    def __init__(self, editor):
        self.editor = editor
        self.session = editor.session
        self.popup = None

    def close(self):
        if self.popup:
            self.popup.popdown()

    def _show(self, child, rect=None, *, menu=False):
        self.close()
        popup = self.popup = Gtk.Popover(autohide=True, has_arrow=not menu)
        popup.set_child(child)
        canvas = self.editor.canvas
        if rect:
            target = Gdk.Rectangle()
            target.x, target.y, target.width, target.height = map(round, rect)
            popup.set_parent(canvas)
            canvas.popup = popup
            popup.set_pointing_to(target)
        else:
            popup.set_parent(self.editor.header.options)
        if not menu:
            popup.set_position(Gtk.PositionType.BOTTOM)

        def closed(widget):
            if self.popup is widget:
                self.popup = None
            if canvas.popup is widget:
                canvas.popup = None
            widget.unparent()

        popup.connect("closed", closed)
        popup.popup()

    def catalog(self, position):
        scrolled, grid = control_menu_grid()
        profile = self.session.profile
        for kind, icon in (
            (Tap, "mapping-tap-symbolic"),
            (DPad, "mapping-d-pad-symbolic"),
            (Swipe, "mapping-swipe-symbolic"),
            (Shift, "object-flip-horizontal-symbolic"),
            (MouseAim, "find-location-symbolic"),
            (Camera, "camera-video-symbolic"),
            (RightClick, "mapping-right-click-symbolic"),
            (MouseWalk, "input-mouse-symbolic"),
            (Macro, "mapping-recorded-action-symbolic"),
        ):
            button = Gtk.Button(sensitive=profile.can_add(kind))
            style_control_button(button, kind.name, icon)
            if kind is DPad:
                button.set_tooltip_text(_("Up to three D-pads per profile."))
            button.connect("clicked", lambda _button, k=kind: self.editor.place(k, position))
            grid.append(button)
        fire = Gtk.Button(sensitive=profile.aim_index is not None)
        style_control_button(fire, _("Left click"), "mapping-fire-symbolic")
        fire.set_tooltip_text(_("Place Mouse aim first, then move its left-click target."))
        fire.connect("clicked", lambda *_: self.editor.place_fire(position))
        grid.insert(fire, 6)
        self._show(scrolled, (*position, 1, 1), menu=True)

    def _key(self, form, label, target, key, *, optional=False):
        row = form.row(label)
        form.action(row, key_label(key) if key else _("Bind"), lambda: self.editor.bind(target))
        if key and optional:
            clear = Gtk.Button(icon_name="edit-clear-symbolic", tooltip_text=_("Disable shortcut"))
            clear.add_css_class("flat")

            def disable(_button):
                self.close()
                self.session.capture(target)
                self.session.assign("")
                self.editor.sync()

            clear.connect("clicked", disable)
            row.append(clear)

    def _update(self, **changes):
        control = self.session.profile.controls[self.session.selected]
        self.session.update(replace(control, **changes))
        self.editor.sync()

    def _configure(self, **changes):
        self.session.configure(replace(self.session.profile.options, **changes))
        self.editor.sync()

    def _preset(self, keys):
        self.close()
        if isinstance(self.session.profile.controls[self.session.selected], MouseAim):
            self.session.capture(Shortcut.AIM)
            self.session.assign(keys[0])
            self.editor.sync()
        else:
            self._update(keys=keys)

    def control(self, position=None):
        index = self.session.selected
        if index is None or self.session.dragging:
            return
        self.session.capture(None)
        self.editor.sync()
        c = self.session.profile.controls[index]
        keys = self.session.profile.keys(index)
        form = SettingsForm(f"{c.name} {_('Settings')}")
        if isinstance(c, DPad):
            form.buttons(
                (label, lambda k=keys: self._preset(k))
                for label, keys in zip(("WASD", "↑↓←→", "IJKL"), DPADS)
            )
            for i, direction in enumerate((_("Up"), _("Down"), _("Left"), _("Right"))):
                self._key(form, direction, KeySlot(index, i), keys[i])
        elif isinstance(c, Paired):
            self._key(form, _("First point"), KeySlot(index, 0), keys[0])
            self._key(form, _("Second point"), KeySlot(index, 1), keys[1])
            if isinstance(c, Shift):
                form.spin(
                    _("Transition (ms)"), c.duration, lambda v: self._update(duration=v), -1, 5000
                )
                form.note(
                    _(
                        "Use −1 for the XtMapper default. Hold one key and press the other to slide without lifting."
                    )
                )
            else:
                form.note(
                    _(
                        "Each key swipes from the centre to its endpoint. Drag the centre to move both."
                    )
                )
        elif keys:
            self._key(
                form, _("Trigger"), KeySlot(index, 0), keys[0], optional=isinstance(c, MouseAim)
            )

        if isinstance(c, Radial):
            form.spin(
                _("Radius (%)"), c.radius, lambda v: self._update(radius=v), 2.5, 50, 0.5, 100
            )
        if isinstance(c, MouseMotion):
            choices = [(_("Middle button"), lambda: self._preset(("MMB",)))]
            if isinstance(c, MouseAim):
                choices.append((_("Right button"), lambda: self._preset(("RMB",))))
            form.buttons(choices)
            form.spin(
                _("Horizontal sensitivity"),
                c.sensitivity_x,
                lambda v: self._update(sensitivity_x=v),
                0.1,
                5,
                0.05,
            )
            form.spin(
                _("Vertical sensitivity"),
                c.sensitivity_y,
                lambda v: self._update(sensitivity_y=v),
                0.1,
                5,
                0.05,
            )
        if isinstance(c, Camera):
            form.toggle(_("Toggle camera"), c.toggle, lambda v: self._update(toggle=v))
        elif isinstance(c, MouseAim):
            form.toggle(_("Limit aim area"), c.limited, lambda v: self._update(limited=v))
            form.toggle(
                _("Nonlinear horizontal sensitivity"),
                c.nonlinear,
                lambda v: self._update(nonlinear=v),
            )
            form.note(
                _(
                    "Drag the handles to resize the aim area. Drag the mouse icon to move the firing point."
                )
            )
        elif isinstance(c, Macro):
            form.note(_("Recorded gesture · %d ms") % sum(c.delays))
        elif isinstance(c, (MouseWalk, RightClick)):
            form.note(_("Mouse walk takes priority over other right-button actions."))
        self._show(form.content(self.close), position or self.editor.canvas.selected_rect())

    def options(self):
        if self.session.dragging:
            return
        self.editor.reset()
        config = self.session.profile.options
        form = SettingsForm(_("XtMapper settings"))
        form.note(_("These settings apply to all XtMapper profiles."))
        form.toggle(
            _("Show controls in Android"),
            config.show_controls,
            lambda v: self._configure(show_controls=v),
        )
        form.spin(
            _("Opacity (%)"),
            config.show_controls_opacity,
            lambda v: self._configure(show_controls_opacity=v),
            0,
            100,
            1,
            100,
        )
        form.toggle(
            _("Toggle mouse aim"),
            config.mouse_aim_shortcut_toggle,
            lambda v: self._configure(mouse_aim_shortcut_toggle=v),
        )
        form.toggle(
            _("Right-click to aim"),
            config.right_click_mouse_aim,
            lambda v: self._configure(right_click_mouse_aim=v),
        )
        form.toggle(
            _("Ctrl + wheel to zoom"),
            config.ctrl_mouse_wheel_zoom,
            lambda v: self._configure(ctrl_mouse_wheel_zoom=v),
        )
        form.toggle(
            _("Ctrl + drag to zoom"),
            config.ctrl_drag_mouse_gesture,
            lambda v: self._configure(ctrl_drag_mouse_gesture=v),
        )
        form.spin(
            _("Swipe delay (ms)"),
            config.swipe_delay_ms,
            lambda v: self._configure(swipe_delay_ms=v),
            0,
            500,
        )
        form.spin(
            _("Shift duration (ms)"),
            config.shift_transition_ms,
            lambda v: self._configure(shift_transition_ms=v),
            0,
            500,
            10,
        )
        form.box.append(Gtk.Separator())
        form.note(_("Profile shortcuts use the modifier keys configured in XtMapper."))
        for shortcut, label in (
            (Shortcut.PAUSE, _("Pause or resume")),
            (Shortcut.EDITOR, _("Android editor")),
            (Shortcut.SWITCH, _("Switch profile")),
            (Shortcut.GRAVE_AIM, _("Alternate aim key")),
        ):
            self._key(
                form, label, shortcut, self.session.profile.shortcuts[shortcut], optional=True
            )
        self._show(form.content(self.close))
