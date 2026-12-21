"""Retained rendering for a mapping control and its editor decorations."""

from __future__ import annotations

import sys
from collections.abc import Callable

import cairo
from gi.repository import Gdk, GLib, Graphene, Gtk


def artwork_scale(widget: Gtk.Widget) -> float:
    """Physical pixels per canvas unit, including the embedded viewport fit."""
    native = widget.get_native()
    if not isinstance(native, Gtk.Widget):
        return widget.get_scale_factor()

    # The controls keep their saved logical allocation while the viewport
    # scales the whole canvas. The monitor scale alone undersamples enlarged
    # hints and wastes memory when fitting a large map into a small window.
    # Legacy overlays also run on GTK versions without fractional scaling.
    density = getattr(native.get_surface(), "get_scale", widget.get_scale_factor)()
    valid, transform = widget.compute_transform(native)
    if not valid:
        return density
    return density * max(transform.get_x_scale(), transform.get_y_scale())


def snapshot_artwork(
    widget: Gtk.Widget,
    snapshot: Gtk.Snapshot,
    draw: Callable[[cairo.Context, int, int], None],
    *,
    padding: int = 0,
) -> None:
    """Retain one independently positioned layer of a control's artwork."""
    width, height = widget.get_width(), widget.get_height()
    if width <= 0 or height <= 0:
        return

    # A recorded swipe can span the whole viewport even when only its
    # endpoint is visible. Record the commands first so transparent
    # margins cost neither texture memory nor blending bandwidth. Cairo
    # reports outward-rounded ink extents within the widget's clip.
    bounds = cairo.Rectangle(-padding, -padding, width + padding * 2, height + padding * 2)
    recording = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, bounds)
    cr = cairo.Context(recording)
    draw(cr, width, height)
    x, y, w, h = map(int, recording.ink_extents())
    if not w or not h:
        return

    # A Cairo node can be uploaded again every time Android changes the
    # pixels below it. GTK retains a texture node until queue_draw() or
    # a size change requests a fresh snapshot. Replay at device resolution
    # and put the cropped texture back in the widget's logical coordinates.
    scale = artwork_scale(widget)
    pixels_w, pixels_h = max(1, round(w * scale)), max(1, round(h * scale))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, pixels_w, pixels_h)
    # Align both edges to the allocated pixels even at fractional scales.
    surface.set_device_scale(pixels_w / w, pixels_h / h)
    target = cairo.Context(surface)
    target.set_source_surface(recording, -x, -y)
    target.paint()
    surface.flush()

    # Cairo ARGB32 is premultiplied and native-endian. Pass bytes explicitly
    # so PyGObject copies the buffer in bulk instead of marshalling a
    # memoryview element by element. Keep the surface stride for row padding.
    fmt = (
        Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED
        if sys.byteorder == "little"
        else Gdk.MemoryFormat.A8R8G8B8_PREMULTIPLIED
    )
    texture = Gdk.MemoryTexture.new(
        surface.get_width(), surface.get_height(), fmt,
        GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride(),
    )
    snapshot.append_texture(texture, Graphene.Rect().init(x, y, w, h))
