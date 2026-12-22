"""Keyboard and mouse defaults shared by the two Waydroid Helper windows."""

from gettext import gettext as _

from gi.repository import Adw, GObject, Gtk

from waydroid_helper.config.models import DefaultHandlerConfig
from waydroid_helper.util.log import logger


_BIND_FLAGS = GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.BIDIRECTIONAL


def add_mapper_input_rows(group: Adw.PreferencesGroup, config: DefaultHandlerConfig) -> None:
    """Add the three shared input controls to a group owned by the caller."""
    group.add(_keyboard_mode_row(config))
    group.add(_switch_row(
        config, "mouse-natural-scroll", _("Natural Scroll"),
        _("Use natural mouse wheel scrolling"),
    ))
    group.add(_switch_row(
        config, "mouse-hover", _("Mouse Hover"),
        _("Enabling hover may affect key mapping"),
    ))


def _keyboard_mode_row(config: DefaultHandlerConfig) -> Adw.ComboRow:
    # Keep stable configuration values paired with their translated labels.
    # Binding to the model lets the caller choose between a staged edit in
    # the legacy dialog and immediate changes in the embedded window.
    modes = {"mixed": _("Mixed"), "text": _("Text"), "raw": _("Raw")}
    values = tuple(modes)
    mode = Adw.ComboRow(
        title=_("Keyboard Inject Mode"),
        subtitle=_("Keyboard injection mode"),
        model=Gtk.StringList.new(list(modes.values())),
    )

    def selected_index(binding, value):
        if value not in values:
            logger.error("Unknown keyboard inject mode in preferences: %r", value)
            return 0
        return values.index(value)

    def selected_value(binding, index):
        if index >= len(values):
            logger.error("Invalid keyboard inject mode selection: %s", index)
            return binding.dup_source().keyboard_inject_mode
        return values[index]

    config.bind_property(
        "keyboard-inject-mode", mode, "selected", _BIND_FLAGS,
        selected_index, selected_value,
    )
    return mode


def _switch_row(
    config: DefaultHandlerConfig, prop: str, title: str, subtitle: str
) -> Adw.ActionRow:
    switch = Gtk.Switch(valign=Gtk.Align.CENTER)
    config.bind_property(prop, switch, "active", _BIND_FLAGS)
    row = Adw.ActionRow(title=title, subtitle=subtitle, activatable_widget=switch)
    row.add_suffix(switch)
    return row
