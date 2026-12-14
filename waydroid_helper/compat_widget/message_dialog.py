"""Present a confirmation and normalize responses across GTK and Libadwaita."""

import asyncio
from collections.abc import Callable

from gi.repository import Adw, Gtk

from . import ADW_VERSION

if ADW_VERSION >= (1, 5, 0):
    base_dialog = Adw.AlertDialog
elif ADW_VERSION >= (1, 2, 0):
    base_dialog = Adw.MessageDialog
else:
    base_dialog = Gtk.MessageDialog


class MessageDialog(base_dialog):
    def __init__(self, heading: str, body: str, parent: Gtk.Window | None, modal: bool = True):
        if ADW_VERSION >= (1, 5, 0):
            super().__init__(heading=heading, body=body)
        elif ADW_VERSION >= (1, 2, 0):
            super().__init__(transient_for=parent, modal=modal, heading=heading, body=body)
        else:
            super().__init__(text=heading, secondary_text=body, transient_for=parent, modal=modal)
            self.connect_after("response", lambda dialog, _response: dialog.destroy())
        self._parent = parent
        self._responses = {}

    def add_response(self, id: Gtk.ResponseType, label: str) -> None:
        if ADW_VERSION < (1, 2, 0):
            super().add_button(label, id)
        else:
            super().add_response(id.value_nick, label)
        self._responses[id.value_nick] = self._responses[id] = id

    def set_response_appearance(self, id: Gtk.ResponseType, css_class: str) -> None:
        if ADW_VERSION < (1, 2, 0):
            super().get_widget_for_response(id).add_css_class(css_class)
            return
        appearance = {
            "destructive-action": Adw.ResponseAppearance.DESTRUCTIVE,
            "suggested-action": Adw.ResponseAppearance.SUGGESTED,
        }
        super().set_response_appearance(
            id.value_nick, appearance.get(css_class, Adw.ResponseAppearance.DEFAULT)
        )

    def set_default_response(self, id: Gtk.ResponseType) -> None:
        super().set_default_response(id if ADW_VERSION < (1, 2, 0) else id.value_nick)

    def set_extra_child(self, child: Gtk.Widget) -> None:
        if ADW_VERSION < (1, 2, 0):
            self.get_message_area().append(child)
        else:
            super().set_extra_child(child)

    def present(self) -> None:
        if ADW_VERSION >= (1, 5, 0):
            super().present(self._parent)
        else:
            super().present()

    def on_response(self, callback: Callable[["MessageDialog", Gtk.ResponseType], None]) -> int:
        # GTK emits integers and Adwaita emits nicknames. Only accept responses
        # offered by this dialog. Dismissal must always resolve a pending choice.
        def respond(dialog, response):
            callback(dialog, dialog._responses.get(response, Gtk.ResponseType.CLOSE))

        return self.connect("response", respond)

    async def wait_response(self) -> Gtk.ResponseType:
        choice = asyncio.get_running_loop().create_future()

        def respond(_dialog, response):
            if not choice.done():
                choice.set_result(response)

        token = self.on_response(respond)
        try:
            self.present()
            return await choice
        finally:
            if self.handler_is_connected(token):
                self.disconnect(token)
