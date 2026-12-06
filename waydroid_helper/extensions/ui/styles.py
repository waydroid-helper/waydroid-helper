"""Shared libadwaita-native CSS styling and Adw >= 1.0 compatible UI helper widgets."""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gtk, Pango

_STYLE_LOADED = False

EXTENSIONS_CSS = """
.ext-pill {
    border-radius: 999px;
    padding: 2px 9px;
    font-size: 0.82em;
    font-weight: 600;
    background-color: alpha(@window_fg_color, 0.08);
    color: @window_fg_color;
}

.ext-pill-installed {
    background-color: alpha(@success_color, 0.16);
    color: @success_color;
}

.ext-pill-update {
    background-color: alpha(@accent_bg_color, 0.18);
    color: @accent_color;
}

.ext-pill-conflict {
    background-color: alpha(@error_color, 0.16);
    color: @error_color;
}

.ext-pill-warning {
    background-color: alpha(@warning_color, 0.18);
    color: @warning_color;
}

.ext-pill-muted {
    background-color: alpha(@window_fg_color, 0.06);
    color: alpha(@window_fg_color, 0.72);
}

.ext-banner {
    border-radius: 12px;
    padding: 12px 14px;
    border: 1px solid alpha(@window_fg_color, 0.10);
    background-color: alpha(@window_fg_color, 0.04);
}

.ext-banner-info {
    border-color: alpha(@accent_bg_color, 0.35);
    background-color: alpha(@accent_bg_color, 0.10);
}

.ext-banner-warning {
    border-color: alpha(@warning_color, 0.40);
    background-color: alpha(@warning_color, 0.12);
}

.ext-banner-error {
    border-color: alpha(@error_color, 0.42);
    background-color: alpha(@error_color, 0.12);
}

.ext-tags > flowboxchild {
    padding: 0;
}

.ext-hero-card {
    padding: 16px;
}

button.link.ext-hero-link {
    padding: 0;
    min-height: 0;
    min-width: 0;
}

.ext-log-view {
    font-family: monospace;
    font-size: 0.85em;
    padding: 8px;
}
"""


def ensure_extension_styles() -> None:
    """Load extension UI CSS provider once on the default display (safe when headless)."""
    global _STYLE_LOADED
    if _STYLE_LOADED:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    if hasattr(provider, "load_from_string"):
        provider.load_from_string(EXTENSIONS_CSS)
    else:
        provider.load_from_data(EXTENSIONS_CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _STYLE_LOADED = True


def create_badge(text: str, variant_class: str = "ext-pill-muted") -> Gtk.Label:
    label = Gtk.Label(label=text)
    label.set_valign(Gtk.Align.CENTER)
    label.add_css_class("ext-pill")
    if variant_class:
        label.add_css_class(variant_class)
    return label


def badge_strip(badges: list[tuple[str, str]]) -> Gtk.Widget:
    if hasattr(Adw, "WrapBox"):
        strip = Adw.WrapBox(child_spacing=6, line_spacing=4, align=0.0)
        strip.add_css_class("ext-tags")
        for text, style in badges:
            strip.append(create_badge(text, style))
        return strip
    strip = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, min_children_per_line=1,
                        max_children_per_line=max(1, len(badges)), column_spacing=6, row_spacing=4)
    strip.add_css_class("ext-tags")
    strip.set_halign(Gtk.Align.START)
    for text, style in badges:
        badge = create_badge(text, style)
        badge.set_halign(Gtk.Align.START)
        strip.insert(badge, -1)
    return strip


def wrapped_label(text: str) -> Gtk.Label:
    return Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)


def create_banner(
    *,
    icon_name: str,
    title: str,
    body: str = "",
    tone_class: str = "ext-banner-info",
    action_label: str | None = None,
    on_action: Callable[[Gtk.Button], None] | None = None,
) -> Gtk.Box:
    """Create a libadwaita >= 1.0 compatible inline banner card."""
    outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    outer.add_css_class("ext-banner")
    outer.add_css_class(tone_class)

    icon = Gtk.Image.new_from_icon_name(icon_name)
    icon.set_valign(Gtk.Align.START)
    icon.set_margin_top(2)
    outer.append(icon)

    text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    text_box.set_hexpand(True)

    title_lbl = Gtk.Label(label=title)
    title_lbl.set_xalign(0.0)
    title_lbl.set_wrap(True)
    title_lbl.add_css_class("heading")
    text_box.append(title_lbl)

    if body:
        body_lbl = Gtk.Label(label=body)
        body_lbl.set_xalign(0.0)
        body_lbl.set_wrap(True)
        body_lbl.add_css_class("dim-label")
        text_box.append(body_lbl)

    outer.append(text_box)

    if action_label and on_action is not None:
        btn = Gtk.Button(label=action_label)
        btn.set_valign(Gtk.Align.CENTER)
        btn.connect("clicked", on_action)
        outer.append(btn)

    return outer
