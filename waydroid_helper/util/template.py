from typing import Callable, TypeVar

T = TypeVar("T")


def template(resource_path: str) -> Callable[[type[T]], type[T]]:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    def decorator(cls: type[T]) -> type[T]:
        return Gtk.Template(resource_path=resource_path)(cls)

    return decorator
