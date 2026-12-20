"""GObject signal connections that do not keep the receiver alive."""

import weakref
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from gi.repository import GObject


@final
class WeakCallback:
    def __init__(self, callback, *user_args, **user_kwargs):
        from gi.repository import GObject

        # GTK can retain a widget while PyGObject replaces its Python wrapper.
        # Follow the native object's lifetime without keeping it alive.
        receiver = callback.__self__
        self._receiver = (
            receiver.weak_ref() if isinstance(receiver, GObject.Object) else weakref.ref(receiver)
        )
        self._method = callback.__func__
        self.gobject_token: int | None = None
        self.sender = None
        self.user_args = user_args
        self.user_kwargs = user_kwargs

    def __call__(self, *args, **kwargs):
        receiver = self._receiver()
        if receiver is None:
            self.disconnect()
            return None
        return self._method(receiver, *args, *self.user_args, **{**self.user_kwargs, **kwargs})

    def disconnect(self) -> None:
        """Detach once, including when another lifecycle hook already did so."""
        sender = self.sender() if self.sender else None
        token = self.gobject_token
        self.sender = self.gobject_token = None
        if sender is not None and token is not None and sender.handler_is_connected(token):
            sender.disconnect(token)


def connect_weakly(
    sender: "GObject.Object", signal: str, callback, *user_args, **user_kwargs
) -> WeakCallback:
    """Connect a bound method and return a handle for optional early teardown."""
    weak_cb = WeakCallback(callback, *user_args, **user_kwargs)
    weak_cb.sender = sender.weak_ref()
    weak_cb.gobject_token = sender.connect(signal, weak_cb)
    return weak_cb
