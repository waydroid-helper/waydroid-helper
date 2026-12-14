"""File picker compatibility for GTK before and after 4.10."""

from collections.abc import Callable
from gettext import gettext as _
from typing import final

from gi.repository import Gio, GLib, GObject, Gtk

from waydroid_helper.util import logger

from . import GTK_VERSION

FileCallback = Callable[[bool, str | None], None]


@final
class FileDialog(GObject.Object):
    __gtype_name__ = "FileDialog"

    def __init__(self, parent: Gtk.Window | None = None, title: str | None = None, modal: bool = True):
        super().__init__()
        self._parent = parent
        self._title = title or ""
        self._modal = modal

    def select_folder(self, callback: FileCallback):
        self._choose(Gtk.FileChooserAction.SELECT_FOLDER, callback)

    def open_file(self, callback: FileCallback, file_filter=None, initial_folder=None):
        self._choose(Gtk.FileChooserAction.OPEN, callback, file_filter, initial_folder)

    def save_file(self, callback: FileCallback, suggested_name=None, file_filter=None, initial_folder=None):
        self._choose(Gtk.FileChooserAction.SAVE, callback, file_filter, initial_folder, suggested_name)

    def _choose(self, action, callback, file_filter=None, initial_folder=None, suggested_name=None):
        folder = Gio.File.new_for_path(initial_folder) if initial_folder else None
        if GTK_VERSION < (4, 10, 0):
            self._choose_legacy(action, callback, file_filter, folder, suggested_name)
            return

        dialog = Gtk.FileDialog(title=self._title, modal=self._modal)
        if suggested_name:
            dialog.set_initial_name(suggested_name)
        if file_filter:
            dialog.set_default_filter(file_filter)
        if folder:
            dialog.set_initial_folder(folder)

        # Each async operation must be paired with its own finish function.
        # Run the application callback outside the GTK error handler so a
        # downstream failure cannot trigger a second, spurious cancellation.
        begin, finish = {
            Gtk.FileChooserAction.OPEN: (dialog.open, dialog.open_finish),
            Gtk.FileChooserAction.SAVE: (dialog.save, dialog.save_finish),
            Gtk.FileChooserAction.SELECT_FOLDER: (dialog.select_folder, dialog.select_folder_finish),
        }[action]

        def completed(_dialog, result, *_args):
            try:
                file = finish(result)
            except GLib.Error as error:
                logger.debug("File selection ended: %s", error)
                file = None
            callback(file is not None, file.get_path() if file else None)

        begin(self._parent, None, completed)

    def _choose_legacy(self, action, callback, file_filter, folder, suggested_name):
        dialog = Gtk.FileChooserDialog(
            title=self._title, modal=self._modal, transient_for=self._parent, action=action,
        )
        dialog.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        dialog.add_button(_("Select"), Gtk.ResponseType.ACCEPT)
        if suggested_name:
            dialog.set_current_name(suggested_name)
        if file_filter:
            dialog.set_filter(file_filter)
        if folder:
            try:
                dialog.set_current_folder(folder)
            except GLib.Error as error:
                logger.warning("Failed to set current folder: %s", error)

        def completed(chooser, response):
            try:
                file = chooser.get_file() if response == Gtk.ResponseType.ACCEPT else None
                callback(file is not None, file.get_path() if file else None)
            finally:
                chooser.destroy()

        dialog.connect("response", completed)
        dialog.present()
