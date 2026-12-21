"""Present the same content as a native dialog or a transient window."""

from gi.repository import Adw, GLib, GObject, Gtk

from . import ADW_VERSION

_NATIVE_DIALOG = ADW_VERSION >= (1, 5, 0)
_BaseDialog = Adw.Dialog if _NATIVE_DIALOG else Adw.Window


class Dialog(_BaseDialog):
    __gtype_name__ = "Dialog"

    if _NATIVE_DIALOG:
        __gsignals__ = {
            "close-request": (GObject.SignalFlags.RUN_LAST, bool, ()),
        }

    def __init__(
        self,
        title: str = "",
        content_widget: Gtk.Widget | None = None,
        parent: Gtk.Window | None = None,
        modal: bool = True,
        content_height: int = 200,
        content_width: int = 400,
        **kwargs,
    ):
        if _NATIVE_DIALOG:
            super().__init__(
                content_height=content_height, content_width=content_width, **kwargs
            )
            if title:
                self.set_title(title)
            # An Adw.Dialog must block the initial close attempt to give a
            # handler (e.g. the terminal's confirmation prompt) the same veto
            # it gets from Gtk.Window. Only an accepted request may bypass it.
            self.set_can_close(False)
            self.connect("close-attempt", self._on_close_attempt)
        else:
            super().__init__(title=title, transient_for=parent, modal=modal, **kwargs)
            self.set_default_size(content_width, content_height)
            self.add_css_class("dialog")
        self._parent = parent
        if content_widget is not None:
            self.set_content(content_widget)

    @staticmethod
    def _on_close_attempt(dialog) -> None:
        if not dialog.emit("close-request"):
            # A standalone dialog is still inside Gtk.Window's close-request
            # handler here. GTK ignores a recursive close until it returns.
            GLib.idle_add(dialog.force_close)

    def set_content(self, widget: Gtk.Widget | None) -> None:
        if _NATIVE_DIALOG:
            self.set_child(widget)
        else:
            super().set_content(widget)

    def get_content(self) -> Gtk.Widget | None:
        return self.get_child() if _NATIVE_DIALOG else super().get_content()

    def present(self) -> None:
        if not _NATIVE_DIALOG:
            super().present()
            return
        parent = self._parent
        if parent is None:
            app = Gtk.Application.get_default()
            if isinstance(app, Gtk.Application):
                parent = app.get_active_window()
        super().present(parent)

    def force_close(self) -> None:
        if _NATIVE_DIALOG:
            self.set_can_close(True)
            super().close()
        else:
            self.destroy()
