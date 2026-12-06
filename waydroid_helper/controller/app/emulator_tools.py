"""Device actions for the embedded window's Tools menu."""

import asyncio
import secrets
import tempfile
from gettext import gettext as _
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from waydroid_helper.compat_widget.file_dialog import FileDialog
from waydroid_helper.util.host import FLATPAK, adb_environment, host_command, host_data_dir
from waydroid_helper.controller.app.emulator_display import device_command
from waydroid_helper.controller.app.emulator_preferences import EmulatorPreferences
from waydroid_helper.controller.app.emulator_location import VirtualLocation
from waydroid_helper.util.log import logger


def _write_file_stream(src: Path, dest: Path) -> None:
    """Stream-copy src into dest via GIO so Flatpak document-portal grants work."""
    out = Gio.File.new_for_path(str(dest)).replace(
        None, False, Gio.FileCreateFlags.NONE, None
    )
    try:
        with src.open("rb") as fh:
            while chunk := fh.read(1024 * 1024):
                ok, _written = out.write_all(chunk, None)
                if not ok:
                    raise OSError(f"Short write while saving {dest}")
        out.close(None)
    except BaseException:
        cancel = Gio.Cancellable()
        cancel.cancel()
        try:
            out.close(cancel)
        except GLib.Error:
            pass
        raise


class EmulatorTools:
    def __init__(self, window):
        self.window = window
        self.location = VirtualLocation(window.preferences)
        self.location_window = None
        self.record_task = None
        self.record_pid = None
        self.record_ready = asyncio.Event()

    @property
    def serial(self):
        return self.window.scrcpy_lifecycle.adb_helper.serial

    def pick_file(self, title, pattern, callback, suggested=None):
        chooser = FileDialog(parent=self.window, title=title, modal=True)
        filt = Gtk.FileFilter()
        filt.set_name(pattern)
        filt.add_pattern(pattern)

        def chosen(ok, path):
            if ok and path:
                self.window.run_device_action(lambda: callback(Path(path)))

        if suggested:
            chooser.save_file(chosen, suggested_name=suggested, file_filter=filt)
        else:
            chooser.open_file(chosen, file_filter=filt)

    def screenshot(self):
        self.pick_file(_("Screenshot"), "*.png", self._screenshot, "Waydroid.png")

    async def _screenshot(self, path):
        data = await device_command(self.serial, "exec-out", "screencap", "-p")
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError(_("Android returned an invalid screenshot."))
        # Replace the destination only after the full image was received.
        await asyncio.to_thread(
            Gio.File.new_for_path(str(path)).replace_contents,
            data,
            None,
            False,
            Gio.FileCreateFlags.NONE,
            None,
        )
        self.window.show_notification(_("Screenshot saved"))

    def install_apk(self):
        self.pick_file(_("Install APK"), "*.apk", self._install)

    async def _install(self, path):
        result = await device_command(
            self.serial, "install", "-r", str(path), timeout=180
        )
        if "Success" not in result.decode(errors="replace").splitlines():
            raise RuntimeError(
                result.decode(errors="replace").strip() or _("APK installation failed.")
            )
        self.window.show_notification(_("APK installed"))

    def toggle_record(self):
        if self.record_task:
            self.window.run_device_action(self.stop_recording)
        else:
            self.pick_file(_("Screen recording"), "*.mp4", self._record, "Waydroid.mp4")

    async def _record(self, path):
        if self.record_task:
            return
        self.record_task = asyncio.current_task()
        self.record_ready.clear()
        remote = f"/data/local/tmp/wdh-{secrets.token_hex(10)}.mp4"
        proc = None
        serial = self.serial
        recorded = False
        empty_recording = False
        saved = False
        try:
            # Capture only this Android display. The shell replaces itself with
            # screenrecord, so SIGINT targets this recording and finalizes MP4.
            proc = await asyncio.create_subprocess_exec(
                "adb",
                "-s",
                serial,
                "shell",
                f"echo $$; exec screenrecord {remote}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=adb_environment(),
            )
            line = await asyncio.wait_for(proc.stdout.readline(), 8)
            if not line.strip().isdigit():
                raise RuntimeError(_("Could not start screen recording."))
            self.record_pid = line.strip().decode()
            self.record_ready.set()
            self.window.show_notification(_("Recording started"))
            stdout, stderr = await asyncio.wait_for(proc.communicate(), 195)
            if proc.returncode not in (0, 130):
                raise RuntimeError(
                    (stderr or stdout).decode(errors="replace").strip()
                    or _("Recording failed.")
                )
            recorded = True
            cache_root = Path(GLib.get_user_cache_dir()) / "waydroid-helper"
            cache_root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                prefix="wdh-record-", dir=cache_root
            ) as directory:
                movie = Path(directory) / "recording.mp4"
                await device_command(serial, "pull", remote, str(movie), timeout=180)
                if not movie.stat().st_size:
                    empty_recording = True
                    raise RuntimeError(_("Android returned an empty recording."))
                await asyncio.to_thread(_write_file_stream, movie, path)
                saved = True
            self.window.show_notification(_("Recording saved"))
        finally:
            if proc and proc.returncode is None:
                proc.kill()
                await proc.wait()
            try:
                if saved or empty_recording or not recorded:
                    try:
                        await device_command(serial, "shell", "rm", "-f", remote)
                    except Exception:
                        logger.warning(
                            "Failed to clean up temporary Android recording %s", remote
                        )
                else:
                    logger.warning(
                        "Preserving Android recording %s after save failure", remote
                    )
            finally:
                self.record_task = self.record_pid = None
                self.record_ready.set()

    async def stop_recording(self):
        task = self.record_task
        if task is None:
            return
        # The user may stop immediately after choosing the destination, before
        # adb has returned a PID. Wait for startup or failure, then finalize
        # this exact recording before the session is disconnected.
        await self.record_ready.wait()
        if self.record_pid and self.record_task is task:
            pid, self.record_pid = self.record_pid, None
            await device_command(self.serial, "shell", "kill", "-2", pid)
        await asyncio.shield(task)

    async def finish(self):
        for cleanup in (self.stop_recording, self.location.detach):
            try:
                await cleanup()
            except Exception:
                logger.exception("Android tool cleanup failed: %s", cleanup.__name__)

    async def rotate(self):
        current = (
            (await device_command(self.serial, "shell", "wm", "user-rotation"))
            .decode()
            .split()
        )
        orientation = int(current[-1]) if current and current[-1].isdigit() else 0
        await device_command(
            self.serial,
            "shell",
            "wm",
            "user-rotation",
            "lock",
            str((orientation + 1) % 4),
        )
        self.window._queue_resolution_refresh()

    def shared_folders(self, side):
        from urllib.parse import quote
        from waydroid_helper.shared_folder import SharedFoldersWidget

        dialog = EmulatorPreferences(self.window, _("Shared folders"))
        panel = SharedFoldersWidget()
        panel.connect("updated", lambda *_: panel.restart_service())
        if side == "settings":
            dialog.page.add(panel)
        else:
            choices = Adw.PreferencesGroup(title=_("Choose a shared folder"))
            dialog.page.add(choices)
            rows = []

            def update(*_args):
                for row in rows:
                    choices.remove(row)
                rows.clear()
                for folder in panel.list_store:
                    path = Path(
                        folder.source if side == "host" else folder.target
                    ).expanduser()
                    row = Adw.ActionRow(
                        title=GLib.markup_escape_text(str(path)), activatable=True
                    )
                    row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))

                    def open_folder(_button, selected=path):
                        if side == "host":
                            uri = selected.absolute().as_uri()
                            if FLATPAK:
                                # A saved host path can be outside the document
                                # portal grants of this particular app instance.
                                Gio.Subprocess.new(host_command("gio", "open", uri), Gio.SubprocessFlags.NONE)
                            else:
                                Gtk.show_uri(self.window, uri, 0)
                        else:
                            media = host_data_dir() / "waydroid/data/media/0"
                            if not selected.is_relative_to(media):
                                self.window.show_notification(
                                    _("This folder is outside Android shared storage.")
                                )
                                return
                            uri = (
                                "content://com.android.externalstorage.documents/document/"
                                + quote(
                                    "primary:" + str(selected.relative_to(media)),
                                    safe="",
                                )
                            )
                            self.window.run_device_action(
                                lambda: device_command(
                                    self.serial,
                                    "shell",
                                    "am",
                                    "start",
                                    "-a",
                                    "android.intent.action.VIEW",
                                    "-d",
                                    uri,
                                    "-t",
                                    "vnd.android.document/directory",
                                )
                            )
                        dialog.close()

                    row.connect("activated", open_folder)
                    rows.append(row)
                    choices.add(row)
                choices.set_description(
                    None if rows else _("No shared folder configured.")
                )

            panel.list_store.connect("items-changed", update)
            update()
        dialog.present()

    async def virtual_location(self):
        try:
            if not await self.window.require_extension("mockgps"):
                return
            from waydroid_helper.controller.app.emulator_location_dialog import VirtualLocationWindow

            if self.location_window is None:
                self.location_window = VirtualLocationWindow(self.window, self.location)
                self.location_window.connect("unrealize", self._location_window_closed)
            self.location_window.present()
        except Exception as error:
            logger.warning("Could not open virtual location: %s", error)
            self.window.show_notification(str(error))

    def _location_window_closed(self, *_):
        self.location_window = None

    async def diagnostics(self):
        from waydroid_helper.controller.app.emulator_display import read_mode

        mode, release = await asyncio.gather(
            read_mode(self.serial),
            device_command(self.serial, "shell", "getprop", "ro.build.version.release"),
        )
        info = (
            f"Android {release.decode().strip()}\n{mode.width} × {mode.height} · {mode.dpi} DPI"
            f"\nADB {self.serial}\nWayland {self.window.session.socket}"
        )
        dialog = EmulatorPreferences(self.window, _("Device diagnostics"), height=240)
        details = Adw.PreferencesGroup()
        details.add(Gtk.Label(label=info, selectable=True, wrap=True, xalign=0))
        dialog.page.add(details)
        dialog.present()
