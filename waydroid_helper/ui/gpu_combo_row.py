from gettext import gettext as _
from operator import attrgetter
from typing import cast

from gi.repository import Adw, Gio, GObject, Gtk

from .popovers import choice_factory


class OptionItem(GObject.Object):
    label = GObject.Property(type=str, default="")
    value = GObject.Property(type=str, default="")

    def __init__(self, label: str = "", value: str = ""):
        super().__init__()
        self.label = label
        self.value = value


class GpuComboRow(Adw.ComboRow):
    __gtype_name__ = "GpuComboRow"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        self.store = Gio.ListStore(item_type=OptionItem)
        get_label = attrgetter("label")
        self.set_factory(choice_factory(popup=False, get_text=get_label))
        self.set_list_factory(choice_factory(get_text=get_label))
        self.set_model(self.store)

    def set_gpu_info(self, devices: list[tuple[str, str]]):
        """Populate the widget from SDK values supplied by the page."""
        self.clear_options()
        self.add_option(_("Default"), "")
        for path, label in devices:
            self.add_option(label=label, value=path)

    def add_option(self, label: str, value: str):
        item = OptionItem(label=label, value=value)
        self.store.append(item)
        return self

    def add_options(self, options: list[tuple[str, str]] | list[dict[str, str]]):
        for option in options:
            if isinstance(option, (list, tuple)):
                label, value = option
            elif isinstance(option, dict):
                label = option["label"]
                value = option["value"]
            else:
                raise ValueError(
                    "Option must be a (label, value) tuple or a dictionary with 'label' and 'value' keys"
                )

            self.add_option(label, value)
        return self

    def clear_options(self):
        self.store.remove_all()
        return self

    def find_index_by_value(self, value: str):
        n_items = self.store.get_n_items()
        for i in range(n_items):
            item = self.store.get_item(i)
            item = cast(OptionItem, item)
            if item.value == value:
                return i
        return Gtk.INVALID_LIST_POSITION

    def find_label_by_value(self, value: str):
        n_items = self.store.get_n_items()
        for i in range(n_items):
            item = self.store.get_item(i)
            item = cast(OptionItem, item)
            if item.value == value:
                return item.label
        return None

    def find_value_by_label(self, label: str):
        n_items = self.store.get_n_items()
        for i in range(n_items):
            item = self.store.get_item(i)
            item = cast(OptionItem, item)
            if item.label == label:
                return item.value
        return None

    def get_selected_value(self):
        selected_index = self.get_selected()
        if selected_index != Gtk.INVALID_LIST_POSITION:
            item = self.store.get_item(selected_index)
            item = cast(OptionItem, item)
            return item.value
        return None

    def get_selected_label(self):
        selected_index = self.get_selected()
        if selected_index != Gtk.INVALID_LIST_POSITION:
            item = self.store.get_item(selected_index)
            item = cast(OptionItem, item)
            return item.label
        return None

    def set_selected_value(self, value: str):
        index = self.find_index_by_value(value)
        if index != Gtk.INVALID_LIST_POSITION:
            self.set_selected(index)
            return True
        return False

    def set_selected_label(self, label: str):
        value = self.find_value_by_label(label)
        if value is not None:
            return self.set_selected_value(value)
        return False
