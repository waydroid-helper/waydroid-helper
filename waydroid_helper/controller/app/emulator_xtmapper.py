"""Adapt the emulator window to the XtMapper controller and its temporary editor."""

from gettext import gettext as _

from waydroid_helper.controller.xtmapper.controller import Draft, Foreground
from waydroid_helper.util.subprocess_manager import launch_helper

PREFERENCE = "emulator-key-mapper"


class EmulatorMapperHost:
    def __init__(self, window):
        self._window = window

    @property
    def closing(self):
        return self._window._is_closing or self._window.restarting

    @property
    def helper_editing(self):
        return self._window.profiles.edit is not None

    @property
    def preferred(self):
        return self._window.preferences.get_string(PREFERENCE) == "xtmapper"

    @property
    def foreground(self):
        return Foreground(self._window.foreground_package, self._window.foreground_task)

    @property
    def resolution(self):
        # The geometry retains the previous display until the new handshake.
        if not self._window.server.input_available():
            return None
        return self._window.screen_geometry.get_resolution()

    async def require_extension(self, *, restore):
        if not restore:
            return await self._window.require_extension("xtmapper")
        if not await self._window.extension_repository.is_installed("xtmapper"):
            self._window.preferences.reset(PREFERENCE)
            raise RuntimeError(_("The XtMapper extension is missing. Using Waydroid Helper."))
        return True

    async def show_extension(self):
        await launch_helper("--open-extension", "xtmapper")

    async def release_helper(self):
        await self._window.ime_setup.detach()

    def restore_helper(self, serial):
        ime = self._window.ime_setup
        if not ime.serial and not self.closing:
            ime.attach(serial)

    def remember(self, enabled, *, restore):
        name = "xtmapper" if enabled else "helper"
        if not self._window.preferences.set_string(PREFERENCE, name):
            raise RuntimeError(_("Could not save the key mapper setting."))
        dialog = self._window.device_settings
        if enabled and not restore and dialog and dialog.stack.get_visible_child_name() == "input":
            dialog.force_close()

    def route_changed(self):
        self._window.mapper_changed()

    def sync(self):
        self._window.sync_mapper_settings()

    def notify(self, text):
        self._window.show_notification(text, duration_ms=4000)

    def focus_task(self, task):
        if self._window.android_tasks:
            self._window.android_tasks.command("focus", task)

    def show_editor(self, draft: Draft):
        from waydroid_helper.controller.xtmapper.ui.editor import XtMapperEditor

        window = self._window
        editor = XtMapperEditor(
            window,
            draft.source.package,
            draft.session,
            draft.source.labels,
            cancel=window.xtmapper.cancel_edit,
            save=window.xtmapper.save_edit,
        )
        window.editors.present(editor)

    def hide_editor(self):
        self._window.editors.dismiss()

    def refresh_editor(self):
        if editor := self._window.editors.current:
            editor.sync()
